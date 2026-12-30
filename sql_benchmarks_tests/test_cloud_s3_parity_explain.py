"""Adversarial & unit tests for PR 2: real cloud S3, fail-closed cold_os, parity oracle, and EXPLAIN capture."""
from __future__ import annotations

from decimal import Decimal
import json
import os
import pathlib
import subprocess
import sys
from typing import Any, Dict, List, Optional

import pyarrow as pa
import pytest
from dagster import StaticPartitionsDefinition, materialize

from sql_benchmarks.assets import benchmark_factory
from sql_benchmarks.resources import (
    datafusion_client,
    datafusion_worker,
    dfv_client,
    duckdb_worker,
    lance_worker,
)
from sql_benchmarks.utils.cloud_s3 import (
    CloudS3Config,
    RealS3ObjectStoreContext,
    resolve_local_path_to_s3_uri,
    resolve_storage_mode,
)
from sql_benchmarks.utils.parity import check_cross_engine_parity, compute_result_digest
from sql_benchmarks.validation import validate_experiment_config


class _ParityStubEngine:
    def __init__(
        self,
        name: str,
        durations: List[float],
        call_log: List[str],
        row_count: int,
        result_hash: str,
        explain_text: str = "PHYSICAL_PLAN_STUB",
    ) -> None:
        self.name = name
        self._durations = list(durations)
        self._call_log = call_log
        self._row_count = row_count
        self._result_hash = result_hash
        self._explain_text = explain_text
        self.explain_calls = 0

    def run_query(
        self,
        sql: str,
        partition_key: str,
        engine_params: Optional[Dict[str, Any]] = None,
    ) -> Optional[float]:
        self._call_log.append(self.name)
        return self._durations.pop(0) if self._durations else 0.05

    def get_last_run_metrics(self, partition_key: str) -> Dict[str, Any]:
        return {
            "peak_rss_bytes": 64 * 1024 * 1024,
            "init_seconds": 0.01,
            "row_count": self._row_count,
            "result_hash": self._result_hash,
        }

    def capture_explain(
        self,
        sql: str,
        partition_key: str,
        engine_params: Optional[Dict[str, Any]] = None,
    ) -> str:
        self.explain_calls += 1
        return f"{self.name}: {self._explain_text} ({partition_key})"


def test_cloud_s3_config_validation_and_credential_rejection() -> None:
    cfg = CloudS3Config.from_dict(
        {"mode": "s3", "bucket": "${SBD_S3_BUCKET}", "prefix": "smoke/run1", "region": "us-east-1"},
        allow_env_placeholder=True,
    )
    assert cfg.bucket == "${SBD_S3_BUCKET}"
    assert cfg.prefix == "smoke/run1"
    assert cfg.region == "us-east-1"

    # Reject any hardcoded credentials in YAML
    for bad_key in ("access_key", "secret_key", "aws_secret_access_key", "session_token"):
        with pytest.raises(ValueError, match="Refusing credential key"):
            CloudS3Config.from_dict(
                {"bucket": "valid-bucket-123", bad_key: "secret-value"}
            )

    # Reject invalid bucket, region, and prefix traversal
    with pytest.raises(ValueError, match="Invalid S3 bucket"):
        CloudS3Config.from_dict({"bucket": "INVALID_UPPERCASE"})
    with pytest.raises(ValueError, match="Invalid AWS region"):
        CloudS3Config.from_dict({"bucket": "valid-bucket-123", "region": "mars-west-99"})
    with pytest.raises(ValueError, match="Unsafe S3 prefix"):
        CloudS3Config.from_dict({"bucket": "valid-bucket-123", "prefix": "../escape"})


def test_resolve_local_path_to_s3_uri_enforces_root_containment(tmp_path: pathlib.Path) -> None:
    root = tmp_path / "data"
    staged = root / "staging" / "hits_1m.parquet"
    staged.parent.mkdir(parents=True)
    staged.write_bytes(b"PAR1")

    uri = resolve_local_path_to_s3_uri(str(staged), str(root), "my-bench-bucket", "study_b")
    assert uri == "s3://my-bench-bucket/study_b/staging/hits_1m.parquet"

    outside = tmp_path / "outside.parquet"
    outside.write_bytes(b"PAR1")
    with pytest.raises(ValueError, match="lies outside object-store root"):
        resolve_local_path_to_s3_uri(str(outside), str(root), "my-bench-bucket", "study_b")


