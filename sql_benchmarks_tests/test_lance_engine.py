"""Unit and contract tests for LanceEngine and peak_rss telemetry."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from sql_benchmarks.assets import benchmark_factory, reporting
from sql_benchmarks.constants import KNOWN_ENGINES
from sql_benchmarks.plotting import ENGINE_DISPLAY
from sql_benchmarks.resources.base_engine import IBenchmarkEngine
from sql_benchmarks.resources.lance_engine import LanceEngine
from sql_benchmarks.resources.lance_client import LanceClient, _validate_lance_params
from sql_benchmarks.resources.lance_worker import _parse_take_directive


def test_lance_engine_contract_and_registration(tmp_path: Path) -> None:
    eng = LanceEngine(data_folder=str(tmp_path / "lance"))
    assert isinstance(eng, IBenchmarkEngine)
    assert eng.get_engine_name() == "lance"
    assert "lance" in KNOWN_ENGINES
    assert "lance" in ENGINE_DISPLAY


def test_lance_params_validation_and_cold_refusal(tmp_path: Path) -> None:
    assert _validate_lance_params({"storage_version": "stable", "compression": "zstd"}) == {
        "storage_version": "stable",
        "compression": "zstd",
    }
    with pytest.raises(ValueError, match="Unknown lance engine_param"):
        _validate_lance_params({"bogus_knob": 1})
    with pytest.raises(ValueError, match="Invalid lance compression"):
        _validate_lance_params({"compression": "gzip"})
    with pytest.raises(ValueError, match="positive integer"):
        _validate_lance_params({"max_rows_per_group": 0})

    client = LanceClient(data_folder=str(tmp_path / "lance"))
    with pytest.raises(NotImplementedError):
        client.run_query("SELECT 1", partition_key="p1", cold=True)


def test_lance_take_directive_parser() -> None:
    spec = _parse_take_directive(
        "-- LANCE_TAKE: table=vec_p1 columns=row_idx,hv count=10 seed=42\nSELECT 1;"
    )
    assert spec == {"table": "vec_p1", "columns": "row_idx,hv", "count": "10", "seed": "42"}
    assert _parse_take_directive("SELECT * FROM t") is None
    with pytest.raises(ValueError, match="Malformed LANCE_TAKE"):
        _parse_take_directive("-- LANCE_TAKE: broken_token")


def test_peak_rss_and_init_seconds_projected_to_csv_records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(benchmark_factory, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(reporting, "RESULTS_DIR", str(tmp_path))

    frag = benchmark_factory.write_benchmark_fragment(
        experiment_id="deadbeef",
        run_id="run-1",
        engine="lance",
        asset_name="e_deadbeef__lance_benchmark_q1",
        pk="c256_rg4096",
        durations=[0.012, 0.014, 0.013],
        params={"num_cols": 256, "row_group_size": 4096},
        extra_metrics={
            "peak_rss_bytes": 100 * 1024 * 1024,
            "peak_rss_raw": [98 * 1024 * 1024, 100 * 1024 * 1024, 102 * 1024 * 1024],
            "init_seconds": 0.025,
            "write_seconds": 0.42,
            "output_bytes": 5_000_000,
        },
    )
    payload = json.loads(Path(frag).read_text(encoding="utf-8"))
    assert len(payload["metrics"]["peak_rss_raw"]) == 3

    records = reporting.parse_fragments_to_records("deadbeef")
    assert len(records) == 1
    row = records[0]
    assert row["Peak_RSS_MB"] == 100.0
    assert row["Init_Seconds"] == 0.025
    assert row["Write_Seconds"] == 0.42
    assert row["Output_Bytes"] == 5_000_000


def test_lance_client_live_isolated_worker_sql_and_take(tmp_path: Path) -> None:
    """End-to-end test of LanceClient bulk_load, ds.sql(), LANCE_TAKE, and telemetry."""
    import shutil
    from sql_benchmarks.resources.duckdb_version_client import _find_uv_bin

    if not shutil.which("uv") and _find_uv_bin() == "uv":
        pytest.skip("uv binary not available on system PATH")

    pq_path = str(tmp_path / "vec_p1.parquet")
    rng = np.random.default_rng(42)
    n_rows, dim = 200, 64
    hvs = rng.standard_normal((n_rows, dim)).astype(np.float16)
    hv_bytes = pa.array([row.tobytes() for row in hvs], type=pa.binary(dim * 2))
    tbl = pa.table({
        "row_idx": pa.array(np.arange(n_rows, dtype=np.int64)),
        "country": pa.array(["US" if i % 2 == 0 else "FR" for i in range(n_rows)]),
        "hv": hv_bytes,
    })
    pq.write_table(tbl, pq_path, compression="zstd")

    eng = LanceEngine(data_folder=str(tmp_path / "lance_data"))
    eng.bulk_load(filepath=pq_path, table_name="vec_p1", partition_key="p1")

    # 1. SQL execution via embedded DataFusion
    dur_sql = eng.run_query("SELECT row_idx, country FROM vec_p1 WHERE row_idx < 10;", partition_key="p1")
    assert dur_sql is not None and dur_sql >= 0.0
    m_sql = eng.get_last_run_metrics("p1")
    assert m_sql["row_count"] == 10
    assert m_sql["peak_rss_bytes"] > 0
    assert m_sql["init_seconds"] >= 0.0
    assert m_sql["output_bytes"] > 0

    # 2. Positional LANCE_TAKE execution
    dur_take = eng.run_query(
        "-- LANCE_TAKE: table=vec_p1 columns=row_idx,hv count=12 seed=42\nSELECT 1;",
        partition_key="p1",
    )
    assert dur_take is not None and dur_take >= 0.0
    m_take = eng.get_last_run_metrics("p1")
    assert m_take["row_count"] == 12
    assert m_take["peak_rss_bytes"] > 0


