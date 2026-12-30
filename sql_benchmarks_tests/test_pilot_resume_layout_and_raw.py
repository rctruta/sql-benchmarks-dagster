"""Tests for PR 4: physical layout audit & assertions, raw_runs.csv, --pilot/--resume, native study YAMLs, and Lance EXPLAIN."""
from __future__ import annotations

import csv
import json
import pathlib

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

from sql_benchmarks.assets import data_factory
from sql_benchmarks.config_loader import ConfigLoader
from sql_benchmarks.coordinator import select_pilot_partitions
from sql_benchmarks.harness import IsolationHarness
from sql_benchmarks.utils.cube_export import collect_capsule_telemetry, write_raw_runs_csv
from sql_benchmarks.utils.hasher import generate_experiment_hash
from sql_benchmarks.validation import validate_experiment_config

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_parquet_layout_audit_records_json_and_enforces_fail_closed_assertions(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pq_path = tmp_path / "sample.parquet"
    tbl = pa.table({"id": list(range(1000)), "val": [i * 2 for i in range(1000)]})
    pq.write_table(tbl, pq_path, row_group_size=500, compression="zstd")

    monkeypatch.setattr(data_factory, "RESULTS_DIR", str(tmp_path / "results"))
    monkeypatch.setattr(data_factory, "EXP_ID", "lay00001")

    # Passes when assertions match physical file (1000 rows, 2 row groups)
    data_factory._record_parquet_layout_audit(
        str(pq_path),
        "sample",
        "p1",
        {"layout_assertions": {"min_rows": 1000, "min_row_groups": 2, "max_row_groups": 2}},
    )
    layout_file = tmp_path / "results" / "lay00001" / "data_stats" / "sample_p1.layout.json"
    assert layout_file.is_file()
    saved = json.loads(layout_file.read_text(encoding="utf-8"))
    assert saved["num_rows"] == 1000
    assert saved["num_row_groups"] == 2
    assert saved["footer_bytes"] > 0

    # Negative tests: violated physical layout constraints MUST raise ValueError
    with pytest.raises(ValueError, match="PHYSICAL LAYOUT ASSERTION FAILED"):
        data_factory._record_parquet_layout_audit(
            str(pq_path), "sample", "p1", {"layout_assertions": {"min_row_groups": 5}}
        )
    with pytest.raises(ValueError, match="PHYSICAL LAYOUT ASSERTION FAILED"):
        data_factory._record_parquet_layout_audit(
            str(pq_path), "sample", "p1", {"layout_assertions": {"min_rows": 5000}}
        )


def test_write_raw_runs_csv_and_collect_capsule_telemetry(tmp_path: pathlib.Path) -> None:
    cdir = tmp_path / "abcd1234"
    (cdir / "fragments").mkdir(parents=True)
    (cdir / "data_stats").mkdir(parents=True)

    frag = {
        "meta": {
            "experiment_id": "abcd1234",
            "engine": "datafusion",
            "asset": "e_abcd1234__datafusion_benchmark_q1",
            "partition": "s3_1m",
        },
        "metrics": {
            "duration_seconds": 0.25,
            "durations_raw": [0.20, 0.30],
            "init_seconds": 0.05,
            "init_seconds_raw": [0.04, 0.06],
            "peak_rss_bytes": 128 * 1024 * 1024,
            "peak_rss_raw": [120 * 1024 * 1024, 136 * 1024 * 1024],
            "round_positions": [0, 1],
            "row_count": 4,
            "result_hash": "8ff246ff909793e3",
            "datafusion_version": "56.0.0",
            "cache_mode": "cold_os",
            "storage_mode": "s3",
            "s3_bucket": "sbd-study-a-test",
            "s3_region": "us-east-1",
            "s3_head_rtt_ms": 9.15,
        },
        "parameters": {"scale": "1m", "object_store.mode": "s3"},
    }
    (cdir / "fragments" / "e_abcd1234__datafusion_benchmark_q1__s3_1m.json").write_text(
        json.dumps(frag), encoding="utf-8"
    )
    (cdir / "data_stats" / "hits_s3_1m.layout.json").write_text(
        json.dumps({"table": "hits", "partition": "s3_1m", "num_rows": 1000000, "num_row_groups": 16}),
        encoding="utf-8",
    )

    csv_path = write_raw_runs_csv(cdir)
    assert csv_path is not None and csv_path.is_file()
    with csv_path.open("r", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 2
    assert rows[0]["Replication"] == "1" and rows[0]["Duration_Seconds"] == "0.2"
    assert rows[1]["Replication"] == "2" and rows[1]["Duration_Seconds"] == "0.3"
    assert rows[0]["Result_Hash"] == "8ff246ff909793e3"
    assert rows[0]["Cache_Mode"] == "cold_os"

    telemetry = collect_capsule_telemetry(cdir)
    assert telemetry["worker_versions"] == {"datafusion": "56.0.0"}
    assert telemetry["s3_head_rtt_ms"]["median_ms"] == pytest.approx(9.15)
    assert len(telemetry["physical_layout"]) == 1
    assert telemetry["physical_layout"][0]["num_row_groups"] == 16


def test_pilot_partition_selection_and_persistent_resume_harness() -> None:
    keys = [f"p{i}" for i in range(1, 33)]
    assert select_pilot_partitions(keys) == ["p1", "p32"]
    assert select_pilot_partitions(["only_one"]) == ["only_one"]
    assert select_pilot_partitions([]) == [None]

    h1 = IsolationHarness("res12345", persistent_resume=True)
    p1 = h1.provision()
    h2 = IsolationHarness("res12345", persistent_resume=True)
    p2 = h2.provision()
    try:
        assert p1["SCRATCHPAD_ROOT"] == p2["SCRATCHPAD_ROOT"]
        assert pathlib.Path(p1["SCRATCHPAD_ROOT"]).name == "sb_resume_res12345"
    finally:
        h1.cleanup()
        assert not pathlib.Path(p1["SCRATCHPAD_ROOT"]).exists()


@pytest.mark.parametrize("yaml_name", ["study_a_ec2.yaml", "study_b_ec2.yaml"])
def test_native_study_ec2_yamls_validate_compile_and_hash(yaml_name: str) -> None:
    path = REPO_ROOT / "sql_benchmarks" / "experiments" / "queue" / yaml_name
    assert path.is_file()
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    validate_experiment_config(cfg, yaml_name)

    loader = ConfigLoader(str(path))
    # 2 arms x 4 scales x 3 row groups = 24 partitions
    assert len(loader.scenario_config) == 24
    exp_id = generate_experiment_hash(cfg, str(REPO_ROOT))
    assert len(exp_id) == 8


def test_premature_contribeross_workflows_removed() -> None:
    wf_dir = REPO_ROOT / ".github" / "workflows"
    assert not (wf_dir / "contribeross-pr-check.yml").exists()
    assert not (wf_dir / "contribeross-morning-digest.yml").exists()
