"""Tests for Pydantic-driven capsule README.md generation and sealing."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError
import yaml

from sql_benchmarks.utils.capsule_readme import (
    CapsuleCard,
    build_capsule_card,
    render_capsule_readme,
    write_capsule_readme,
)
from sql_benchmarks.utils.hasher import generate_integrity_seal


def _seed_capsule(
    tmp_path: Path,
    exp_id: str = "abcd1234",
    *,
    num_fragments: int = 2,
    include_output_bytes: bool = True,
    include_dnf: bool = False,
    tier: str = "verified",
) -> Path:
    cap = tmp_path / exp_id
    (cap / "fragments").mkdir(parents=True)
    (cap / "queries" / "dfv").mkdir(parents=True)
    (cap / "data_stats").mkdir(parents=True)

    cfg = {
        "meta": {
            "name": "Parquet Variant Write Test",
            "tier": tier,
            "description": "Measure write latency and file size across codecs.",
        },
        "dataset": {
            "source": "sql_benchmarks.plugins.data_sources.passthrough_parquet_loader",
            "tables": {"bluesky": {"external_parquet": True}},
        },
        "execution": {
            "test_suite": "variant_write",
            "replication": 3,
            "engines": ["dfv"],
            "engine_params": {"dfv": {"fsync_output": True}},
            "matrix": {
                "dfv.compression": ["snappy", "zstd3"],
                "shredding": ["unshredded", "sparse"],
            },
        },
    }
    (cap / "experiment_config.yaml").write_text(
        f"# experiment_id: {exp_id}\n" + yaml.safe_dump(cfg, sort_keys=False),
        encoding="utf-8",
    )
    (cap / f"metadata_{exp_id}.json").write_text(
        json.dumps(
            {
                "experiment_id": exp_id,
                "timestamp": 1796657094.0,
                "generator": "sqlbenchdag@fb8a5ef",
                "dataset_seed": 42,
                "environment": {
                    "os": "Darwin 24.4.0",
                    "machine": "arm64",
                    "cpu_count_physical": 8,
                    "cpu_count_logical": 8,
                    "ram_total_gb": 16.0,
                    "python": "3.11.14",
                    "duckdb": "1.5.3",
                    "dagster": "1.13.31",
                },
            }
        ),
        encoding="utf-8",
    )
    (cap / f"{exp_id}.csv").write_text("Asset,Partition,Duration\n", encoding="utf-8")
    (cap / f"{exp_id}.html").write_text("<html></html>", encoding="utf-8")
    (cap / "queries" / "dfv" / "variant_write.sql").write_text("SELECT 1;\n", encoding="utf-8")

    for i in range(num_fragments):
        is_dnf = include_dnf and i == num_fragments - 1
        metrics = {
            "duration_seconds": None if is_dnf else 1.2 + 0.1 * i,
            "durations_raw": [] if is_dnf else [1.1 + 0.1 * i, 1.2 + 0.1 * i, 1.3 + 0.1 * i],
            "replication_factor": 3,
            "dnf": is_dnf,
        }
        if include_output_bytes and not is_dnf:
            metrics["output_bytes"] = 112_254_887 + i * 1024
        frag = {
            "meta": {
                "experiment_id": exp_id,
                "engine": "dfv",
                "asset": f"e_{exp_id}__dfv_benchmark_variant_write",
                "partition": f"p{i:02d}",
            },
            "metrics": metrics,
            "parameters": {},
        }
        (cap / "fragments" / f"frag_{i:02d}.json").write_text(
            json.dumps(frag),
            encoding="utf-8",
        )
    return cap


def test_capsule_readme_builds_validates_and_renders_all_sections(tmp_path: Path) -> None:
    cap = _seed_capsule(tmp_path, include_output_bytes=True, include_dnf=True)
    readme_path = write_capsule_readme(cap, include_pending_seal=True)
    text = readme_path.read_text(encoding="utf-8")

    assert "# Parquet Variant Write Test" in text
    assert "| **Experiment ID** | `abcd1234` |" in text
    assert "| **Tier** | `verified` |" in text
    assert "| **Build** | `sqlbenchdag@fb8a5ef` |" in text
    assert "Measure write latency and file size across codecs." in text
    assert "`external_parquet=true`" in text
    assert "Darwin 24.4.0 arm64 · 8 cores · 16.0 GB RAM" in text
    assert "| Output Size |" in text
    assert "107.1 MiB" in text
    assert "| `p01` | `dfv` | `variant_write` | — | — | — | DNF |" in text
    assert "[`abcd1234.csv`](./abcd1234.csv)" in text
    assert "WIP — experimental Plotly charts" in text
    assert "[`integrity.seal`](./integrity.seal)" in text
    assert "uvx sqlbenchdag verify abcd1234" in text
    assert "sqlbench verify abcd1234" in text
    assert "./run.sh sql_benchmarks/experiments/results/abcd1234/experiment_config.yaml --auto" in text


def test_capsule_readme_caps_summary_rows_and_omits_output_size_when_absent(tmp_path: Path) -> None:
    cap = _seed_capsule(tmp_path, num_fragments=7, include_output_bytes=False)
    card = build_capsule_card(cap, max_summary_rows=3)
    assert card.total_result_rows == 7
    assert len(card.displayed_results) == 3
    assert card.truncated is True
    assert card.has_output_bytes is False

    rendered = render_capsule_readme(card)
    assert "| Output Size |" not in rendered
    assert "Showing 3 of 7 rows. See the complete dataset in [`abcd1234.csv`](./abcd1234.csv)" in rendered


def test_capsule_card_forbids_extra_fields_and_invalid_exp_id(tmp_path: Path) -> None:
    bad_dir = tmp_path / "not_hex_id"
    bad_dir.mkdir()
    with pytest.raises(ValueError, match="8-hex"):
        build_capsule_card(bad_dir)

    with pytest.raises(ValidationError):
        CapsuleCard(
            experiment_id="abcd1234",
            name="x",
            test_suite="t",
            engines=["dfv"],
            replication=1,
            partition_count=0,
            run_timestamp_utc="now",
            generator="sqlbenchdag",
            environment={"os": "Darwin"},
            verify_command="verify",
            unexpected_extra_field="boom",
        )


def test_capsule_readme_is_sealed_inside_integrity_seal(tmp_path: Path) -> None:
    cap = _seed_capsule(tmp_path)
    readme_path = write_capsule_readme(cap, include_pending_seal=True)
    seal_before = generate_integrity_seal(str(cap))
    (cap / "integrity.seal").write_text(seal_before, encoding="utf-8")

    # Recomputing seal matches cleanly
    assert generate_integrity_seal(str(cap)) == seal_before

    # Tampering with README.md invalidates the seal
    readme_path.write_text(readme_path.read_text(encoding="utf-8") + "\ntampered\n", encoding="utf-8")
    assert generate_integrity_seal(str(cap)) != seal_before


def test_cloud_capsules_build_canonical_readme_cards() -> None:
    results_root = Path(__file__).resolve().parent.parent / "sql_benchmarks" / "experiments" / "results"
    for cid, expected_rows, has_explain in (("c928f745", 144, True), ("47cc581c", 280, False)):
        cdir = results_root / cid
        card = build_capsule_card(cdir)
        assert card.experiment_id == cid
        assert card.total_result_rows == expected_rows
        assert card.s3_rtt_summary is not None
        assert card.cloud_reproduce_doc is not None
        assert card.host_quietness_summary is not None
        assert card.environment.cpu_count_logical == 8
        assert card.environment.ram_total_gb == pytest.approx(15.3)
        labels = {a.label for a in card.artifacts}
        assert "raw_runs.csv" in labels
        assert ("explain/" in labels) is has_explain
        rendered = render_capsule_readme(card)
        assert "<!-- Generated automatically by sqlbenchdag" in rendered
        assert (cdir / "README.md").read_text(encoding="utf-8") == rendered
