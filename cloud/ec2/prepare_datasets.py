#!/usr/bin/env python3
"""Pure dataset downloader & streaming Parquet builder for native EC2 sqlbenchdag studies.

Strictly prepares real input Parquet datasets on local NVMe (ZERO benchmark execution):
  - ``--dataset bluesky``    -> ClickHouse JSONBench Bluesky 1M-16M Parquet Variant (zstd(3), 6-field sparse)
  - ``--dataset clickbench`` -> ClickHouse ClickBench hits 1M-16M (105 cols, UTF-8 normalized)

After running this once on EC2, execute the benchmark natively via:
  ``uv run sqlbenchdag run sql_benchmarks/experiments/queue/study_a_ec2.yaml --pilot``
  ``uv run sqlbenchdag run sql_benchmarks/experiments/queue/study_b_ec2.yaml --pilot``
"""
from __future__ import annotations

import argparse
import concurrent.futures
import os
import pathlib
import re
import subprocess
import sys
import tempfile
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sql_benchmarks.utils.cloud_bench import inspect_parquet_layout  # noqa: E402

CLICKBENCH_BASE = "https://datasets.clickhouse.com/hits_compatible/athena_partitioned"
SCALE_FILE_COUNTS: dict[str, int] = {"1m": 1, "4m": 4, "8m": 8, "16m": 16}
RG_TARGET_ROWS: dict[str, int] = {"rg64k": 65_536, "rg256k": 262_144, "rg1m": 1_048_576}

SPARSE_SHREDDING = (
    '{"data": "STRUCT<kind VARCHAR, did VARCHAR, time_us BIGINT, '
    'commit STRUCT<collection VARCHAR, operation VARCHAR, '
    'record STRUCT<\\"createdAt\\" VARCHAR, text VARCHAR>>>"}'
)

_DFV_ERROR_RE = re.compile(
    r"(?m)^(Error:|DataFusion error:|Arrow error:|External error:|SQL error:|Execution error:|Plan error:)"
)

_MINIMAL_ENV_KEYS = ("PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR")


def _safe_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: os.environ[k] for k in _MINIMAL_ENV_KEYS if k in os.environ}
    if extra:
        env.update(extra)
    return env


def _normalized_schema(raw_schema: pa.Schema) -> pa.Schema:
    return pa.schema(
        [
            pa.field(f.name, pa.string(), nullable=f.nullable)
            if (pa.types.is_binary(f.type) or pa.types.is_large_binary(f.type))
            else f
            for f in raw_schema
        ]
    )


def _normalize_batch(batch: pa.RecordBatch, target_schema: pa.Schema) -> pa.RecordBatch:
    cols = []
    for i, field in enumerate(target_schema):
        arr = batch.column(i)
        if arr.type != field.type:
            try:
                arr = pc.cast(arr, field.type)
            except pa.ArrowInvalid:
                arr = pa.array(
                    [b.decode("utf-8", errors="replace") if b is not None else None for b in arr.to_pylist()],
                    type=pa.string(),
                )
        cols.append(arr)
    return pa.RecordBatch.from_arrays(cols, schema=target_schema)


def prepare_bluesky(
    out_dir: pathlib.Path,
    dfv_bin: str,
    scales: list[str],
    rgs: list[str],
    raw_dir: pathlib.Path,
) -> list[dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)
    env = _safe_env({"DFV_BSKY_DIR": str(raw_dir)})

    max_files = max(SCALE_FILE_COUNTS[s] for s in scales)
    expected = [out_dir / f"bluesky_{sc}_{rg}_zstd3_sparse.parquet" for sc in scales for rg in rgs]
    if not all(p.is_file() for p in expected):
        print(f"=== Pre-fetching real Bluesky files 1..{max_files} via dfv load_bsky ===")
        prefetch_sql = "SELECT COUNT(*) FROM load_bsky(1, __MAX__);".replace(
            "__MAX__", str(int(max_files))
        )
        res = subprocess.run(
            [dfv_bin, "-c", prefetch_sql],
            env=env,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0 or _DFV_ERROR_RE.search(res.stdout + "\n" + res.stderr):
            raise RuntimeError(f"dfv load_bsky failed:\n{(res.stderr or res.stdout)[-800:]}")

    audits: list[dict[str, Any]] = []
    copy_tmpl = (
        "COPY (SELECT try_parse_json(json_data) AS data FROM __BSKY__) "
        "TO '__OUT__' STORED AS PARQUET "
        "OPTIONS ('variant.shredding' '__SHRED__');"
    )
    for sc in scales:
        n_files = SCALE_FILE_COUNTS[sc]
        bsky_call = "load_bsky(1)" if n_files == 1 else f"load_bsky(1, {n_files})"
        for rg in rgs:
            out_path = out_dir / f"bluesky_{sc}_{rg}_zstd3_sparse.parquet"
            if not out_path.is_file():
                tmp_path = out_dir / f".tmp_{out_path.name}"
                tmp_path.unlink(missing_ok=True)
                copy_stmt = (
                    copy_tmpl.replace("__BSKY__", bsky_call)
                    .replace("__OUT__", str(tmp_path))
                    .replace("__SHRED__", SPARSE_SHREDDING)
                )
                sql = "\n".join(
                    [
                        "SET datafusion.execution.target_partitions = 1;",
                        "SET datafusion.execution.parquet.compression = 'zstd(3)';",
                        f"SET datafusion.execution.parquet.max_row_group_size = {RG_TARGET_ROWS[rg]};",
                        copy_stmt,
                    ]
                )
                with tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False, encoding="utf-8") as tf:
                    tf.write(sql)
                    sql_file = tf.name
                try:
                    res = subprocess.run([dfv_bin, "-f", sql_file], env=env, capture_output=True, text=True)
                finally:
                    os.unlink(sql_file)
                if res.returncode != 0 or _DFV_ERROR_RE.search(res.stdout + "\n" + res.stderr) or not tmp_path.is_file():
                    raise RuntimeError(f"dfv write failed for {out_path.name}:\n{(res.stderr or res.stdout)[-800:]}")
                tmp_path.replace(out_path)
            info = inspect_parquet_layout(out_path)
            audits.append(info)
            print(
                f"  [bluesky] {out_path.name}: {info['num_rows']:,} rows, "
                f"{info['num_row_groups']} RGs, {info['file_mib']} MiB, footer {info['footer_kib']} KiB"
            )
    return audits


