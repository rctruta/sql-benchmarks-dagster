"""Standalone isolated worker process for Lance (`pylance`) benchmarks via uv.

Zero project dependencies required in the main environment; executed via:
    uv run --quiet --no-project --with pylance==<VER> --with pyarrow==<PA_VER> --with numpy==<NP_VER> \
        python -m sql_benchmarks.resources.lance_worker <bulk_load|query> [options]

Timing contract (exact parity with duckdb_worker.py and dfv_client.py):
  - `duration_seconds` measures strictly in-process execution (`ds.take(...)` or
    `ds.sql(...).build().to_stream_reader().read_all()`), excluding `uv run`,
    Python imports, and `lance.dataset()` open.
  - `init_seconds` records dataset open time separately so cold-process setup is
    visible without inflating query execution latency.
  - `peak_rss_bytes` records the OS kernel high-water mark (`ru_maxrss`, normalized
    to bytes across macOS and Linux) for this isolated single-run process.
"""
from __future__ import annotations

import argparse
from decimal import Decimal
import hashlib
import json
import math
import os
import re
import resource
import sys
import time
from typing import Any, Dict, List

_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_LOOPBACK_URL_RE = re.compile(r"^http://127\.0\.0\.1:(\d{1,5})$")
_ALLOWED_COMPRESSIONS = frozenset({"zstd", "lz4", "none"})
_ALLOWED_STORAGE_VERSIONS = frozenset({"stable", "legacy", "2.0", "2.1", "2.2"})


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


def _dir_size_bytes(path: str) -> int:
    if os.path.isfile(path):
        return os.path.getsize(path)
    total = 0
    for root, _dirs, files in os.walk(path):
        for fname in files:
            total += os.path.getsize(os.path.join(root, fname))
    return total


def _assert_safe_ident(val: str, label: str) -> str:
    if not _SAFE_IDENT_RE.match(val):
        raise ValueError(f"Unsafe {label}: {val!r}")
    return val


def _parse_take_directive(sql: str) -> Dict[str, str] | None:
    """Parse optional `-- LANCE_TAKE: table=<t> columns=<c1,c2> count=<k> seed=<s>` header."""
    body: str | None = None
    for raw_line in sql.splitlines():
        stripped = raw_line.lstrip()
        if not stripped.startswith("--"):
            continue
        after_dashes = stripped[2:].lstrip()
        if after_dashes.upper().startswith("LANCE_TAKE:"):
            body = after_dashes[len("LANCE_TAKE:") :].strip()
            break
    if body is None:
        return None
    kv: Dict[str, str] = {}
    for token in body.split():
        if "=" not in token:
            raise ValueError(f"Malformed LANCE_TAKE token (expected key=value): {token!r}")
        k, v = token.split("=", 1)
        kv[k.strip().lower()] = v.strip()
    return kv


def cmd_bulk_load(args: argparse.Namespace) -> None:
    _ensure_no_local_shadow()
    import lance
    import pyarrow as pa
    import pyarrow.parquet as pq

    _assert_safe_ident(args.table_name, "table name")
    filepath = os.path.realpath(args.filepath)
    dataset_path = os.path.realpath(args.dataset_path)
    os.makedirs(os.path.dirname(dataset_path), exist_ok=True)

    storage_version = str(args.storage_version or "stable").strip().lower()
    if storage_version not in _ALLOWED_STORAGE_VERSIONS:
        raise ValueError(f"Unsupported Lance storage_version: {storage_version!r}")

    compression = str(args.compression or "zstd").strip().lower()
    if compression not in _ALLOWED_COMPRESSIONS:
        raise ValueError(f"Unsupported Lance compression: {compression!r}")

    pf = pq.ParquetFile(filepath)
    base_schema = pf.schema_arrow
    num_rows = int(pf.metadata.num_rows)
    num_columns = len(base_schema)

    if compression != "none":
        meta = {"lance-encoding:compression": compression}
        fields = []
        for f in base_schema:
            merged = dict(f.metadata or {})
            merged.update({k.encode("utf-8"): v.encode("utf-8") for k, v in meta.items()})
            fields.append(pa.field(f.name, f.type, nullable=f.nullable, metadata=merged))
        target_schema = pa.schema(fields)
    else:
        target_schema = base_schema

    def _batch_stream():
        for batch in pf.iter_batches(batch_size=131_072):
            yield pa.RecordBatch.from_arrays(batch.columns, schema=target_schema)

    reader = pa.RecordBatchReader.from_batches(target_schema, _batch_stream())

    t0 = time.perf_counter()
    write_kwargs: Dict[str, Any] = {
        "mode": "overwrite",
        "data_storage_version": storage_version,
    }
    if args.max_rows_per_file:
        write_kwargs["max_rows_per_file"] = int(args.max_rows_per_file)
    if args.max_rows_per_group:
        write_kwargs["max_rows_per_group"] = int(args.max_rows_per_group)
    lance.write_dataset(reader, dataset_path, **write_kwargs)
    duration = time.perf_counter() - t0

    output = {
        "status": "ok",
        "action": "bulk_load",
        "table": args.table_name,
        "dataset_path": dataset_path,
        "row_count": num_rows,
        "num_columns": num_columns,
        "duration_seconds": round(duration, 6),
        "output_bytes": _dir_size_bytes(dataset_path),
        "peak_rss_bytes": _peak_rss_bytes(),
        "version": getattr(lance, "__version__", "unknown"),
        "pyarrow_version": pa.__version__,
    }
    print(json.dumps(output))


