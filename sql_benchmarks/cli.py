"""Command-line entry point for sqlbench.

Exposed as the `sqlbench` console script (see pyproject.toml). The top-level
run_experiment.py is a thin shim over this so `./run.sh` keeps working.

Subcommands:
  sqlbench run <target> [--auto]       Run experiment(s) (default; also the
                                       legacy positional invocation).
  sqlbench project <projection> <id>   Print a granular projection over
                                       a completed experiment's fragments,
                                       as JSON. Projections: means, scaling,
                                       stability, summary. See
                                       `sql_benchmarks/api/logic/projections.py`.
  sqlbench verify [path_or_id] [--json]
                                       Verify a capsule's integrity.seal (and
                                       optional OpenTimestamps .ots proof) from
                                       any working directory. Accepts a capsule
                                       directory path (default '.') or an 8-hex
                                       Experiment ID.
  sqlbench plot <id_or_path> [...]     Generate publication-ready figures from
                                       one or more sealed/local capsules (auto-
                                       detects scaling, write, sweep, or bars;
                                       pass --compare to overlay capsules or
                                       --all to plot every sealed capsule).

Legacy invocation preserved: `sqlbench <target>` (no subcommand) behaves
exactly like `sqlbench run <target>` — this is what `run.sh` calls.
"""
import argparse
import json
import os
import sys

from .constants import EXPERIMENTS_DIR, EXPERIMENT_EXTENSIONS, PROCESSED_SUFFIX


# Known subcommands. Anything not in this set falls through to the legacy
# "positional target" behavior so `sqlbench <file>` keeps working.
SUBCOMMANDS = {"run", "project", "verify", "plot", "host-check", "export-cube"}


def _is_safe_path(path: str, base: str) -> bool:
    """Returns True only if path is within base (prevents directory traversal)."""
    return os.path.realpath(path).startswith(os.path.realpath(base) + os.sep)


def resolve_targets(target_input: str) -> list:
    """Resolves input string to a list of YAML files."""
    # Absolute or relative path to a specific file
    if os.path.isfile(target_input):
        abs_path = os.path.abspath(target_input)
        # Must live within the experiments directory
        if not _is_safe_path(abs_path, EXPERIMENTS_DIR):
            print(f"[ERROR] Path '{target_input}' is outside the experiments directory.")
            return []
        return [abs_path]

    # Symbolic name (e.g. "queue", "archive") — resolved relative to EXPERIMENTS_DIR only
    symbolic_path = os.path.join(EXPERIMENTS_DIR, target_input)
    if os.path.isdir(symbolic_path) and _is_safe_path(symbolic_path, EXPERIMENTS_DIR):
        return sorted([
            os.path.join(symbolic_path, f)
            for f in os.listdir(symbolic_path)
            if f.endswith(EXPERIMENT_EXTENSIONS) and not f.endswith(PROCESSED_SUFFIX)
        ])

    return []


def _cmd_run(
    target: str,
    auto: bool,
    *,
    allow_busy_host: bool = False,
    quiet_gate: str | None = None,
    pilot: bool = False,
    resume: bool = False,
) -> int:
    from .coordinator import ExperimentCoordinator

    targets = resolve_targets(target)
    if not targets:
        print(f"[ERROR] No valid targets found for '{target}'")
        return 1
    print(f"[RUNNER] Processing {len(targets)} targets...")
    overall_success = True
    for t in targets:
        print(f"\n>>> COORDINATING: {os.path.basename(t)}")
        coordinator = ExperimentCoordinator(
            t,
            headless=auto,
            allow_busy_host=allow_busy_host,
            quiet_gate=quiet_gate,
            pilot=pilot,
            resume=resume,
        )
        if not coordinator.run():
            overall_success = False
            if not auto:
                break  # Stop on first failure in interactive mode
    return 0 if overall_success else 1


def _cmd_host_check(
    *,
    as_json: bool = False,
    max_cpu_percent: float | None = None,
    max_load_per_core: float | None = None,
    min_available_ram_gb: float | None = None,
    sample_seconds: float = 0.5,
) -> int:
    from .utils.host_quietness import measure_host_quietness

    report = measure_host_quietness(
        sample_seconds=sample_seconds,
        max_cpu_percent=max_cpu_percent,
        max_load_per_core=max_load_per_core,
        min_available_ram_gb=min_available_ram_gb,
    )
    if as_json:
        print(json.dumps(report.model_dump(), indent=2))
    else:
        badge = "QUIET" if report.quiet else "BUSY"
        print(f"[HOST {badge}] {report.to_summary()}")
        if report.reasons:
            print("Reasons:")
            for reason in report.reasons:
                print(f"  - {reason}")
        if report.remediation:
            print("Remediation:")
            for step in report.remediation:
                print(f"  - {step}")
    return 0 if report.quiet else 1


