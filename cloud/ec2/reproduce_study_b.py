#!/usr/bin/env python3
"""Reproduce Study B (capsule 47cc581c): ClickBench hits 1M-16M (105 cols) on EC2 NVMe & S3.

Implements the 2x2 Format-vs-Engine controlled factorial design:
  - DataFusion 56 (Parquet rg64k/rg256k/rg1m) vs. Lance 15 (Lance v2.2) -> isolates format
  - DataFusion 56 (Parquet) vs. DuckDB 2.0 (Parquet) on byte-identical files -> isolates engine

Uses streaming OOM-safe PyArrow conversion (``binary -> utf8`` matching apache/datafusion#16591),
Linux ``drop_caches`` cold disk eviction, child ``VmHWM`` Peak RSS, and mirrored-cyclic ABBA.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import datetime as dt
import hashlib
import json
import os
import pathlib
import platform
import subprocess
import sys
import tarfile
import tempfile
import time
from typing import Any

import psutil
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sql_benchmarks.utils.cloud_bench import (  # noqa: E402
    build_mirrored_abba_schedule,
    drop_linux_page_caches,
    inspect_parquet_layout,
    probe_s3_head_rtt_ms,
)
from sql_benchmarks.utils.host_quietness import measure_host_quietness  # noqa: E402

CLICKBENCH_BASE = "https://datasets.clickhouse.com/hits_compatible/athena_partitioned"
SCALE_FILE_COUNTS: dict[str, int] = {"1m": 1, "4m": 4, "8m": 8, "16m": 16}
RG_TARGET_ROWS: dict[str, int] = {"rg64k": 65_536, "rg256k": 262_144, "rg1m": 1_048_576}

QUERIES: dict[str, dict[str, Any]] = {
    "q1": {"sql": 'SELECT COUNT(*) FROM hits WHERE "AdvEngineID" <> 0', "scalar": True},
    "q9": {
        "sql": (
            'SELECT "RegionID", SUM("AdvEngineID"), COUNT(*) AS c, '
            'AVG("ResolutionWidth"), COUNT(DISTINCT "UserID") '
            'FROM hits GROUP BY "RegionID" ORDER BY c DESC LIMIT 10'
        ),
        "scalar": False,
    },
    "q19": {"sql": 'SELECT "UserID" FROM hits WHERE "UserID" = 435090932899640449', "scalar": False},
    "q20": {"sql": 'SELECT COUNT(*) FROM hits WHERE "URL" LIKE \'%google%\'', "scalar": True},
    "q23": {"sql": 'SELECT * FROM hits WHERE "URL" LIKE \'%google%\' ORDER BY "EventTime" LIMIT 10', "scalar": False},
}

_VMHWM_SNIPPET = r"""
def _child_peak_rss_mb():
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as fh:
            for ln in fh:
                if ln.startswith("VmHWM:"):
                    return round(int(ln.split()[1]) / 1024.0, 2)
    except OSError:
        pass
    import resource, sys
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(r / (1024.0 * 1024.0 if sys.platform == "darwin" else 1024.0), 2)
"""

_DF56_WORKER = _VMHWM_SNIPPET + r"""
import inspect, json, os, sys, time, datafusion
loc, sql, is_s3, scalar, bucket, region = sys.argv[1], sys.argv[2], sys.argv[3] == "1", sys.argv[4] == "1", sys.argv[5], sys.argv[6]
t0 = time.perf_counter()
ctx = datafusion.SessionContext()
if is_s3:
    from datafusion.object_store import AmazonS3
    sig_params = set(inspect.signature(AmazonS3).parameters.keys())
    tok_kw = next((tk for tk in ("session_token", "token", "aws_token") if tk in sig_params), None)
    kwargs = {"bucket_name": bucket, "region": region}
    if not os.environ.get("AWS_SESSION_TOKEN") or tok_kw:
        if "access_key_id" in sig_params and os.environ.get("AWS_ACCESS_KEY_ID"):
            kwargs["access_key_id"] = os.environ["AWS_ACCESS_KEY_ID"]
        if "secret_access_key" in sig_params and os.environ.get("AWS_SECRET_ACCESS_KEY"):
            kwargs["secret_access_key"] = os.environ["AWS_SECRET_ACCESS_KEY"]
        if tok_kw and os.environ.get("AWS_SESSION_TOKEN"):
            kwargs[tok_kw] = os.environ["AWS_SESSION_TOKEN"]
    ctx.register_parquet("hits", loc, object_store=AmazonS3(**kwargs))
else:
    ctx.register_parquet("hits", loc)
