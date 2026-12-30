import os
import re
import yaml
import shutil
import time
import subprocess
import sys
import json
import traceback
from typing import Optional, Tuple
from .validation import validate_experiment_config
from .canonicalization import canonicalize
from .failure_marker import write_failure_marker
from .capsule_registry import check_registry
from .running_marker import write_running_marker, clear_running_marker
from .constants import ROOT_DIR, CONFIG_ARCHIVE_DIR, EXPERIMENTS_DIR, PROCESSED_SUFFIX, RESULTS_DIR, VIOLATIONS_DIR, REPORTS_DIR, AUDIT_LOCK_PATH, ACTIVE_CONFIG_PATH


# Markers for locating the load-bearing error line in captured subprocess
# output. Split into two tiers so we prefer specific errors (DB / typed
# exceptions / our own [FAILURE] tag) over generic wrappers (Dagster's
# outer "Error occurred while executing op" line, which merely wraps the
# real error one line up).
_SPECIFIC_ERROR_MARKERS = (
    "[SDK] Exception", "[FAILURE]",
    "Catalog Error", "IntegrityError", "ProgrammingError",
    "ValueError", "TypeError", "KeyError", "AttributeError",
    "FileNotFoundError", "PermissionError",
)
_GENERIC_ERROR_MARKERS = ("Error:", "Exception:", "Traceback")


def _extract_error_summary(captured: str) -> str:
    """Return a one-line, load-bearing error message from subprocess output.

    Prefers specific error markers (DB errors, typed Python exceptions,
    our own [FAILURE] tag) over generic ones (`Error:`, `Exception:`).
    Within a tier, walks from the end. Falls back to the last non-blank
    line if nothing matches.

    This becomes the `error` field of the failure marker — what the agent
    sees as `detail` from /status. Actionable > verbose."""
    if not captured:
        return "subprocess produced no output"
    lines = [ln.strip() for ln in captured.splitlines() if ln.strip()]
    if not lines:
        return "subprocess produced no output"
    for line in reversed(lines):
        if any(marker in line for marker in _SPECIFIC_ERROR_MARKERS):
            return line
    for line in reversed(lines):
        if any(marker in line for marker in _GENERIC_ERROR_MARKERS):
            return line
    return lines[-1]


def _tail_lines(text: str, n: int = 50) -> str:
    """Return the last n lines of text as a single string. Used for the
    `traceback` field of the failure marker — enough context to debug
    without the marker file becoming a full log dump."""
    if not text:
        return ""
    return "\n".join(text.splitlines()[-n:])


# Dagster op names follow: e_<8hex>__<engine_prefix>_benchmark_<suite>
# Engine prefix comes from utils/common.py::get_engine_asset_prefix: `pg_` for
# postgres, `<engine>_` for everything else. So the string between `__` and
# `_benchmark` in the op name is the engine's asset prefix.
_OP_NAME_RE = re.compile(r'executing op "e_[0-9a-f]{8}__(.+?)_benchmark')

# Inverse of get_engine_asset_prefix. Only `pg` is asymmetric; every other
# engine prefix is its own name.
_ASSET_PREFIX_TO_ENGINE = {"pg": "postgres"}


def _extract_failing_engine(captured: str) -> Optional[str]:
    """Return the engine name of the failing op if the traceback names one.

    Dagster wraps every step's exception in an outer message of the form
    `Error occurred while executing op "e_<id>__<engine>_benchmark_..."`.
    In a multi-engine run, a bare error line like `Parser Error at or near
    "GROUP"` is ambiguous (DuckDB and Postgres both use `Parser Error:`);
    without the op name the agent has to guess which engine failed and
    burns turns doing so — the failure mode observed in the 2026-07-03
    v5 live-fire (specimen equivalents on the sqlbenchdag side).

    Returns None if no op-name pattern matches. Walks from the END of the
    captured output so we get the LAST failing op — the one that
    ultimately killed the subprocess."""
    if not captured:
        return None
    matches = _OP_NAME_RE.findall(captured)
    if not matches:
        return None
    prefix = matches[-1]
    return _ASSET_PREFIX_TO_ENGINE.get(prefix, prefix)