def _resolve_target_table(sql: str, manifest: Dict[str, str], explicit_table: str = "") -> tuple[str, str]:
    if explicit_table:
        _assert_safe_ident(explicit_table, "LANCE_TAKE table")
        if explicit_table not in manifest:
            raise KeyError(f"Table {explicit_table!r} not found in Lance manifest: {sorted(manifest)}")
        return explicit_table, manifest[explicit_table]
    for tbl_name in sorted(manifest.keys(), key=len, reverse=True):
        if re.search(rf"\b{re.escape(tbl_name)}\b", sql):
            return tbl_name, manifest[tbl_name]
    if len(manifest) == 1:
        tbl_name = next(iter(manifest.keys()))
        return tbl_name, manifest[tbl_name]
    raise ValueError(f"Could not match any manifest table {sorted(manifest)} in SQL query.")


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


def _compute_table_digest(tbl: Any, max_rows: int = 10_000) -> tuple[int, str | None]:
    n = int(tbl.num_rows)
    if n > max_rows:
        return n, None
    py_cols = [col.to_pylist() for col in tbl.columns]
    encoded = sorted("\x1f".join(_norm_cell(col[idx]) for col in py_cols) for idx in range(n))
    return n, hashlib.sha256("\x1e".join(encoded).encode("utf-8")).hexdigest()[:16]


def _open_lance_dataset(lance_mod: Any, ds_path: str) -> Any:
    """Open local `.lance` dataset, loopback simulated S3, or real cloud S3 URI."""
    raw_url = (os.getenv("SB_OBJECT_STORE_URL") or "").strip().rstrip("/")
    if raw_url:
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
        ds_real = os.path.realpath(ds_path)
        if ds_real != root_real and not ds_real.startswith(root_real + os.sep):
            raise ValueError(f"Lance dataset {ds_path!r} lies outside SB_OBJECT_STORE_ROOT {root_real!r}")
        bucket = (os.getenv("SB_OBJECT_STORE_BUCKET") or "bench").strip()
        ephemeral_token = (os.getenv("SB_OBJECT_STORE_TOKEN") or "").strip()
        if not ephemeral_token:
            raise ValueError("SB_OBJECT_STORE_TOKEN is required when SB_OBJECT_STORE_URL is set")
        rel = os.path.relpath(ds_real, root_real).replace(os.sep, "/").lstrip("/")
        s3_uri = f"s3://{bucket}/{rel}"
        return lance_mod.dataset(
            s3_uri,
            storage_options={
                "aws_endpoint": raw_url,
                "allow_http": "true",
                "aws_skip_signature": "true",
                "aws_access_key_id": ephemeral_token,
                "aws_secret_access_key": ephemeral_token,
                "aws_region": "us-east-1",
                "aws_virtual_hosted_style_request": "false",
            },
        )

    cloud_bucket = (os.getenv("SB_CLOUD_S3_BUCKET") or "").strip()
    if cloud_bucket:
        root = os.getenv("SB_CLOUD_S3_ROOT") or ""
        if not root:
            raise ValueError("SB_CLOUD_S3_ROOT is required when SB_CLOUD_S3_BUCKET is set")
        root_real = os.path.realpath(root)
        ds_real = os.path.realpath(ds_path)
        if ds_real != root_real and not ds_real.startswith(root_real + os.sep):
            raise ValueError(f"Lance dataset {ds_path!r} lies outside SB_CLOUD_S3_ROOT {root_real!r}")
        prefix = (os.getenv("SB_CLOUD_S3_PREFIX") or "").strip().strip("/")
        region = (os.getenv("SB_CLOUD_S3_REGION") or os.getenv("AWS_REGION") or "us-east-1").strip()
        rel = os.path.relpath(ds_real, root_real).replace(os.sep, "/").lstrip("/")
        key = f"{prefix}/{rel}" if prefix else rel
        s3_uri = f"s3://{cloud_bucket}/{key}"
        storage_opts: Dict[str, str] = {"aws_region": region}
        if os.environ.get("AWS_ACCESS_KEY_ID"):
            storage_opts["aws_access_key_id"] = os.environ["AWS_ACCESS_KEY_ID"]
        if os.environ.get("AWS_SECRET_ACCESS_KEY"):
            storage_opts["aws_secret_access_key"] = os.environ["AWS_SECRET_ACCESS_KEY"]
        if os.environ.get("AWS_SESSION_TOKEN"):
            storage_opts["aws_session_token"] = os.environ["AWS_SESSION_TOKEN"]
        return lance_mod.dataset(s3_uri, storage_options=storage_opts)

    return lance_mod.dataset(ds_path)