init_s = time.perf_counter() - t0
t1 = time.perf_counter()
tbl = ctx.sql(sql).to_arrow_table()
dur_s = time.perf_counter() - t1
scalar_val = int(tbl.column(0)[0].as_py()) if (scalar and tbl.num_rows == 1) else None
print("SBD_JSON:" + json.dumps({
    "init_s": round(init_s, 6), "duration_s": round(dur_s, 6), "total_s": round(init_s + dur_s, 6),
    "rows": tbl.num_rows, "scalar": scalar_val, "peak_rss_mb": _child_peak_rss_mb(),
}))
"""

_DDB2_WORKER = r"""
import json, os, resource, sys, time, duckdb
def _child_peak_rss_mb():
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as fh:
            for ln in fh:
                if ln.startswith("VmHWM:"):
                    return round(int(ln.split()[1]) / 1024.0, 2)
    except OSError:
        pass
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(r / (1024.0 * 1024.0 if sys.platform == "darwin" else 1024.0), 2)
loc, sql, is_s3, scalar, _bucket, region = sys.argv[1], sys.argv[2], sys.argv[3] == "1", sys.argv[4] == "1", sys.argv[5], sys.argv[6]
t0 = time.perf_counter()
con = duckdb.connect()
con.execute("SET enable_progress_bar = false;")
if is_s3:
    con.execute("LOAD httpfs;")
    ak, sk, tok = os.environ.get("AWS_ACCESS_KEY_ID", ""), os.environ.get("AWS_SECRET_ACCESS_KEY", ""), os.environ.get("AWS_SESSION_TOKEN", "")
    if ak and sk:
        tok_clause = f", SESSION_TOKEN '{tok}'" if tok else ""
        con.execute(f"CREATE SECRET (TYPE s3, KEY_ID '{ak}', SECRET '{sk}', REGION '{region}'{tok_clause});")
con.execute(f"CREATE VIEW hits AS SELECT * FROM read_parquet('{loc}');")
init_s = time.perf_counter() - t0
t1 = time.perf_counter()
rows = con.execute(sql).fetchall()
dur_s = time.perf_counter() - t1
scalar_val = int(rows[0][0]) if (scalar and len(rows) == 1) else None
print("SBD_JSON:" + json.dumps({
    "init_s": round(init_s, 6), "duration_s": round(dur_s, 6), "total_s": round(init_s + dur_s, 6),
    "rows": len(rows), "scalar": scalar_val, "peak_rss_mb": _child_peak_rss_mb(),
}))
"""

_LANCE15_WORKER = _VMHWM_SNIPPET + r"""
import json, os, sys, time, lance
loc, sql, is_s3, scalar, _bucket, region = sys.argv[1], sys.argv[2], sys.argv[3] == "1", sys.argv[4] == "1", sys.argv[5], sys.argv[6]
t0 = time.perf_counter()
opts = {"aws_region": region} if is_s3 else None
if is_s3 and os.environ.get("AWS_ACCESS_KEY_ID"):
    opts["aws_access_key_id"] = os.environ["AWS_ACCESS_KEY_ID"]
    opts["aws_secret_access_key"] = os.environ["AWS_SECRET_ACCESS_KEY"]
    if os.environ.get("AWS_SESSION_TOKEN"):
        opts["aws_token"] = os.environ["AWS_SESSION_TOKEN"]