from .utils.capsule_readme import write_capsule_readme
from .utils.cube_export import (
    collect_capsule_telemetry,
    write_capsule_cube,
    write_raw_runs_csv,
)
from .utils.hasher import generate_experiment_hash, generate_integrity_seal
from .utils.host_quietness import evaluate_quietness_gate
from .utils.common import copy_suite_queries
from .utils.semantic_auditor import SemanticAuditor
from .harness import IsolationHarness

def select_pilot_partitions(keys: list, max_partitions: int = 2) -> list:
    """Return boundary partitions (first + last, deduped) for a fast Pre-Commitment Pilot Gate."""
    if not keys:
        return [None]
    if len(keys) <= max_partitions:
        return list(keys)
    picked = [keys[0], keys[-1]]
    return list(dict.fromkeys(picked))


def detect_pilot_anomalies(
    pilot_dir: str,
    telemetry: dict,
    *,
    env: dict | None = None,
) -> list[str]:
    """Run mechanical validity checks over pilot outputs so confounders surface before full runs."""
    import math

    anomalies: list[str] = []
    e = env if env is not None else os.environ

    work_root = (e.get("SBD_WORK_ROOT") or "").strip()
    uv_cache = (e.get("UV_CACHE_DIR") or "").strip()
    if work_root:
        work_real = os.path.realpath(work_root)
        if not uv_cache:
            anomalies.append(
                f"UV_CACHE_DIR is unset while SBD_WORK_ROOT={work_root!r}; "
                "isolated engine wheels may page off slow root EBS under drop_caches=3."
            )
        else:
            uv_real = os.path.realpath(uv_cache)
            if uv_real != work_real and not uv_real.startswith(work_real + os.sep):
                anomalies.append(
                    f"UV_CACHE_DIR={uv_cache!r} lies outside SBD_WORK_ROOT={work_root!r}; "
                    "isolated engine wheels may page off a different disk under drop_caches=3."
                )

    for layout in telemetry.get("physical_layout") or []:
        if not isinstance(layout, dict):
            continue
        n_rows = int(layout.get("num_rows") or 0)
        n_rgs = int(layout.get("num_row_groups") or 0)
        min_r = int(layout.get("min_rows_per_rg") or 0)
        max_r = int(layout.get("max_rows_per_rg") or 0)
        if n_rgs > 2 and max_r > 0 and n_rows > 0:
            expected_min_rgs = math.ceil(n_rows / max_r)
            if min_r < 0.25 * max_r and n_rgs > expected_min_rgs + 1:
                anomalies.append(
                    f"Parquet stub row-group fragmentation in {layout.get('filename')}: "
                    f"{n_rgs} RGs (min={min_r:,}, max={max_r:,}, expected ~{expected_min_rgs} RGs)."
                )

    frag_dir = os.path.join(pilot_dir, "fragments")
    init_presence: dict[str, dict[str, bool]] = {}
    if os.path.isdir(frag_dir):
        for fname in sorted(os.listdir(frag_dir)):
            if not fname.endswith(".json"):
                continue
            try:
                with open(os.path.join(frag_dir, fname), "r", encoding="utf-8") as fh:
                    payload = json.load(fh)
            except (OSError, json.JSONDecodeError):
                continue
            meta = payload.get("meta") or {}
            metrics = payload.get("metrics") or {}
            params = payload.get("parameters") or {}
            eng = str(meta.get("engine") or "")
            asset = str(meta.get("asset") or "")
            mode = str(params.get("object_store.mode") or "local").lower()
            has_init = metrics.get("init_seconds") is not None
            if eng:
                init_presence.setdefault(eng, {})
                init_presence[eng][mode] = init_presence[eng].get(mode, False) or has_init
            dur = metrics.get("duration_seconds")
            if (
                mode == "local"
                and isinstance(dur, (int, float))
                and dur > 0.15
                and (asset.endswith("_q0") or asset.endswith("_count"))
            ):
                anomalies.append(
                    f"High local metadata-query floor on {eng} ({asset}): {dur:.3f}s > 0.15s "
                    "(check cold .so binary demand-paging or warm-touch before timing)."
                )

    for eng, modes in sorted(init_presence.items()):
        if modes.get("s3") and ("local" in modes) and not modes.get("local"):
            anomalies.append(
                f"Asymmetric init_seconds for engine={eng!r}: present on s3 but missing on local "
                "(local footer-open may be leaking inside timed duration_seconds)."
            )

    return anomalies


