"""The MCP server must be useful with nothing else running.

Written after noticing every tool proxied http://localhost:8000, so a freshly
installed server could not answer a single question until the user also started
a REST API. Nine of the ten tools are backed by pure filesystem readers, so the
network hop was overhead inherited from the API layer.
"""
import asyncio

import pytest

from sql_benchmarks.mcp import server


def _call(tool, *a, **kw):
    """FastMCP wraps tools; reach the underlying coroutine either way."""
    fn = getattr(tool, "fn", tool)
    return asyncio.run(fn(*a, **kw))


def test_read_tools_work_with_no_api_running():
    """The whole point: no server, no port, still answers."""
    assert server.API_BASE is None, "test assumes SB_API_BASE is unset"
    out = _call(server.list_categories)
    assert "categories" in out and out["categories"], out


def test_engines_come_from_the_filesystem():
    out = _call(server.list_engines)
    names = {e["name"] for e in out["engines"]}
    assert "duckdb" in names, names
    assert "dfv" in names, names


def test_mcp_exposes_published_verify_and_readme_tools():
    pub = _call(server.list_published_capsules, "columnar", "variant_write", "dfv", "verified", True)
    ids = {c["experiment_id"] for c in pub["capsules"]}
    assert "da65c7db" in ids, ids
    assert "b833cf71" in ids, ids
    first = pub["capsules"][0]
    assert first["created_at"] and first["tier"] == "verified"
    assert first["tracked_in_git"] is True
    assert "engine_params" in first

    ver = _call(server.verify_capsule, "da65c7db")
    assert ver["valid"] is True and ver["integrity_ok"] is True, ver

    card = _call(server.get_capsule_readme, "da65c7db")
    assert card["source"] == "sealed"
    assert "# Parquet Variant Write Matrix" in card["markdown"]

    ab = _call(server.compare_experiments, "da65c7db", "b833cf71")
    assert set(ab["overlapping_partitions"]) == {
        "zstd3_rg64k_envelope",
        "zstd3_rg64k_sparse",
        "zstd3_rg64k_unshredded",
    }
    assert ab["baseline"]["engine_params"] == {"dfv": {"fsync_output": False}}
    assert ab["candidate"]["engine_params"] == {"dfv": {"fsync_output": True}}
    assert ab["comparisons"]["zstd3_rg64k_sparse"]["dfv"]["baseline_output_bytes"] > 0


def test_submit_refuses_rather_than_silently_losing_the_run():
    """In-process, a BackgroundTask would block for the entire experiment and
    die with this server. Refusing is honest; pretending to submit is not."""
    out = _call(server.submit_experiment, "meta:\n  name: x\n")
    assert "error" in out
    assert "requires a running REST API" in out["error"]
    assert "fix" in out and "SB_API_BASE" in out["fix"], "must say how to fix it"


def test_api_base_is_not_defaulted_to_localhost():
    """A default of http://localhost:8000 is what made the server look broken
    on a clean install -- it silently pointed at a port nobody was serving."""
    import inspect
    src = inspect.getsource(server)
    assert 'os.getenv("SB_API_BASE")' in src
    assert 'os.getenv("SB_API_BASE", "http://localhost:8000")' not in src


def test_rejects_invalid_or_traversal_experiment_id_and_template_name():
    for bad_id in ("../experiments", "1234", "ABCDEF12", "deadbeef/../../x", ""):
        res_a = _call(server.analyze_experiment, bad_id, "summary")
        assert "error" in res_a and "Invalid experiment_id" in res_a["error"]
        res_s = _call(server.get_experiment_status, bad_id)
        assert "error" in res_s and "Invalid experiment_id" in res_s["error"]
        res_v = _call(server.verify_capsule, bad_id)
        assert "error" in res_v and "Invalid experiment_id" in res_v["error"]
        res_r = _call(server.get_capsule_readme, bad_id)
        assert "error" in res_r and "Invalid experiment_id" in res_r["error"]
        res_c1 = _call(server.compare_experiments, bad_id, "da65c7db")
        assert "error" in res_c1 and "Invalid experiment_id" in res_c1["error"]
        res_c2 = _call(server.compare_experiments, "da65c7db", bad_id)
        assert "error" in res_c2 and "Invalid experiment_id" in res_c2["error"]
        res_p1 = _call(server.plot_capsule, bad_id)
        assert "error" in res_p1 and "Invalid experiment_id" in res_p1["error"]
        res_p2 = _call(server.plot_capsule, "da65c7db", compare_with_id=bad_id)
        assert "error" in res_p2 and "Invalid experiment_id" in res_p2["error"]

    for bad_name in ("../../etc/passwd", "a/b", "foo?bar=1", "..", ""):
        res_t = _call(server.get_template, bad_name)
        assert "error" in res_t and "Invalid template name" in res_t["error"]


def test_remote_get_closes_async_client_and_handles_non_json_error(monkeypatch):
    closed = []

    class _FakeResponse:
        status_code = 502

        def json(self):
            raise ValueError("not json")

    class _FakeAsyncClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            closed.append(True)

        async def get(self, path, params=None):
            return _FakeResponse()

    monkeypatch.setattr(server, "API_BASE", "http://example.invalid:8000")
    monkeypatch.setattr(server.httpx, "AsyncClient", _FakeAsyncClient)

    out = _call(server.list_categories)
    assert closed == [True], "Remote httpx.AsyncClient must be closed via async with"
    assert "error" in out and out["status_code"] == 502


def test_mcp_plot_capsule_returns_in_memory_png_single_and_compare():
    from fastmcp.utilities.types import Image

    single = _call(server.plot_capsule, "1776d796")
    assert isinstance(single, Image), single
    assert single.data[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(single.data) > 4_000

    overlay = _call(
        server.plot_capsule,
        "014fb8f6",
        compare_with_id="75e5b5b8",
        partition="snappy_rg64k_sparse",
    )
    assert isinstance(overlay, Image), overlay
    assert overlay.data[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(overlay.data) > 4_000

    bad_kind = _call(server.plot_capsule, "1776d796", kind="pie")
    assert isinstance(bad_kind, dict) and "error" in bad_kind
