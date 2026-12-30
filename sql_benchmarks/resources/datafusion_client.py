"""Subprocess-isolated client for vanilla Apache DataFusion benchmarks.

Supports two isolated execution backends with identical metrology contracts:
  1. Default (`python` backend): spawns a fresh `uv run --no-project
     --with datafusion==<version>` worker (`datafusion_worker.py`) per
     `run_query`. Zero main-venv dependency pollution and no Rust toolchain
     required.
  2. Optional (`cli` backend): activated when `datafusion_binary` or
     `SB_DATAFUSION_BIN` is configured. Spawns a fresh `datafusion-cli`
     subprocess per `run_query` (ideal for benchmarking local
     `apache/datafusion` PR branches in sealed capsules).

Design invariants (matching `lance_client.py` + `dfv_client.py`):
  1. Fresh subprocess per `run_query` -> empty engine/metadata caches and exact
     per-process peak RSS (`ru_maxrss`) on every replication.
  2. Strict query-only timing -> `duration_seconds` excludes subprocess startup
     and Parquet table registration (`init_seconds` recorded separately).
  3. Honest cache contract -> `cold` has no default; `cold=True` raises via
     `refuse_cold` until verified OS page-cache eviction exists.
  4. Strict `engine_params` allowlist -> unknown keys or invalid values fail
     loudly instead of silently becoming no-ops.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import tempfile
import time
from typing import Any, Dict, Optional

from ..constants import ROOT_DIR
from ..utils.paths import safe_join
from .dfv_client import (
    _escape_sql_path,
    _parse_ddl_init_seconds,
    _parse_last_elapsed_seconds,
    _run_with_child_rusage,
)
from .duckdb_client import refuse_cold
from .duckdb_version_client import _find_uv_bin, _parse_worker_error

logger = logging.getLogger("dagster")

DEFAULT_DATAFUSION_VERSION = "56.0.0"

DATAFUSION_SETTING_KEYS: Dict[str, tuple[str, str]] = {
    "target_partitions": ("datafusion.execution.target_partitions", "int"),
    "batch_size": ("datafusion.execution.batch_size", "int"),
    "compression": ("datafusion.execution.parquet.compression", "compression"),
    "max_row_group_size": ("datafusion.execution.parquet.max_row_group_size", "int"),
    "allow_single_file_parallelism": (
        "datafusion.execution.parquet.allow_single_file_parallelism",
        "bool",
    ),
    "pushdown_filters": ("datafusion.execution.parquet.pushdown_filters", "bool"),
    "enable_page_index": ("datafusion.execution.parquet.enable_page_index", "bool"),
    "parquet_pruning": ("datafusion.execution.parquet.pruning", "bool"),
    "metadata_size_hint": ("datafusion.execution.parquet.metadata_size_hint", "int"),
}

DATAFUSION_RUNTIME_KEYS = frozenset({"memory_limit", "memory_pool"})
_ALLOWED_MEMORY_POOLS = frozenset({"fair", "greedy"})

_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COMPRESSION_RE = re.compile(
    r"^(uncompressed|snappy|gzip(\(\d+\))?|brotli(\(\d+\))?|lz4|lz4_raw|zstd(\(\d+\))?)$",
    re.IGNORECASE,
)
_MEMORY_UNIT_BYTES = {
    "kb": 1024,
    "kib": 1024,
    "mb": 1024**2,
    "mib": 1024**2,
    "gb": 1024**3,
    "gib": 1024**3,
    "tb": 1024**4,
    "tib": 1024**4,
}
_MEMORY_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([KMGT]i?B)\s*$", re.IGNORECASE)
_DF_ERROR_RE = re.compile(
    r"(?m)^(Error:|DataFusion error:|Arrow error:|External error:|SQL error:|"
    r"Execution error:|Plan error:|Internal error:|Resources exhausted:)"
)

# Out-of-band per-(data_folder, partition_key) telemetry from the last run.
_LAST_RUN_METRICS: Dict[tuple[str, str], Dict[str, Any]] = {}


def parse_memory_limit_bytes(value: Any) -> int:
    """Parse a DataFusion memory_limit ('256MB', '512MiB', '1.5GB') into bytes.

    Intentionally matches `validation._parse_memory_bytes` (KB/KiB/MB/MiB/GB/GiB/TB/TiB
    strings only) so no YAML value accepted here can ever bypass the fail-closed
    50% host-RAM guard in `validation._check_memory_limits_fit_host`.
    """
    if not isinstance(value, str):
        raise ValueError(
            f"datafusion setting 'memory_limit' expects a memory size string (e.g. '256MB'), got {value!r}"
        )
    match = _MEMORY_RE.fullmatch(value)
    if not match:
        raise ValueError(f"Invalid datafusion memory_limit: {value!r}")
    amount = float(match.group(1))
    unit = match.group(2).lower()
    total = int(amount * _MEMORY_UNIT_BYTES[unit])
    if total <= 0:
        raise ValueError(f"datafusion setting 'memory_limit' must be positive, got {value!r}")
    return total


def validate_datafusion_params(engine_params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate and normalize DataFusion engine_params against the strict allowlist."""
    raw = dict(engine_params or {})
    allowed = sorted(set(DATAFUSION_SETTING_KEYS) | DATAFUSION_RUNTIME_KEYS)
    validated: Dict[str, Any] = {}

    for key, value in raw.items():
        if key == "memory_limit":
            # Normalize to exact integer bytes so both Python RuntimeEnvBuilder
            # and datafusion-cli (--memory-limit) agree even on MiB/fractional inputs.
            validated["memory_limit"] = parse_memory_limit_bytes(value)
            continue
        if key == "memory_pool":
            if not isinstance(value, str) or value.strip().lower() not in _ALLOWED_MEMORY_POOLS:
                raise ValueError(
                    f"Invalid datafusion memory_pool {value!r}. Allowed: {sorted(_ALLOWED_MEMORY_POOLS)}"
                )
            validated["memory_pool"] = value.strip().lower()
            continue
        if key not in DATAFUSION_SETTING_KEYS:
            raise ValueError(
                f"Unknown datafusion engine_param {key!r}. Allowed keys: {allowed}"
            )
        _df_key, kind = DATAFUSION_SETTING_KEYS[key]
        if kind == "int":
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(
                    f"datafusion setting {key!r} expects a positive integer, got {value!r}"
                )
            validated[key] = value
        elif kind == "bool":
            if not isinstance(value, bool):
                raise ValueError(
                    f"datafusion setting {key!r} expects a boolean, got {value!r}"
                )
            validated[key] = value
        elif kind == "compression":
            if not isinstance(value, str) or not _COMPRESSION_RE.match(value.strip()):
                raise ValueError(
                    f"datafusion setting 'compression' has invalid codec {value!r}"
                )
            validated[key] = value.strip().lower()
    return validated


