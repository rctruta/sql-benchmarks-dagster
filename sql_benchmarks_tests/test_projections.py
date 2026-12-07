"""Tests for the granular projections (sql_benchmarks/api/logic/projections.py)
and their REST + CLI wrappers.

Same-code-path parity between Python function, REST endpoint, and CLI
subcommand is verified explicitly: each surface hits the identical
projection function, so a shape mismatch would fail one of these tests
first."""
import json
import os
import subprocess
import sys
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from sql_benchmarks.api.app import create_app
from sql_benchmarks.api.data import reader as reader_module
from sql_benchmarks.api.data.reader import ResultReader
from sql_benchmarks.api.logic.projections import (
    get_experiment_summary,
    get_means_by_partition,
    get_replication_stability,
    get_scaling_factor,
)


EXP = "aabb1234"


def _write_fragment(results_dir, exp_id, asset, partition, engine, duration,
                    durations_raw=None):
    frag_dir = os.path.join(results_dir, exp_id, "fragments")
    os.makedirs(frag_dir, exist_ok=True)
    payload = {
        "meta": {
            "timestamp": "2026-07-04T00:00:00",
            "experiment_id": exp_id,
            "dagster_run_id": "run-x",
            "engine": engine,
            "asset": asset,
            "partition": partition,
        },
        "metrics": {
            "duration_seconds": duration,
            "replication_factor": 5,
            **({"durations_raw": durations_raw} if durations_raw is not None else {}),
        },
        "parameters": {"rows": 1000},
    }
    with open(os.path.join(frag_dir, f"{asset}__{partition}.json"), "w") as f:
        json.dump(payload, f)


@pytest.fixture
def three_scale_lab(tmp_path, monkeypatch):
    """Small three-scale experiment: duckdb+postgres × small/medium/large."""
    results_dir = str(tmp_path / "results")
    experiments_dir = str(tmp_path / "experiments")
    config_archive = os.path.join(experiments_dir, "configs")
    os.makedirs(config_archive, exist_ok=True)

    # duckdb: linear 10x scaling
    _write_fragment(results_dir, EXP, "duckdb_analytical", "small",  "duckdb", 0.010,
                    durations_raw=[0.009, 0.010, 0.011])
    _write_fragment(results_dir, EXP, "duckdb_analytical", "medium", "duckdb", 0.100,
                    durations_raw=[0.098, 0.100, 0.102])
    _write_fragment(results_dir, EXP, "duckdb_analytical", "large",  "duckdb", 1.000,
                    durations_raw=[0.980, 1.000, 1.020])
    # postgres: linear 5x scaling
    _write_fragment(results_dir, EXP, "pg_analytical", "small",  "postgres", 0.050,
                    durations_raw=[0.048, 0.050, 0.052])
    _write_fragment(results_dir, EXP, "pg_analytical", "medium", "postgres", 0.250,
                    durations_raw=[0.240, 0.250, 0.260])
    _write_fragment(results_dir, EXP, "pg_analytical", "large",  "postgres", 1.250,
                    durations_raw=[1.200, 1.250, 1.300])

    with open(os.path.join(results_dir, EXP, f"metadata_{EXP}.json"), "w") as f:
        json.dump({"experiment_id": EXP, "timestamp": 1760000000.0}, f)
    import yaml
    with open(os.path.join(config_archive, f"config_{EXP}.yaml"), "w") as f:
        yaml.dump({"execution": {"test_suite": "analytical_wall"}}, f)
    with open(os.path.join(results_dir, EXP, f"{EXP}.csv"), "w") as f:
        f.write("engine,duration\n")

    monkeypatch.setattr(reader_module, "RESULTS_DIR", results_dir)
    monkeypatch.setattr(reader_module, "EXPERIMENTS_DIR", experiments_dir)
    monkeypatch.setattr(reader_module, "CONFIG_ARCHIVE_DIR", config_archive)
    return {"results": results_dir, "experiments": experiments_dir, "configs": config_archive}


# ---------------------------------------------------------------------------
# Python function surface (the core layer)
# ---------------------------------------------------------------------------

def test_get_means_by_partition_returns_mean_and_sample_count(three_scale_lab):
    result = get_means_by_partition(EXP, ResultReader())
    assert result["experiment_id"] == EXP
    # Alphabetic partition order — matches existing lab convention
    assert list(result["partitions"].keys()) == ["large", "medium", "small"]
    small = result["partitions"]["small"]
    assert small["duckdb"]["mean_duration_seconds"] == 0.010
    assert small["duckdb"]["sample_count"] == 1
    assert small["postgres"]["mean_duration_seconds"] == 0.050


