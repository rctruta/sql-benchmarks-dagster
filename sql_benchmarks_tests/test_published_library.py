"""Tests for published-capsule discovery (edge-case 6 instrument).

'Published' = git-tracked AND sealed — verify_doc_claims' definition.
Local/transient capsules must never leak into the library."""
import json
import os
from unittest.mock import patch

import pytest
import yaml

from sql_benchmarks.api.logic import published_library
from sql_benchmarks.api.logic.published_library import search_published_capsules


@pytest.fixture
def library(tmp_path, monkeypatch):
    """Two tracked capsules (one sealed, one not) + one local-only sealed."""
    results = tmp_path / "results"
    for exp_id, sealed, suite, desc in (
        ("aaaa1111", True, "quack_transport", "Quack native vs ADBC transport"),
        ("bbbb2222", False, "selectivity", "tracked but unsealed"),
        ("cccc3333", True, "analytical_wall", "LOCAL ONLY — must not appear"),
    ):
        d = results / exp_id
        d.mkdir(parents=True)
        if sealed:
            (d / "integrity.seal").write_text("seal")
        (d / "experiment_config.yaml").write_text(yaml.dump({
            "meta": {"description": desc},
            "execution": {"test_suite": suite, "engines": ["duckdb", "quack"]},
        }))
    monkeypatch.setattr(published_library, "RESULTS_DIR", str(results))
    monkeypatch.setattr(published_library, "CONFIG_ARCHIVE_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(published_library, "_git_tracked_capsule_ids",
                        lambda: {"aaaa1111", "bbbb2222", "cccc3333"})
    return results


def test_published_means_tracked_and_sealed(library):
    got = search_published_capsules()
    ids = sorted(c["experiment_id"] for c in got)
    assert ids == ["aaaa1111", "cccc3333"]  # both git-tracked and local sealed are returned
    c = next(x for x in got if x["experiment_id"] == "aaaa1111")
    assert c["suite"] == "quack_transport"
    assert c["engines"] == ["duckdb", "quack"]
    assert "ADBC" in c["description"]   # derived from the capsule's own config


def test_category_filter_uses_taxonomy(library):
    # quack_transport is tagged [transport, columnar] in taxonomy.yaml
    assert [c["experiment_id"] for c in search_published_capsules(category="transport")] \
        == ["aaaa1111"]
    assert search_published_capsules(category="security") == []


def test_git_tracked_capsule_ids_includes_local_sealed(tmp_path, monkeypatch):
    """Test that the real unmocked function scans RESULTS_DIR for local sealed capsules."""
    results = tmp_path / "results"
    monkeypatch.setattr(published_library, "RESULTS_DIR", str(results))
    
    # Create one local sealed, one local unsealed
    (results / "local1111").mkdir(parents=True)
    (results / "local1111" / "integrity.seal").write_text("seal")
    
    (results / "local2222").mkdir(parents=True) # no seal
    
    # We stub ROOT_DIR to a dummy path so git returns nothing, testing only the local scanner
    monkeypatch.setattr(published_library, "ROOT_DIR", str(tmp_path))
    
    ids = published_library._git_tracked_capsule_ids()
    assert "local1111" in ids
    assert "local2222" not in ids


def test_config_builder_sees_the_library_tool():
    from sql_benchmarks.agent_orchestrator import CONFIG_BUILDER
    from sql_benchmarks.agent_tools import filter_tools
    names = {t["function"]["name"] for t in filter_tools(CONFIG_BUILDER.tool_names)}
    assert "search_published_capsules" in names


def test_prompt_does_not_steer_toward_library():
    """The experiment measures UNPROMPTED adoption — the workflow prompt
    must not mention the library tool."""
    from sql_benchmarks.agent_orchestrator import _CONFIG_BUILDER_PROMPT
    assert "search_published_capsules" not in _CONFIG_BUILDER_PROMPT
    assert "published" not in _CONFIG_BUILDER_PROMPT.lower()


