"""Unit tests for ``sql_benchmarks.utils.cloud_bench``."""

from __future__ import annotations

import pathlib

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from sql_benchmarks.utils.cloud_bench import (
    build_mirrored_abba_schedule,
    drop_linux_page_caches,
    inspect_parquet_layout,
    is_s3_uri,
    parse_dfv_explain_metrics,
    parse_s3_uri,
    read_process_vmhwm_mb,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


class TestS3UriParsing:
    def test_valid_s3_uri(self) -> None:
        assert is_s3_uri("s3://example-bucket/study_a/file.parquet") is True
        bucket, key = parse_s3_uri("s3://example-bucket/study_a/file.parquet")
        assert bucket == "example-bucket"
        assert key == "study_a/file.parquet"

    @pytest.mark.parametrize(
        "bad_uri",
        [
            "https://example-bucket.s3.us-east-1.amazonaws.com/file.parquet",
            "s3://example-bucket",
            "s3://example-bucket/",
            "s3:///only-key.parquet",
            "/local/path/file.parquet",
            "",
        ],
    )
    def test_rejects_invalid_s3_uris(self, bad_uri: str) -> None:
        assert is_s3_uri(bad_uri) is False
        with pytest.raises(ValueError, match=r"Expected s3://<bucket>/<key>"):
            parse_s3_uri(bad_uri)


class TestParquetLayoutAudit:
    def test_inspect_parquet_layout_counts_row_groups_and_footer(self, tmp_path: pathlib.Path) -> None:
        table = pa.table({"id": list(range(250)), "val": [f"row-{i}" for i in range(250)]})
        out = tmp_path / "sample.parquet"
        pq.write_table(table, out, row_group_size=100, compression="zstd")

        audit = inspect_parquet_layout(out)
        assert audit["filename"] == "sample.parquet"
        assert audit["num_rows"] == 250
        assert audit["num_columns"] == 2
        assert audit["num_row_groups"] == 3
        assert audit["min_rows_per_rg"] == 50
        assert audit["max_rows_per_rg"] == 100
        assert audit["footer_bytes"] > 0
        assert audit["footer_kib"] > 0
        assert audit["file_bytes"] == out.stat().st_size
        assert audit["column_names"] == ["id", "val"]


class TestProcessVmHwm:
    def test_reads_linux_vmhwm_when_present(self, tmp_path: pathlib.Path) -> None:
        mock_status = tmp_path / "status"
        mock_status.write_text(
            "Name:\tpython3\nVmPeak:\t2048000 kB\nVmHWM:\t524288 kB\nVmRSS:\t262144 kB\n",
            encoding="utf-8",
        )
        assert read_process_vmhwm_mb(mock_status) == 512.0

    def test_falls_back_when_status_missing(self, tmp_path: pathlib.Path) -> None:
        rss_mb = read_process_vmhwm_mb(tmp_path / "does_not_exist")
        assert rss_mb > 0.0


class TestDropLinuxPageCaches:
    def test_dry_run_never_executes_eviction(self) -> None:
        res = drop_linux_page_caches(dry_run=True)
        assert res["dropped"] is False
        assert "platform" in res


class TestExplainAnalyzeParser:
    def test_parses_sealed_04495d5c_explain_16m_rg1m_q1(self) -> None:
        explain_path = (
            REPO_ROOT
            / "sql_benchmarks"
            / "experiments"
            / "results"
            / "04495d5c"
            / "explain"
            / "dfv__q1__s3_same_region_rg1m_16m.txt"
        )
        assert explain_path.exists(), f"Missing sealed explain artifact: {explain_path}"
        metrics = parse_dfv_explain_metrics(explain_path.read_text(encoding="utf-8"))
        assert metrics["found_scan"] is True
        assert metrics["projection"] == ["data"]
        assert metrics["bytes_scanned_mb"] == 1671.4
        assert metrics["output_bytes_gb"] == 17.3
        assert metrics["output_rows"] == 16_000_000
        assert metrics["output_rows_skew_pct"] == 1.86
        assert metrics["scan_efficiency_pct"] == 99.93

    def test_returns_not_found_on_empty_plan(self) -> None:
        assert parse_dfv_explain_metrics("ProjectionExec: expr=[a@0]") == {"found_scan": False}


class TestMirroredAbbaSchedule:
    def test_two_engine_abba_exact_symmetry(self) -> None:
        sched = build_mirrored_abba_schedule(["dfv", "duckdb"], replications=4)
        assert sched == [
            ["dfv", "duckdb"],
            ["duckdb", "dfv"],
            ["duckdb", "dfv"],
            ["dfv", "duckdb"],
        ]

    def test_multi_lane_mirrored_symmetry(self) -> None:
        lanes = ["df_64k", "df_256k", "df_1m", "ddb_64k", "ddb_256k", "ddb_1m", "lance"]
        sched = build_mirrored_abba_schedule(lanes, replications=14)
        # For n = 2*k rounds, every lane appears in every position exactly twice.
        pos_sums = {lane: 0 for lane in lanes}
        for round_order in sched:
            assert len(round_order) == len(lanes)
            assert set(round_order) == set(lanes)
            for idx, lane in enumerate(round_order):
                pos_sums[lane] += idx
        assert len(set(pos_sums.values())) == 1

    def test_rejects_empty_items_or_zero_reps(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            build_mirrored_abba_schedule([], replications=2)
        with pytest.raises(ValueError, match=">= 1"):
            build_mirrored_abba_schedule(["a"], replications=0)