def _format_setting_sql(key: str, value: Any) -> str:
    df_key, kind = DATAFUSION_SETTING_KEYS[key]
    if kind == "int":
        return f"SET {df_key} = {value};"
    if kind == "bool":
        return f"SET {df_key} = {'true' if value else 'false'};"
    if kind == "compression":
        return f"SET {df_key} = '{value}';"
    raise ValueError(f"Unsupported setting kind {kind!r} for key {key!r}")


def find_datafusion_binary(explicit_path: Optional[str] = None) -> Optional[str]:
    """Return configured executable `datafusion-cli` path, or None to use Python wheel mode.

    Raises FileNotFoundError loudly if an explicit path or `SB_DATAFUSION_BIN`
    was configured but is missing or not executable.
    """
    cand = explicit_path or os.getenv("SB_DATAFUSION_BIN")
    if not cand:
        return None
    resolved = os.path.expanduser(os.path.expandvars(cand))
    if os.path.isfile(resolved) and os.access(resolved, os.X_OK):
        return resolved
    raise FileNotFoundError(
        f"Configured datafusion-cli binary is not executable: {resolved!r}"
    )


class DataFusionClient:
    """Manifest-backed isolated client for vanilla Apache DataFusion."""

    def __init__(
        self,
        data_folder: str,
        datafusion_version: str = DEFAULT_DATAFUSION_VERSION,
        datafusion_binary: Optional[str] = None,
        workdir: Optional[str] = None,
    ) -> None:
        self.data_folder = data_folder
        self.datafusion_version = datafusion_version
        self.datafusion_binary = datafusion_binary
        self.workdir = workdir or ROOT_DIR

    def _manifest_path(self, partition_key: str) -> str:
        safe_pk = partition_key or "default"
        return safe_join(self.data_folder, f"tables_{safe_pk}.json")

    def _load_manifest(self, partition_key: str) -> Dict[str, str]:
        path = self._manifest_path(partition_key)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict):
            raise ValueError(f"Corrupt datafusion table manifest: {path}")
        return {str(k): str(v) for k, v in data.items()}

    def bulk_load(
        self,
        filepath: str,
        target_table_name: str,
        partition_key: str,
        table_def: Optional[dict] = None,
    ) -> None:
        """Register a staged Parquet file in this partition's manifest (zero-copy)."""
        if not _SAFE_IDENT_RE.match(target_table_name):
            raise ValueError(f"Invalid SQL table identifier: {target_table_name!r}")
        real_path = os.path.realpath(filepath)
        try:
            os.stat(real_path)
        except FileNotFoundError as exc:
            raise FileNotFoundError(
                f"Parquet file not found for datafusion bulk_load: {real_path}"
            ) from exc

        os.makedirs(self.data_folder, exist_ok=True)
        manifest = self._load_manifest(partition_key)
        manifest[target_table_name] = real_path
        manifest_path = self._manifest_path(partition_key)
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2, sort_keys=True)

    def _base_worker_cmd(self) -> list[str]:
        worker_script = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "datafusion_worker.py"
        )
        return [
            _find_uv_bin(),
            "run",
            "--quiet",
            "--no-project",
            f"--with=datafusion=={self.datafusion_version}",
            "python",
            worker_script,
        ]

    def build_cli_script(
        self,
        sql: str,
        partition_key: str,
        validated_params: Dict[str, Any],
    ) -> str:
        """Assemble ordered SQL script (SET -> CREATE EXTERNAL TABLE -> query) for datafusion-cli."""
        lines: list[str] = []
        for key in sorted(validated_params.keys()):
            if key in DATAFUSION_RUNTIME_KEYS:
                continue
            lines.append(_format_setting_sql(key, validated_params[key]))

        manifest = self._load_manifest(partition_key)
        cloud_bucket = (os.getenv("SB_CLOUD_S3_BUCKET") or "").strip()
        cloud_root = os.getenv("SB_CLOUD_S3_ROOT") or ""
        cloud_prefix = (os.getenv("SB_CLOUD_S3_PREFIX") or "").strip().strip("/")
        for tbl_name, tbl_path in sorted(manifest.items()):
            if not _SAFE_IDENT_RE.match(tbl_name):
                raise ValueError(f"Invalid table name in manifest: {tbl_name!r}")
            loc_path = tbl_path
            if cloud_bucket and cloud_root:
                from ..utils.cloud_s3 import resolve_local_path_to_s3_uri

                loc_path = resolve_local_path_to_s3_uri(
                    tbl_path, cloud_root, cloud_bucket, cloud_prefix
                )
            escaped = _escape_sql_path(loc_path)
            lines.append(
                f"CREATE EXTERNAL TABLE IF NOT EXISTS {tbl_name} "
                f"STORED AS PARQUET LOCATION '{escaped}';"
            )

        query = sql.strip()
        if not query:
            raise ValueError("datafusion run_query received empty SQL")
        if not query.endswith(";"):
            query = query + ";"
        lines.append(query)
        return "\n".join(lines) + "\n"

    def _run_python_worker(
        self,
        sql: str,
        partition_key: str,
        validated_params: Dict[str, Any],
        cache_key: tuple[str, str],
    ) -> Optional[float]:
        manifest_path = self._manifest_path(partition_key)
        cmd = [
            *self._base_worker_cmd(),
            "query",
            "--manifest-path",
            manifest_path,
        ]
        if validated_params:
            cmd.extend(["--engine-params", json.dumps(validated_params)])

        result = subprocess.run(cmd, input=sql, capture_output=True, text=True)
        if result.returncode != 0:
            worker_error = _parse_worker_error(result.stderr)
            if worker_error is None:
                raise RuntimeError(
                    f"DataFusion {self.datafusion_version} worker did not run "
                    f"(code {result.returncode}): "
                    f"{result.stderr.strip() or result.stdout.strip()}"
                )
            logger.warning(
                "DataFusion %s rejected query (%s): %s",
                self.datafusion_version,
                worker_error.get("error_type"),
                worker_error.get("error"),
            )
            return None

        try:
            lines = [line.strip() for line in result.stdout.strip().splitlines() if line.strip()]
            payload = json.loads(lines[-1])
            duration = float(payload["duration_seconds"])
        except Exception as exc:
            raise RuntimeError(
                f"Failed to parse DataFusion worker output: {result.stdout!r}. Error: {exc}"
            ) from exc

        _LAST_RUN_METRICS[cache_key] = {
            "peak_rss_bytes": int(payload["peak_rss_bytes"]),
            "init_seconds": float(payload["init_seconds"]),
            "row_count": int(payload["row_count"]),
            "result_hash": payload.get("result_hash"),
            "datafusion_version": str(payload.get("version", self.datafusion_version)),
            "backend": "python",
        }
        return duration

    def _run_cli(
        self,
        binary: str,
        sql: str,
        partition_key: str,
        validated_params: Dict[str, Any],
        cache_key: tuple[str, str],
    ) -> Optional[float]:
        script_text = self.build_cli_script(sql, partition_key, validated_params)

        cmd = [binary]
        if "memory_limit" in validated_params:
            mem_bytes = int(validated_params["memory_limit"])
            mem_pool = validated_params.get("memory_pool", "fair")
            cmd.extend(["--memory-limit", f"{mem_bytes}b", "--mem-pool-type", mem_pool])

        tmp_path: Optional[str] = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                suffix=".sql",
                prefix="sbd_df_",
                delete=False,
            ) as tmp:
                tmp.write(script_text)
                tmp_path = tmp.name

            cmd.extend(["-f", tmp_path])
            t0 = time.perf_counter()
            returncode, stdout_text, stderr_text, child_peak_rss = _run_with_child_rusage(
                cmd,
                cwd=self.workdir,
            )
            wall_duration = time.perf_counter() - t0
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except FileNotFoundError:
                    pass

        combined_output = "\n".join(part for part in (stdout_text, stderr_text) if part)
        err_match = _DF_ERROR_RE.search(combined_output)
        if err_match:
            logger.warning(
                "datafusion-cli reported a SQL/execution error (partition=%s): %s",
                partition_key,
                combined_output[err_match.start() : err_match.start() + 400].strip(),
            )
            return None
        if returncode != 0:
            raise RuntimeError(
                f"datafusion-cli exited with code {returncode}: {combined_output.strip()[:600]}"
            )

        query_elapsed = _parse_last_elapsed_seconds(stdout_text or "")
        duration = query_elapsed if query_elapsed is not None else wall_duration

        metrics: Dict[str, Any] = {"backend": "cli"}
        if child_peak_rss is not None:
            metrics["peak_rss_bytes"] = child_peak_rss
        init_s = _parse_ddl_init_seconds(stdout_text or "")
        if init_s is not None:
            metrics["init_seconds"] = init_s
        _LAST_RUN_METRICS[cache_key] = metrics
        return duration

    def run_query(
        self,
        sql: str,
        partition_key: str,
        engine_params: Optional[Dict[str, Any]] = None,
        *,
        cold: bool,
    ) -> Optional[float]:
        """Run one vanilla DataFusion SQL query in a fresh isolated subprocess."""
        refuse_cold(cold)
        if not (sql or "").strip():
            raise ValueError("datafusion run_query received empty SQL")
        validated_params = validate_datafusion_params(engine_params)
        cache_key = (os.path.realpath(self.data_folder), partition_key or "default")
        _LAST_RUN_METRICS.pop(cache_key, None)

        cli_bin = find_datafusion_binary(self.datafusion_binary)
        if cli_bin is not None:
            return self._run_cli(cli_bin, sql, partition_key, validated_params, cache_key)
        return self._run_python_worker(sql, partition_key, validated_params, cache_key)

    def capture_explain(
        self,
        sql: str,
        partition_key: str,
        engine_params: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """Capture verbatim EXPLAIN ANALYZE output outside timed benchmark reps."""
        clean_sql = (sql or "").strip().rstrip(";").strip()
        if not clean_sql:
            return None
        validated_params = validate_datafusion_params(engine_params)
        cli_bin = find_datafusion_binary(self.datafusion_binary)
        if cli_bin is not None:
            script_text = self.build_cli_script(
                f"EXPLAIN ANALYZE {clean_sql};", partition_key, validated_params
            )
            tmp_path: Optional[str] = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", suffix=".sql", prefix="sbd_df_exp_", delete=False
                ) as tmp:
                    tmp.write(script_text)
                    tmp_path = tmp.name
                res = subprocess.run([cli_bin, "-f", tmp_path], cwd=self.workdir, capture_output=True, text=True)
                return res.stdout if res.returncode == 0 else None
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    os.unlink(tmp_path)

        manifest_path = self._manifest_path(partition_key)
        cmd = [*self._base_worker_cmd(), "query", "--manifest-path", manifest_path, "--explain"]
        if validated_params:
            cmd.extend(["--engine-params", json.dumps(validated_params)])
        res = subprocess.run(cmd, input=clean_sql, capture_output=True, text=True)
        if res.returncode != 0:
            return None
        lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
        if not lines:
            return None
        payload = json.loads(lines[-1])
        return str(payload.get("explain_text") or "")

    def get_last_run_metrics(self, partition_key: str) -> Dict[str, Any]:
        """Return auxiliary telemetry (peak_rss_bytes, init_seconds, row_count, version) from last run."""
        cache_key = (os.path.realpath(self.data_folder), partition_key or "default")
        return dict(_LAST_RUN_METRICS.get(cache_key) or {})
