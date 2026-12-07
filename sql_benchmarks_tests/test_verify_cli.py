"""Tests for standalone, repo-independent `sqlbench verify` CLI & utils.verify."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from sql_benchmarks.utils.verify import compute_integrity_seal, verify_capsule_target


def _make_sealed_capsule(base: Path, exp_id: str = "cafe1234") -> Path:
    cap = base / exp_id
    cap.mkdir(parents=True)
    (cap / "experiment_config.yaml").write_text("meta:\n  name: Test\n", encoding="utf-8")
    (cap / f"{exp_id}.csv").write_text("Asset,Duration\nq1,0.123\n", encoding="utf-8")
    seal = compute_integrity_seal(str(cap))
    (cap / "integrity.seal").write_text(seal, encoding="utf-8")
    return cap


def test_verify_works_from_any_cwd_via_directory_path_and_dot(tmp_path: Path) -> None:
    cap = _make_sealed_capsule(tmp_path / "downloaded_elsewhere", "cafe1234")
    unrelated_cwd = tmp_path / "outside_repo"
    unrelated_cwd.mkdir()

    # 1. Verify via explicit directory path from an unrelated CWD
    proc = subprocess.run(
        [sys.executable, "-m", "sql_benchmarks.cli", "verify", str(cap), "--json"],
        cwd=str(unrelated_cwd),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["valid"] is True
    assert payload["integrity_ok"] is True
    assert payload["experiment_id"] == "cafe1234"

    # 2. Verify via default '.' when cd'd inside the capsule itself
    proc_dot = subprocess.run(
        [sys.executable, "-m", "sql_benchmarks.cli", "verify", "--json"],
        cwd=str(cap),
        capture_output=True,
        text=True,
    )
    assert proc_dot.returncode == 0, proc_dot.stderr
    assert json.loads(proc_dot.stdout)["valid"] is True


def test_verify_detects_tampering_and_unsealed_capsules(tmp_path: Path) -> None:
    cap = _make_sealed_capsule(tmp_path, "dead5678")
    (cap / "dead5678.csv").write_text("Asset,Duration\nq1,0.001\n", encoding="utf-8")

    res = verify_capsule_target(str(cap))
    assert res.valid is False
    assert res.integrity_ok is False
    assert any("integrity violation" in m.lower() for m in res.messages)

    unsealed = tmp_path / "00001111"
    unsealed.mkdir()
    (unsealed / "00001111.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    res_unsealed = verify_capsule_target(str(unsealed))
    assert res_unsealed.valid is False
    assert res_unsealed.integrity_ok is False
    assert any("UNSEALED" in m for m in res_unsealed.messages)


def test_verify_resolves_8hex_id_via_results_dir(tmp_path: Path) -> None:
    results_dir = tmp_path / "custom_results"
    _make_sealed_capsule(results_dir, "face9999")

    res = verify_capsule_target("face9999", results_dir=str(results_dir))
    assert res.valid is True
    assert res.integrity_ok is True
    assert res.experiment_id == "face9999"