ds = lance.dataset(loc, storage_options=opts) if opts else lance.dataset(loc)
init_s = time.perf_counter() - t0
t1 = time.perf_counter()
tbl = lance.sql(sql).table("hits", ds).build().to_arrow()
dur_s = time.perf_counter() - t1
scalar_val = int(tbl.column(0)[0].as_py()) if (scalar and tbl.num_rows == 1) else None
print("SBD_JSON:" + json.dumps({
    "init_s": round(init_s, 6), "duration_s": round(dur_s, 6), "total_s": round(init_s + dur_s, 6),
    "rows": tbl.num_rows, "scalar": scalar_val, "peak_rss_mb": _child_peak_rss_mb(),
}))
"""


def _export_aws_env(region: str) -> dict[str, str]:
    env = os.environ.copy()
    env["AWS_DEFAULT_REGION"] = region
    env["AWS_REGION"] = region
    res = subprocess.run(
        ["aws", "configure", "export-credentials", "--format", "env-no-export"],
        capture_output=True,
        text=True,
        check=True,
    )
    for line in res.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def _normalized_schema(raw_schema: pa.Schema) -> pa.Schema:
    return pa.schema([
        pa.field(f.name, pa.string(), nullable=f.nullable)
        if (pa.types.is_binary(f.type) or pa.types.is_large_binary(f.type))
        else f
        for f in raw_schema
    ])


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


def _iter_normalized_batches(src_files: list[pathlib.Path], target_schema: pa.Schema, batch_size: int = 65_536):
    for src in src_files:
        pf = pq.ParquetFile(src)
        for batch in pf.iter_batches(batch_size=batch_size):
            yield _normalize_batch(batch, target_schema)


def _build_and_upload(
    study_dir: pathlib.Path,
    lance_py: str,
    bucket: str,
    region: str,
    scales: list[str],
    rgs: list[str],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    raw_dir = study_dir / "raw_hits"
    data_dir = study_dir / "data"
    raw_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    max_files = max(SCALE_FILE_COUNTS[s] for s in scales)
    raw_files = [raw_dir / f"hits_{i}.parquet" for i in range(max_files)]
    missing = [i for i in range(max_files) if not (raw_dir / f"hits_{i}.parquet").exists()]
    if missing:
        print(f"=== Downloading {len(missing)} real ClickBench hits partitions ===")

        def _dl(idx: int) -> None:
            dst = raw_dir / f"hits_{idx}.parquet"
            tmp = raw_dir / f".tmp_hits_{idx}.parquet"
            subprocess.run(["curl", "-fsSL", f"{CLICKBENCH_BASE}/hits_{idx}.parquet", "-o", str(tmp)], check=True)
            tmp.rename(dst)

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            list(ex.map(_dl, missing))

    target_schema = _normalized_schema(pq.ParquetFile(raw_files[0]).schema_arrow)
    col_indices = {
        f.name: {"index": idx, "out_of": len(target_schema), "type": str(f.type)}
        for idx, f in enumerate(target_schema)
        if f.name in {"AdvEngineID", "RegionID", "ResolutionWidth", "UserID", "URL", "EventTime"}
    }

    audits: list[dict[str, Any]] = []
    subprocess.run(["aws", "s3", "mb", f"s3://{bucket}", "--region", region], check=False)

    for sc in scales:
        src_slice = raw_files[: SCALE_FILE_COUNTS[sc]]
        for rg in rgs:
            out_path = data_dir / f"hits_{sc}_{rg}_zstd.parquet"
            tmp_path = data_dir / f".tmp_{out_path.name}"
            if not out_path.exists():
                rg_rows = RG_TARGET_ROWS[rg]
                buf: list[pa.RecordBatch] = []
                buf_rows = 0
                with pq.ParquetWriter(tmp_path, target_schema, compression="zstd", write_page_index=True) as writer:
                    for batch in _iter_normalized_batches(src_slice, target_schema):
                        buf.append(batch)
                        buf_rows += batch.num_rows
                        while buf_rows >= rg_rows:
                            combined = pa.Table.from_batches(buf, schema=target_schema)
                            writer.write_table(combined.slice(0, rg_rows), row_group_size=rg_rows)
                            rem = combined.slice(rg_rows)
                            buf = rem.to_batches() if rem.num_rows > 0 else []
                            buf_rows = rem.num_rows
                    if buf_rows > 0:
                        writer.write_table(pa.Table.from_batches(buf, schema=target_schema), row_group_size=rg_rows)
                tmp_path.rename(out_path)
            layout = inspect_parquet_layout(out_path)
            layout.update({"scale": sc, "row_group": rg})
            audits.append(layout)
            subprocess.run(
                ["aws", "s3", "cp", str(out_path), f"s3://{bucket}/study_b/{out_path.name}", "--region", region, "--only-show-errors"],
                check=True,
            )

        lance_dir = data_dir / f"hits_{sc}.lance"
        if not lance_dir.exists():
            src_pq = data_dir / f"hits_{sc}_{rgs[-1]}_zstd.parquet"
            writer_code = (
                "import sys, pyarrow.parquet as pq, lance; "
                "pf = pq.ParquetFile(sys.argv[1]); "
                "rdr = pf.iter_batches(batch_size=65536); "
                "lance.write_dataset(rdr, sys.argv[2], schema=pf.schema_arrow, max_rows_per_file=1048576, data_storage_version='2.2')"
            )
            subprocess.run([lance_py, "-c", writer_code, str(src_pq), str(lance_dir)], check=True)
        subprocess.run(
            ["aws", "s3", "sync", str(lance_dir), f"s3://{bucket}/study_b/{lance_dir.name}", "--region", region, "--only-show-errors"],
            check=True,
        )

    return audits, col_indices


def _run_lane(
    py_exe: str,
    worker_src: str,
    loc: str,
    sql: str,
    *,
    is_s3: bool,
    scalar: bool,
    bucket: str,
    region: str,
    env: dict[str, str],
) -> dict[str, Any]:
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as out_f, tempfile.TemporaryFile(
        mode="w+t", encoding="utf-8", errors="replace"
    ) as err_f:
        proc = subprocess.Popen(
            [py_exe, "-c", worker_src, loc, sql, "1" if is_s3 else "0", "1" if scalar else "0", bucket, region],
            stdout=out_f,
            stderr=err_f,
            env=env,
        )
        rc = proc.wait()
        out_f.seek(0)
        err_f.seek(0)
        out, err = out_f.read(), err_f.read()
    if rc != 0:
        raise RuntimeError(f"Worker failed ({loc}):\n{(err or out)[-800:]}")
    line = next((ln for ln in reversed(out.splitlines()) if ln.startswith("SBD_JSON:")), "")
    if not line:
        raise RuntimeError(f"Missing SBD_JSON marker:\n{out[-500:]}")
    return json.loads(line.split("SBD_JSON:", 1)[1])


def _seal_directory(root: pathlib.Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.name.startswith("integrity.seal"):
            continue
        try:
            payload = p.read_bytes()
        except (IsADirectoryError, FileNotFoundError, PermissionError):
            continue
        h.update(p.relative_to(root).as_posix().encode("utf-8"))
        h.update(b"\x00")
        h.update(payload)
        h.update(b"\x00")
    digest = h.hexdigest()
    (root / "integrity.seal").write_text(digest + "\n", encoding="utf-8")
    return digest[:8]


def main() -> None:
    parser = argparse.ArgumentParser(description="Reproduce Study B (ClickBench hits 1M-16M) on EC2 NVMe & S3")
    parser.add_argument("--mode", choices=["pilot", "full"], default="pilot")
    parser.add_argument("--study-dir", default=os.environ.get("STUDY_B_DIR", "/mnt/nvme/sbd_cloud/study_b"))
    parser.add_argument("--df56-py", default=os.environ.get("DF56_PY", sys.executable))
    parser.add_argument("--duckdb-py", default=os.environ.get("DUCKDB2_PY", sys.executable))
    parser.add_argument("--lance-py", default=os.environ.get("LANCE15_PY", sys.executable))
    parser.add_argument("--bucket", default=os.environ.get("SBD_STUDY_BUCKET", ""))
    parser.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"))
    parser.add_argument("--scales", nargs="+", default=["1m", "4m", "8m", "16m"])
    parser.add_argument("--rgs", nargs="+", default=["rg64k", "rg256k", "rg1m"])
    parser.add_argument("--queries", nargs="+", default=["q1", "q9", "q19", "q20", "q23"])
    parser.add_argument("--reps", type=int, default=4)
    args = parser.parse_args()

    if not args.bucket:
        raise SystemExit("ERROR: --bucket or SBD_STUDY_BUCKET is required (source /mnt/nvme/sbd_cloud/env.sh)")

    study_dir = pathlib.Path(args.study_dir)
    data_dir = study_dir / "data"
    audits, col_indices = _build_and_upload(study_dir, args.lance_py, args.bucket, args.region, args.scales, args.rgs)
    rtt = probe_s3_head_rtt_ms(args.bucket, f"study_b/{audits[0]['filename']}", args.region)
    print(f"Column indices (0..104): {json.dumps(col_indices)}")
    print(f"S3 warm HEAD RTT: {rtt['median_ms']} ms")

    lanes: list[tuple[str, str, str, str]] = (
        [(f"datafusion_{rg}", "datafusion", rg, args.df56_py) for rg in args.rgs]
        + [(f"duckdb_{rg}", "duckdb_2_0", rg, args.duckdb_py) for rg in args.rgs]
        + [("lance_v2", "lance", "lance_v2", args.lance_py)]
    )
    lane_map = {lid: (eng, layout, py_exe) for lid, eng, layout, py_exe in lanes}
    worker_map = {"datafusion": _DF56_WORKER, "duckdb_2_0": _DDB2_WORKER, "lance": _LANCE15_WORKER}

    if args.mode == "pilot":
        pilot_scales = [args.scales[0], args.scales[-1]]
        pilot_lanes = [f"datafusion_{args.rgs[0]}", f"datafusion_{args.rgs[-1]}", f"duckdb_{args.rgs[-1]}", "lance_v2"]
        aws_env = _export_aws_env(args.region)
        for arm, is_s3 in [("nvme_cold", False), ("s3_same_region", True)]:
            for sc in pilot_scales:
                for qid in args.queries:
                    qmeta = QUERIES[qid]
                    seen_rows, seen_scalars = set(), set()
                    for lid in pilot_lanes:
                        eng, layout, py_exe = lane_map[lid]
                        fname = f"hits_{sc}.lance" if eng == "lance" else f"hits_{sc}_{layout}_zstd.parquet"
                        loc = f"s3://{args.bucket}/study_b/{fname}" if is_s3 else str(data_dir / fname)
                        if not is_s3:
                            drop_linux_page_caches()
                        r = _run_lane(
                            py_exe, worker_map[eng], loc, qmeta["sql"],
                            is_s3=is_s3, scalar=qmeta["scalar"], bucket=args.bucket, region=args.region, env=aws_env,
                        )
                        seen_rows.add(r["rows"])
                        if qmeta["scalar"]:
                            seen_scalars.add(r["scalar"])
                    if len(seen_rows) != 1 or (qmeta["scalar"] and len(seen_scalars) != 1):
                        raise RuntimeError(f"Parity mismatch on {arm} {sc} {qid}: rows={seen_rows}, scalars={seen_scalars}")
                    print(f"  PILOT [{arm:14s}] {sc:3s} {qid:3s}: parity=OK (rows={next(iter(seen_rows))})")
        print("Pilot Gate PASSED. Re-run with --mode full to execute the full 1,120-run matrix.")
        return

    q_before = measure_host_quietness(sample_seconds=1.0).model_dump()
    schedule = build_mirrored_abba_schedule([lid for lid, *_ in lanes], args.reps)
    raw_rows: list[dict[str, Any]] = []
    t_start = time.perf_counter()

    for arm, is_s3 in [("nvme_cold", False), ("s3_same_region", True)]:
        for sc in args.scales:
            for qid in args.queries:
                qmeta = QUERIES[qid]
                for rep_idx, order in enumerate(schedule, start=1):
                    aws_env = _export_aws_env(args.region) if is_s3 else os.environ.copy()
                    seen_rows, seen_scalars = set(), set()
                    for lid in order:
                        eng, layout, py_exe = lane_map[lid]
                        fname = f"hits_{sc}.lance" if eng == "lance" else f"hits_{sc}_{layout}_zstd.parquet"
                        loc = f"s3://{args.bucket}/study_b/{fname}" if is_s3 else str(data_dir / fname)
                        if not is_s3:
                            drop_linux_page_caches()
                        r = _run_lane(
                            py_exe, worker_map[eng], loc, qmeta["sql"],
                            is_s3=is_s3, scalar=qmeta["scalar"], bucket=args.bucket, region=args.region, env=aws_env,
                        )
                        seen_rows.add(r["rows"])
                        if qmeta["scalar"]:
                            seen_scalars.add(r["scalar"])
                        raw_rows.append({
                            "arm": arm,
                            "scale": sc,
                            "layout": layout,
                            "query": qid,
                            "engine": eng,
                            "rep": rep_idx,
                            "duration_s": r["duration_s"],
                            "init_s": r["init_s"],
                            "total_s": r["total_s"],
                            "peak_rss_mb": r["peak_rss_mb"],
                            "rows": r["rows"],
                            "scalar": r["scalar"],
                        })
                    if len(seen_rows) != 1 or (qmeta["scalar"] and len(seen_scalars) != 1):
                        raise RuntimeError(f"Parity mismatch at {arm} {sc} {qid} rep={rep_idx}")

    q_after = measure_host_quietness(sample_seconds=1.0).model_dump()
    cap_dir = study_dir / "capsules" / "study_b_ec2_capsule"
    cap_dir.mkdir(parents=True, exist_ok=True)
    with (cap_dir / "raw_runs.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(raw_rows[0].keys()))
        w.writeheader()
        w.writerows(raw_rows)
    (cap_dir / "metadata.json").write_text(
        json.dumps(
            {
                "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                "elapsed_s": round(time.perf_counter() - t_start, 2),
                "host": {"platform": platform.platform(), "arch": platform.machine(), "cpus": psutil.cpu_count(logical=True)},
                "s3_rtt": rtt,
                "column_indices": col_indices,
                "host_quietness_before": q_before,
                "host_quietness_after": q_after,
                "physical_audit": audits,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    seal_prefix = _seal_directory(cap_dir)
    tar_path = study_dir / "study_b_capsules.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tf:
        tf.add(cap_dir, arcname=cap_dir.name)
    print(f"Sealed Study B capsule ({seal_prefix}, {len(raw_rows)} runs) -> {tar_path}")


if __name__ == "__main__":
    main()
