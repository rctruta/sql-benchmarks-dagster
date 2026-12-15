"""Unit and contract tests for DfvEngine, DfvClient, passthrough Parquet loader,
Variant data_quality fallback, and the variant_write_matrix YAML contract."""
from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

from sql_benchmarks.config_loader import ConfigLoader
from sql_benchmarks.plugins.data_sources import passthrough_parquet_loader
from sql_benchmarks.resources.dfv import DfvEngine
from sql_benchmarks.resources.dfv_client import (
    DfvClient,
    _parse_last_elapsed_seconds,
    find_dfv_binary,
)


def _make_fake_dfv(tmp_path: Path, body: str) -> str:
    script = tmp_path / "fake_dfv.sh"
    script.write_text("#!/usr/bin/env bash\nset -euo pipefail\n" + body + "\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return str(script)


def _write_sample_parquet(path: Path, rows: int = 5) -> None:
    tbl = pa.table({"id": list(range(rows)), "val": [f"v{i}" for i in range(rows)]})
    pq.write_table(tbl, path)


def test_dfv_build_script_orders_settings_tables_and_query(tmp_path: Path) -> None:
    parquet_file = tmp_path / "in.parquet"
    _write_sample_parquet(parquet_file)

    client = DfvClient(data_folder=str(tmp_path / "dfv_meta"))
    client.bulk_load(str(parquet_file), "bluesky_p1", "p1")

    script, fsync_flag = client.build_script(
        "SELECT count(*) FROM bluesky_p1",
        partition_key="p1",
        engine_params={
            "compression": "zstd(3)",
            "max_row_group_size": 65536,
            "target_partitions": 4,
            "pushdown_filters": True,
            "fsync_output": True,
        },
    )
    assert fsync_flag is True
    lines = script.strip().splitlines()
    assert lines[0] == "SET datafusion.execution.parquet.compression = 'zstd(3)';"
    assert lines[1] == "SET datafusion.execution.parquet.max_row_group_size = 65536;"
    assert lines[2] == "SET datafusion.execution.parquet.pushdown_filters = true;"
    assert lines[3] == "SET datafusion.execution.target_partitions = 4;"
    assert "CREATE EXTERNAL TABLE IF NOT EXISTS bluesky_p1 STORED AS PARQUET LOCATION" in lines[4]
    assert lines[5] == "SELECT count(*) FROM bluesky_p1;"


def test_dfv_rejects_unknown_or_invalid_engine_params(tmp_path: Path) -> None:
    client = DfvClient(data_folder=str(tmp_path / "dfv_meta"))
    with pytest.raises(ValueError, match="Unknown dfv engine_param"):
        client.build_script("SELECT 1", "p1", {"not_a_real_setting": 1})
    with pytest.raises(ValueError, match="positive integer"):
        client.build_script("SELECT 1", "p1", {"max_row_group_size": -1})
    with pytest.raises(ValueError, match="positive integer"):
        client.build_script("SELECT 1", "p1", {"target_partitions": True})
    with pytest.raises(ValueError, match="invalid codec"):
        client.build_script("SELECT 1", "p1", {"compression": "snappy; DROP TABLE x"})
    with pytest.raises(ValueError, match="boolean"):
        client.build_script("SELECT 1", "p1", {"fsync_output": "yes"})


def test_dfv_refuses_cold_true(tmp_path: Path) -> None:
    client = DfvClient(data_folder=str(tmp_path / "dfv_meta"))
    with pytest.raises(NotImplementedError):
        client.run_query("SELECT 1", "p1", cold=True)


def test_dfv_detects_silent_exit_zero_statement_error(tmp_path: Path) -> None:
    """dfv exits 0 even after printing a SQL/DataFusion error; client must catch it."""
    fake_dfv = _make_fake_dfv(
        tmp_path,
        'echo "Error: DataFusion error: SQL error: ParserError" >&2; exit 0',
    )
    client = DfvClient(data_folder=str(tmp_path / "dfv_meta"), dfv_binary=fake_dfv)
    result = client.run_query("SELECT bad_syntax", "p1", cold=False)
    assert result is None


def test_dfv_raises_when_copy_output_missing(tmp_path: Path) -> None:
    fake_dfv = _make_fake_dfv(tmp_path, 'echo "1 row(s) fetched."')
    out_file = tmp_path / "out" / "missing.parquet"
    client = DfvClient(data_folder=str(tmp_path / "dfv_meta"), dfv_binary=fake_dfv)
    with pytest.raises(RuntimeError, match="expected COPY output is missing"):
        client.run_query(
            f"COPY t TO '{out_file}' STORED AS PARQUET;",
            "p1",
            cold=False,
        )


def test_dfv_runs_copy_and_fsyncs_output(tmp_path: Path) -> None:
    out_file = tmp_path / "nested" / "written.parquet"
    fake_dfv = _make_fake_dfv(
        tmp_path,
        f'printf "PAR1fake" > "{out_file}"; echo "1 row(s) fetched."',
    )
    engine = DfvEngine(data_folder=str(tmp_path / "dfv_meta"), dfv_binary=fake_dfv)
    duration = engine.run_query(
        sql=f"COPY t TO '{out_file}' STORED AS PARQUET;",
        partition_key="p1",
        engine_params={"compression": "snappy", "fsync_output": True},
    )
    assert duration is not None and duration >= 0.0
    assert out_file.is_file()


def test_find_dfv_binary_missing_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SB_DFV_BIN", raising=False)
    monkeypatch.setattr("shutil.which", lambda _: None)
    with pytest.raises(FileNotFoundError, match="SB_DFV_BIN"):
        find_dfv_binary(None)


def test_passthrough_parquet_loader_preserves_bytes_and_expands_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "source_variant.parquet"
    _write_sample_parquet(src, rows=12)
    dst = tmp_path / "staging" / "bluesky_p1.parquet"
    monkeypatch.setenv("TEST_VARIANT_SRC", str(src))

    ctx = SimpleNamespace(
        partition_key="p1",
        log=SimpleNamespace(info=lambda *a, **k: None),
    )
    res = passthrough_parquet_loader.generate(
        context=ctx,
        params={},
        table_name="bluesky",
        target_path=str(dst),
        dataset_config={"paths": {"bluesky": "${TEST_VARIANT_SRC}"}},
    )
    assert dst.exists()
    assert dst.read_bytes() == src.read_bytes()
    assert res.metadata["row_count"].value == 12


def test_variant_write_matrix_yaml_validates_and_sparse_json_is_valid() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    yaml_path = repo_root / "sql_benchmarks" / "experiments" / "queue" / "variant_write_matrix.yaml"
    loader = ConfigLoader(config_path=str(yaml_path))
    assert len(loader.partition_keys) == 18  # 3 shredding x 3 compression x 2 row-group sizes

    # Verify the sparse OPTIONS clause contains valid JSON with camelCase "createdAt"
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    sparse_opt = raw["definitions"]["shredding"]["sparse"]
    m = re.search(r"'variant\.shredding'\s+'(.+)'\)", sparse_opt)
    assert m is not None, f"Could not extract JSON payload from {sparse_opt!r}"
    parsed = json.loads(m.group(1))
    assert '"createdAt" VARCHAR' in parsed["data"]


def test_dfv_resolves_relative_copy_target_against_workdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workdir = tmp_path / "repo_root"
    workdir.mkdir()
    other_cwd = tmp_path / "elsewhere"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)

    fake_dfv = _make_fake_dfv(
        tmp_path,
        'printf "PAR1ok" > "rel_out/cell.parquet"; echo "1 row(s) fetched."',
    )
    client = DfvClient(
        data_folder=str(tmp_path / "dfv_meta"),
        dfv_binary=fake_dfv,
        workdir=str(workdir),
    )
    duration = client.run_query(
        "COPY t TO 'rel_out/cell.parquet' STORED AS PARQUET;",
        "p1",
        cold=False,
    )
    assert duration is not None and duration >= 0.0
    assert (workdir / "rel_out" / "cell.parquet").is_file()
    assert not (other_cwd / "rel_out" / "cell.parquet").exists()


