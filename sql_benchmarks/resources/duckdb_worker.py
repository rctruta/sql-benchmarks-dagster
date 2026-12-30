"""Standalone worker process executed under a specific DuckDB version via uv.

Zero third-party dependencies beyond `duckdb`.
Executed via:
    uv run --no-project --with duckdb==<VERSION> python -m sql_benchmarks.resources.duckdb_worker <command> [options]
"""
import argparse
import json
import os
import re
import resource
import sys
import time
from typing import Dict, Any

_SAFE_IDENTIFIER = re.compile(r"^\w+$")
_SAFE_SETTING_VALUE = re.compile(r"^[A-Za-z0-9._]+$")
_LOOPBACK_URL_RE = re.compile(r"^http://127\.0\.0\.1:(\d{1,5})$")

DUCKDB_SETTING_KEYS = frozenset({
    "threads",
    "memory_limit",
})


def _peak_rss_bytes(proc_status_path: str = "/proc/self/status") -> int:
    """Return exact child peak RSS in bytes.

    Prefers Linux ``/proc/self/status`` ``VmHWM`` (immune to POSIX ``fork()``
    ``ru_maxrss`` inheritance from memory-heavy parent processes), falling back
    to ``resource.getrusage(RUSAGE_SELF).ru_maxrss`` on macOS / non-Linux.
    """
    try:
        with open(proc_status_path, "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmHWM:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        return int(parts[1]) * 1024
    except OSError:
        pass
    raw = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return raw if sys.platform == "darwin" else raw * 1024


def _assert_safe_identifier(value: str, label: str) -> None:
    if not _SAFE_IDENTIFIER.match(value):
        raise ValueError(f"Unsafe {label}: '{value}'. Only word characters allowed.")


def _apply_engine_params(con, engine_params: Dict[str, Any]) -> None:
    for key, value in (engine_params or {}).items():
        if key not in DUCKDB_SETTING_KEYS:
            raise ValueError(
                f"Unknown duckdb engine_params key '{key}'. "
                f"Allowed: {sorted(DUCKDB_SETTING_KEYS)}"
            )
        if not _SAFE_SETTING_VALUE.match(str(value)):
            raise ValueError(f"Unsafe value for duckdb setting '{key}': {value!r}")
        con.execute(f"SET {key} = '{value}'")


def cmd_bulk_load(args: argparse.Namespace) -> None:
    import duckdb

    _assert_safe_identifier(args.table_name, "table name")
    filepath = os.path.realpath(args.filepath)

    os.makedirs(os.path.dirname(args.db_path), exist_ok=True)
    t0 = time.perf_counter()
    with duckdb.connect(args.db_path, read_only=False) as con:
        rel = con.read_parquet(filepath)
        if getattr(args, "external_parquet", False):
            rel.to_view(args.table_name, replace=True)
        else:
            con.sql(f"DROP TABLE IF EXISTS {args.table_name}")
            rel.to_table(args.table_name)
    write_seconds = time.perf_counter() - t0
    db_size_bytes = os.path.getsize(args.db_path) if os.path.isfile(args.db_path) else 0

    output = {
        "status": "ok",
        "action": "bulk_load",
        "table": args.table_name,
        "version": duckdb.__version__,
        "write_seconds": write_seconds,
        "db_size_bytes": db_size_bytes,
    }
    print(json.dumps(output))


def _setup_http_object_store_views(con, manifest_path: str) -> float:
    """Register remote HTTP Parquet views against the loopback simulated object store."""
    raw_url = (os.getenv("SB_OBJECT_STORE_URL") or "").strip().rstrip("/")
    match = _LOOPBACK_URL_RE.fullmatch(raw_url)
    if not match or not (1 <= int(match.group(1)) <= 65535):
        raise ValueError(
            f"Refusing non-loopback SB_OBJECT_STORE_URL {raw_url!r}; "
            "only http://127.0.0.1:<port> is permitted."
        )
    root = os.getenv("SB_OBJECT_STORE_ROOT") or ""
    if not root:
        raise ValueError("SB_OBJECT_STORE_ROOT is required when SB_OBJECT_STORE_URL is set")
    root_real = os.path.realpath(root)

    with open(manifest_path, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)
    if not isinstance(manifest, dict) or not manifest:
        raise ValueError(f"Empty or corrupt DuckDB table manifest: {manifest_path}")

    # Ensure httpfs is installed and loaded before timing remote metadata registration,
    # matching DataFusion (AmazonS3 client setup) and Lance (module import) init boundaries.
    try:
        con.execute("LOAD httpfs")
    except Exception:
        con.execute("INSTALL httpfs")
        con.execute("LOAD httpfs")

    t_init0 = time.perf_counter()
    for tbl_name, tbl_path in sorted(manifest.items()):
        _assert_safe_identifier(str(tbl_name), "table name")
        real = os.path.realpath(str(tbl_path))
        if os.path.commonpath([root_real, real]) != root_real:
            raise ValueError(
                f"Parquet path {tbl_path!r} lies outside SB_OBJECT_STORE_ROOT {root_real!r}"
            )
        rel = os.path.relpath(real, root_real).replace(os.sep, "/")
        http_url = f"{raw_url}/{rel}"
        con.read_parquet(http_url).to_view(str(tbl_name), replace=True)
    return time.perf_counter() - t_init0


def cmd_query(args: argparse.Namespace) -> None:
    import duckdb

    if args.sql:
        sql = args.sql
    else:
        sql = sys.stdin.read()

    engine_params = {}
    if args.engine_params:
        engine_params = json.loads(args.engine_params)

    use_object_store = bool((os.getenv("SB_OBJECT_STORE_URL") or "").strip())
    db_target = ":memory:" if use_object_store else args.db_path
    with duckdb.connect(db_target, read_only=False) as con:
        _apply_engine_params(con, engine_params)
        init_seconds = None
        if use_object_store:
            if not args.manifest_path:
                raise ValueError("--manifest-path is required when SB_OBJECT_STORE_URL is set")
            init_seconds = _setup_http_object_store_views(con, args.manifest_path)

        # High-resolution CPU/wall timing
        start_time = time.perf_counter()
        con.sql(sql).fetchall()
        end_time = time.perf_counter()

        duration = end_time - start_time
        peak_rss_bytes = _peak_rss_bytes()
        peak_rss_legacy = peak_rss_bytes if sys.platform == "darwin" else peak_rss_bytes // 1024

        output = {
            "status": "ok",
            "action": "query",
            "duration_seconds": duration,
            "version": duckdb.__version__,
            "peak_rss": peak_rss_legacy,
            "peak_rss_bytes": peak_rss_bytes,
        }
        if init_seconds is not None:
            output["init_seconds"] = init_seconds
        print(json.dumps(output))


def main() -> None:
    parser = argparse.ArgumentParser(description="DuckDB Version-Isolated Worker")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # Bulk load parser
    load_parser = subparsers.add_parser("bulk_load")
    load_parser.add_argument("--db-path", required=True, help="Path to DuckDB database file")
    load_parser.add_argument("--table-name", required=True, help="Target table name")
    load_parser.add_argument("--filepath", required=True, help="Source parquet file path")
    load_parser.add_argument(
        "--external-parquet",
        action="store_true",
        help="Register a zero-copy read_parquet VIEW instead of copying into a native table",
    )

    # Query parser
    query_parser = subparsers.add_parser("query")
    query_parser.add_argument("--db-path", required=True, help="Path to DuckDB database file")
    query_parser.add_argument("--sql", default=None, help="SQL string to execute (or stdin)")
    query_parser.add_argument("--engine-params", default=None, help="JSON string of engine params")
    query_parser.add_argument(
        "--manifest-path",
        default=None,
        help="Optional table-to-parquet manifest JSON for simulated HTTP object-store reads",
    )

    args = parser.parse_args()

    try:
        if args.subcommand == "bulk_load":
            cmd_bulk_load(args)
        elif args.subcommand == "query":
            cmd_query(args)
    except Exception as e:
        err_output = {
            "status": "error",
            "error": str(e),
            "error_type": type(e).__name__,
        }
        print(json.dumps(err_output), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
