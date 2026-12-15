"""Tests for the standard, externally callable capsule figure generator."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from unittest.mock import patch

import pytest

from sql_benchmarks import cli, plotting
from sql_benchmarks.constants import RESULTS_DIR
from sql_benchmarks.utils import verify as verify_mod


def _make_capsule_tarball(exp_id: str, files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for rel, payload in files.items():
            info = tarfile.TarInfo(
                name=f"sql-benchmarks-dagster-main/sql_benchmarks/experiments/results/{exp_id}/{rel}"
            )
            info.size = len(payload)
            tf.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


def test_partition_and_query_semantic_sort():
    assert sorted(
        ["zstd3_rg1m_sparse", "zstd3_rg16k_sparse", "zstd3_rg64k_sparse", "zstd3_rg128k_sparse"],
        key=plotting.partition_sort_key,
    ) == ["zstd3_rg16k_sparse", "zstd3_rg64k_sparse", "zstd3_rg128k_sparse", "zstd3_rg1m_sparse"]

    assert sorted(
        ["large", "tiny", "xlarge", "small", "medium"],
        key=plotting.partition_sort_key,
    ) == ["tiny", "small", "medium", "large", "xlarge"]

    assert sorted(
        ["q10", "q2", "q1", "q7"],
        key=plotting.query_sort_key,
    ) == ["q1", "q2", "q7", "q10"]


def test_detect_plot_kind_for_published_archetypes():
    assert plotting.detect_plot_kind(plotting.load_capsule("c6fdb60a", allow_remote=False)) == "write"
    assert plotting.detect_plot_kind(plotting.load_capsule("02c9a581", allow_remote=False)) == "write"
    assert plotting.detect_plot_kind(plotting.load_capsule("b8e2bfaf", allow_remote=False)) == "scaling"
    assert plotting.detect_plot_kind(plotting.load_capsule("d60c474a", allow_remote=False)) == "sweep"
    assert plotting.detect_plot_kind(plotting.load_capsule("75e5b5b8", allow_remote=False)) == "bars"
    assert plotting.detect_plot_kind(plotting.load_capsule("014fb8f6", allow_remote=False)) == "bars"


def test_all_tracked_published_capsules_render_cleanly(tmp_path):
    """Every published capsule tracked in git must render a non-empty PNG via auto-detect."""
    repo_root = Path(RESULTS_DIR).parents[2]
    tracked = subprocess.check_output(
        ["git", "-C", str(repo_root), "ls-files", "sql_benchmarks/experiments/results/*/integrity.seal"],
        text=True,
    ).splitlines()
    exp_ids = sorted(Path(p).parent.name for p in tracked)
    assert len(exp_ids) >= 19

    for exp_id in exp_ids:
        out_file = plotting.plot_capsule(
            exp_id,
            tmp_path,
            dpi=80,
            allow_remote=False,
        )
        assert out_file.is_file(), f"Missing output for {exp_id}"
        assert out_file.stat().st_size > 4_000, f"Suspiciously small PNG for {exp_id}"


def test_plot_comparison_cross_storage_capsules(tmp_path):
    """Overlay external Parquet (014fb8f6) with native .duckdb anchor (75e5b5b8)."""
    out_file = plotting.plot_comparison(
        ["014fb8f6", "75e5b5b8"],
        tmp_path,
        partitions=["snappy_rg64k_sparse"],
        dpi=100,
        allow_remote=False,
    )
    assert out_file.is_file()
    assert out_file.name == "compare_014fb8f6_vs_75e5b5b8.png"
    assert out_file.stat().st_size > 5_000


def test_plot_svg_explicit_file_and_verify_seal(tmp_path):
    target_svg = tmp_path / "custom_out.svg"
    out = plotting.plot_capsule(
        "1776d796",
        target_svg,
        verify_seal=True,
        allow_remote=False,
    )
    assert out == target_svg
    assert target_svg.is_file()
    assert "<svg" in target_svg.read_text(encoding="utf-8")


def test_plot_remote_github_fallback(tmp_path):
    """Callable from outside any repo checkout: fetches capsule by 8-hex ID from GitHub."""
    frag = {
        "meta": {"asset": "dfv_benchmark_q1", "engine": "dfv", "partition": "snappy_rg64k_sparse"},
        "metrics": {"duration_seconds": 0.086, "durations_raw": [0.085, 0.086, 0.089]},
        "parameters": {},
    }
    tar_bytes = _make_capsule_tarball(
        "deadbeef",
        {"fragments/dfv_benchmark_q1__snappy_rg64k_sparse.json": json.dumps(frag).encode("utf-8")},
    )
    empty_results = tmp_path / "empty_results"
    empty_results.mkdir()
    out_dir = tmp_path / "figs"

    with patch.object(verify_mod, "_download_github_archive", return_value=tar_bytes):
        saved = plotting.plot_capsule(
            "deadbeef",
            out_dir,
            results_dir=str(empty_results),
            dpi=80,
            allow_remote=True,
        )

    assert saved.is_file()
    assert saved.name == "deadbeef_bars.png"
    assert saved.stat().st_size > 4_000


def test_cli_plot_subcommand(tmp_path, monkeypatch, capsys):
    out_dir = tmp_path / "cli_figs"
    monkeypatch.setattr(
        sys,
        "argv",
        ["sqlbench", "plot", "1776d796", "-o", str(out_dir), "--dpi", "80", "--offline"],
    )
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    captured = capsys.readouterr()
    assert "1776d796_write.png" in captured.out
    assert (out_dir / "1776d796_write.png").is_file()


def test_cli_plot_missing_targets_returns_usage_error(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["sqlbench", "plot"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2


def test_discover_capsules_finds_sealed_only(tmp_path):
    sealed = tmp_path / "a1b2c3d4"
    (sealed / "fragments").mkdir(parents=True)
    (sealed / "fragments" / "f.json").write_text("{}", encoding="utf-8")
    (sealed / "integrity.seal").write_text("abc", encoding="utf-8")

    unsealed = tmp_path / "11223344"
    (unsealed / "fragments").mkdir(parents=True)
    (unsealed / "fragments" / "f.json").write_text("{}", encoding="utf-8")

    assert plotting.discover_capsules(str(tmp_path), sealed_only=True) == ["a1b2c3d4"]
    assert plotting.discover_capsules(str(tmp_path), sealed_only=False) == ["11223344", "a1b2c3d4"]


def test_detect_plot_kind_multi_engine_read_with_lance_output_bytes_is_bars(tmp_path):
    """Read capsules where only Lance reports dataset output_bytes must plot as 'bars', not 'write'."""
    cap = tmp_path / "abcdef12"
    frags = cap / "fragments"
    frags.mkdir(parents=True)
    for eng, ob in (("lance", 10_485_760), ("duckdb_2_0", None)):
        for q in ("q1", "q2"):
            payload = {
                "meta": {"asset": f"{eng}_benchmark_{q}", "engine": eng, "partition": "p1"},
                "metrics": {
                    "duration_seconds": 0.02,
                    "durations_raw": [0.02, 0.02, 0.02],
                    **({"output_bytes": ob} if ob is not None else {}),
                },
                "parameters": {},
            }
            (frags / f"{eng}_{q}.json").write_text(json.dumps(payload), encoding="utf-8")

    data = plotting.load_capsule("abcdef12", results_dir=str(tmp_path), allow_remote=False)
    assert plotting.detect_plot_kind(data) == "bars"
    out = plotting.plot_capsule("abcdef12", tmp_path / "out", results_dir=str(tmp_path), dpi=80, allow_remote=False)
    assert out.name == "abcdef12_bars.png"
    assert out.stat().st_size > 4_000