def test_get_means_provenance_names_every_fragment(three_scale_lab):
    result = get_means_by_partition(EXP, ResultReader())
    prov = result["provenance"]
    assert prov["fragment_count"] == 6
    assert set(prov["fragment_keys"]) == {
        "duckdb_analytical__small", "duckdb_analytical__medium", "duckdb_analytical__large",
        "pg_analytical__small", "pg_analytical__medium", "pg_analytical__large",
    }
    assert "computed_at" in prov


def test_get_scaling_factor_computes_ratios_in_semantic_order(three_scale_lab):
    """The synthetic data has partitions small=0.01, medium=0.1, large=1.0
    for duckdb — in semantic order (small,medium,large) that's an
    INCREASING series with ratios 10.0, 10.0. Overall ratio: 100.0."""
    result = get_scaling_factor(EXP, ResultReader())
    duckdb = result["engines"]["duckdb"]
    assert duckdb["partitions_order"] == ["small", "medium", "large"]
    assert duckdb["mean_durations"] == [0.01, 0.1, 1.0]
    assert duckdb["adjacent_ratios"] == [10.0, 10.0]
    assert duckdb["overall_ratio"] == 100.0
    # And the tool must emit the ordering note
    assert "semantically" in result["note"].lower()


def test_get_replication_stability_uses_durations_raw(three_scale_lab):
    result = get_replication_stability(EXP, ResultReader())
    small_duckdb = result["partitions"]["small"]["duckdb"]
    assert small_duckdb["sample_count"] == 3
    assert small_duckdb["min_duration_seconds"] == 0.009
    assert small_duckdb["max_duration_seconds"] == 0.011
    assert small_duckdb["std_duration_seconds"] > 0
    assert small_duckdb["coefficient_of_variation"] is not None


def test_get_replication_stability_falls_back_when_raw_missing(tmp_path, monkeypatch):
    """Older fragments (no `durations_raw`) get sample_count=1 and std=0
    — the machine-readable signal that stability isn't measurable from
    what was stored."""
    results_dir = str(tmp_path / "results")
    experiments_dir = str(tmp_path / "experiments")
    config_archive = os.path.join(experiments_dir, "configs")
    os.makedirs(config_archive, exist_ok=True)
    _write_fragment(results_dir, EXP, "asset", "only", "duckdb", 0.5)  # no durations_raw
    with open(os.path.join(results_dir, EXP, f"metadata_{EXP}.json"), "w") as f:
        json.dump({"experiment_id": EXP, "timestamp": 1760000000.0}, f)
    import yaml
    with open(os.path.join(config_archive, f"config_{EXP}.yaml"), "w") as f:
        yaml.dump({"execution": {"test_suite": "x"}}, f)
    monkeypatch.setattr(reader_module, "RESULTS_DIR", results_dir)
    monkeypatch.setattr(reader_module, "EXPERIMENTS_DIR", experiments_dir)
    monkeypatch.setattr(reader_module, "CONFIG_ARCHIVE_DIR", config_archive)

    result = get_replication_stability(EXP, ResultReader())
    only = result["partitions"]["only"]["duckdb"]
    assert only["sample_count"] == 1
    assert only["std_duration_seconds"] == 0.0


def test_get_experiment_summary_includes_narrative_and_machine_readable(three_scale_lab):
    result = get_experiment_summary(EXP, ResultReader())
    assert result["experiment_id"] == EXP
    assert result["suite"] == "analytical_wall"
    assert sorted(result["engines"]) == ["duckdb", "postgres"]
    assert result["partitions"] == ["large", "medium", "small"]
    # Prose narrative for humans
    assert "duckdb" in result["narrative"]
    assert "postgres" in result["narrative"]
    assert "scaling" in result["narrative"]
    # Machine-readable structure preserved
    assert result["means"]["small"]["duckdb"]["mean_duration_seconds"] == 0.010
    assert "overall_ratio" in result["scaling"]["duckdb"]


# ---------------------------------------------------------------------------
# REST surface — must hit the same code path as the Python function
# ---------------------------------------------------------------------------

@pytest.fixture
def rest_client(three_scale_lab):
    return TestClient(create_app())


def test_rest_projection_means_matches_python(rest_client):
    py = get_means_by_partition(EXP, ResultReader())
    rest = rest_client.get(f"/v1/results/{EXP}/projections/means").json()
    # `computed_at` will differ by microseconds between the two calls
    py.pop("provenance", None)["computed_at"] if False else None
    py["provenance"].pop("computed_at")
    rest["provenance"].pop("computed_at")
    assert py == rest


def test_rest_projection_scaling_matches_python(rest_client):
    py = get_scaling_factor(EXP, ResultReader())
    rest = rest_client.get(f"/v1/results/{EXP}/projections/scaling").json()
    py["provenance"].pop("computed_at")
    rest["provenance"].pop("computed_at")
    assert py == rest


