"""Tests for cold timing hygiene, symmetric local/S3 DuckDB init_seconds,
natural query sorting, capsule README worker versions, and mechanical pilot anomaly checks."""
from __future__ import annotations

import json
import pathlib

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from sql_benchmarks.coordinator import detect_pilot_anomalies
from sql_benchmarks.resources.datafusion_client import DataFusionClient
from sql_benchmarks.resources.duckdb_version_client import DuckDBVersionClient
from sql_benchmarks.resources.lance_client import LanceClient
from sql_benchmarks.utils.capsule_readme import build_capsule_card, render_capsule_readme
from sql_benchmarks.utils.cube_export import _sort_dim_values

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_sort_dim_values_orders_queries_and_scales_numerically() -> None:
    assert _sort_dim_values(["q0", "q1", "q19", "q2", "q20", "q23", "q6", "q9"]) == [
        "q0",
        "q1",
        "q2",
        "q6",
        "q9",
        "q19",
        "q20",
        "q23",
    ]
    assert _sort_dim_values(["rg1m", "rg64k", "rg256k"]) == ["rg64k", "rg256k", "rg1m"]
    assert _sort_dim_values(["16m", "1m", "8m", "4m"]) == ["1m", "4m", "8m", "16m"]


def test_detect_pilot_anomalies_catches_all_four_confounders(tmp_path: pathlib.Path) -> None:
    pilot_dir = tmp_path / "deadbeef_pilot"
    frag_dir = pilot_dir / "fragments"
    frag_dir.mkdir(parents=True)

    # Fragment 1: local q0 with 0.228s floor + missing init_seconds for duckdb_2_0
    (frag_dir / "df_local_q0.json").write_text(
        json.dumps(
            {
                "meta": {"engine": "datafusion", "asset": "e_deadbeef__datafusion_benchmark_q0"},
                "parameters": {"object_store.mode": "local"},
                "metrics": {"duration_seconds": 0.228, "init_seconds": 0.067},
            }
        ),
        encoding="utf-8",
    )
    (frag_dir / "ddb_local_q0.json").write_text(
        json.dumps(
            {
                "meta": {"engine": "duckdb_2_0", "asset": "e_deadbeef__duckdb_2_0_benchmark_q0"},
                "parameters": {"object_store.mode": "local"},
                "metrics": {"duration_seconds": 0.074},
            }
        ),
        encoding="utf-8",
    )
    (frag_dir / "ddb_s3_q0.json").write_text(
        json.dumps(
            {
                "meta": {"engine": "duckdb_2_0", "asset": "e_deadbeef__duckdb_2_0_benchmark_q0"},
                "parameters": {"object_store.mode": "s3"},
                "metrics": {"duration_seconds": 0.036, "init_seconds": 0.104},
            }
        ),
        encoding="utf-8",
    )

    telemetry = {
        "physical_layout": [
            {
                "filename": "hits_16m_rg1m.parquet",
                "num_rows": 16_000_000,
                "num_row_groups": 31,
                "min_rows_per_rg": 16_960,
                "max_rows_per_rg": 1_048_576,
            }
        ]
    }
    anomalies = detect_pilot_anomalies(
        str(pilot_dir),
        telemetry,
        env={"SBD_WORK_ROOT": "/mnt/nvme"},
    )
    joined = "\n".join(anomalies)
    assert "UV_CACHE_DIR is unset" in joined
    assert "stub row-group fragmentation" in joined
    assert "High local metadata-query floor" in joined
    assert "Asymmetric init_seconds for engine='duckdb_2_0'" in joined

    # Clean pilot produces zero anomalies
    clean_dir = tmp_path / "clean_pilot"
    (clean_dir / "fragments").mkdir(parents=True)
    (clean_dir / "fragments" / "ddb_local.json").write_text(
        json.dumps(
            {
                "meta": {"engine": "duckdb_2_0", "asset": "e_clean__duckdb_2_0_benchmark_q0"},
                "parameters": {"object_store.mode": "local"},
                "metrics": {"duration_seconds": 0.005, "init_seconds": 0.012},
            }
        ),
        encoding="utf-8",
    )
    (clean_dir / "fragments" / "ddb_s3.json").write_text(
        json.dumps(
            {
                "meta": {"engine": "duckdb_2_0", "asset": "e_clean__duckdb_2_0_benchmark_q0"},
                "parameters": {"object_store.mode": "s3"},
                "metrics": {"duration_seconds": 0.030, "init_seconds": 0.095},
            }
        ),
        encoding="utf-8",
    )
    clean_telemetry = {
        "physical_layout": [
            {
                "filename": "hits_16m_rg1m.parquet",
                "num_rows": 16_000_000,
                "num_row_groups": 16,
                "min_rows_per_rg": 271_360,
                "max_rows_per_rg": 1_048_576,
            }
        ]
    }
    assert (
        detect_pilot_anomalies(
            str(clean_dir),
            clean_telemetry,
            env={"SBD_WORK_ROOT": "/mnt/nvme", "UV_CACHE_DIR": "/mnt/nvme/uv-cache"},
        )
        == []
    )