def _cmd_project(projection: str, exp_id: str) -> int:
    from .api.data.reader import ResultReader
    from .api.logic.projections import (
        get_experiment_summary,
        get_means_by_partition,
        get_replication_stability,
        get_scaling_factor,
    )

    dispatch = {
        "means": get_means_by_partition,
        "scaling": get_scaling_factor,
        "stability": get_replication_stability,
        "summary": get_experiment_summary,
    }
    if projection not in dispatch:
        print(f"[ERROR] Unknown projection '{projection}'. "
              f"Available: {sorted(dispatch.keys())}", file=sys.stderr)
        return 2

    reader = ResultReader()
    if not reader.results_exist(exp_id):
        print(f"[ERROR] Experiment '{exp_id}' not found", file=sys.stderr)
        return 1

    result = dispatch[projection](exp_id, reader)
    print(json.dumps(result, indent=2))
    return 0


def _cmd_verify(
    target: str,
    as_json: bool = False,
    repo: str = "rctruta/sql-benchmarks-dagster",
    ref: str = "main",
    offline: bool = False,
) -> int:
    from .utils.verify import verify_capsule_target

    res = verify_capsule_target(
        target,
        repo=repo,
        ref=ref,
        allow_remote=not offline,
    )
    if as_json:
        print(json.dumps(res.to_dict(), indent=2))
    else:
        for line in res.messages:
            print(line)
    return 0 if res.valid else 1


def _cmd_plot(
    targets: list[str],
    *,
    out: str = "figures",
    kind: str = "auto",
    compare: bool = False,
    plot_all: bool = False,
    partitions: list[str] | None = None,
    queries: list[str] | None = None,
    engines: list[str] | None = None,
    stat: str = "median",
    log_y: str = "auto",
    fmt: str = "png",
    dpi: int = 220,
    title: str | None = None,
    results_dir: str | None = None,
    repo: str = "rctruta/sql-benchmarks-dagster",
    ref: str = "main",
    offline: bool = False,
    verify_seal: bool = False,
) -> int:
    from .plotting import discover_capsules, plot_capsule, plot_comparison

    resolved_targets = list(targets)
    if plot_all:
        discovered = discover_capsules(results_dir=results_dir, sealed_only=True)
        for cid in discovered:
            if cid not in resolved_targets:
                resolved_targets.append(cid)

    if not resolved_targets:
        print(
            "[ERROR] Provide one or more capsule IDs/paths, or pass --all to plot "
            "all sealed capsules.",
            file=sys.stderr,
        )
        return 2

    try:
        if compare:
            saved = plot_comparison(
                resolved_targets,
                out,
                partitions=partitions,
                queries=queries,
                engines=engines,
                stat=stat,
                log_y=log_y,
                fmt=fmt,
                dpi=dpi,
                title=title,
                results_dir=results_dir,
                repo=repo,
                ref=ref,
                allow_remote=not offline,
                verify_seal=verify_seal,
            )
            print(f"wrote {saved}")
            return 0

        for target in resolved_targets:
            saved = plot_capsule(
                target,
                out,
                kind=kind,
                partitions=partitions,
                queries=queries,
                engines=engines,
                stat=stat,
                log_y=log_y,
                fmt=fmt,
                dpi=dpi,
                title=title,
                results_dir=results_dir,
                repo=repo,
                ref=ref,
                allow_remote=not offline,
                verify_seal=verify_seal,
            )
            print(f"wrote {saved}")
        return 0
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


def _cmd_export_cube(target: str, out: str | None = None) -> int:
    from .constants import RESULTS_DIR
    from .utils.cube_export import write_capsule_cube

    if os.path.isdir(target):
        capsule_dir = target
    else:
        capsule_dir = os.path.join(RESULTS_DIR, target)
    if not os.path.isdir(capsule_dir):
        print(f"[ERROR] Capsule directory not found: {target}", file=sys.stderr)
        return 1
    written = write_capsule_cube(capsule_dir, out_path=out)
    if written is None:
        print(f"[WARN] No non-DNF fragments in {capsule_dir}; no cube.json written.")
        return 1
    print(f"[OK] Wrote validated BenchPlot cube: {written}")
    return 0


