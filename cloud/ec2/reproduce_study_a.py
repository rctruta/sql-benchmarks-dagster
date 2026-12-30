#!/usr/bin/env python3
"""[ARCHIVED HISTORICAL REPRODUCER] Reproduce Study A (historical capsule c928f745).

NOTE: New cloud runs should use the native declarative sqlbenchdag contract:
  ``sqlbenchdag run sql_benchmarks/experiments/queue/study_a_ec2.yaml --pilot``
  (or ``bash cloud/ec2/run_remote.sh <EC2_IP> <KEY> sql_benchmarks/experiments/queue/study_a_ec2.yaml``).
This script is retained strictly for Tier-2 historical verification of capsule ``c928f745``.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import pathlib
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import time
from typing import Any

import psutil

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sql_benchmarks.utils.cloud_bench import (  # noqa: E402
    build_mirrored_abba_schedule,
    drop_linux_page_caches,
    inspect_parquet_layout,
    parse_dfv_explain_metrics,
    probe_s3_head_rtt_ms,
)
from sql_benchmarks.utils.host_quietness import measure_host_quietness  # noqa: E402

SPARSE_SHREDDING = (
    '{"data": "STRUCT<kind VARCHAR, did VARCHAR, time_us BIGINT, '
    'commit STRUCT<collection VARCHAR, operation VARCHAR, '
    'record STRUCT<text VARCHAR>>>"}'
)

SCALE_FILE_COUNTS: dict[str, int] = {"1m": 1, "4m": 4, "8m": 8, "16m": 16}
RG_TARGET_ROWS: dict[str, int] = {"rg64k": 65_536, "rg256k": 262_144, "rg1m": 1_048_576}

DFV_ERROR_RE = re.compile(
    r"(?m)^(Error:|DataFusion error:|Arrow error:|External error:|SQL error:|Execution error:|Plan error:)"
)
DFV_ELAPSED_RE = re.compile(r"(?m)^Elapsed[ \t]+([0-9]+(?:\.[0-9]+)?)[ \t]+seconds\.[ \t\r]*$")
DFV_ROWS_RE = re.compile(r"(?m)^([0-9]+)[ \t]+row(?:\(s\)|s)?[ \t]+(?:fetched|in[ \t]+set)\.")

_DUCKDB_WORKER = r"""
import json, os, resource, sys, time, duckdb

def _vmhwm_mb():
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as fh:
            for ln in fh:
                if ln.startswith("VmHWM:"):
                    return round(int(ln.split()[1]) / 1024.0, 2)
    except OSError:
        pass
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(r / (1024.0 * 1024.0 if sys.platform == "darwin" else 1024.0), 2)

loc, sql, is_s3 = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
t0 = time.perf_counter()
con = duckdb.connect()
con.execute("SET enable_progress_bar = false;")
if is_s3:
    con.execute("LOAD httpfs;")
    region = os.environ.get("AWS_REGION", "us-east-1")
    ak = os.environ.get("AWS_ACCESS_KEY_ID", "")
    sk = os.environ.get("AWS_SECRET_ACCESS_KEY", "")
    tok = os.environ.get("AWS_SESSION_TOKEN", "")
    if ak and sk:
        tok_clause = f", SESSION_TOKEN '{tok}'" if tok else ""
        con.execute(
            f"CREATE SECRET (TYPE s3, KEY_ID '{ak}', SECRET '{sk}', REGION '{region}'{tok_clause});"
        )