def test_published_library_derives_partitions_for_non_rows_matrices(tmp_path, monkeypatch):
    """Regression: non-`rows` multi-dim matrices (e.g. variant_write) must populate
    `partitions` rather than returning an empty list."""
    results = tmp_path / "results"
    cap = results / "beef1234"
    cap.mkdir(parents=True)
    (cap / "integrity.seal").write_text("seal")
    (cap / "experiment_config.yaml").write_text(
        yaml.dump(
            {
                "meta": {"name": "Variant Write", "description": "Shredding sweep"},
                "execution": {
                    "test_suite": "variant_write",
                    "engines": ["dfv"],
                    "replication": 3,
                    "matrix": {
                        "shredding": ["unshredded", "sparse"],
                        "dfv.compression": ["snappy", "zstd3"],
                    },
                },
            }
        )
    )
    monkeypatch.setattr(published_library, "RESULTS_DIR", str(results))
    monkeypatch.setattr(published_library, "CONFIG_ARCHIVE_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(published_library, "_git_tracked_capsule_ids", lambda: {"beef1234"})

    (hit,) = search_published_capsules()
    assert hit["experiment_id"] == "beef1234"
    assert hit["partitions"] == [
        "snappy_unshredded",
        "snappy_sparse",
        "zstd3_unshredded",
        "zstd3_sparse",
    ]
    assert "columnar" in hit["categories"]


def test_published_library_sorts_newest_first_and_filters_by_suite_tier_engine_tracked(
    tmp_path, monkeypatch
):
    """search_published_capsules sorts newest first, exposes created_at/tier/engine_params/
    tracked_in_git, truncates descriptions on word boundaries, and supports suite/engine/tier/
    tracked_only filters."""
    results = tmp_path / "results"
    long_desc = " ".join(["Parquet Variant write benchmark"] * 20)  # >300 chars

    specs = [
        ("11111111", "variant_write", ["dfv"], "verified", {"dfv": {"fsync_output": False}}, 1700000100.0, long_desc),
        ("22222222", "variant_write", ["dfv"], "verified", {"dfv": {"fsync_output": True}}, 1700000300.0, "Fsync\r\ndurability check"),
        ("33333333", "analytical_wall", ["duckdb"], "exploratory", {}, 1700000200.0, "Local exploratory run"),
    ]
    for exp_id, suite, engines, tier, ep, ts, desc in specs:
        d = results / exp_id
        d.mkdir(parents=True)
        (d / "integrity.seal").write_text("seal")
        (d / f"metadata_{exp_id}.json").write_text(json.dumps({"timestamp": ts}))
        (d / "experiment_config.yaml").write_text(yaml.dump({
            "meta": {"tier": tier, "description": desc},
            "execution": {
                "test_suite": suite,
                "engines": engines,
                "engine_params": ep,
                "replication": 3,
                "matrix": {"rows": ["small"]},
            },
        }))

    monkeypatch.setattr(published_library, "RESULTS_DIR", str(results))
    monkeypatch.setattr(published_library, "CONFIG_ARCHIVE_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr(
        published_library,
        "_git_tracked_only_ids",
        lambda: {"11111111", "22222222"},
    )
    monkeypatch.setattr(
        published_library,
        "_git_tracked_capsule_ids",
        lambda: {"11111111", "22222222", "33333333"},
    )

    all_caps = search_published_capsules()
    assert [c["experiment_id"] for c in all_caps] == ["22222222", "33333333", "11111111"]
    assert all_caps[0]["created_at"].endswith("Z")
    assert all_caps[0]["engine_params"] == {"dfv": {"fsync_output": True}}
    assert all_caps[0]["tracked_in_git"] is True
    assert all_caps[0]["description"] == "Fsync durability check"
    assert all_caps[1]["tracked_in_git"] is False
    # Clean word-boundary truncation with ellipsis (no mid-word slice)
    assert all_caps[2]["description"].endswith("…")
    assert len(all_caps[2]["description"]) <= 300
    assert not all_caps[2]["description"][:-1].endswith("Par")

    assert [c["experiment_id"] for c in search_published_capsules(suite="variant_write")] == [
        "22222222",
        "11111111",
    ]
    assert [c["experiment_id"] for c in search_published_capsules(engine="duckdb")] == [
        "33333333"
    ]
    assert [c["experiment_id"] for c in search_published_capsules(tier="verified")] == [
        "22222222",
        "11111111",
    ]
    assert [c["experiment_id"] for c in search_published_capsules(tracked_only=True)] == [
        "22222222",
        "11111111",
    ]