def test_capsule_readme_renders_native_worker_versions_and_s3_rtt(tmp_path: pathlib.Path) -> None:
    cdir = tmp_path / "a1b2c3d4"
    (cdir / "fragments").mkdir(parents=True)
    (cdir / "experiment_config.yaml").write_text(
        "meta:\n  name: Native Cloud Test\n  tier: verified\n"
        "dataset:\n  source: passthrough\n"
        "execution:\n  test_suite: clickbench_hits\n  engines: [datafusion, duckdb_2_0, lance]\n  replication: 3\n",
        encoding="utf-8",
    )
    (cdir / "metadata_a1b2c3d4.json").write_text(
        json.dumps(
            {
                "experiment_id": "a1b2c3d4",
                "timestamp": 1798670000.0,
                "environment": {"os": "Linux 7.0", "machine": "aarch64", "cpu_count_logical": 8, "ram_total_gb": 15.3},
                "worker_versions": {"datafusion": "56.0.0", "duckdb_2_0": "2.0.0", "lance": "15.0.0"},
                "s3_head_rtt_ms": {"median_ms": 8.71, "region": "us-east-1"},
            }
        ),
        encoding="utf-8",
    )
    card = build_capsule_card(cdir)
    md = render_capsule_readme(card)
    assert "Engine workers:" in md
    assert "`datafusion 56.0.0`" in md
    assert "`duckdb_2_0 2.0.0`" in md
    assert "`lance 15.0.0`" in md
    assert "warm HEAD RTT median `8.71 ms`" in md


def test_ec2_scripts_export_uv_cache_dir_on_nvme() -> None:
    boot = (REPO_ROOT / "cloud" / "ec2" / "01_bootstrap.sh").read_text(encoding="utf-8")
    remote = (REPO_ROOT / "cloud" / "ec2" / "run_remote.sh").read_text(encoding="utf-8")
    assert 'UV_CACHE_DIR="${NVME_MOUNT}/uv-cache"' in boot
    assert "UV_CACHE_DIR=" in remote


@pytest.mark.integration
def test_live_workers_warm_touch_and_local_duckdb_init_seconds(tmp_path: pathlib.Path) -> None:
    pq_path = tmp_path / "mini.parquet"
    pq.write_table(pa.table({"x": [1, 2, 3, 4], "y": ["a", "b", "c", "d"]}), pq_path)

    pk = "local_1m"
    tbl = "mini_local_1m"

    df = DataFusionClient(data_folder=str(tmp_path / "df"))
    ddb = DuckDBVersionClient(version="2.0.0", data_folder=str(tmp_path / "ddb"))
    lance = LanceClient(data_folder=str(tmp_path / "lance"))

    df.bulk_load(str(pq_path), tbl, pk)
    ddb.bulk_load(str(pq_path), tbl, pk, table_def={"external_parquet": True})
    lance.bulk_load(str(pq_path), tbl, pk, table_def={"lance_storage_version": "2.2"})

    for client, name in ((df, "datafusion"), (ddb, "duckdb_2_0"), (lance, "lance")):
        dur = client.run_query("SELECT COUNT(*) FROM mini_local_1m", pk, cold=False)
        assert dur is not None and dur >= 0
        m = client.get_last_run_metrics(pk)
        assert m.get("row_count") == 1, f"{name} bad row_count: {m}"
        assert m.get("init_seconds") is not None and m["init_seconds"] >= 0, f"{name} missing init_seconds: {m}"