class ExperimentCoordinator:
    """
    Orchestrates the Zero-Copy experiment lifecycle:
    Validation -> Host Quietness Gate -> Redirection -> Execution -> Monitoring -> Commitment
    """
    
    
    def __init__(
        self,
        target_yaml: str,
        headless: bool = False,
        allow_busy_host: bool = False,
        quiet_gate: Optional[str] = None,
        pilot: bool = False,
        resume: bool = False,
    ):
        self.target_yaml = target_yaml
        self.headless = headless
        self.allow_busy_host = bool(allow_busy_host)
        self.quiet_gate = quiet_gate
        self.pilot = bool(pilot)
        self.resume = bool(resume)
        self.config = None
        self.exp_id = None
        self._quietness_decision = None
        # Raw source bytes, captured at validation — the exact text that was
        # parsed and hashed. Archived verbatim into the capsule so the stored
        # config is the author's file, not a re-serialization of it.
        self._source_yaml = None

    def _write_failure(self, stage: str, error: str, tb: str = None) -> None:
        """Write results/<exp_id>/failure.json so /status can surface the failure.
        No-op if the exp_id hasn't been assigned yet (validation failures happen
        before the hash is computed and have no ID to key the marker on)."""
        if not self.exp_id:
            return
        try:
            write_failure_marker(RESULTS_DIR, self.exp_id, stage, error, tb)
        except Exception as e:
            print(f"[WARN] could not write failure marker for {self.exp_id}: {e}")

    def run(self) -> bool:
        # 0. Safety Check
        if os.path.exists(AUDIT_LOCK_PATH):
            print("[CRITICAL] AUDIT LOCK ACTIVE. Experiment aborted for safety.")
            return False

        # Phase 1: STRICT VALIDATION
        try:
            with open(self.target_yaml, "r") as f:
                self._source_yaml = f.read()
            self.config = yaml.safe_load(self._source_yaml)

            # Canonicalize set-like fields BEFORE validation and hashing so the
            # active.yaml written below reflects the canonical form the system
            # actually operates on. The archived source config (via
            # `_archive_source_config`) still uses `self._source_yaml` — the
            # author's exact bytes — so byte-fidelity provenance is preserved.
            self.config = canonicalize(self.config)

            validate_experiment_config(self.config, source_label=os.path.basename(self.target_yaml))
            
            # Derive Identity (STRICT SHA-BASED)
            self.exp_id = generate_experiment_hash(self.config, ROOT_DIR)
            
            self.config["meta"] = self.config.get("meta", {})
            self.config["meta"]["experiment_id"] = self.exp_id
            
            # Check Registry (skipped in --pilot mode so pre-flight probes never block
            # on or mutate the permanent experiment registry).
            if not self.pilot:
                registry_status = check_registry(self.exp_id, self.config, CONFIG_ARCHIVE_DIR, results_dir=RESULTS_DIR)
                if registry_status == "duplicate":
                    print(f"[INFO] SKIPPING: Experiment {self.exp_id} already exists in registry.")
                    return True
                if registry_status == "collision":
                    print(
                        f"[CRITICAL] Hash collision: experiment_id {self.exp_id} is "
                        "already held by a different config. Refusing to run "
                        "(would silently overwrite / mis-attribute results). "
                        "See TODO.md #5."
                    )
                    return False
            else:
                self.config.setdefault("execution", {})["replication"] = 1
                print(
                    f"[PILOT] Pre-Commitment Pilot Gate active for {self.exp_id}: "
                    "replication=1 on boundary partitions (non-sealing)."
                )
                
        except Exception as e:
            print(f"[REJECTED] Experiment contract failed validation: {e}")
            return False

        # Phase 1.5: HOST QUIETNESS METROLOGY GATE
        # Guard publication-grade (`tier: verified`) runs against background
        # CPU contention or memory pressure BEFORE provisioning Dagster.
        # Exploratory runs emit an advisory warning and still record the reading.
        tier = (self.config.get("meta") or {}).get("tier")
        decision = evaluate_quietness_gate(
            tier,
            allow_busy_host=self.allow_busy_host,
            gate_mode=self.quiet_gate,
        )
        self._quietness_decision = decision
        if not decision.allowed:
            self._write_failure("host_quietness", decision.message)
            print(f"[BLOCKED] Host quietness gate: {decision.message}")
            for step in decision.report.remediation:
                print(f"          -> {step}")
            return False
        if not decision.report.quiet:
            print(f"[WARN] {decision.message}")
        elif decision.policy != "off":
            print(f"[INFO] {decision.message}")

        # Phase 2: PREPARE EXECUTION (Isolated)
        #
        # Write the canonical active.yaml FIRST (with experiment_id injected).
        # This is the single source of truth: every component that reads
        # active.yaml will see the same config, and the file can be traced back
        # to the exact experiment being run.
        with open(ACTIVE_CONFIG_PATH, 'w') as f:
            yaml.dump(self.config, f, sort_keys=False)
        print(f"[INFO] active.yaml updated → experiment_id: {self.exp_id}")

        harness = IsolationHarness(self.exp_id, persistent_resume=self.resume and not self.pilot)
        redirects = harness.provision()
        os.environ.update(redirects)

        # Point the scratchpad's active.yaml at the same config so that
        # subprocesses running inside the scratchpad read the correct experiment.
        active_path = os.path.join(redirects["SCRATCHPAD_ROOT"], "active.yaml")
        os.environ["ACTIVE_CONFIG_PATH"] = active_path
        os.makedirs(os.path.dirname(active_path), exist_ok=True)
        with open(active_path, 'w') as f:
            yaml.dump(self.config, f, sort_keys=False)

        # Phase 3: EXECUTION
        print(f"[INFO] Executing {self.exp_id} in isolated scratchpad...")

        # Write the running marker BEFORE any subprocess spawns, so /status
        # returns `running` within seconds of the coordinator picking up the
        # queue entry. Without this the status stayed `queued` for the entire
        # execution window (results dir is only created at finalize), and
        # agents polling `queued` for minutes concluded the run had stalled
        # and re-submitted — opening a race window in check_registry that
        # spawned duplicate concurrent runs (Gap 1, TODO #2 context).
        try:
            write_running_marker(RESULTS_DIR, self.exp_id)
        except Exception as e:
            print(f"[WARN] could not write running marker for {self.exp_id}: {e}")

        run_succeeded = False
        try:
            try:
                # Prepare environment
                local_env = os.environ.copy()
                t_exec0 = time.perf_counter()
                success, captured = self._execute_direct(local_env)
                t_exec_elapsed = time.perf_counter() - t_exec0

                if not success:
                    # Build the marker's `error` field: engine name (if the
                    # Dagster op-name pattern is present in the traceback) +
                    # the load-bearing error line. `[duckdb] Parser Error at
                    # or near "GROUP"` disambiguates which engine failed in a
                    # multi-engine run — without it, the agent can't tell
                    # DuckDB errors from Postgres ones (both use `Parser
                    # Error:`) and burns turns guessing.
                    engine = _extract_failing_engine(captured or "")
                    summary = _extract_error_summary(captured or "")
                    error_field = f"[{engine}] {summary}" if engine else summary
                    self._write_failure(
                        "execution",
                        error_field,
                        _tail_lines(captured or "", 50),
                    )
                    print("[FAILURE] Technical execution failed.")
                    return False

                if self.pilot:
                    run_succeeded = self._finalize_pilot(t_exec_elapsed)
                    if run_succeeded:
                        clear_running_marker(RESULTS_DIR, self.exp_id)
                    return run_succeeded

                # Phase 4: CODE-DRIFT GATE
                # The Experiment ID was computed from the code at submission; if
                # the package changed during execution, the ID no longer names
                # what actually ran. Refuse to finalize — loudly.
                drift = harness.check_integrity()
                if drift:
                    self._write_failure(
                        "drift",
                        "Code drift detected during execution: " + "; ".join(drift),
                    )
                    print("[CRITICAL] Code drift detected during execution — results NOT committed:")
                    for d in drift:
                        print(f"           {d}")
                    return False

                # Phase 5: FINAL VERIFICATION & REGISTRY
                result = self._finalize_results()
                run_succeeded = bool(result)
                # Clear the running marker on successful finalize — the
                # config archive now exists, `is_complete` becomes the
                # authoritative signal, and a stale running marker would
                # only confuse readers.
                if result:
                    clear_running_marker(RESULTS_DIR, self.exp_id)
                return result

            except Exception as e:
                # Catch-all so unexpected exceptions in the execution/finalize
                # path still produce a failure marker the /status endpoint can
                # surface. Without this, the FastAPI background task would
                # swallow the exception and the poller would hang on 'queued'.
                self._write_failure(
                    "coordinator_exception",
                    f"{type(e).__name__}: {e}",
                    traceback.format_exc(),
                )
                raise
        finally:
            if run_succeeded or not harness.persistent_resume:
                harness.cleanup()
            else:
                print(
                    f"[RESUME] Preserving partial scratchpad at {harness.scratchpad_root} "
                    "— re-run with --resume to continue."
                )
            # Belt-and-suspenders: if we exit via any non-happy path (failure
            # marker written, drift, coordinator_exception), the running
            # marker is now misleading — the run is no longer running. Clear
            # it. `is_complete` and `has_failure` take priority over the
            # running check in the status endpoint anyway, but keeping the
            # filesystem tidy avoids a class of subtle debugging distractions.
            if self.exp_id:
                clear_running_marker(RESULTS_DIR, self.exp_id)

    def _execute_direct(self, local_env: dict) -> Tuple[bool, Optional[str]]:
        """Run the executor subprocess for each partition + a final reporting pass.

        Returns (success, captured_output). captured_output is None on
        success and the combined stdout+stderr of the first failing
        subprocess on failure — used by run() to write an actionable
        `error` and `traceback` into the failure marker.
        """
        from .utils.common import generate_partition_keys

        matrix = self.config.get("execution", {}).get("matrix") or self.config.get("execution", {}).get("dimensions")
        all_keys = generate_partition_keys(matrix)
        keys = select_pilot_partitions(all_keys) if self.pilot else (all_keys if all_keys else [None])

        checkpoint_path = (
            os.path.join(local_env["SCRATCHPAD_ROOT"], "completed_partitions.json")
            if self.resume and local_env.get("SCRATCHPAD_ROOT")
            else None
        )
        completed_set: set[str] = set()
        if checkpoint_path:
            try:
                with open(checkpoint_path, "r", encoding="utf-8") as cfh:
                    completed_set = set(json.load(cfh))
            except (OSError, json.JSONDecodeError):
                completed_set = set()

        overall_success = True
        failed_output: Optional[str] = None

        for pk in keys:
            if pk and pk in completed_set:
                print(f"       -> [RESUME] Skipping completed partition: {pk}")
                continue
            cmd = [sys.executable, "execute_run.py"]
            if pk:
                print(f"       -> Partition: {pk}")
                cmd.extend(["--partition", pk])
            else:
                cmd.append("--all")

            # capture_output=True: needed so the failure marker's error field
            # can carry the actual DB / executor error message (previously the
            # subprocess wrote to inherited stdout, so the coordinator only
            # had the exit code — TODO #2's post-mortem).
            p = subprocess.run(cmd, cwd=ROOT_DIR, env=local_env,
                               capture_output=True, text=True)
            # Relay to operator's terminal so long-running runs still show
            # progress in the server log — capturing must not blind the human.
            if p.stdout:
                print(p.stdout, end="")
            if p.stderr:
                print(p.stderr, end="", file=sys.stderr)

            if p.returncode != 0:
                overall_success = False
                if failed_output is None:
                    failed_output = (p.stdout or "") + (p.stderr or "")
            elif checkpoint_path and pk:
                completed_set.add(pk)
                with open(checkpoint_path, "w", encoding="utf-8") as cfh:
                    json.dump(sorted(completed_set), cfh, indent=2)

        # Final Reporting
        cmd_report = [sys.executable, "execute_run.py", "--reporting"]
        p_report = subprocess.run(cmd_report, cwd=ROOT_DIR, env=local_env,
                                  capture_output=True, text=True)
        if p_report.stdout:
            print(p_report.stdout, end="")
        if p_report.stderr:
            print(p_report.stderr, end="", file=sys.stderr)
        if p_report.returncode != 0 and failed_output is None:
            failed_output = (p_report.stdout or "") + (p_report.stderr or "")

        success = overall_success and p_report.returncode == 0
        return success, (None if success else failed_output)

    def _finalize_pilot(self, pilot_elapsed_s: float) -> bool:
        """Write non-sealing pilot gate artifacts + runtime estimate under `<exp_id>_pilot/`."""
        from .utils.common import generate_partition_keys

        scratchpad_results = os.environ.get("SB_RESULTS_DIR", RESULTS_DIR)
        scratch_exp_folder = os.path.join(scratchpad_results, self.exp_id)
        pilot_dest = os.path.join(RESULTS_DIR, f"{self.exp_id}_pilot")
        if os.path.exists(pilot_dest):
            shutil.rmtree(pilot_dest)
        if os.path.isdir(scratch_exp_folder):
            shutil.copytree(scratch_exp_folder, pilot_dest)
        else:
            os.makedirs(pilot_dest, exist_ok=True)

        telemetry = collect_capsule_telemetry(pilot_dest)
        anomalies = detect_pilot_anomalies(pilot_dest, telemetry)
        matrix = (self.config.get("execution") or {}).get("matrix") or {}
        total_partitions = max(1, len(generate_partition_keys(matrix)))
        pilot_partitions = max(1, len(select_pilot_partitions(generate_partition_keys(matrix))))
        orig_reps = int(
            (yaml.safe_load(self._source_yaml or "{}").get("execution") or {}).get("replication", 1)
        )
        est_full_s = round(pilot_elapsed_s * (total_partitions / pilot_partitions) * orig_reps, 1)

        summary = {
            "experiment_id": self.exp_id,
            "mode": "pilot",
            "pilot_partitions": pilot_partitions,
            "total_partitions": total_partitions,
            "full_replications": orig_reps,
            "pilot_elapsed_seconds": round(pilot_elapsed_s, 2),
            "estimated_full_seconds": est_full_s,
            "anomalies": anomalies,
            **telemetry,
        }
        with open(os.path.join(pilot_dest, "pilot_report.json"), "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=2)
        for warn in anomalies:
            print(f"[PILOT WARN] {warn}")
        print(
            f"[PILOT PASSED] {self.exp_id} ({pilot_partitions}/{total_partitions} boundary partitions, "
            f"{pilot_elapsed_s:.1f}s elapsed, est. full run ~{est_full_s:.0f}s, "
            f"{len(anomalies)} anomaly warning(s)). Report: {pilot_dest}/pilot_report.json"
        )
        return True

    def _finalize_results(self) -> bool:
        """
        Verifies results in the scratchpad, then commits them to the canonical
        results directory.

        The scratchpad env var (SB_RESULTS_DIR) is set by the harness AFTER
        coordinator constants are imported, so the module-level RESULTS_DIR
        still points to the real experiments/results/ dir.  We therefore look
        for results in the scratchpad first, then copy them to the canonical dir.
        """
        # The subprocess wrote results here (env-redirected scratchpad)
        scratchpad_results = os.environ.get("SB_RESULTS_DIR", RESULTS_DIR)
        scratch_exp_folder = os.path.join(scratchpad_results, self.exp_id)

        # Canonical destination (the real experiments/results/ dir)
        canonical_exp_folder = os.path.join(RESULTS_DIR, self.exp_id)

        csv_target = os.path.join(scratch_exp_folder, f"{self.exp_id}.csv")
        dashboard_target = os.path.join(scratch_exp_folder, f"{self.exp_id}.html")

        if not os.path.exists(csv_target) and not os.path.exists(dashboard_target):
            self._write_failure(
                "no_results",
                f"Run finished but produced no CSV or dashboard (looked at {csv_target}).",
            )
            print(f"[ERROR] Run finished but no results found (Checked {csv_target} and {dashboard_target})")
            return False

        # 1. Capture Metadata (in scratchpad first)
        from .utils.system import capture_environment, generator_id
        exec_cfg = self.config.get("execution") or {}
        gen_id = generator_id()
        metadata = {
            "experiment_id": self.exp_id,
            "timestamp": time.time(),
            "config_id": f"config_{self.exp_id}",
            # Conditions, not identity: the bench this question was answered on
            "environment": capture_environment(),
            # Effective data seed (declarative_gen): explicit even when the
            # YAML omits it — a capsule must state the seed its data came
            # from, never leave it implied by a code default.
            "dataset_seed": (self.config.get("dataset") or {}).get("seed", 42),
            # Maker's mark: which tool + build produced this capsule.
            "generator": gen_id,
            # Execution provenance: proves this capsule was executed natively by sqlbenchdag.
            "provenance": {
                "runner": "sqlbenchdag",
                "generator": gen_id,
                "target_yaml": os.path.basename(self.target_yaml),
                "cache_mode": str(exec_cfg.get("cache_mode") or "cold_process"),
                "parity_mode": str(exec_cfg.get("parity") or "row_and_value"),
                "capture_explain": bool(exec_cfg.get("capture_explain", False)),
            },
        }
        if self._quietness_decision is not None:
            metadata["host_quietness"] = self._quietness_decision.to_metadata_dict()
        telemetry = collect_capsule_telemetry(scratch_exp_folder)
        metadata.update(telemetry)
        with open(os.path.join(scratch_exp_folder, f"metadata_{self.exp_id}.json"), "w") as f:
            json.dump(metadata, f, indent=4)

        # 1.5 Semantic Audit
        auditor = SemanticAuditor()
        violations = []
        fragments_dir = os.path.join(scratch_exp_folder, "fragments")

        if os.path.exists(fragments_dir):
            for filename in os.listdir(fragments_dir):
                file_path = os.path.join(fragments_dir, filename)
                if filename.endswith(".json"):
                    with open(file_path, 'r') as f:
                        try:
                            data = json.load(f)
                            audit_res = auditor.audit_fragment(data)
                            if not audit_res["success"]:
                                violations.append(f"JSON {filename} failed audit: {audit_res['violations']}")
                        except json.JSONDecodeError as e:
                            violations.append(f"JSON {filename} is malformed: {e}")

        is_semantically_valid = len(violations) == 0
        if not is_semantically_valid:
            print(f"[WARNING] Semantic Violation Detected in {self.exp_id}: {violations}")
            violation_dest = os.path.join(VIOLATIONS_DIR, self.exp_id)
            os.makedirs(violation_dest, exist_ok=True)
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(csv_target, flags)
            with os.fdopen(fd, "rb") as src_fh, open(
                os.path.join(violation_dest, "results.csv"), "wb"
            ) as dst_fh:
                shutil.copyfileobj(src_fh, dst_fh)
            return False

        # 2. Commit scratchpad → canonical results dir
        # Guard: source and destination must be disjoint trees. A destination
        # nested inside its source turns copytree into infinite recursive
        # nesting (historical incident: 5K+ file explosion -> OOM).
        src_real = os.path.realpath(scratch_exp_folder)
        dst_real = os.path.realpath(canonical_exp_folder)
        if src_real.startswith(dst_real + os.sep) or dst_real.startswith(src_real + os.sep):
            raise RuntimeError(
                f"REFUSED: nested copy {src_real} <-> {dst_real} would recurse infinitely."
            )
        if scratch_exp_folder != canonical_exp_folder:
            if os.path.exists(canonical_exp_folder):
                # Only ever delete a folder named exactly for this experiment
                if os.path.basename(dst_real) != self.exp_id:
                    raise RuntimeError(
                        f"REFUSED: rmtree target '{dst_real}' is not this experiment's capsule."
                    )
                shutil.rmtree(canonical_exp_folder)
            shutil.copytree(scratch_exp_folder, canonical_exp_folder)
            print(f"[INFO] Results committed: {scratch_exp_folder} → {canonical_exp_folder}")

        # Update csv_target to canonical location for final log message
        csv_target = os.path.join(canonical_exp_folder, f"{self.exp_id}.csv")

        # 3. Archive the EXACT source config into the capsule.
        # Byte-faithful: the author's original file, NOT a yaml.dump
        # re-serialization. A round-trip launders formatting that carries intent
        # — underscored ints (1_000_000 -> 1000000), folded prose blocks ->
        # escaped one-liners, real unicode dashes -> \uXXXX — and so the stored
        # file would misrepresent "the exact config that ran." The Experiment ID
        # is hashed from the PARSED dict, so byte-faithful archival changes no
        # ID; the ID itself is recorded in the folder name and metadata_<ID>.json.
        experiment_config_dest = os.path.join(canonical_exp_folder, "experiment_config.yaml")
        self._archive_source_config(experiment_config_dest)

        # 3.4 Embed the queries that ran — the selected engines' dialect SQL —
        # into queries/ so a reader sees them without tracing fragments to
        # source. A convenience copy; the Experiment ID hashes the full suite
        # from source independently (see utils.common.copy_suite_queries).
        copy_suite_queries(canonical_exp_folder)

        # 3.45 Export flat raw_runs.csv, validated BenchPlot cube.json, and canonical
        # Pydantic README.md BEFORE sealing so every artifact is covered by integrity.seal.
        write_raw_runs_csv(canonical_exp_folder)
        write_capsule_cube(canonical_exp_folder)
        write_capsule_readme(canonical_exp_folder, include_pending_seal=True)

        # 3.5 Seal the capsule: aggregate hash over every file in the final
        # canonical folder (the seal itself excluded). verify_capsule.py
        # recomputes and compares — tamper evidence for published results.
        # (Designed in docs/integrity_sealing.md; wiring completed here.)
        seal = generate_integrity_seal(canonical_exp_folder)
        with open(os.path.join(canonical_exp_folder, "integrity.seal"), "w") as f:
            f.write(seal)

        # 4. Archive Config registry
        registry_path = os.path.join(CONFIG_ARCHIVE_DIR, f"config_{self.exp_id}.yaml")
        os.makedirs(os.path.dirname(registry_path), exist_ok=True)
        shutil.copy(ACTIVE_CONFIG_PATH, registry_path)

        # 5. Archive copy in experiments/archive
        filename = os.path.basename(self.target_yaml)
        clean_name = filename if not filename.endswith(PROCESSED_SUFFIX) else filename[:-len(PROCESSED_SUFFIX)]
        archive_dest = os.path.join(EXPERIMENTS_DIR, "archive", clean_name)
        os.makedirs(os.path.dirname(archive_dest), exist_ok=True)
        shutil.copy(os.environ["ACTIVE_CONFIG_PATH"], archive_dest)

        print(f"[SUCCESS] Experiment {self.exp_id} finalized. Results at {csv_target}")
        return is_semantically_valid

    def _archive_source_config(self, dest_path: str) -> None:
        """Write the captured source YAML (the exact bytes that were parsed and
        hashed) into the capsule, prefixed with a one-line provenance header that
        stamps the Experiment ID. The header is a YAML comment, so it is invisible
        to the hash (the ID is computed from the parsed config) and the body below
        stays byte-identical to the author's source. Fail loud if never captured —
        an empty/missing archived config is a silent provenance hole."""
        if not self._source_yaml:
            raise RuntimeError(
                "REFUSED: no source config captured; cannot archive the capsule's "
                "experiment_config.yaml. (Was the coordinator run via run()?)"
            )
        header = f"# experiment_id: {self.exp_id}  (run conditions: metadata_{self.exp_id}.json)\n"
        with open(dest_path, "w", encoding="utf-8") as f:
            f.write(header + self._source_yaml)