def test_rest_projection_stability_matches_python(rest_client):
    py = get_replication_stability(EXP, ResultReader())
    rest = rest_client.get(f"/v1/results/{EXP}/projections/stability").json()
    py["provenance"].pop("computed_at")
    rest["provenance"].pop("computed_at")
    assert py == rest


def test_rest_projection_summary_matches_python(rest_client):
    py = get_experiment_summary(EXP, ResultReader())
    rest = rest_client.get(f"/v1/results/{EXP}/projections/summary").json()
    py["provenance"].pop("computed_at")
    rest["provenance"].pop("computed_at")
    assert py == rest


def test_rest_projection_404_on_missing_experiment(rest_client):
    for path in ("means", "scaling", "stability", "summary"):
        resp = rest_client.get(f"/v1/results/deadbeef/projections/{path}")
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# CLI surface — same code path via the `sqlbench project` subcommand
# ---------------------------------------------------------------------------

def test_cli_project_dispatches_to_python_function(three_scale_lab, capsys):
    """CLI must produce byte-identical JSON to the Python function (modulo
    `computed_at`). Verified in-process to avoid subprocess startup cost."""
    from sql_benchmarks import cli

    py = get_means_by_partition(EXP, ResultReader())

    with patch.object(sys, "argv", ["sqlbench", "project", "means", EXP]):
        with pytest.raises(SystemExit) as exc_info:
            cli.main()
    assert exc_info.value.code == 0

    out = capsys.readouterr().out
    cli_result = json.loads(out)
    py["provenance"].pop("computed_at")
    cli_result["provenance"].pop("computed_at")
    assert cli_result == py


def test_cli_project_rejects_unknown_projection(three_scale_lab, capsys):
    from sql_benchmarks import cli

    with patch.object(sys, "argv", ["sqlbench", "project", "bogus", EXP]):
        with pytest.raises(SystemExit) as exc_info:
            cli.main()
    # argparse rejects at parse time with code 2
    assert exc_info.value.code == 2


def test_cli_project_returns_error_for_missing_experiment(three_scale_lab, capsys):
    from sql_benchmarks import cli

    with patch.object(sys, "argv", ["sqlbench", "project", "means", "deadbeef"]):
        with pytest.raises(SystemExit) as exc_info:
            cli.main()
    assert exc_info.value.code == 1
    err = capsys.readouterr().err
    assert "not found" in err


def test_cli_legacy_positional_invocation_still_dispatches_to_run(monkeypatch):
    """`sqlbench <target>` (no subcommand) must still route to _cmd_run —
    this is what `./run.sh` depends on."""
    from sql_benchmarks import cli

    calls = []
    monkeypatch.setattr(cli, "_cmd_run", lambda target, auto: calls.append((target, auto)) or 0)
    with patch.object(sys, "argv", ["sqlbench", "queue", "--auto"]):
        with pytest.raises(SystemExit) as exc_info:
            cli.main()
    assert exc_info.value.code == 0
    assert calls == [("queue", True)]


def test_get_means_by_benchmark_disaggregates(three_scale_lab):
    """Pooled projections average across benchmarks; this keeps them
    apart — the view null_logic/selectivity suites need."""
    from sql_benchmarks.api.logic.projections import get_means_by_benchmark
    result = get_means_by_benchmark(EXP, ResultReader())
    assert "duckdb_analytical" in result["benchmarks"]
    small = result["benchmarks"]["duckdb_analytical"]["small"]["duckdb"]
    assert small["sample_count"] == 3          # durations_raw, not pooled means
    assert abs(small["mean_duration_seconds"] - 0.010) < 1e-6
    assert small["std_duration_seconds"] > 0
    assert result["provenance"]["fragment_count"] == 6


