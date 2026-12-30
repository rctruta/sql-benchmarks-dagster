"""Standalone isolated worker process for Apache DataFusion via uv.

Zero project dependencies required in the main environment; executed via:
    uv run --quiet --no-project --with datafusion==<VER> \
        python sql_benchmarks/resources/datafusion_worker.py query \
        --manifest-path <path> [--engine-params <json>]

Timing contract (exact parity with lance_worker.py and duckdb_worker.py):
  - `duration_seconds` measures strictly in-process query execution
    (`ctx.sql(sql).collect()`), excluding `uv run`, Python imports, and
    `ctx.register_parquet(...)` catalog registration.
  - `init_seconds` records Parquet registration time separately so cold-process
    metadata/footer decode cost is visible without inflating query latency.
  - `peak_rss_bytes` records the OS kernel high-water mark (`ru_maxrss`,
    normalized to bytes across macOS and Linux) for this single-run process.
"""
from __future__ import annotations

import argparse
from decimal import Decimal
import hashlib
import inspect
import json
import math
import os
import re
import resource
import sys
import time
from typing import Any, Dict

_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COMPRESSION_RE = re.compile(
    r"^(uncompressed|snappy|gzip(\(\d+\))?|brotli(\(\d+\))?|lz4|lz4_raw|zstd(\(\d+\))?)$",
    re.IGNORECASE,
)
_MEMORY_UNIT_BYTES = {
    "b": 1,
    "kb": 1024,
    "kib": 1024,
    "mb": 1024**2,
    "mib": 1024**2,
    "gb": 1024**3,
    "gib": 1024**3,
    "tb": 1024**4,
    "tib": 1024**4,
}
_MEMORY_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([KMGT]?i?B)\s*$", re.IGNORECASE)
_LOOPBACK_URL_RE = re.compile(r"^http://127\.0\.0\.1:(\d{1,5})$")