def test_data_quality_falls_back_to_pyarrow_on_variant_compute_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import polars as pl
    from dagster import build_asset_context
    from sql_benchmarks.assets import data_quality

    staging = tmp_path / "staging"
    staging.mkdir()
    results = tmp_path / "results"
    results.mkdir()
    pfile = staging / "bluesky_p1.parquet"
    _write_sample_parquet(pfile, rows=7)

    monkeypatch.setattr(data_quality, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(data_quality, "RESULTS_DIR", str(results))
    monkeypatch.setattr(
        data_quality,
        "load_context",
        lambda: {"meta": {"experiment_id": "exp_var"}, "table_defs": {"bluesky": {}}},
    )

    def _raise_variant_err(_path):
        raise pl.exceptions.ComputeError(
            "parquet: File out of specification: LogicalType union has no variant set"
        )

    monkeypatch.setattr(data_quality.pl, "read_parquet", _raise_variant_err)

    asset_fn = data_quality.make_quality_asset("bluesky")
    ctx = build_asset_context(partition_key="p1")
    out = asset_fn(ctx)
    stats_path = Path(out.value)
    assert stats_path.is_file()
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    assert stats["rows"] == 7
    assert stats["profile_backend"] == "pyarrow_footer_metadata"
    assert set(stats["columns"].keys()) == {"id", "val"}


def test_dfv_captures_output_bytes_and_resets_on_read_query(tmp_path: Path) -> None:
    out_file = tmp_path / "written.parquet"
    fake_dfv = _make_fake_dfv(
        tmp_path,
        f'if grep -q "COPY" "$2"; then printf "PAR1abcdef" > "{out_file}"; fi; echo "1 row(s) fetched."',
    )
    engine = DfvEngine(data_folder=str(tmp_path / "dfv_meta"), dfv_binary=fake_dfv)

    write_dur = engine.run_query(f"COPY t TO '{out_file}' STORED AS PARQUET;", "p_write")
    assert write_dur is not None and write_dur >= 0.0
    write_metrics = engine.get_last_run_metrics("p_write")
    assert write_metrics["output_bytes"] == 10
    assert write_metrics.get("peak_rss_bytes", 0) > 0

    read_dur = engine.run_query("SELECT 1;", "p_write")
    assert read_dur is not None and read_dur >= 0.0
    read_metrics = engine.get_last_run_metrics("p_write")
    assert "output_bytes" not in read_metrics
    assert read_metrics.get("peak_rss_bytes", 0) > 0


def test_write_fragment_and_reporting_surface_output_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sql_benchmarks.assets import benchmark_factory, reporting

    monkeypatch.setattr(benchmark_factory, "RESULTS_DIR", str(tmp_path))
    monkeypatch.setattr(reporting, "RESULTS_DIR", str(tmp_path))

    benchmark_factory.write_benchmark_fragment(
        experiment_id="exp_outb",
        run_id="run-1",
        engine="dfv",
        asset_name="dfv_benchmark_variant_write",
        pk="zstd3_rg256k_sparse",
        durations=[1.6, 1.7],
        params={"shredding": "sparse"},
        extra_metrics={"output_bytes": 112254887},
    )
    (rec,) = reporting.parse_fragments_to_records("exp_outb")
    assert rec["Output_Bytes"] == 112254887
    assert rec["Partition"] == "zstd3_rg256k_sparse"


def test_duckdb_external_parquet_creates_view_not_table(tmp_path: Path) -> None:
    import duckdb
    import subprocess
    import sys
    from sql_benchmarks.resources.duckdb_client import DuckDBClient

    pq_file = tmp_path / "ext.parquet"
    _write_sample_parquet(pq_file, rows=6)

    # 1. Direct DuckDBClient
    client = DuckDBClient(data_folder=str(tmp_path / "duck_direct"))
    client.bulk_load(
        filepath=str(pq_file),
        target_table_name="ext_tbl",
        partition_key="p1",
        table_def={"external_parquet": True},
    )
    with duckdb.connect(client._get_db_path("p1"), read_only=True) as con:
        ttype = con.execute(
            "SELECT table_type FROM information_schema.tables WHERE table_name = 'ext_tbl'"
        ).fetchone()[0]
        cnt = con.execute("SELECT COUNT(*) FROM ext_tbl").fetchone()[0]
    assert ttype == "VIEW"
    assert cnt == 6

    # 2. Versioned worker CLI (--external-parquet)
    worker_db = tmp_path / "duck_worker" / "bench.duckdb"
    res = subprocess.run(
        [
            sys.executable,
            "-m",
            "sql_benchmarks.resources.duckdb_worker",
            "bulk_load",
            "--db-path",
            str(worker_db),
            "--table-name",
            "ext_tbl",
            "--filepath",
            str(pq_file),
            "--external-parquet",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(res.stdout.strip())["status"] == "ok"
    with duckdb.connect(str(worker_db), read_only=True) as con:
        ttype = con.execute(
            "SELECT table_type FROM information_schema.tables WHERE table_name = 'ext_tbl'"
        ).fetchone()[0]
        cnt = con.execute("SELECT COUNT(*) FROM ext_tbl").fetchone()[0]
    assert ttype == "VIEW"
    assert cnt == 6


def test_variant_read_suite_and_matrix_yaml_validate() -> None:
    import yaml
    from sql_benchmarks.config_loader import ConfigLoader
    from sql_benchmarks.constants import EXPERIMENTS_DIR, SQL_DIR
    from sql_benchmarks.utils.common import get_tables_used_in_sql

    for dialect in ("dfv", "duckdb"):
        for idx in range(1, 8):
            sql_path = Path(SQL_DIR) / "variant_read" / dialect / f"q{idx}.sql"
            assert sql_path.is_file(), f"Missing {sql_path}"
            tables, _raw = get_tables_used_in_sql(str(sql_path), {"bluesky"})
            assert tables == ["bluesky"], f"{sql_path} did not reference bluesky_table"

    yaml_path = Path(EXPERIMENTS_DIR) / "queue" / "variant_read_matrix.yaml"
    cfg = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    loader = ConfigLoader(str(yaml_path))
    assert len(loader.scenario_config) == 18
    assert cfg["execution"]["engines"] == ["dfv", "duckdb_1_5", "duckdb_2_0"]
    assert cfg["dataset"]["tables"]["bluesky"]["external_parquet"] is True


def test_parse_last_elapsed_seconds_handles_multistatement_crlf_zero_and_tables() -> None:
    stdout = (
        "dfv (DataFusion Variant CLI) v0.1.0\r\n"
        "0 row(s) fetched. \r\n"
        "Elapsed 0.002 seconds.\r\n"
        "0 row(s) fetched. \r\n"
        "Elapsed 0.041 seconds.\r\n"
        "+--------------------------+\r\n"
        "| msg                      |\r\n"
        "+--------------------------+\r\n"
        "| Elapsed 9.999 seconds.   |\r\n"
        "+--------------------------+\r\n"
        "1 row(s) fetched. \r\n"
        "Elapsed 0.128 seconds.\r\n"
    )
    assert _parse_last_elapsed_seconds(stdout) == pytest.approx(0.128, abs=1e-9)
    assert _parse_last_elapsed_seconds("0 row(s) fetched.\nElapsed 0.000 seconds.\n") == 0.0
    assert _parse_last_elapsed_seconds("| Elapsed 9.999 seconds. |\n") is None
    assert _parse_last_elapsed_seconds("") is None


def test_dfv_run_query_uses_last_elapsed_over_wall_time(tmp_path: Path) -> None:
    fake_dfv = _make_fake_dfv(
        tmp_path,
        'printf "0 row(s) fetched.\\nElapsed 0.041 seconds.\\n3 row(s) fetched.\\nElapsed 1.234 seconds.\\n"',
    )
    client = DfvClient(data_folder=str(tmp_path / "dfv_meta"), dfv_binary=fake_dfv)
    duration = client.run_query("SELECT 1", "p1", cold=False)
    assert duration == pytest.approx(1.234, abs=1e-9)


def test_dfv_run_query_zero_elapsed_does_not_fallback_to_wall_time(tmp_path: Path) -> None:
    fake_dfv = _make_fake_dfv(
        tmp_path,
        'printf "1 row(s) fetched.\\nElapsed 0.000 seconds.\\n"',
    )
    client = DfvClient(data_folder=str(tmp_path / "dfv_meta"), dfv_binary=fake_dfv)
    duration = client.run_query("SELECT 1", "p1", cold=False)
    assert duration == 0.0


def test_dfv_run_query_adds_measured_fsync_delta_onto_elapsed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sql_benchmarks.resources.dfv_client as dfv_client_mod

    out_file = tmp_path / "out.parquet"
    fake_dfv = _make_fake_dfv(
        tmp_path,
        f'printf "PAR1ok" > "{out_file}"; printf "1 row(s) fetched.\\nElapsed 2.500 seconds.\\n"',
    )
    # Deterministic perf_counter ticks: t0=10.0, t_after_proc=10.3, t_end=10.35 -> fsync=0.05s
    ticks = iter([10.0, 10.3, 10.35])
    monkeypatch.setattr(dfv_client_mod.time, "perf_counter", lambda: next(ticks))

    client = DfvClient(data_folder=str(tmp_path / "dfv_meta"), dfv_binary=fake_dfv)
    duration = client.run_query(
        f"COPY t TO '{out_file}' STORED AS PARQUET;",
        "p1",
        engine_params={"fsync_output": True},
        cold=False,
    )
    assert duration == pytest.approx(2.55, abs=1e-9)


def test_dfv_run_query_falls_back_to_wall_time_without_elapsed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sql_benchmarks.resources.dfv_client as dfv_client_mod

    fake_dfv = _make_fake_dfv(tmp_path, 'echo "1 row(s) fetched."')
    ticks = iter([100.0, 100.42, 100.42])
    monkeypatch.setattr(dfv_client_mod.time, "perf_counter", lambda: next(ticks))

    client = DfvClient(data_folder=str(tmp_path / "dfv_meta"), dfv_binary=fake_dfv)
    duration = client.run_query("SELECT 1", "p1", cold=False)
    assert duration == pytest.approx(0.42, abs=1e-9)