def test_categorical_matrix_omits_scaling_and_surfaces_output_bytes_and_engine_params(
    tmp_path, monkeypatch
):
    """Factorial/categorical matrices (including tricky substrings like 'tinyint_col')
    must mark scaling applicable=False instead of emitting bogus alphabetical ratios,
    and must surface output_bytes, replication_count, tier, and engine_params."""
    import yaml
    from sql_benchmarks.api.logic.projections import (
        _semantic_sort_key,
        compare_two_experiments,
    )

    # Verify token-level size sorting: tiny < small < large < xlarge, and tinyint stays categorical
    assert _semantic_sort_key("tiny") < _semantic_sort_key("small")
    assert _semantic_sort_key("large") < _semantic_sort_key("xlarge")
    assert _semantic_sort_key("tinyint_col")[0] == 3

    results_dir = str(tmp_path / "results")
    experiments_dir = str(tmp_path / "experiments")
    config_archive = os.path.join(experiments_dir, "configs")
    os.makedirs(config_archive, exist_ok=True)

    def _write_write_frag(exp_id, part, dur, raw, out_bytes):
        frag_dir = os.path.join(results_dir, exp_id, "fragments")
        os.makedirs(frag_dir, exist_ok=True)
        payload = {
            "meta": {
                "timestamp": "2026-12-07T00:00:00",
                "experiment_id": exp_id,
                "dagster_run_id": "run-1",
                "engine": "dfv",
                "asset": f"e_{exp_id}__dfv_benchmark_variant_write",
                "partition": part,
            },
            "metrics": {
                "duration_seconds": dur,
                "replication_factor": len(raw),
                "durations_raw": raw,
                "output_bytes": out_bytes,
            },
            "parameters": {},
        }
        with open(os.path.join(frag_dir, f"e_{exp_id}__dfv_benchmark_variant_write__{part}.json"), "w") as fh:
            json.dump(payload, fh)

    base_id = "aaaa0001"
    cand_id = "bbbb0002"
    _write_write_frag(base_id, "snappy_rg64k_unshredded", 0.700, [0.69, 0.70, 0.71], 201326592)
    _write_write_frag(base_id, "zstd3_rg64k_sparse", 1.600, [1.58, 1.60, 1.62], 114189926)
    _write_write_frag(base_id, "tinyint_col", 1.100, [1.09, 1.10, 1.11], 120000000)

    _write_write_frag(cand_id, "zstd3_rg64k_sparse", 1.640, [1.62, 1.64, 1.66], 114189926)

    with open(os.path.join(results_dir, base_id, "experiment_config.yaml"), "w") as fh:
        yaml.dump({
            "meta": {"tier": "verified", "description": "Baseline fsync=false"},
            "execution": {"test_suite": "variant_write", "engine_params": {"dfv": {"fsync_output": False}}},
        }, fh)
    with open(os.path.join(results_dir, cand_id, "experiment_config.yaml"), "w") as fh:
        yaml.dump({
            "meta": {"tier": "verified", "description": "Candidate fsync=true"},
            "execution": {"test_suite": "variant_write", "engine_params": {"dfv": {"fsync_output": True}}},
        }, fh)

    monkeypatch.setattr(reader_module, "RESULTS_DIR", results_dir)
    monkeypatch.setattr(reader_module, "EXPERIMENTS_DIR", experiments_dir)
    monkeypatch.setattr(reader_module, "CONFIG_ARCHIVE_DIR", config_archive)

    rdr = ResultReader()
    scaling = get_scaling_factor(base_id, rdr)
    assert scaling["applicable"] is False
    assert scaling["axis_type"] == "categorical"
    assert scaling["engines"]["dfv"]["adjacent_ratios"] == []
    assert scaling["engines"]["dfv"]["overall_ratio"] is None

    summary = get_experiment_summary(base_id, rdr)
    assert summary["tier"] == "verified"
    assert summary["engine_params"] == {"dfv": {"fsync_output": False}}
    assert summary["scaling_applicable"] is False
    assert "scaling " not in summary["narrative"]
    assert "fsync_output" in summary["narrative"]
    assert "MiB" in summary["narrative"]
    cell = summary["means"]["zstd3_rg64k_sparse"]["dfv"]
    assert cell["replication_count"] == 3
    assert cell["output_bytes"] == 114189926

    diff = compare_two_experiments(base_id, cand_id, rdr)
    assert diff["baseline"]["engine_params"] == {"dfv": {"fsync_output": False}}
    assert diff["candidate"]["engine_params"] == {"dfv": {"fsync_output": True}}
    assert diff["overlapping_partitions"] == ["zstd3_rg64k_sparse"]
    assert set(diff["baseline_only_partitions"]) == {"snappy_rg64k_unshredded", "tinyint_col"}
    assert diff["candidate_only_partitions"] == []
    row = diff["comparisons"]["zstd3_rg64k_sparse"]["dfv"]
    assert row["delta_seconds"] == pytest.approx(0.04, abs=1e-6)
    assert row["delta_pct"] == pytest.approx(2.5, abs=0.01)
    assert row["output_bytes_delta"] == 0

    client = TestClient(create_app())
    resp = client.get(f"/v1/results/compare-experiments?baseline={base_id}&candidate={cand_id}")
    assert resp.status_code == 200
    rest_diff = resp.json()
    rest_diff["provenance"].pop("computed_at")
    diff["provenance"].pop("computed_at")
    assert rest_diff == diff

    # Invalid ID rejected with 400; missing ID rejected with 404
    assert client.get(f"/v1/results/compare-experiments?baseline=../bad&candidate={cand_id}").status_code == 400
    assert client.get(f"/v1/results/compare-experiments?baseline=deadbeef&candidate={cand_id}").status_code == 404