_SETTING_KEYS: Dict[str, tuple[str, str]] = {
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
_ALLOWED_MEMORY_POOLS = frozenset({"fair", "greedy"})


def _ensure_no_local_shadow() -> None:
    """Remove this script's directory from sys.path so sibling files never shadow third-party packages."""
    here = os.path.realpath(os.path.dirname(os.path.abspath(__file__)))
    sys.path[:] = [p for p in sys.path if os.path.realpath(p or os.getcwd()) != here]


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


def _assert_safe_ident(val: str, label: str) -> str:
    if not _SAFE_IDENT_RE.match(val):
        raise ValueError(f"Unsafe {label}: {val!r}")
    return val


def _parse_memory_bytes(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError(f"memory_limit expects a size string or positive integer bytes, got {value!r}")
    if isinstance(value, int):
        if value <= 0:
            raise ValueError(f"memory_limit must be positive, got {value!r}")
        return value
    if not isinstance(value, str):
        raise ValueError(f"memory_limit expects a size string or positive integer bytes, got {value!r}")
    match = _MEMORY_RE.fullmatch(value)
    if not match:
        raise ValueError(f"Invalid memory_limit value: {value!r}")
    amount = float(match.group(1))
    unit = match.group(2).lower()
    total = int(amount * _MEMORY_UNIT_BYTES[unit])
    if total <= 0:
        raise ValueError(f"memory_limit must be positive, got {value!r}")
    return total


def _apply_config(params: Dict[str, Any]) -> tuple[Any, Any]:
    """Construct validated (SessionConfig, RuntimeEnvBuilder) for DataFusion."""
    from datafusion import RuntimeEnvBuilder, SessionConfig

    cfg = SessionConfig()
    runtime = RuntimeEnvBuilder().with_disk_manager_os()

    mem_limit = params.get("memory_limit")
    mem_pool = str(params.get("memory_pool", "fair")).strip().lower()
    if mem_pool not in _ALLOWED_MEMORY_POOLS:
        raise ValueError(f"Invalid memory_pool {mem_pool!r}; expected one of {sorted(_ALLOWED_MEMORY_POOLS)}")

    if mem_limit is not None:
        mem_bytes = _parse_memory_bytes(mem_limit)
        if mem_pool == "fair":
            runtime = runtime.with_fair_spill_pool(mem_bytes)
        else:
            runtime = runtime.with_greedy_memory_pool(mem_bytes)

    for key in sorted(params.keys()):
        if key in ("memory_limit", "memory_pool"):
            continue
        if key not in _SETTING_KEYS:
            raise ValueError(f"Unknown datafusion engine_param {key!r}")
        df_key, kind = _SETTING_KEYS[key]
        val = params[key]
        if kind == "int":
            if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
                raise ValueError(f"datafusion setting {key!r} expects a positive integer, got {val!r}")
            cfg = cfg.set(df_key, str(val))
        elif kind == "bool":
            if not isinstance(val, bool):
                raise ValueError(f"datafusion setting {key!r} expects a boolean, got {val!r}")
            cfg = cfg.set(df_key, "true" if val else "false")
        elif kind == "compression":
            if not isinstance(val, str) or not _COMPRESSION_RE.match(val.strip()):
                raise ValueError(f"datafusion setting 'compression' has invalid codec {val!r}")
            cfg = cfg.set(df_key, val.strip().lower())

    return cfg, runtime


def _resolve_proxy_context() -> tuple[str, str, str] | None:
    """Return validated (base_url, root_real, bucket) when simulated object store is active."""
    raw_url = (os.getenv("SB_OBJECT_STORE_URL") or "").strip().rstrip("/")
    if not raw_url:
        return None
    match = _LOOPBACK_URL_RE.fullmatch(raw_url)
    if not match or not (1 <= int(match.group(1)) <= 65535):
        raise ValueError(
            f"Refusing non-loopback SB_OBJECT_STORE_URL {raw_url!r}; "
            "only http://127.0.0.1:<port> is permitted."
        )
    root = os.getenv("SB_OBJECT_STORE_ROOT") or ""
    if not root:
        raise ValueError("SB_OBJECT_STORE_ROOT is required when SB_OBJECT_STORE_URL is set")
    bucket = (os.getenv("SB_OBJECT_STORE_BUCKET") or "bench").strip()
    return raw_url, os.path.realpath(root), bucket


def _norm_cell(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, Decimal):
        val = float(val)
    if isinstance(val, float):
        if math.isnan(val):
            return "NaN"
        if math.isinf(val):
            return "Inf" if val > 0 else "-Inf"
        return f"{0.0 if val == 0.0 else val:.6g}"
    if isinstance(val, (bytes, bytearray, memoryview)):
        return bytes(val).hex()
    return str(val)


def _compute_batches_digest(batches: list[Any], max_rows: int = 10_000) -> tuple[int, str | None]:
    row_count = sum(int(batch.num_rows) for batch in batches)
    if row_count > max_rows:
        return row_count, None
    encoded: list[str] = []
    for batch in batches:
        py_cols = [col.to_pylist() for col in batch.columns]
        for idx in range(int(batch.num_rows)):
            encoded.append("\x1f".join(_norm_cell(col[idx]) for col in py_cols))
    encoded.sort()
    return row_count, hashlib.sha256("\x1e".join(encoded).encode("utf-8")).hexdigest()[:16]


def _resolve_cloud_s3_context() -> tuple[str, str, str, str] | None:
    """Return `(bucket, region, prefix, root_real)` when real cloud S3 is active."""
    bucket = (os.getenv("SB_CLOUD_S3_BUCKET") or "").strip()
    if not bucket:
        return None
    root = os.getenv("SB_CLOUD_S3_ROOT") or ""
    if not root:
        raise ValueError("SB_CLOUD_S3_ROOT is required when SB_CLOUD_S3_BUCKET is set")
    region = (os.getenv("SB_CLOUD_S3_REGION") or os.getenv("AWS_REGION") or "us-east-1").strip()
    prefix = (os.getenv("SB_CLOUD_S3_PREFIX") or "").strip().strip("/")
    return bucket, region, prefix, os.path.realpath(root)


def _local_path_to_s3_uri(local_path: str, root_real: str, bucket: str, prefix: str = "") -> str:
    real = os.path.realpath(local_path)
    if real != root_real and not real.startswith(root_real + os.sep):
        raise ValueError(f"Parquet path {local_path!r} lies outside object-store root {root_real!r}")
    rel = os.path.relpath(real, root_real).replace(os.sep, "/").lstrip("/")
    key = f"{prefix}/{rel}" if prefix else rel
    return f"s3://{bucket}/{key}"


def _build_real_s3_store(bucket: str, region: str) -> Any:
    from datafusion.object_store import AmazonS3

    sig_params = set(inspect.signature(AmazonS3).parameters.keys())
    tok_kw = next((tk for tk in ("session_token", "token", "aws_token") if tk in sig_params), None)
    kwargs: Dict[str, Any] = {"bucket_name": bucket, "region": region}
    sess_tok = os.environ.get("AWS_SESSION_TOKEN")
    if not sess_tok or tok_kw:
        if "access_key_id" in sig_params and os.environ.get("AWS_ACCESS_KEY_ID"):
            kwargs["access_key_id"] = os.environ["AWS_ACCESS_KEY_ID"]
        if "secret_access_key" in sig_params and os.environ.get("AWS_SECRET_ACCESS_KEY"):
            kwargs["secret_access_key"] = os.environ["AWS_SECRET_ACCESS_KEY"]
        if tok_kw and sess_tok:
            kwargs[tok_kw] = sess_tok
    return AmazonS3(**kwargs)


def cmd_query(args: argparse.Namespace) -> None:
    _ensure_no_local_shadow()
    import datafusion

    sql = args.sql if args.sql else sys.stdin.read()
    sql = (sql or "").strip()
    if not sql:
        raise ValueError("DataFusion worker received empty SQL.")

    with open(args.manifest_path, "r", encoding="utf-8") as fh:
        manifest_raw = json.load(fh)
    if not isinstance(manifest_raw, dict) or not manifest_raw:
        raise ValueError(f"Empty or corrupt DataFusion table manifest: {args.manifest_path}")
    manifest: Dict[str, str] = {str(k): str(v) for k, v in manifest_raw.items()}

    params: Dict[str, Any] = {}
    if args.engine_params:
        parsed = json.loads(args.engine_params)
        if not isinstance(parsed, dict):
            raise ValueError("--engine-params must decode to a JSON object")
        params = parsed

    cfg, runtime = _apply_config(params)
    ctx = datafusion.SessionContext(cfg, runtime)

    proxy_ctx = _resolve_proxy_context()
    cloud_s3_ctx = _resolve_cloud_s3_context() if proxy_ctx is None else None
    s3_store = None
    if proxy_ctx is not None:
        from datafusion.object_store import AmazonS3

        base_url, root_real, bucket = proxy_ctx
        ephemeral_token = os.getenv("SB_OBJECT_STORE_TOKEN")
        if not ephemeral_token:
            raise ValueError("SB_OBJECT_STORE_TOKEN is required when SB_OBJECT_STORE_URL is set")
        s3_store = AmazonS3(
            bucket_name=bucket,
            region="us-east-1",
            access_key_id=ephemeral_token,
            secret_access_key=ephemeral_token,
            endpoint=base_url,
            allow_http=True,
        )
    elif cloud_s3_ctx is not None:
        bucket, region, _prefix, _root_real = cloud_s3_ctx
        s3_store = _build_real_s3_store(bucket, region)

    t_init0 = time.perf_counter()
    for tbl_name, tbl_path in sorted(manifest.items()):
        _assert_safe_ident(tbl_name, "table name")
        if proxy_ctx is not None:
            _base_url, root_real, bucket = proxy_ctx
            s3_uri = _local_path_to_s3_uri(tbl_path, root_real, bucket)
            ctx.register_parquet(tbl_name, s3_uri, object_store=s3_store)
        elif cloud_s3_ctx is not None:
            bucket, _region, prefix, root_real = cloud_s3_ctx
            s3_uri = _local_path_to_s3_uri(tbl_path, root_real, bucket, prefix)
            ctx.register_parquet(tbl_name, s3_uri, object_store=s3_store)
        else:
            ctx.register_parquet(tbl_name, tbl_path)
    t_init1 = time.perf_counter()
    init_seconds = t_init1 - t_init0

    clean_sql = sql.rstrip().rstrip(";").strip()
    if not clean_sql:
        raise ValueError("DataFusion worker received empty SQL after stripping semicolons.")

    if getattr(args, "explain", False):
        explain_batches = ctx.sql(f"EXPLAIN ANALYZE {clean_sql}").collect()
        lines: list[str] = []
        for batch in explain_batches:
            py_cols = [col.to_pylist() for col in batch.columns]
            for idx in range(int(batch.num_rows)):
                lines.append(" | ".join(str(col[idx]) for col in py_cols))
        print(
            json.dumps(
                {
                    "status": "ok",
                    "action": "explain",
                    "explain_text": "\n".join(lines),
                    "version": getattr(datafusion, "__version__", "unknown"),
                }
            )
        )
        return

    # Zero-data engine warm-touch: fault SQL parser/planner .so code pages into RAM
    # after drop_caches=3 while leaving Parquet data files 100% evicted from OS cache.
    ctx.sql("SELECT 1").collect()

    t0 = time.perf_counter()
    batches = ctx.sql(clean_sql).collect()
    t1 = time.perf_counter()

    row_count, result_hash = _compute_batches_digest(batches)
    num_columns = int(batches[0].num_columns) if batches else 0

    output = {
        "status": "ok",
        "action": "query",
        "duration_seconds": t1 - t0,
        "init_seconds": init_seconds,
        "row_count": row_count,
        "result_hash": result_hash,
        "num_columns": num_columns,
        "peak_rss_bytes": _peak_rss_bytes(),
        "version": getattr(datafusion, "__version__", "unknown"),
    }
    print(json.dumps(output))


def main() -> None:
    parser = argparse.ArgumentParser(description="Isolated Apache DataFusion benchmark worker")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_q = sub.add_parser("query")
    p_q.add_argument("--manifest-path", required=True)
    p_q.add_argument("--sql", default=None)
    p_q.add_argument("--engine-params", default=None)
    p_q.add_argument("--explain", action="store_true")

    args = parser.parse_args()
    try:
        cmd_query(args)
    except Exception as exc:
        err = {
            "status": "error",
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
        print(json.dumps(err), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
