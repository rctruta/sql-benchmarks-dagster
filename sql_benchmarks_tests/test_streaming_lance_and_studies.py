"""Tests for PR 5: streaming Lance bulk_load, shared per-scale Lance datasets,
expanded Study A (7q) & Study B (8q) contracts, and prepare_datasets.py helpers."""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import subprocess
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

from sql_benchmarks.config_loader import ConfigLoader
from sql_benchmarks.resources.datafusion_client import DataFusionClient
from sql_benchmarks.resources.duckdb_version_client import DuckDBVersionClient
from sql_benchmarks.resources.lance_client import LanceClient
from sql_benchmarks.utils.cloud_s3 import CloudS3Config, RealS3ObjectStoreContext
from sql_benchmarks.utils.parity import check_cross_engine_parity
from sql_benchmarks.validation import validate_experiment_config

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load_prepare_datasets_module():
    path = REPO_ROOT / "cloud" / "ec2" / "prepare_datasets.py"
    spec = importlib.util.spec_from_file_location("prepare_datasets", str(path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_expanded_study_a_and_study_b_contracts_validate() -> None:
    study_a = REPO_ROOT / "sql_benchmarks" / "experiments" / "queue" / "study_a_ec2.yaml"
    cfg_a = yaml.safe_load(study_a.read_text(encoding="utf-8"))
    validate_experiment_config(cfg_a, "study_a_ec2.yaml")
    assert cfg_a["execution"]["replication"] == 3
    assert cfg_a["execution"]["test_suite"] == "variant_read"
    assert cfg_a["execution"]["engines"] == ["dfv", "duckdb_2_0"]
    assert cfg_a["execution"]["cache_mode"] == "cold_os"
    assert cfg_a["execution"]["capture_explain"] is True
    assert len(ConfigLoader(str(study_a)).scenario_config) == 24

    study_b = REPO_ROOT / "sql_benchmarks" / "experiments" / "queue" / "study_b_ec2.yaml"
    cfg_b = yaml.safe_load(study_b.read_text(encoding="utf-8"))
    validate_experiment_config(cfg_b, "study_b_ec2.yaml")
    assert cfg_b["execution"]["replication"] == 3
    assert cfg_b["execution"]["test_suite"] == "clickbench_hits"
    assert cfg_b["execution"]["engines"] == ["datafusion", "duckdb_2_0", "lance"]
    assert cfg_b["execution"]["parity"] == "row_and_value"
    assert cfg_b["dataset"]["tables"]["hits"]["lance_shared_dims"] == ["scale"]
    assert len(ConfigLoader(str(study_b)).scenario_config) == 24


def test_prepare_datasets_normalizes_binary_utf8_and_has_sparse_created_at() -> None:
    mod = _load_prepare_datasets_module()
    parsed = json.loads(mod.SPARSE_SHREDDING)
    assert '"createdAt" VARCHAR' in parsed["data"]

    raw_batch = pa.RecordBatch.from_arrays(
        [
            pa.array([1, 2, 3], type=pa.int64()),
            pa.array([b"hello", b"bad\xffbytes", None], type=pa.binary()),
            pa.array([b"wide", b"ok", None], type=pa.large_binary()),
        ],
        names=["UserID", "URL", "SearchPhrase"],
    )
    target_schema = mod._normalized_schema(raw_batch.schema)
    assert target_schema.field("UserID").type == pa.int64()
    assert target_schema.field("URL").type == pa.string()
    assert target_schema.field("SearchPhrase").type == pa.string()

    norm = mod._normalize_batch(raw_batch, target_schema)
    assert norm.schema == target_schema
    assert norm.column("URL").to_pylist() == ["hello", "bad\ufffdbytes", None]
    assert norm.column("SearchPhrase").to_pylist() == ["wide", "ok", None]


def test_cloud_s3_sync_honors_shared_lance_manifest_and_skips_uploaded_versions(
    tmp_path: pathlib.Path,
) -> None:
    lance_dir = tmp_path / "lance"
    shared_ds = lance_dir / "hits_1m.lance"
    (shared_ds / "_versions").mkdir(parents=True)
    (shared_ds / "_versions" / "1.manifest").write_bytes(b"v1")
    manifest = {"hits_s3_1m_rg64k": str(shared_ds)}
    (lance_dir / "tables_s3_1m_rg64k.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )

    cfg = CloudS3Config(bucket="sbd-study-a-test", prefix="study_b", region="us-east-1")
    ctx = RealS3ObjectStoreContext(str(tmp_path), cfg)

    calls: list[list[str]] = []

    def _fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[:3] == ["aws", "s3", "ls"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="2026-12-30 12:00:00 2 1.manifest\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    with patch("sql_benchmarks.utils.cloud_s3.subprocess.run", side_effect=_fake_run):
        uploaded = ctx.sync_partition_files("s3_1m_rg64k")

    assert uploaded == ["s3://sbd-study-a-test/study_b/lance/hits_1m.lance"]
    assert len(calls) == 1
    assert calls[0][:3] == ["aws", "s3", "ls"]
    assert not any(c[:3] == ["aws", "s3", "sync"] for c in calls)


def _write_mock_clickbench_parquet(path: pathlib.Path) -> None:
    tbl = pa.table(
        {
            "AdvEngineID": pa.array([0, 1, 2, 0, 5, 0, 3, 1, 0, 2], type=pa.int16()),
            "RegionID": pa.array([10, 20, 10, 30, 20, 10, 40, 20, 10, 30], type=pa.int32()),
            "UserID": pa.array([101, 102, 101, 103, 104, 105, 102, 106, 107, 103], type=pa.int64()),
            "URL": pa.array(
                [
                    "https://example.com/a",
                    "https://example.com/b",
                    "https://example.com/a",
                    "https://example.com/c",
                    "https://example.com/google/search",
                    "https://example.com/d",
                    "https://example.com/google/news",
                    "https://example.com/e",
                    "https://example.com/f",
                    "https://example.com/google/maps",
                ],
                type=pa.string(),
            ),
            "ResolutionWidth": pa.array(
                [1920, 1280, 1920, 1440, 1920, 1366, 2560, 1920, 1280, 1440],
                type=pa.int16(),
            ),
            "EventTime": pa.array(
                [1373846400 + i * 60 for i in range(10)],
                type=pa.int64(),
            ),
            "SearchPhrase": pa.array(
                ["", "cats", "", "dogs", "google", "", "cats", "birds", "", "google"],
                type=pa.string(),
            ),
        }
    )
    pq.write_table(tbl, path, row_group_size=4)


@pytest.mark.integration
def test_streaming_lance_shared_dataset_and_8_query_clickbench_parity(
    tmp_path: pathlib.Path,
) -> None:
    parquet_path = tmp_path / "hits_mock.parquet"
    _write_mock_clickbench_parquet(parquet_path)

    df_client = DataFusionClient(data_folder=str(tmp_path / "df"))
    ddb_client = DuckDBVersionClient(version="2.0.0", data_folder=str(tmp_path / "ddb"))
    lance_client = LanceClient(data_folder=str(tmp_path / "lance"))

    pk1 = "nvme_1m_rg64k"
    pk2 = "nvme_1m_rg1m"
    tbl1 = f"hits_{pk1}"
    tbl2 = f"hits_{pk2}"

    df_client.bulk_load(str(parquet_path), tbl1, pk1)
    ddb_client.bulk_load(str(parquet_path), tbl1, pk1, table_def={"external_parquet": True})

    shared_tdef = {
        "lance_storage_version": "2.2",
        "lance_compression": "zstd",
        "_resolved_lance_dataset_name": "hits_1m",
    }
    lance_client.bulk_load(str(parquet_path), tbl1, pk1, table_def=shared_tdef)
    shared_ds = tmp_path / "lance" / "hits_1m.lance"
    assert (shared_ds / "_versions").is_dir()

    # Second partition with the same shared dataset name must reuse without invoking lance_worker
    with patch(
        "sql_benchmarks.resources.lance_client.subprocess.run",
        side_effect=AssertionError("Should reuse shared dataset!"),
    ):
        lance_client.bulk_load(str(parquet_path), tbl2, pk2, table_def=shared_tdef)
    manifest2 = json.loads((tmp_path / "lance" / f"tables_{pk2}.json").read_text(encoding="utf-8"))
    assert os.path.realpath(manifest2[tbl2]) == os.path.realpath(str(shared_ds))

    cb_root = REPO_ROOT / "sql_benchmarks" / "scripts" / "sql" / "clickbench_hits"
    expected_queries = ("q0", "q1", "q2", "q6", "q9", "q19", "q20", "q23")
    for qname in expected_queries:
        sql_df = (cb_root / "datafusion" / f"{qname}.sql").read_text(encoding="utf-8").replace("{{ hits_table }}", tbl1)
        sql_ddb = (cb_root / "duckdb" / f"{qname}.sql").read_text(encoding="utf-8").replace("{{ hits_table }}", tbl1)
        sql_l = (cb_root / "lance" / f"{qname}.sql").read_text(encoding="utf-8").replace("{{ hits_table }}", tbl1)

        dur_df = df_client.run_query(sql_df, pk1, cold=False)
        dur_ddb = ddb_client.run_query(sql_ddb, pk1, cold=False)
        dur_l = lance_client.run_query(sql_l, pk1, cold=False)
        assert dur_df is not None and dur_df >= 0
        assert dur_ddb is not None and dur_ddb >= 0
        assert dur_l is not None and dur_l >= 0

        m_df = df_client.get_last_run_metrics(pk1)
        m_ddb = ddb_client.get_last_run_metrics(pk1)
        m_l = lance_client.get_last_run_metrics(pk1)
        res = check_cross_engine_parity(
            {"datafusion": m_df, "duckdb_2_0": m_ddb, "lance": m_l},
            mode="row_and_value",
            query_name=qname,
            partition_key=pk1,
        )
        assert res["status"] == "PASSED", f"Parity failed on {qname}: {m_df} vs {m_ddb} vs {m_l}"
        assert res["result_hash"] is not None
