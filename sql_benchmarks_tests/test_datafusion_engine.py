"""Unit, contract, CLI-backend, and live-worker tests for DataFusionEngine."""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from sql_benchmarks.constants import KNOWN_ENGINES
from sql_benchmarks.definitions import defs
from sql_benchmarks.plotting import ENGINE_DISPLAY
from sql_benchmarks.resources.base_engine import IBenchmarkEngine
from sql_benchmarks.resources.datafusion_client import (
    DataFusionClient,
    find_datafusion_binary,
    parse_memory_limit_bytes,
    validate_datafusion_params,
)
from sql_benchmarks.resources.datafusion_engine import DataFusionEngine
from sql_benchmarks.validation import _check_memory_limits_fit_host


def _write_sample_parquet(path: Path, n_rows: int = 200) -> Path:
    tbl = pa.table(
        {
            "id": list(range(n_rows)),
            "group_key": [f"g{i % 5}" for i in range(n_rows)],
            "val": [float(i * 2) for i in range(n_rows)],
        }
    )
    pq.write_table(tbl, path)
    return path


def _make_fake_cli(script_path: Path, body: str) -> str:
    script_path.write_text(f"#!{sys.executable}\n{body}\n", encoding="utf-8")
    script_path.chmod(script_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(script_path)


def test_datafusion_engine_contract_and_registration(tmp_path: Path) -> None:
    eng = DataFusionEngine(data_folder=str(tmp_path / "datafusion"))
    assert isinstance(eng, IBenchmarkEngine)
    assert eng.get_engine_name() == "datafusion"
    assert "datafusion" in KNOWN_ENGINES
    assert "datafusion" in ENGINE_DISPLAY
    assert "datafusion" in defs.resources


def test_datafusion_params_validation_and_memory_normalization() -> None:
    validated = validate_datafusion_params(
        {
            "target_partitions": 4,
            "batch_size": 4096,
            "pushdown_filters": True,
            "enable_page_index": True,
            "parquet_pruning": True,
            "allow_single_file_parallelism": False,
            "compression": "ZSTD(3)",
            "memory_limit": "1.5GB",
            "memory_pool": "Greedy",
        }
    )
    assert validated["target_partitions"] == 4
    assert validated["compression"] == "zstd(3)"
    assert validated["memory_limit"] == int(1.5 * 1024**3)
    assert validated["memory_pool"] == "greedy"
    assert parse_memory_limit_bytes("512MiB") == 512 * 1024**2

    with pytest.raises(ValueError, match="Unknown datafusion engine_param"):
        validate_datafusion_params({"bogus_knob": 1})
    with pytest.raises(ValueError, match="positive integer"):
        validate_datafusion_params({"target_partitions": True})
    with pytest.raises(ValueError, match="positive integer"):
        validate_datafusion_params({"batch_size": 0})
    with pytest.raises(ValueError, match="boolean"):
        validate_datafusion_params({"pushdown_filters": "true"})
    with pytest.raises(ValueError, match="invalid codec"):
        validate_datafusion_params({"compression": "lzma"})
    with pytest.raises(ValueError, match="Invalid datafusion memory_pool"):
        validate_datafusion_params({"memory_pool": "unbounded"})
    with pytest.raises(ValueError, match="Invalid datafusion memory_limit"):
        validate_datafusion_params({"memory_limit": "not_a_size"})
    with pytest.raises(ValueError, match="Invalid datafusion memory_limit"):
        validate_datafusion_params({"memory_limit": "10g"})
    with pytest.raises(ValueError, match="Invalid datafusion memory_limit"):
        validate_datafusion_params({"memory_limit": "999999999999B"})
    with pytest.raises(ValueError, match="memory size string"):
        validate_datafusion_params({"memory_limit": 1024**4})
    with pytest.raises(ValueError, match="memory size string"):
        validate_datafusion_params({"memory_limit": True})

    # Host RAM guard automatically protects datafusion.memory_limit
    with pytest.raises(ValueError, match="exceeds 50% of this host's physical RAM"):
        _check_memory_limits_fit_host(
            {"execution": {"matrix": {"datafusion.memory_limit": ["999TB"]}}},
            "test.yaml",
        )


def test_datafusion_cold_refusal_empty_sql_and_binary_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SB_DATAFUSION_BIN", raising=False)
    assert find_datafusion_binary(None) is None

    with pytest.raises(FileNotFoundError, match="not executable"):
        find_datafusion_binary(str(tmp_path / "missing_df_cli"))

    client = DataFusionClient(data_folder=str(tmp_path / "df"))
    with pytest.raises(NotImplementedError):
        client.run_query("SELECT 1", partition_key="p1", cold=True)
    with pytest.raises(ValueError, match="empty SQL"):
        client.run_query("   ", partition_key="p1", cold=False)


def test_datafusion_bulk_load_manifest_and_identifier_guard(tmp_path: Path) -> None:
    pq_path = _write_sample_parquet(tmp_path / "items_p1.parquet", n_rows=20)
    client = DataFusionClient(data_folder=str(tmp_path / "df_data"))

    with pytest.raises(ValueError, match="Invalid SQL table identifier"):
        client.bulk_load(str(pq_path), "items; DROP TABLE x", "p1")
    with pytest.raises(FileNotFoundError):
        client.bulk_load(str(tmp_path / "nonexistent.parquet"), "items_p1", "p1")

    client.bulk_load(str(pq_path), "items_p1", "p1")
    manifest = client._load_manifest("p1")
    assert manifest == {"items_p1": os.path.realpath(str(pq_path))}


def test_datafusion_cli_backend_flags_elapsed_rusage_and_errors(tmp_path: Path) -> None:
    pq_path = _write_sample_parquet(tmp_path / "items_p1.parquet", n_rows=25)
    args_capture = tmp_path / "captured_args.txt"
    sql_capture = tmp_path / "captured_sql.sql"

    ok_cli = _make_fake_cli(
        tmp_path / "fake_df_ok.py",
        f"""
import sys
from pathlib import Path
Path({str(args_capture)!r}).write_text("\\n".join(sys.argv[1:]), encoding="utf-8")
f_idx = sys.argv.index("-f")
Path({str(sql_capture)!r}).write_text(Path(sys.argv[f_idx + 1]).read_text(encoding="utf-8"), encoding="utf-8")
print("0 row(s) fetched.\\nElapsed 0.004 seconds.")
print("0 row(s) fetched.\\nElapsed 0.011 seconds.")
print("5 row(s) fetched.\\nElapsed 0.042 seconds.")
""",
    )

    eng = DataFusionEngine(
        data_folder=str(tmp_path / "df_cli"),
        datafusion_binary=ok_cli,
    )
    eng.bulk_load(str(pq_path), "items_p1", "p1")
    dur = eng.run_query(
        "SELECT group_key, COUNT(*) FROM items_p1 GROUP BY group_key",
        partition_key="p1",
        engine_params={
            "target_partitions": 2,
            "pushdown_filters": True,
            "memory_limit": "512MiB",
        },
    )
    assert dur == pytest.approx(0.042)
    metrics = eng.get_last_run_metrics("p1")
    assert metrics["backend"] == "cli"
    assert metrics["init_seconds"] == pytest.approx(0.015)
    assert metrics["peak_rss_bytes"] > 0

    argv_lines = args_capture.read_text(encoding="utf-8").splitlines()
    assert "--memory-limit" in argv_lines
    assert f"{512 * 1024**2}b" in argv_lines
    assert "--mem-pool-type" in argv_lines
    assert "fair" in argv_lines

    sql_text = sql_capture.read_text(encoding="utf-8")
    assert "SET datafusion.execution.target_partitions = 2;" in sql_text
    assert "SET datafusion.execution.parquet.pushdown_filters = true;" in sql_text
    assert "CREATE EXTERNAL TABLE IF NOT EXISTS items_p1 STORED AS PARQUET LOCATION" in sql_text
    assert sql_text.strip().endswith("GROUP BY group_key;")

    # Resources exhausted (OOM under memory_limit) -> clean DNF (None)
    oom_cli = _make_fake_cli(
        tmp_path / "fake_df_oom.py",
        'import sys; print("Resources exhausted: Failed to allocate additional 4096 bytes", file=sys.stderr); sys.exit(1)',
    )
    eng_oom = DataFusionEngine(data_folder=str(tmp_path / "df_cli"), datafusion_binary=oom_cli)
    assert eng_oom.run_query("SELECT * FROM items_p1", partition_key="p1") is None

    # Unexplained crash (no DataFusion error marker) -> RuntimeError
    crash_cli = _make_fake_cli(
        tmp_path / "fake_df_crash.py",
        'import sys; print("segmentation fault", file=sys.stderr); sys.exit(139)',
    )
    eng_crash = DataFusionEngine(data_folder=str(tmp_path / "df_cli"), datafusion_binary=crash_cli)
    with pytest.raises(RuntimeError, match="exited with code 139"):
        eng_crash.run_query("SELECT * FROM items_p1", partition_key="p1")


def test_datafusion_live_isolated_worker_query_and_memory_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end live test of DataFusionEngine via isolated uv worker (datafusion==56.0.0)."""
    import shutil
    from sql_benchmarks.resources.duckdb_version_client import _find_uv_bin

    if not shutil.which("uv") and _find_uv_bin() == "uv":
        pytest.skip("uv binary not available on system PATH")

    monkeypatch.delenv("SB_DATAFUSION_BIN", raising=False)
    pq_path = _write_sample_parquet(tmp_path / "items_p1.parquet", n_rows=500)

    eng = DataFusionEngine(data_folder=str(tmp_path / "df_live"))
    eng.bulk_load(filepath=str(pq_path), table_name="items_p1", partition_key="p1")

    dur = eng.run_query(
        "SELECT group_key, COUNT(*) AS cnt, SUM(val) AS total FROM items_p1 GROUP BY group_key ORDER BY group_key;",
        partition_key="p1",
        engine_params={
            "target_partitions": 2,
            "pushdown_filters": True,
            "memory_limit": "128MB",
            "memory_pool": "fair",
        },
    )
    assert dur is not None and dur >= 0.0
    m = eng.get_last_run_metrics("p1")
    assert m["backend"] == "python"
    assert m["row_count"] == 5
    assert m["peak_rss_bytes"] > 0
    assert m["init_seconds"] >= 0.0
    assert m["datafusion_version"] == "56.0.0"

    # Invalid table reference -> clean DNF (None), not uncaught exception
    dnf_res = eng.run_query("SELECT * FROM nonexistent_table_xyz;", partition_key="p1")
    assert dnf_res is None
