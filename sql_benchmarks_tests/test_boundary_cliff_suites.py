"""Contract validation and full-stack live tests for Upgrade #4 cross-engine cliff suites."""
from __future__ import annotations

import json
from pathlib import Path

from dagster import StaticPartitionsDefinition, materialize
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

from sql_benchmarks.assets import benchmark_factory, reporting
from sql_benchmarks.config_loader import ConfigLoader
from sql_benchmarks.constants import EXPERIMENTS_DIR, ROOT_DIR, SQL_DIR
from sql_benchmarks.resources.datafusion_engine import DataFusionEngine
from sql_benchmarks.resources.duckdb import DuckDBEngine
from sql_benchmarks.resources.lance_engine import LanceEngine
from sql_benchmarks.utils.hasher import generate_experiment_hash
from sql_benchmarks.validation import validate_experiment_config

QUEUE_CONFIGS = [
    "null_logic_datafusion_duckdb.yaml",
    "sort_spill_datafusion_duckdb.yaml",
]


@pytest.mark.parametrize("filename", QUEUE_CONFIGS)
def test_cliff_queue_configs_validate_compile_and_hash(filename: str) -> None:
    cfg_path = Path(EXPERIMENTS_DIR) / "queue" / filename
    assert cfg_path.is_file(), f"Missing queue config: {cfg_path}"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))

    # 1. Fail-closed submission validation passes
    validate_experiment_config(cfg, source_label=filename)

    # 2. ConfigLoader compiles partition matrix & namespaced engine_params cleanly
    loader = ConfigLoader(str(cfg_path))
    assert len(loader.partition_keys) >= 1
    assert loader.execution.get("interleaved") is True
    assert loader.execution.get("interleave_strategy") == "abba"

    # 3. Deterministic 8-hex semantic experiment ID
    exp_id = generate_experiment_hash(cfg, ROOT_DIR)
    assert len(exp_id) == 8
    assert exp_id == generate_experiment_hash(cfg, ROOT_DIR)


def test_datafusion_dialects_registered_in_taxonomy() -> None:
    taxonomy = yaml.safe_load((Path(EXPERIMENTS_DIR) / "taxonomy.yaml").read_text(encoding="utf-8"))
    assert "remote_object_store_cliff" not in taxonomy["suites"]

    for suite, expected_queries in (
        ("null_logic", {"2VL_identity.sql", "3VL_identity.sql", "indistinct_identity.sql"}),
        ("sort_spill", {"sort_full.sql", "sort_wide_rows.sql"}),
        ("wide_schema", {"q1_narrow_proj_4cols.sql", "q2_agg_2cols.sql", "q3_medium_proj_32cols.sql"}),
    ):
        df_dir = Path(SQL_DIR) / suite / "datafusion"
        found = {p.name for p in df_dir.glob("*.sql")}
        assert found == expected_queries, f"Suite {suite}/datafusion mismatch: {found}"


