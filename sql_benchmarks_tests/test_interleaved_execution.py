"""Unit and Dagster @multi_asset execution tests for paired interleaved benchmarking."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from dagster import AssetSelection, StaticPartitionsDefinition, materialize
import pytest

from sql_benchmarks.assets import benchmark_factory, reporting, semantic_gate
from sql_benchmarks.utils.interleaving import (
    build_round_schedule,
    compute_paired_stats,
    median_ci95_rel_half_width,
    validate_interleave_config,
)
from sql_benchmarks.validation import _check_interleave_config


def test_abba_schedule_2_and_3_engines_counterbalanced() -> None:
    sched2 = build_round_schedule(["datafusion", "duckdb_2_0"], 4, strategy="abba")
    assert sched2 == [
        ["datafusion", "duckdb_2_0"],
        ["duckdb_2_0", "datafusion"],
        ["datafusion", "duckdb_2_0"],
        ["duckdb_2_0", "datafusion"],
    ]

    # For 3 engines across 6 rounds, every engine visits positions 0, 1, and 2 twice
    engines3 = ["datafusion", "duckdb_2_0", "lance"]
    sched3 = build_round_schedule(engines3, 6, strategy="abba")
    assert len(sched3) == 6
    for eng in engines3:
        positions = [r.index(eng) for r in sched3]
        assert sorted(positions) == [0, 0, 1, 1, 2, 2]

    # Seeded random is deterministic and valid
    s_a = build_round_schedule(engines3, 5, strategy="seeded_random", seed=123)
    s_b = build_round_schedule(engines3, 5, strategy="seeded_random", seed=123)
    assert s_a == s_b
    assert all(sorted(r) == engines3 for r in s_a)


def test_interleave_config_validation() -> None:
    assert validate_interleave_config({}) == (False, "abba", 42)
    assert validate_interleave_config(
        {"interleaved": True, "interleave_strategy": "seeded_random", "interleave_seed": 7}
    ) == (True, "seeded_random", 7)

    with pytest.raises(ValueError, match="must be a boolean"):
        _check_interleave_config({"execution": {"interleaved": "yes"}}, "test.yaml")
    with pytest.raises(ValueError, match="Unknown execution.interleave_strategy"):
        _check_interleave_config(
            {"execution": {"interleaved": True, "interleave_strategy": "bogus"}},
            "test.yaml",
        )
    with pytest.raises(ValueError, match="must be an integer"):
        _check_interleave_config(
            {"execution": {"interleaved": True, "interleave_seed": True}},
            "test.yaml",
        )


def test_paired_stats_cancels_monotonic_thermal_drift() -> None:
    # Simulate 6 rounds where CPU slows linearly from 1.0x to 2.0x across rounds,
    # while engine_b is intrinsically 2.0x slower than engine_a in every round.
    drift = [1.0, 1.2, 1.4, 1.6, 1.8, 2.0]
    durations = {
        "engine_a": [0.10 * d for d in drift],
        "engine_b": [0.20 * d for d in drift],
    }
    stats = compute_paired_stats(durations)
    vs_a = stats["engine_b"]["engine_a"]
    assert vs_a["n_pairs"] == 6
    assert vs_a["median_ratio"] == pytest.approx(2.0)
    assert vs_a["ci95_rel_half_width"] == pytest.approx(0.0)
    assert stats["engine_a"]["engine_b"]["median_ratio"] == pytest.approx(0.5)

    # Fewer than 6 pairs -> CI is None
    assert median_ci95_rel_half_width([1.0, 1.1, 0.9, 1.05]) is None

    # Zero peer duration safely skipped without ZeroDivisionError
    safe = compute_paired_stats({"a": [0.1, 0.2], "b": [0.0, 0.4]})
    assert safe["a"]["b"]["n_pairs"] == 1
    assert safe["a"]["b"]["median_ratio"] == pytest.approx(0.5)


class _StubEngine:
    """Minimal in-memory engine stub recording exact execution order & returning deterministic timings."""

    def __init__(
        self,
        name: str,
        timings: List[Optional[float]],
        call_log: List[str],
        rss_bytes: int,
    ) -> None:
        self._name = name
        self._timings = list(timings)
        self._call_log = call_log
        self._rss_bytes = rss_bytes
        self._idx = 0

    def get_engine_name(self) -> str:
        return self._name

    def run_query(
        self,
        sql: str,
        partition_key: str,
        engine_params: Optional[Dict[str, Any]] = None,
    ) -> Optional[float]:
        self._call_log.append(self._name)
        val = self._timings[self._idx]
        self._idx += 1
        return val

    def get_last_run_metrics(self, partition_key: str) -> Dict[str, Any]:
        return {"peak_rss_bytes": self._rss_bytes, "init_seconds": 0.005}


def test_dagster_multi_asset_interleaved_execution_and_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(benchmark_factory, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(reporting, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(benchmark_factory, "EXP_ID", "ab12cd34")
    monkeypatch.setattr(benchmark_factory, "EXPERIMENT_META", {"experiment_id": "ab12cd34"})
    monkeypatch.setattr(benchmark_factory, "REPLICATION_FACTOR", 4)
    monkeypatch.setattr(
        benchmark_factory,
        "partitions_def",
        StaticPartitionsDefinition(["p1"]),
    )
    monkeypatch.setattr(
        benchmark_factory,
        "SCENARIO_CONFIG",
        {"p1": {"rows": 1000}},
    )
    monkeypatch.setattr(benchmark_factory, "ALL_COLUMNS", set())

    specs = [
        {
            "engine": "datafusion",
            "used_tables": [],
            "raw_template": "SELECT 1;",
            "static_meta": {},
        },
        {
            "engine": "duckdb_2_0",
            "used_tables": [],
            "raw_template": "SELECT 1;",
            "static_meta": {},
        },
    ]
    multi_def = benchmark_factory.make_interleaved_benchmark_asset(
        query_name="q1",
        engine_specs=specs,
        strategy="abba",
        seed=42,
    )

    # Verify semantic gates attach cleanly to every output key of the @multi_asset
    gates = semantic_gate.get_semantic_gate_assets([multi_def])
    assert len(gates) == 2

    # Verify execute_run.py's AssetSelection.groups(...) resolves every engine key
    resolved = AssetSelection.groups(
        "dynamic_bench_datafusion", "dynamic_bench_duckdb_2_0"
    ).resolve([multi_def])
    assert {k.path[-1] for k in resolved} == {
        "e_ab12cd34__datafusion_benchmark_q1",
        "e_ab12cd34__duckdb_2_0_benchmark_q1",
    }

    call_log: List[str] = []
    res_df = _StubEngine("datafusion", [0.10, 0.12, 0.14, 0.16], call_log, 64 * 1024 * 1024)
    res_duck = _StubEngine("duckdb_2_0", [0.20, 0.24, 0.28, 0.32], call_log, 96 * 1024 * 1024)

    result = materialize(
        [multi_def],
        partition_key="p1",
        resources={"datafusion": res_df, "duckdb_2_0": res_duck},
    )
    assert result.success

    # Exact ABBA execution order proved in live Dagster execution!
    assert call_log == [
        "datafusion",
        "duckdb_2_0",
        "duckdb_2_0",
        "datafusion",
        "datafusion",
        "duckdb_2_0",
        "duckdb_2_0",
        "datafusion",
    ]

    frag_dir = tmp_path / "ab12cd34" / "fragments"
    df_frag = json.loads((frag_dir / "e_ab12cd34__datafusion_benchmark_q1__p1.json").read_text())
    duck_frag = json.loads((frag_dir / "e_ab12cd34__duckdb_2_0_benchmark_q1__p1.json").read_text())

    assert df_frag["metrics"]["interleaved"] is True
    assert df_frag["metrics"]["interleave_strategy"] == "abba"
    assert df_frag["metrics"]["round_positions"] == [0, 1, 0, 1]
    assert duck_frag["metrics"]["round_positions"] == [1, 0, 1, 0]
    assert df_frag["metrics"]["paired_vs"]["duckdb_2_0"]["median_ratio"] == pytest.approx(0.5)
    assert duck_frag["metrics"]["paired_vs"]["datafusion"]["median_ratio"] == pytest.approx(2.0)

    records = reporting.parse_fragments_to_records("ab12cd34")
    assert len(records) == 2
    assert all(r["Interleaved"] is True for r in records)


def test_dagster_multi_asset_interleaved_dnf_isolates_failing_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(benchmark_factory, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(reporting, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(benchmark_factory, "EXP_ID", "dead9999")
    monkeypatch.setattr(benchmark_factory, "EXPERIMENT_META", {"experiment_id": "dead9999"})
    monkeypatch.setattr(benchmark_factory, "REPLICATION_FACTOR", 3)
    monkeypatch.setattr(
        benchmark_factory,
        "partitions_def",
        StaticPartitionsDefinition(["p1"]),
    )
    monkeypatch.setattr(benchmark_factory, "SCENARIO_CONFIG", {"p1": {"rows": 500}})
    monkeypatch.setattr(benchmark_factory, "ALL_COLUMNS", set())

    specs = [
        {"engine": "datafusion", "used_tables": [], "raw_template": "SELECT 1;", "static_meta": {}},
        {"engine": "duckdb_2_0", "used_tables": [], "raw_template": "SELECT 1;", "static_meta": {}},
    ]
    multi_def = benchmark_factory.make_interleaved_benchmark_asset("q_oom", specs, strategy="abba")

    call_log: List[str] = []
    # datafusion DNFs on round 1; duckdb_2_0 must still finish all 3 rounds!
    res_df = _StubEngine("datafusion", [0.10, None, 0.12], call_log, 32 * 1024 * 1024)
    res_duck = _StubEngine("duckdb_2_0", [0.20, 0.21, 0.22], call_log, 64 * 1024 * 1024)

    result = materialize(
        [multi_def],
        partition_key="p1",
        resources={"datafusion": res_df, "duckdb_2_0": res_duck},
    )
    assert result.success
    # Round 0: df, duck; Round 1: duck, df(None); Round 2: duck only (df stopped after DNF)
    assert call_log == ["datafusion", "duckdb_2_0", "duckdb_2_0", "datafusion", "duckdb_2_0"]

    records = {r["Engine"]: r for r in reporting.parse_fragments_to_records("dead9999")}
    assert records["datafusion"]["DNF"] is True
    assert records["duckdb_2_0"]["DNF"] is False
    assert records["duckdb_2_0"]["Duration"] == pytest.approx(0.21)