def test_real_s3_context_activate_env_and_cli_script_rewriting(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "data"
    staged = root / "staging" / "t_p1.parquet"
    staged.parent.mkdir(parents=True)
    staged.write_bytes(b"PAR1")

    monkeypatch.setenv("SBD_TEST_BUCKET", "bench-smoke-bucket")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIATESTDUMMY")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "SECRETDUMMY")
    monkeypatch.setenv("SB_OBJECT_STORE_URL", "http://127.0.0.1:9999")

    cfg = CloudS3Config.from_dict(
        {"mode": "s3", "bucket": "${SBD_TEST_BUCKET}", "prefix": "smoke", "region": "us-east-1"},
        allow_env_placeholder=True,
    )
    ctx = RealS3ObjectStoreContext(str(root), cfg)
    dfv_c = dfv_client.DfvClient(data_folder=str(tmp_path / "dfv"))
    dfv_c.bulk_load(str(staged), "t_p1", "p1")

    df_c = datafusion_client.DataFusionClient(data_folder=str(tmp_path / "df"))
    df_c.bulk_load(str(staged), "t_p1", "p1")

    with ctx.activate_env():
        assert os.environ.get("SB_OBJECT_STORE_URL") is None
        assert os.environ.get("SB_CLOUD_S3_BUCKET") == "bench-smoke-bucket"
        dfv_sql, _ = dfv_c.build_script("SELECT count(*) FROM t_p1;", "p1")
        df_sql = df_c.build_cli_script("SELECT count(*) FROM t_p1;", "p1", {})
        assert "LOCATION 's3://bench-smoke-bucket/smoke/staging/t_p1.parquet'" in dfv_sql
        assert "LOCATION 's3://bench-smoke-bucket/smoke/staging/t_p1.parquet'" in df_sql

    # Env cleanly restored on exit
    assert os.environ.get("SB_CLOUD_S3_BUCKET") is None
    assert os.environ.get("SB_OBJECT_STORE_URL") == "http://127.0.0.1:9999"


def test_validation_accepts_matrix_local_vs_s3_and_rejects_bad_cache_or_parity() -> None:
    base_cfg = {
        "meta": {"name": "Storage Matrix Test"},
        "dataset": {"tables": {"hits": {"rows": "small"}}},
        "definitions": {
            "rows": {"small": 1000},
            "object_store.mode": {"nvme_cold": "local", "s3_same_region": "s3"},
        },
        "execution": {
            "engines": ["datafusion", "duckdb_2_0"],
            "cache_mode": "cold_os",
            "parity": "row_and_value",
            "capture_explain": True,
            "engine_params": {
                "object_store": {
                    "bucket": "${SBD_S3_BUCKET}",
                    "prefix": "smoke",
                    "region": "us-east-1",
                }
            },
            "matrix": {
                "object_store.mode": ["nvme_cold", "s3_same_region"],
            },
        },
    }
    validate_experiment_config(base_cfg, "valid_s3_matrix.yaml")
    assert resolve_storage_mode({"mode": "local"}) == "local"
    assert resolve_storage_mode({"mode": "s3", "bucket": "b-123"}) == "s3"

    bad_cache = json.loads(json.dumps(base_cfg))
    bad_cache["execution"]["cache_mode"] = "ice_cold"
    with pytest.raises(ValueError, match="invalid execution.cache_mode"):
        validate_experiment_config(bad_cache, "bad_cache.yaml")

    bad_parity = json.loads(json.dumps(base_cfg))
    bad_parity["execution"]["parity"] = "fuzzy"
    with pytest.raises(ValueError, match="invalid execution.parity"):
        validate_experiment_config(bad_parity, "bad_parity.yaml")


def test_cross_worker_canonical_result_digest_matches_identically() -> None:
    """parity.py, datafusion_worker, duckdb_worker, and lance_worker must emit identical hashes."""
    # Unsorted rows with NULL, bool, negative zero, Decimal vs float
    duck_rows = [
        ("b", 2, -0.0, None, True),
        ("a", 1, Decimal("3.1415926"), "ok", False),
    ]
    arrow_tbl = pa.table(
        {
            "c0": ["a", "b"],
            "c1": [1, 2],
            "c2": [3.14159265, 0.0],
            "c3": ["ok", None],
            "c4": [False, True],
        }
    )

    n_ref, h_ref = compute_result_digest(duck_rows)
    n_duck, h_duck = duckdb_worker._compute_rows_digest(duck_rows)
    n_df, h_df = datafusion_worker._compute_batches_digest(arrow_tbl.to_batches())
    n_lance, h_lance = lance_worker._compute_table_digest(arrow_tbl)

    assert n_ref == n_duck == n_df == n_lance == 2
    assert h_ref is not None
    assert h_ref == h_duck == h_df == h_lance


def test_parity_oracle_fails_closed_on_row_count_or_hash_mismatch() -> None:
    # Matching engines pass
    ok = check_cross_engine_parity(
        {
            "datafusion": {"row_count": 10, "result_hash": "abcdef0123456789"},
            "duckdb_2_0": {"row_count": 10, "result_hash": "abcdef0123456789"},
        },
        mode="row_and_value",
        query_name="q1",
        partition_key="p1",
    )
    assert ok["status"] == "PASSED"

    # Negative test 1: row_count mismatch fails closed
    with pytest.raises(RuntimeError, match=r"PARITY MISMATCH \(row_count\)"):
        check_cross_engine_parity(
            {
                "datafusion": {"row_count": 10, "result_hash": "aaaa"},
                "duckdb_2_0": {"row_count": 9, "result_hash": "aaaa"},
            },
            mode="row_and_value",
        )

    # Negative test 2: same row_count, different value hash fails closed
    with pytest.raises(RuntimeError, match=r"PARITY MISMATCH \(result_hash\)"):
        check_cross_engine_parity(
            {
                "datafusion": {"row_count": 10, "result_hash": "aaaa"},
                "duckdb_2_0": {"row_count": 10, "result_hash": "bbbb"},
            },
            mode="row_and_value",
        )


def test_cold_os_fails_closed_when_drop_caches_unsupported(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(benchmark_factory, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(benchmark_factory, "EXP_ID", "cold0001")
    monkeypatch.setattr(benchmark_factory, "EXPERIMENT_META", {"experiment_id": "cold0001"})
    monkeypatch.setattr(benchmark_factory, "REPLICATION_FACTOR", 2)
    monkeypatch.setattr(
        benchmark_factory,
        "FULL_CONFIG",
        {"execution": {"cache_mode": "cold_os", "parity": "row_and_value"}},
    )
    monkeypatch.setattr(benchmark_factory, "partitions_def", StaticPartitionsDefinition(["p1"]))
    monkeypatch.setattr(benchmark_factory, "SCENARIO_CONFIG", {"p1": {"rows": 100}})
    monkeypatch.setattr(benchmark_factory, "ALL_COLUMNS", set())
    monkeypatch.setattr(
        benchmark_factory,
        "drop_linux_page_caches",
        lambda: {"supported": False, "dropped": False, "platform": "darwin", "reason": "macOS"},
    )

    asset_def = benchmark_factory.make_benchmark_asset(
        name="q1", engine="datafusion", used_tables=[], raw_template="SELECT 1;", static_meta={}
    )
    stub = _ParityStubEngine("datafusion", [0.1, 0.2], [], 1, "abcd")
    with pytest.raises(RuntimeError, match="cache_mode='cold_os' failed closed"):
        materialize([asset_def], partition_key="p1", resources={"datafusion": stub})


def test_interleaved_cold_os_parity_and_explain_end_to_end(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(benchmark_factory, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(benchmark_factory, "EXP_ID", "full0002")
    monkeypatch.setattr(benchmark_factory, "EXPERIMENT_META", {"experiment_id": "full0002"})
    monkeypatch.setattr(benchmark_factory, "REPLICATION_FACTOR", 2)
    monkeypatch.setattr(
        benchmark_factory,
        "FULL_CONFIG",
        {"execution": {"cache_mode": "cold_os", "parity": "row_and_value", "capture_explain": True}},
    )
    monkeypatch.setattr(benchmark_factory, "partitions_def", StaticPartitionsDefinition(["p1"]))
    monkeypatch.setattr(benchmark_factory, "SCENARIO_CONFIG", {"p1": {"rows": 100}})
    monkeypatch.setattr(benchmark_factory, "ALL_COLUMNS", set())

    drop_calls = 0

    def _fake_drop():
        nonlocal drop_calls
        drop_calls += 1
        return {"supported": True, "dropped": True, "platform": "linux", "reason": "ok"}

    monkeypatch.setattr(benchmark_factory, "drop_linux_page_caches", _fake_drop)

    specs = [
        {"engine": "datafusion", "used_tables": [], "raw_template": "SELECT 1;", "static_meta": {}},
        {"engine": "duckdb_2_0", "used_tables": [], "raw_template": "SELECT 1;", "static_meta": {}},
    ]
    multi_def = benchmark_factory.make_interleaved_benchmark_asset("q1", specs, strategy="abba")

    call_log: List[str] = []
    res_df = _ParityStubEngine("datafusion", [0.10, 0.12], call_log, 1, "hash_ok_1234")
    res_duck = _ParityStubEngine("duckdb_2_0", [0.20, 0.22], call_log, 1, "hash_ok_1234")

    result = materialize(
        [multi_def],
        partition_key="p1",
        resources={"datafusion": res_df, "duckdb_2_0": res_duck},
    )
    assert result.success
    # 2 engines x 2 reps = 4 drops strictly before each timed rep
    assert drop_calls == 4
    # EXPLAIN captured exactly once per engine AFTER timed reps
    assert res_df.explain_calls == 1
    assert res_duck.explain_calls == 1

    explain_df = tmp_path / "full0002" / "explain" / "datafusion__q1__p1.txt"
    explain_duck = tmp_path / "full0002" / "explain" / "duckdb_2_0__q1__p1.txt"
    assert explain_df.is_file()
    assert explain_duck.is_file()
    assert "datafusion: PHYSICAL_PLAN_STUB" in explain_df.read_text(encoding="utf-8")

    frag = json.loads(
        (tmp_path / "full0002" / "fragments" / "e_full0002__datafusion_benchmark_q1__p1.json").read_text(
            encoding="utf-8"
        )
    )
    assert frag["metrics"]["cache_mode"] == "cold_os"
    assert frag["metrics"]["parity"]["status"] == "PASSED"
    assert frag["metrics"]["explain_file"] == "explain/datafusion__q1__p1.txt"

    # Adversarial check: mismatched hash MUST fail the interleaved asset
    bad_duck = _ParityStubEngine("duckdb_2_0", [0.20, 0.22], [], 1, "hash_WRONG")
    res_df2 = _ParityStubEngine("datafusion", [0.10, 0.12], [], 1, "hash_ok_1234")
    with pytest.raises(RuntimeError, match=r"PARITY MISMATCH \(result_hash\)"):
        materialize(
            [multi_def],
            partition_key="p1",
            resources={"datafusion": res_df2, "duckdb_2_0": bad_duck},
        )


def test_duckdb_worker_cli_emits_result_hash_and_explain(tmp_path: pathlib.Path) -> None:
    db_path = str(tmp_path / "test.duckdb")
    sql = "SELECT 42 AS num, 'hello' AS label"

    res_q = subprocess.run(
        [sys.executable, "-m", "sql_benchmarks.resources.duckdb_worker", "query", "--db-path", db_path],
        input=sql,
        capture_output=True,
        text=True,
    )
    assert res_q.returncode == 0
    payload_q = json.loads(res_q.stdout.strip())
    assert payload_q["row_count"] == 1
    assert isinstance(payload_q["result_hash"], str) and len(payload_q["result_hash"]) == 16

    res_e = subprocess.run(
        [
            sys.executable,
            "-m",
            "sql_benchmarks.resources.duckdb_worker",
            "query",
            "--db-path",
            db_path,
            "--explain",
        ],
        input=sql,
        capture_output=True,
        text=True,
    )
    assert res_e.returncode == 0
    payload_e = json.loads(res_e.stdout.strip())
    assert payload_e["status"] == "ok"
    assert payload_e["action"] == "explain"
    assert len(payload_e["explain_text"]) > 10


def test_warm_cache_mode_runs_unmeasured_warmups_before_measured_reps(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(benchmark_factory, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(benchmark_factory, "EXP_ID", "warm0001")
    monkeypatch.setattr(benchmark_factory, "EXPERIMENT_META", {"experiment_id": "warm0001"})
    monkeypatch.setattr(benchmark_factory, "REPLICATION_FACTOR", 3)
    monkeypatch.setattr(
        benchmark_factory,
        "FULL_CONFIG",
        {"execution": {"cache_mode": "warm", "warmup_replications": 2}},
    )
    monkeypatch.setattr(benchmark_factory, "partitions_def", StaticPartitionsDefinition(["p1"]))
    monkeypatch.setattr(benchmark_factory, "SCENARIO_CONFIG", {"p1": {"rows": 100}})
    monkeypatch.setattr(benchmark_factory, "ALL_COLUMNS", set())

    call_log: List[str] = []
    # First 2 durations are discarded warmups (9.0, 8.0); measured reps are 0.1, 0.2, 0.3
    stub = _ParityStubEngine("datafusion", [9.0, 8.0, 0.1, 0.2, 0.3], call_log, 1, "abcd")
    asset_def = benchmark_factory.make_benchmark_asset(
        name="q1", engine="datafusion", used_tables=[], raw_template="SELECT 1;", static_meta={}
    )
    res = materialize([asset_def], partition_key="p1", resources={"datafusion": stub})
    assert res.success
    assert len(call_log) == 5

    frag = json.loads(
        (tmp_path / "warm0001" / "fragments" / "e_warm0001__datafusion_benchmark_q1__p1.json").read_text(
            encoding="utf-8"
        )
    )
    assert frag["metrics"]["cache_mode"] == "warm"
    assert frag["metrics"]["durations_raw"] == [0.1, 0.2, 0.3]
    assert frag["metrics"]["duration_seconds"] == pytest.approx(0.2)
