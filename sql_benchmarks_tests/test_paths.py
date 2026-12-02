import pytest

from sql_benchmarks.utils.paths import safe_join


def test_safe_join_allows_relative_children(tmp_path):
    result = safe_join(tmp_path, "staging", "orders_p1.parquet")
    assert result == str(tmp_path / "staging" / "orders_p1.parquet")


def test_safe_join_blocks_dotdot_escape(tmp_path):
    with pytest.raises(ValueError, match="escapes base directory"):
        safe_join(tmp_path, "..", "outside.txt")


def test_safe_join_blocks_absolute_override(tmp_path):
    with pytest.raises(ValueError, match="escapes base directory"):
        safe_join(tmp_path, "/etc/passwd")


def test_safe_join_blocks_nested_dotdot_escape(tmp_path):
    with pytest.raises(ValueError, match="escapes base directory"):
        safe_join(tmp_path, "a", "..", "..", "escape.duckdb")


def test_result_reader_refuses_traversal():
    from sql_benchmarks.api.data.reader import ResultReader

    reader = ResultReader()
    for bad_id in ("../configs", "../../etc", "/etc/passwd"):
        assert reader.results_exist(bad_id) is False
        assert reader.get_metadata(bad_id) is None
        assert reader.get_config(bad_id) is None
        assert reader.get_fragments(bad_id) == []
        assert reader.has_csv(bad_id) is False
        assert reader.has_dashboard(bad_id) is False
        assert reader.is_queued(bad_id) is False
        assert reader.is_complete(bad_id) is False