con.execute(f"CREATE VIEW bluesky AS SELECT * FROM read_parquet('{loc}');")
init_s = time.perf_counter() - t0
t1 = time.perf_counter()
rows = con.execute(sql).fetchall()
dur_s = time.perf_counter() - t1
print("SBD_JSON:" + json.dumps({
    "init_s": round(init_s, 6),
    "duration_s": round(dur_s, 6),
    "total_s": round(init_s + dur_s, 6),
    "rows": len(rows),
    "peak_rss_mb": _vmhwm_mb(),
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


def _run_with_rusage(cmd: list[str], env: dict[str, str]) -> tuple[int, str, str, float, float]:
    t0 = time.perf_counter()
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8", errors="replace") as out_f, tempfile.TemporaryFile(
        mode="w+t", encoding="utf-8", errors="replace"
    ) as err_f:
        proc = subprocess.Popen(cmd, stdout=out_f, stderr=err_f, env=env)
        _pid, status, rusage = os.wait4(proc.pid, 0)
        wall_s = time.perf_counter() - t0
        rc = os.waitstatus_to_exitcode(status)
        raw_rss = int(getattr(rusage, "ru_maxrss", 0) or 0)
        rss_bytes = raw_rss if sys.platform == "darwin" else raw_rss * 1024
        out_f.seek(0)
        err_f.seek(0)
        return rc, out_f.read(), err_f.read(), wall_s, round(rss_bytes / (1024 * 1024), 2)


def _load_queries(engine_dir: str, selected: list[str]) -> dict[str, str]:
    qdir = REPO_ROOT / "sql_benchmarks" / "scripts" / "sql" / "variant_read" / engine_dir
    return {
        q: (qdir / f"{q}.sql").read_text(encoding="utf-8").replace("{{ bluesky_table }}", "bluesky").strip()
        for q in selected
    }


def _run_dfv_one(dfv_bin: str, location: str, sql: str, *, env: dict[str, str], explain: bool = False) -> dict[str, Any]:
    stmt = f"EXPLAIN ANALYZE {sql}" if explain else sql
    if not stmt.endswith(";"):
        stmt += ";"
    script = f"CREATE EXTERNAL TABLE bluesky STORED AS PARQUET LOCATION '{location}';\n{stmt}\n"
    with tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False, encoding="utf-8") as tf:
        tf.write(script)
        sql_file = tf.name
    try:
        rc, out, err, wall_s, rss_mb = _run_with_rusage([dfv_bin, "-f", sql_file], env=env)
    finally:
        os.unlink(sql_file)

    if rc != 0 or DFV_ERROR_RE.search(out + "\n" + err):
        raise RuntimeError(f"dfv failed on {location}:\n{(err or out)[-800:]}")

    elapsed = [float(x) for x in DFV_ELAPSED_RE.findall(out)]
    dur_s = elapsed[-1] if elapsed else wall_s
    init_s = sum(elapsed[:-1]) if len(elapsed) > 1 else 0.0
    row_matches = DFV_ROWS_RE.findall(out)
    rows = int(row_matches[-1]) if row_matches else -1
    return {
        "init_s": round(init_s, 6),
        "duration_s": round(dur_s, 6),
        "total_s": round(init_s + dur_s, 6),
        "peak_rss_mb": rss_mb,
        "rows": rows,
        "stdout": out if explain else "",
    }


def _run_duckdb_one(duckdb_py: str, location: str, sql: str, *, is_s3: bool, env: dict[str, str]) -> dict[str, Any]:
    rc, out, err, _wall_s, _rss = _run_with_rusage(
        [duckdb_py, "-c", _DUCKDB_WORKER, location, sql, "1" if is_s3 else "0"],
        env=env,
    )
    if rc != 0:
        raise RuntimeError(f"duckdb failed on {location}:\n{(err or out)[-800:]}")
    payload_line = next((ln for ln in reversed(out.splitlines()) if ln.startswith("SBD_JSON:")), "")
    if not payload_line:
        raise RuntimeError(f"Missing SBD_JSON marker from DuckDB worker:\n{out[-500:]}")
    return json.loads(payload_line.split("SBD_JSON:", 1)[1])


def _build_and_upload(
    study_dir: pathlib.Path,
    dfv_bin: str,
    bucket: str,
    region: str,
    scales: list[str],
    rgs: list[str],
    env: dict[str, str],
) -> list[dict[str, Any]]:
    data_dir = study_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    pathlib.Path(os.environ.get("DFV_BSKY_DIR", str(study_dir / "raw_bluesky"))).mkdir(parents=True, exist_ok=True)

    max_files = int(max(SCALE_FILE_COUNTS[s] for s in scales))
    expected = [data_dir / f"bluesky_{sc}_{rg}_zstd3_sparse.parquet" for sc in scales for rg in rgs]
    if not all(p.exists() for p in expected):
        print(f"=== Pre-fetching real Bluesky files 1..{max_files} via dfv load_bsky ===")
        prefetch_sql = "SELECT COUNT(*) FROM load_bsky(1, __N__);".replace("__N__", str(max_files))
        rc, out, err, wall_s, _ = _run_with_rusage(
            [dfv_bin, "-c", prefetch_sql],
            env=env,
        )
        if rc != 0 or DFV_ERROR_RE.search(out + "\n" + err):
            raise RuntimeError(f"load_bsky failed:\n{(err or out)[-800:]}")
        print(f"Pre-fetched in {wall_s:.1f}s")

    audits: list[dict[str, Any]] = []
    copy_tmpl = (
        "COPY (SELECT try_parse_json(json_data) AS data FROM __BSKY__) "
        "TO '__OUT__' STORED AS PARQUET "
        "OPTIONS ('variant.shredding' '__SHRED__');"
    )
    for sc in scales:
        n_files = int(SCALE_FILE_COUNTS[sc])
        bsky_call = "load_bsky(1)" if n_files == 1 else f"load_bsky(1, {n_files})"
        for rg in rgs:
            out_path = data_dir / f"bluesky_{sc}_{rg}_zstd3_sparse.parquet"
            tmp_path = data_dir / f".tmp_{out_path.name}"
            if not out_path.exists():
                copy_stmt = (
                    copy_tmpl.replace("__BSKY__", bsky_call)
                    .replace("__OUT__", str(tmp_path))
                    .replace("__SHRED__", SPARSE_SHREDDING)
                )
                sql = "\n".join([
                    "SET datafusion.execution.target_partitions = 1;",
                    "SET datafusion.execution.parquet.compression = 'zstd(3)';",
                    f"SET datafusion.execution.parquet.max_row_group_size = {int(RG_TARGET_ROWS[rg])};",
                    copy_stmt,
                ])
                with tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False, encoding="utf-8") as tf:
                    tf.write(sql)
                    sql_file = tf.name
                try:
                    rc, out, err, wall_s, _ = _run_with_rusage([dfv_bin, "-f", sql_file], env=env)
                finally:
                    os.unlink(sql_file)
                if rc != 0 or DFV_ERROR_RE.search(out + "\n" + err) or not tmp_path.exists():
                    raise RuntimeError(f"Write failed for {out_path.name}:\n{(err or out)[-800:]}")
                tmp_path.rename(out_path)
                print(f"  Built {out_path.name} in {wall_s:.1f}s")

            layout = inspect_parquet_layout(out_path)
            layout.update({"scale": sc, "row_group": rg, "target_rg_rows": RG_TARGET_ROWS[rg]})
            audits.append(layout)

    subprocess.run(["aws", "s3", "mb", f"s3://{bucket}", "--region", region], check=False)
    for rec in audits:
        local = data_dir / rec["filename"]
        subprocess.run(
            ["aws", "s3", "cp", str(local), f"s3://{bucket}/study_a/{rec['filename']}", "--region", region, "--only-show-errors"],
            check=True,
        )
    return audits