def cmd_query(args: argparse.Namespace) -> None:
    _ensure_no_local_shadow()
    import lance
    import numpy as np

    sql = args.sql if args.sql else sys.stdin.read()
    sql = (sql or "").strip()
    if not sql:
        raise ValueError("Lance worker received empty SQL.")

    with open(args.manifest_path, "r", encoding="utf-8") as fh:
        manifest_raw = json.load(fh)
    if not isinstance(manifest_raw, dict) or not manifest_raw:
        raise ValueError(f"Empty or corrupt Lance table manifest: {args.manifest_path}")
    manifest: Dict[str, str] = {str(k): str(v) for k, v in manifest_raw.items()}

    take_spec = _parse_take_directive(sql)
    tbl_name, ds_path = _resolve_target_table(
        sql,
        manifest,
        explicit_table=(take_spec.get("table", "") if take_spec else ""),
    )

    t_init0 = time.perf_counter()
    ds = _open_lance_dataset(lance, ds_path)
    t_init1 = time.perf_counter()
    init_seconds = t_init1 - t_init0

    if getattr(args, "explain", False):
        if take_spec is not None:
            explain_text = f"LANCE_TAKE table={tbl_name} spec={json.dumps(take_spec, sort_keys=True)}"
        else:
            clean_sql = sql.rstrip().rstrip(";").strip()
            exp_tbl = (
                ds.sql(f"EXPLAIN ANALYZE {clean_sql}")
                .table_name(tbl_name)
                .build()
                .to_stream_reader()
                .read_all()
            )
            lines: list[str] = []
            for row in exp_tbl.to_pylist():
                ptype = row.get("plan_type")
                plan = row.get("plan")
                if ptype and plan:
                    lines.append(f"{ptype}:\n{plan}")
                else:
                    lines.append(" | ".join(str(v) for v in row.values()))
            explain_text = "\n\n".join(lines)
        print(
            json.dumps(
                {
                    "status": "ok",
                    "action": "explain",
                    "explain_text": explain_text,
                    "version": getattr(lance, "__version__", "unknown"),
                }
            )
        )
        return

    if take_spec is not None:
        raw_cols = take_spec.get("columns", "")
        cols: List[str] | None = (
            [_assert_safe_ident(c.strip(), "column") for c in raw_cols.split(",") if c.strip()]
            if raw_cols and raw_cols != "*"
            else None
        )
        if "rows" in take_spec:
            idxs = [int(x.strip()) for x in take_spec["rows"].split(",") if x.strip()]
        elif "count" in take_spec:
            k = int(take_spec["count"])
            seed = int(take_spec.get("seed", "42"))
            n_rows = ds.count_rows()
            rng = np.random.default_rng(seed)
            idxs = sorted(rng.choice(n_rows, size=min(k, n_rows), replace=False).tolist())
        else:
            raise ValueError("LANCE_TAKE requires either rows=<i1,i2,...> or count=<k>.")

        t0 = time.perf_counter()
        result_tbl = ds.take(idxs, columns=cols)
        t1 = time.perf_counter()
        mode = "take"
    else:
        # Zero-data engine warm-touch: fault Lance/DataFusion SQL planner .so pages
        # into RAM after drop_caches=3 while leaving .lance data files 100% cold.
        ds.sql("SELECT 1").table_name(tbl_name).build().to_stream_reader().read_all()

        # Execute SQL via Lance's embedded Rust DataFusion engine (`ds.sql`)
        # Strip trailing semicolons which Lance's SQL builder does not expect
        clean_sql = sql.rstrip().rstrip(";").strip()
        builder = ds.sql(clean_sql).table_name(tbl_name)
        q = builder.build()
        t0 = time.perf_counter()
        result_tbl = q.to_stream_reader().read_all()
        t1 = time.perf_counter()
        mode = "sql"

    duration = t1 - t0
    row_count, result_hash = _compute_table_digest(result_tbl)
    output = {
        "status": "ok",
        "action": "query",
        "mode": mode,
        "table": tbl_name,
        "duration_seconds": duration,
        "init_seconds": init_seconds,
        "row_count": row_count,
        "result_hash": result_hash,
        "num_columns": int(result_tbl.num_columns),
        "peak_rss_bytes": _peak_rss_bytes(),
        "version": getattr(lance, "__version__", "unknown"),
    }
    print(json.dumps(output))


def main() -> None:
    parser = argparse.ArgumentParser(description="Isolated Lance benchmark worker")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_load = sub.add_parser("bulk_load")
    p_load.add_argument("--dataset-path", required=True)
    p_load.add_argument("--table-name", required=True)
    p_load.add_argument("--filepath", required=True)
    p_load.add_argument("--storage-version", default="stable")
    p_load.add_argument("--compression", default="zstd")
    p_load.add_argument("--max-rows-per-file", type=int, default=None)
    p_load.add_argument("--max-rows-per-group", type=int, default=None)

    p_q = sub.add_parser("query")
    p_q.add_argument("--manifest-path", required=True)
    p_q.add_argument("--sql", default=None)
    p_q.add_argument("--engine-params", default=None)
    p_q.add_argument("--explain", action="store_true")

    args = parser.parse_args()
    try:
        if args.subcommand == "bulk_load":
            cmd_bulk_load(args)
        else:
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