def test_live_full_stack_abba_three_engines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Full-stack live test composing DataFusion, DuckDB, Lance, proxy, and ABBA execution."""
    import shutil
    from sql_benchmarks.resources.duckdb_version_client import _find_uv_bin

    if not shutil.which("uv") and _find_uv_bin() == "uv":
        pytest.skip("uv binary not available on system PATH")

    monkeypatch.delenv("SB_DATAFUSION_BIN", raising=False)

    data_root = tmp_path / "data"
    staging = data_root / "staging"
    staging.mkdir(parents=True)
    results_root = tmp_path / "results"
    results_root.mkdir()

    pq_path = str(staging / "wide_p1.parquet")
    rng = np.random.default_rng(42)
    n_rows = 400
    tbl = pa.table({
        "id": pa.array(np.arange(n_rows, dtype=np.int64)),
        "group_key": pa.array(rng.integers(0, 16, size=n_rows, dtype=np.int32)),
        "metric_0": pa.array(rng.standard_normal(n_rows).astype(np.float32)),
    })
    pq.write_table(tbl, pq_path, compression="zstd", row_group_size=200)

    df_eng = DataFusionEngine(data_folder=str(data_root / "datafusion"))
    df_eng.bulk_load(pq_path, "wide_p1", "p1")

    duck_eng = DuckDBEngine(
        data_folder=str(data_root / "duckdb_1_5"),
        version="1.5.3",
        engine_name="duckdb_1_5",
    )
    duck_eng.bulk_load(pq_path, "wide_p1", "p1", table_def={"external_parquet": True})

    lance_eng = LanceEngine(data_folder=str(data_root / "lance"))
    lance_eng.bulk_load(pq_path, "wide_p1", "p1")

    monkeypatch.setattr(benchmark_factory, "DATA_DIR", str(data_root))
    monkeypatch.setattr(benchmark_factory, "RESULTS_DIR", str(results_root))
    monkeypatch.setattr(reporting, "RESULTS_DIR", str(results_root))
    monkeypatch.setattr(benchmark_factory, "EXP_ID", "f00dcafe")
    monkeypatch.setattr(benchmark_factory, "EXPERIMENT_META", {"experiment_id": "f00dcafe"})
    monkeypatch.setattr(benchmark_factory, "REPLICATION_FACTOR", 2)
    monkeypatch.setattr(benchmark_factory, "partitions_def", StaticPartitionsDefinition(["p1"]))
    monkeypatch.setattr(
        benchmark_factory,
        "SCENARIO_CONFIG",
        {
            "p1": {
                "rows": 400,
                "object_store.profile": "local_zero",
                "engine_params": {
                    "object_store": {"profile": "local_zero", "rtt_ms": 5.0},
                },
            }
        },
    )
    monkeypatch.setattr(benchmark_factory, "ALL_COLUMNS", set())

    raw_sql = (
        "SELECT group_key, COUNT(*) AS cnt, AVG(metric_0) AS avg_m0 "
        "FROM {{ wide_table }} GROUP BY group_key ORDER BY group_key;"
    )

    specs = [
        {"engine": "datafusion", "used_tables": ["wide"], "raw_template": raw_sql, "static_meta": {}},
        {"engine": "duckdb_1_5", "used_tables": ["wide"], "raw_template": raw_sql, "static_meta": {}},
        {"engine": "lance", "used_tables": ["wide"], "raw_template": raw_sql, "static_meta": {}},
    ]
    multi_def = benchmark_factory.make_interleaved_benchmark_asset(
        query_name="q2_agg_2cols",
        engine_specs=specs,
        strategy="abba",
        seed=42,
    )

    res = materialize(
        [multi_def],
        partition_key="p1",
        resources={"datafusion": df_eng, "duckdb_1_5": duck_eng, "lance": lance_eng},
    )
    assert res.success

    records = {r["Engine"]: r for r in reporting.parse_fragments_to_records("f00dcafe")}
    assert set(records.keys()) == {"datafusion", "duckdb_1_5", "lance"}
    for eng, row in records.items():
        assert row["DNF"] is False, f"{eng} DNF'd unexpectedly"
        assert row["Interleaved"] is True
        assert row["HTTP_Requests"] >= 2, f"{eng} did not hit proxy"
        assert row["HTTP_Bytes_Transferred"] > 0
        assert row["Peak_RSS_MB"] > 0
        assert row["Init_Seconds"] < 0.2, (
            f"{eng} Init_Seconds={row['Init_Seconds']}s unexpectedly high on 5ms loopback "
            "(check AWS_EC2_METADATA_DISABLED / static loopback credentials)"
        )

    # Verify paired ratios were written into fragments
    frag_dir = results_root / "f00dcafe" / "fragments"
    df_frag = json.loads((frag_dir / "e_f00dcafe__datafusion_benchmark_q2_agg_2cols__p1.json").read_text())
    assert set(df_frag["metrics"]["paired_vs"].keys()) == {"duckdb_1_5", "lance"}
    assert df_frag["metrics"]["execution_schedule"] == [
        ["datafusion", "duckdb_1_5", "lance"],
        ["lance", "duckdb_1_5", "datafusion"],
    ]