def _seal_directory(root: pathlib.Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.name.startswith("integrity.seal"):
            continue
        try:
            payload = p.read_bytes()
        except (IsADirectoryError, FileNotFoundError, PermissionError):
            continue
        rel = p.relative_to(root).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        h.update(payload)
        h.update(b"\x00")
    digest = h.hexdigest()
    (root / "integrity.seal").write_text(digest + "\n", encoding="utf-8")
    return digest[:8]


def main() -> None:
    parser = argparse.ArgumentParser(description="Reproduce Study A (Bluesky 1M-16M Variant) on EC2 NVMe & S3")
    parser.add_argument("--mode", choices=["pilot", "full"], default="pilot")
    parser.add_argument("--study-dir", default=os.environ.get("STUDY_A_DIR", "/mnt/nvme/sbd_cloud/study_a"))
    parser.add_argument("--dfv-bin", default=os.environ.get("DFV_BIN", "dfv"))
    parser.add_argument("--duckdb-py", default=os.environ.get("DUCKDB2_PY", sys.executable))
    parser.add_argument("--bucket", default=os.environ.get("SBD_STUDY_BUCKET", ""))
    parser.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"))
    parser.add_argument("--scales", nargs="+", default=["1m", "4m", "8m", "16m"])
    parser.add_argument("--rgs", nargs="+", default=["rg64k", "rg256k", "rg1m"])
    parser.add_argument("--queries", nargs="+", default=["q1", "q3", "q4"])
    parser.add_argument("--reps", type=int, default=4)
    args = parser.parse_args()

    if not args.bucket:
        raise SystemExit("ERROR: --bucket or SBD_STUDY_BUCKET is required (source /mnt/nvme/sbd_cloud/env.sh)")

    study_dir = pathlib.Path(args.study_dir)
    data_dir = study_dir / "data"
    explain_dir = study_dir / "explain"
    explain_dir.mkdir(parents=True, exist_ok=True)

    aws_env = _export_aws_env(args.region)
    audits = _build_and_upload(study_dir, args.dfv_bin, args.bucket, args.region, args.scales, args.rgs, aws_env)
    rtt = probe_s3_head_rtt_ms(args.bucket, f"study_a/{audits[0]['filename']}", args.region)
    print(f"Physical audit complete ({len(audits)} files). S3 warm HEAD RTT: {rtt['median_ms']} ms")

    dfv_queries = _load_queries("dfv", args.queries)
    ddb_queries = _load_queries("duckdb", args.queries)

    # Always capture key EXPLAIN ANALYZE snapshots
    for sc, rg, qid in [("1m", "rg1m", "q1"), ("8m", "rg1m", "q1"), ("16m", "rg64k", "q1"), ("16m", "rg1m", "q1")]:
        if sc in args.scales and rg in args.rgs and qid in dfv_queries:
            loc = str(data_dir / f"bluesky_{sc}_{rg}_zstd3_sparse.parquet")
            res = _run_dfv_one(args.dfv_bin, loc, dfv_queries[qid], env=aws_env, explain=True)
            out_txt = explain_dir / f"explain_{sc}_{rg}_{qid}.txt"
            out_txt.write_text(res["stdout"], encoding="utf-8")
            parsed = parse_dfv_explain_metrics(res["stdout"])
            print(f"  EXPLAIN {sc} {rg} {qid}: {json.dumps(parsed)}")

    if args.mode == "pilot":
        for sc in [args.scales[0], args.scales[-1]]:
            for rg in [args.rgs[0], args.rgs[-1]]:
                qid = args.queries[0]
                for arm, is_s3 in [("nvme_cold", False), ("s3_same_region", True)]:
                    fname = f"bluesky_{sc}_{rg}_zstd3_sparse.parquet"
                    loc = f"s3://{args.bucket}/study_a/{fname}" if is_s3 else str(data_dir / fname)
                    if not is_s3:
                        drop_linux_page_caches()
                    r_dfv = _run_dfv_one(args.dfv_bin, loc, dfv_queries[qid], env=aws_env)
                    if not is_s3:
                        drop_linux_page_caches()
                    r_ddb = _run_duckdb_one(args.duckdb_py, loc, ddb_queries[qid], is_s3=is_s3, env=aws_env)
                    if r_dfv["rows"] != r_ddb["rows"]:
                        raise RuntimeError(f"Row parity mismatch on {arm} {sc} {rg} {qid}: {r_dfv['rows']} vs {r_ddb['rows']}")
                    print(f"  PILOT [{arm:14s}] {sc:3s} {rg:6s} {qid}: dfv={r_dfv['duration_s']}s | ddb={r_ddb['duration_s']}s | parity=OK")
        print("Pilot Gate PASSED. Re-run with --mode full to execute the full symmetric ABBA matrix.")
        return

    # Full symmetric ABBA execution
    q_before = measure_host_quietness(sample_seconds=1.0).model_dump()
    raw_rows: list[dict[str, Any]] = []
    schedule = build_mirrored_abba_schedule(["dfv", "duckdb_2_0"], args.reps)
    t_start = time.perf_counter()

    for arm, is_s3 in [("nvme_cold", False), ("s3_same_region", True)]:
        for sc in args.scales:
            for rg in args.rgs:
                fname = f"bluesky_{sc}_{rg}_zstd3_sparse.parquet"
                loc = f"s3://{args.bucket}/study_a/{fname}" if is_s3 else str(data_dir / fname)
                for qid in args.queries:
                    for rep_idx, order in enumerate(schedule, start=1):
                        aws_env = _export_aws_env(args.region) if is_s3 else aws_env
                        rep_results: dict[str, dict[str, Any]] = {}
                        for eng in order:
                            if not is_s3:
                                drop_linux_page_caches()
                            if eng == "dfv":
                                r = _run_dfv_one(args.dfv_bin, loc, dfv_queries[qid], env=aws_env)
                            else:
                                r = _run_duckdb_one(args.duckdb_py, loc, ddb_queries[qid], is_s3=is_s3, env=aws_env)
                            rep_results[eng] = r
                            raw_rows.append({
                                "arm": arm,
                                "scale": sc,
                                "row_group": rg,
                                "query": qid,
                                "engine": eng,
                                "rep": rep_idx,
                                "duration_s": r["duration_s"],
                                "init_s": r["init_s"],
                                "total_s": r["total_s"],
                                "peak_rss_mb": r["peak_rss_mb"],
                                "rows": r["rows"],
                            })
                        if rep_results["dfv"]["rows"] != rep_results["duckdb_2_0"]["rows"]:
                            raise RuntimeError(f"Parity mismatch at {arm} {sc} {rg} {qid} rep={rep_idx}")

    q_after = measure_host_quietness(sample_seconds=1.0).model_dump()
    cap_dir = study_dir / "capsules" / "study_a_ec2_capsule"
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
                "dfv_commit": os.environ.get("DFV_COMMIT", "unknown"),
                "s3_rtt": rtt,
                "host_quietness_before": q_before,
                "host_quietness_after": q_after,
                "physical_audit": audits,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    seal_prefix = _seal_directory(cap_dir)
    tar_path = study_dir / "study_a_capsules.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tf:
        tf.add(cap_dir, arcname=cap_dir.name)
    print(f"Sealed Study A capsule ({seal_prefix}, {len(raw_rows)} runs) -> {tar_path}")


if __name__ == "__main__":
    main()