def main():
    # Backwards-compat: `sqlbench <target> [--auto]` (no subcommand) still
    # runs the target. Preserves `./run.sh` and any external callers that
    # rely on the positional invocation.
    if (
        len(sys.argv) >= 2
        and sys.argv[1] not in SUBCOMMANDS
        and not sys.argv[1].startswith("-")
    ):
        parser = argparse.ArgumentParser(description="sqlbench — legacy positional invocation")
        parser.add_argument("target", help="YAML file or directory (e.g., 'queue')")
        parser.add_argument("--auto", action="store_true", help="Automated mode")
        parser.add_argument(
            "--allow-busy-host",
            action="store_true",
            help="Proceed even if the host fails the pre-flight quietness gate (disclosed in metadata)",
        )
        parser.add_argument(
            "--no-quiet-gate",
            action="store_true",
            help="Disable the pre-flight host quietness gate for this invocation",
        )
        args = parser.parse_args()
        if args.allow_busy_host or args.no_quiet_gate:
            sys.exit(
                _cmd_run(
                    args.target,
                    args.auto,
                    allow_busy_host=args.allow_busy_host,
                    quiet_gate="off" if args.no_quiet_gate else None,
                )
            )
        sys.exit(_cmd_run(args.target, args.auto))

    # New subcommand parser
    parser = argparse.ArgumentParser(prog="sqlbench")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="Run experiment(s)")
    p_run.add_argument("target", help="YAML file or directory (e.g., 'queue')")
    p_run.add_argument("--auto", action="store_true", help="Automated mode")
    p_run.add_argument(
        "--allow-busy-host",
        action="store_true",
        help="Proceed even if the host fails the pre-flight quietness gate (disclosed in metadata)",
    )
    p_run.add_argument(
        "--no-quiet-gate",
        action="store_true",
        help="Disable the pre-flight host quietness gate for this invocation",
    )
    p_run.add_argument(
        "--pilot",
        action="store_true",
        help="Run a non-sealing 1-rep Pre-Commitment Pilot Gate on boundary partitions with runtime estimate",
    )
    p_run.add_argument(
        "--resume",
        action="store_true",
        help="Skip already-completed partitions from a previous interrupted run",
    )

    p_hc = sub.add_parser(
        "host-check",
        help="Check whether host CPU, load average, and RAM meet quietness thresholds",
    )
    p_hc.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    p_hc.add_argument("--max-cpu", type=float, default=None, help="Max CPU%% threshold (default: 25.0)")
    p_hc.add_argument(
        "--max-load-per-core",
        type=float,
        default=None,
        help="Max 1-min load per logical core (default: 0.75)",
    )
    p_hc.add_argument(
        "--min-ram-gb",
        type=float,
        default=None,
        help="Min available RAM in GB (default: 2.0)",
    )
    p_hc.add_argument(
        "--sample-seconds",
        type=float,
        default=0.5,
        help="CPU sampling window in seconds (default: 0.5)",
    )

    p_proj = sub.add_parser("project",
                            help="Print a granular projection over a completed experiment")
    p_proj.add_argument("projection",
                        choices=["means", "scaling", "stability", "summary"],
                        help="Which projection to compute")
    p_proj.add_argument("exp_id", help="Experiment ID (8-hex)")

    p_ver = sub.add_parser(
        "verify",
        help="Verify a capsule's integrity.seal (and optional OTS proof) by 8-hex ID or local path",
    )
    p_ver.add_argument(
        "target",
        nargs="?",
        default=".",
        help="8-hex Experiment ID (verified locally or fetched from GitHub) or local capsule directory path (default: '.')",
    )
    p_ver.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    p_ver.add_argument(
        "--repo",
        default="rctruta/sql-benchmarks-dagster",
        help="GitHub owner/repo for remote capsule fetch (default: rctruta/sql-benchmarks-dagster)",
    )
    p_ver.add_argument(
        "--ref",
        default="main",
        help="Git branch or tag for remote capsule fetch (default: main)",
    )
    p_ver.add_argument(
        "--offline",
        action="store_true",
        help="Disable GitHub fallback when the capsule ID is not found locally",
    )

    p_plot = sub.add_parser(
        "plot",
        help="Generate standard figures from one or more sealed/local capsules",
    )
    p_plot.add_argument(
        "targets",
        nargs="*",
        help="One or more 8-hex Experiment IDs (local or fetched from GitHub) or capsule directory paths",
    )
    p_plot.add_argument(
        "-o",
        "--out",
        default="figures",
        help="Output directory or explicit file path (.png/.svg/.pdf) (default: ./figures)",
    )
    p_plot.add_argument(
        "--kind",
        choices=["auto", "scaling", "write", "sweep", "bars"],
        default="auto",
        help="Chart type (default: auto-detected from capsule shape)",
    )
    p_plot.add_argument(
        "--compare",
        action="store_true",
        help="Overlay multiple capsules into a single comparison figure instead of one figure per capsule",
    )
    p_plot.add_argument(
        "--all",
        action="store_true",
        dest="plot_all",
        help="Discover and plot all sealed capsules in RESULTS_DIR",
    )
    p_plot.add_argument(
        "--partition",
        action="append",
        dest="partitions",
        help="Filter to specific partition(s) (repeatable)",
    )
    p_plot.add_argument(
        "--query",
        action="append",
        dest="queries",
        help="Filter to specific query name(s) (repeatable)",
    )
    p_plot.add_argument(
        "--engine",
        action="append",
        dest="engines",
        help="Filter to specific engine(s) (repeatable)",
    )
    p_plot.add_argument(
        "--stat",
        choices=["median", "mean"],
        default="median",
        help="Summary statistic across replications (default: median)",
    )
    p_plot.add_argument(
        "--log-y",
        choices=["auto", "always", "never"],
        default="auto",
        help="Y-axis log scaling policy for bar/sweep charts (default: auto)",
    )
    p_plot.add_argument(
        "--format",
        choices=["png", "svg", "pdf"],
        default="png",
        dest="fmt",
        help="Output image format when --out is a directory (default: png)",
    )
    p_plot.add_argument(
        "--dpi",
        type=int,
        default=220,
        help="Output DPI for raster formats (default: 220)",
    )
    p_plot.add_argument("--title", default=None, help="Override figure title")
    p_plot.add_argument(
        "--results-dir",
        default=None,
        help="Override local RESULTS_DIR for 8-hex ID resolution and --all discovery",
    )
    p_plot.add_argument(
        "--repo",
        default="rctruta/sql-benchmarks-dagster",
        help="GitHub owner/repo for remote capsule fetch (default: rctruta/sql-benchmarks-dagster)",
    )
    p_plot.add_argument(
        "--ref",
        default="main",
        help="Git branch or tag for remote capsule fetch (default: main)",
    )
    p_plot.add_argument(
        "--offline",
        action="store_true",
        help="Disable GitHub fallback when a capsule ID is not found locally",
    )
    p_plot.add_argument(
        "--verify",
        action="store_true",
        dest="verify_seal",
        help="Verify each capsule's integrity.seal before plotting",
    )

    p_cube = sub.add_parser(
        "export-cube",
        help="Export a validated BenchPlot cube.json from a capsule directory or 8-hex Experiment ID",
    )
    p_cube.add_argument("target", help="Capsule directory path or 8-hex Experiment ID")
    p_cube.add_argument(
        "-o", "--out",
        default=None,
        help="Optional output path (default: <capsule_dir>/cube.json)",
    )

    args = parser.parse_args()
    if args.cmd == "run":
        if args.allow_busy_host or args.no_quiet_gate or args.pilot or args.resume:
            sys.exit(
                _cmd_run(
                    args.target,
                    args.auto,
                    allow_busy_host=args.allow_busy_host,
                    quiet_gate="off" if args.no_quiet_gate else None,
                    pilot=args.pilot,
                    resume=args.resume,
                )
            )
        sys.exit(_cmd_run(args.target, args.auto))
    elif args.cmd == "host-check":
        sys.exit(
            _cmd_host_check(
                as_json=args.as_json,
                max_cpu_percent=args.max_cpu,
                max_load_per_core=args.max_load_per_core,
                min_available_ram_gb=args.min_ram_gb,
                sample_seconds=args.sample_seconds,
            )
        )
    elif args.cmd == "project":
        sys.exit(_cmd_project(args.projection, args.exp_id))
    elif args.cmd == "verify":
        sys.exit(
            _cmd_verify(
                args.target,
                as_json=args.as_json,
                repo=args.repo,
                ref=args.ref,
                offline=args.offline,
            )
        )
    elif args.cmd == "plot":
        sys.exit(
            _cmd_plot(
                args.targets,
                out=args.out,
                kind=args.kind,
                compare=args.compare,
                plot_all=args.plot_all,
                partitions=args.partitions,
                queries=args.queries,
                engines=args.engines,
                stat=args.stat,
                log_y=args.log_y,
                fmt=args.fmt,
                dpi=args.dpi,
                title=args.title,
                results_dir=args.results_dir,
                repo=args.repo,
                ref=args.ref,
                offline=args.offline,
                verify_seal=args.verify_seal,
            )
        )
    elif args.cmd == "export-cube":
        sys.exit(_cmd_export_cube(args.target, out=args.out))


if __name__ == "__main__":
    main()