def prepare_clickbench(
    out_dir: pathlib.Path,
    scales: list[str],
    rgs: list[str],
    raw_dir: pathlib.Path,
) -> list[dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)
    env = _safe_env()

    max_files = max(SCALE_FILE_COUNTS[s] for s in scales)
    raw_files = [raw_dir / f"hits_{i}.parquet" for i in range(max_files)]

    def _has_raw_file(p: pathlib.Path) -> bool:
        try:
            return p.stat().st_size >= 1_000_000
        except OSError:
            return False

    missing = [p for p in raw_files if not _has_raw_file(p)]
    if missing:
        print(f"=== Downloading {len(missing)} real ClickBench hits partitions ===")

        def _dl(dest: pathlib.Path) -> None:
            tmp = dest.with_suffix(".parquet.part")
            url = f"{CLICKBENCH_BASE}/{dest.name}"
            subprocess.run(["curl", "-fsSL", "-o", str(tmp), url], env=env, check=True)
            tmp.replace(dest)

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(_dl, missing))

    target_schema = _normalized_schema(pq.ParquetFile(raw_files[0]).schema_arrow)
    audits: list[dict[str, Any]] = []
    for sc in scales:
        src_files = raw_files[: SCALE_FILE_COUNTS[sc]]
        for rg in rgs:
            out_path = out_dir / f"hits_{sc}_{rg}_zstd.parquet"
            if not out_path.is_file():
                tmp_path = out_dir / f".tmp_{out_path.name}"
                tmp_path.unlink(missing_ok=True)
                with pq.ParquetWriter(
                    tmp_path,
                    target_schema,
                    compression="zstd",
                    use_dictionary=True,
                    write_page_index=True,
                ) as writer:
                    rg_rows = RG_TARGET_ROWS[rg]
                    buf: list[pa.RecordBatch] = []
                    buf_rows = 0
                    for src in src_files:
                        pf = pq.ParquetFile(src)
                        for batch in pf.iter_batches(batch_size=65_536):
                            norm_b = _normalize_batch(batch, target_schema)
                            buf.append(norm_b)
                            buf_rows += norm_b.num_rows
                            while buf_rows >= rg_rows:
                                combined = pa.Table.from_batches(buf, schema=target_schema)
                                writer.write_table(combined.slice(0, rg_rows), row_group_size=rg_rows)
                                rem = combined.slice(rg_rows)
                                buf = rem.to_batches() if rem.num_rows > 0 else []
                                buf_rows = rem.num_rows
                    if buf_rows > 0:
                        combined = pa.Table.from_batches(buf, schema=target_schema)
                        writer.write_table(combined, row_group_size=rg_rows)
                tmp_path.replace(out_path)
            info = inspect_parquet_layout(out_path)
            audits.append(info)
            print(
                f"  [clickbench] {out_path.name}: {info['num_rows']:,} rows, "
                f"{info['num_row_groups']} RGs, {info['file_mib']} MiB, footer {info['footer_kib']} KiB"
            )
    return audits


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare real Bluesky or ClickBench Parquet datasets for sqlbenchdag")
    parser.add_argument("--dataset", choices=("bluesky", "clickbench"), required=True)
    parser.add_argument("--out-dir", required=True, help="Output directory for prepared Parquet files")
    parser.add_argument("--raw-dir", default=None, help="Cache directory for raw downloaded source files")
    parser.add_argument("--dfv-bin", default=os.environ.get("DFV_BIN") or os.environ.get("SB_DFV_BIN") or "")
    parser.add_argument("--scales", nargs="+", default=["1m", "4m", "8m", "16m"], choices=list(SCALE_FILE_COUNTS))
    parser.add_argument("--rgs", nargs="+", default=["rg64k", "rg256k", "rg1m"], choices=list(RG_TARGET_ROWS))
    args = parser.parse_args()

    out_dir = pathlib.Path(args.out_dir)
    raw_dir = pathlib.Path(args.raw_dir) if args.raw_dir else (out_dir.parent / f"raw_{args.dataset}")
    if args.dataset == "bluesky":
        if not args.dfv_bin:
            raise SystemExit("ERROR: --dfv-bin (or DFV_BIN env var) is required for --dataset bluesky")
        prepare_bluesky(out_dir, args.dfv_bin, args.scales, args.rgs, raw_dir)
    else:
        prepare_clickbench(out_dir, args.scales, args.rgs, raw_dir)


if __name__ == "__main__":
    main()
