"""Repo-wide methodological and structural invariant tests for sqlbenchdag.

Each test enforces a non-negotiable invariant across the entire codebase rather
than a single edited call site, and includes negative/adversarial cases so
regressions fail loudly in CI.
"""
from __future__ import annotations

import ast
import json
import pathlib
import tomllib

import pytest
from dagster import AssetKey, StaticPartitionsDefinition, materialize

from sql_benchmarks.assets import benchmark_factory, reporting, semantic_gate
from sql_benchmarks.resources import (
    datafusion_worker,
    duckdb_worker,
    lance_worker,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
RESOURCES_DIR = REPO_ROOT / "sql_benchmarks" / "resources"


def test_benchmark_fragment_stores_median_p95_iqr_and_raw(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Primary duration_seconds must be median (outlier-resistant), never mean."""
    monkeypatch.setattr(benchmark_factory, "RESULTS_DIR", str(tmp_path))

    # Skewed distribution where mean (25.75) diverges sharply from median (1.0).
    skewed = [1.0, 1.0, 1.0, 100.0]
    frag_path = benchmark_factory.write_benchmark_fragment(
        experiment_id="inv00001",
        run_id="run-1",
        engine="duckdb_2_0",
        asset_name="e_inv00001__duckdb_2_0_benchmark_q1",
        pk="p1",
        durations=skewed,
        params={"rows": 1000},
    )
    payload = json.loads(pathlib.Path(frag_path).read_text(encoding="utf-8"))
    metrics = payload["metrics"]

    assert metrics["duration_seconds"] == pytest.approx(1.0)
    assert metrics["duration_seconds"] != pytest.approx(25.75)
    assert metrics["duration_mean"] == pytest.approx(25.75)
    assert metrics["duration_p95"] == pytest.approx(85.15)
    assert metrics["duration_iqr"] == pytest.approx(24.75)
    assert metrics["durations_raw"] == skewed

    # Downstream reporting.parse_fragments_to_records must preserve median + p95 + iqr
    monkeypatch.setattr(reporting, "RESULTS_DIR", str(tmp_path))
    rows = reporting.parse_fragments_to_records("inv00001")
    assert len(rows) == 1
    assert rows[0]["Duration"] == pytest.approx(1.0)
    assert rows[0]["Duration_P95"] == pytest.approx(85.15)
    assert rows[0]["Duration_IQR"] == pytest.approx(24.75)


def test_benchmark_factory_ast_never_assigns_mean_to_primary_duration() -> None:
    """Static guard: benchmark_factory.py must not assign statistics.mean to primary duration."""
    src = (REPO_ROOT / "sql_benchmarks" / "assets" / "benchmark_factory.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value in ("duration_seconds", "duration"):
                    code = ast.unparse(v)
                    assert "statistics.mean" not in code, (
                        f"Primary key {k.value!r} must use median, found: {code}"
                    )


@pytest.mark.parametrize(
    "worker_mod",
    [datafusion_worker, duckdb_worker, lance_worker],
    ids=["datafusion_worker", "duckdb_worker", "lance_worker"],
)
def test_all_workers_read_linux_vmhwm_before_ru_maxrss(
    worker_mod, tmp_path: pathlib.Path
) -> None:
    """Every isolated worker must read /proc/self/status VmHWM on Linux."""
    fake_status = tmp_path / "status"
    fake_status.write_text(
        "Name:\tpython3\nVmPeak:\t  500000 kB\nVmHWM:\t  123456 kB\nVmRSS:\t  100000 kB\n",
        encoding="utf-8",
    )
    assert worker_mod._peak_rss_bytes(str(fake_status)) == 123456 * 1024


def test_every_worker_file_in_resources_implements_vmhwm() -> None:
    """Repo-wide scan: no *_worker.py may rely solely on bare ru_maxrss on Linux."""
    worker_files = sorted(RESOURCES_DIR.glob("*_worker.py"))
    assert len(worker_files) >= 3, "Expected at least 3 isolated worker modules"
    for wf in worker_files:
        text = wf.read_text(encoding="utf-8")
        assert "/proc/self/status" in text and "VmHWM:" in text, (
            f"{wf.name} must read Linux /proc/self/status VmHWM to avoid fork() ru_maxrss inheritance"
        )


def test_semantic_gate_reads_experiment_scoped_fragment_and_catches_violations(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Semantic gate must locate RESULTS_DIR/<exp_id>/fragments/ and flag invalid durations."""
    exp_id = "gate1234"
    asset_name = f"e_{exp_id}__duckdb_benchmark_q1"
    monkeypatch.setattr(benchmark_factory, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(semantic_gate, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(semantic_gate, "EXP_ID", exp_id)
    monkeypatch.setattr(
        semantic_gate,
        "partitions_def",
        StaticPartitionsDefinition(["p1"]),
    )
    monkeypatch.setattr(
        "sql_benchmarks.utils.common.load_context",
        lambda: {"meta": {"experiment_id": exp_id}},
    )

    gate_asset = semantic_gate.make_semantic_gate_asset(AssetKey(asset_name))

    # 1. Negative test: absent fragment reports missing_fragment
    res_missing = materialize([gate_asset], partition_key="p1")
    assert res_missing.success
    ev_missing = res_missing.asset_materializations_for_node(gate_asset.op.name)[0]
    assert ev_missing.metadata["status"].value == "missing_fragment"

    # 2. Positive test: valid experiment-scoped fragment passes
    benchmark_factory.write_benchmark_fragment(
        experiment_id=exp_id,
        run_id="r1",
        engine="duckdb",
        asset_name=asset_name,
        pk="p1",
        durations=[0.25, 0.30, 0.28],
        params={"rows": 100},
    )
    res_pass = materialize([gate_asset], partition_key="p1")
    assert res_pass.success
    ev_pass = res_pass.asset_materializations_for_node(gate_asset.op.name)[0]
    assert ev_pass.metadata["audit_status"].value == "PASSED"

    # 3. Adversarial negative test: negative duration MUST fail the semantic gate
    benchmark_factory.write_benchmark_fragment(
        experiment_id=exp_id,
        run_id="r2",
        engine="duckdb",
        asset_name=asset_name,
        pk="p1",
        durations=[-0.5, -0.4, -0.6],
        params={"rows": 100},
    )
    res_fail = materialize([gate_asset], partition_key="p1")
    assert res_fail.success
    ev_fail = res_fail.asset_materializations_for_node(gate_asset.op.name)[0]
    assert ev_fail.metadata["audit_status"].value == "FAILED"
    assert any("Negative duration" in v for v in ev_fail.metadata["violations"].value)


def test_pyproject_has_no_dead_removed_dependencies() -> None:
    """Dead packages removed during unbloating must not silently creep back into pyproject.toml."""
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = [d.lower() for d in data["project"]["dependencies"]]
    for forbidden in ("modal", "dagster-cloud", "dagster-postgres", "dagster-duckdb"):
        assert not any(
            d == forbidden or d.startswith(f"{forbidden}>") or d.startswith(f"{forbidden}=")
            for d in deps
        ), f"Dead dependency {forbidden!r} must not be declared in core dependencies"
