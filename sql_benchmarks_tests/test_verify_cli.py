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


def test_compute_seal_is_invariant_to_filesystem_dir_order_and_supports_legacy(
    tmp_path: Path,
) -> None:
    """Cross-OS regression: canonical seals sort dirs (APFS/ext4/NTFS parity),
    while legacy unsorted-dir seals still verify and still catch 1-byte tampering."""
    import hashlib

    cap = tmp_path / "abcd9999"
    (cap / "fragments").mkdir(parents=True)
    (cap / "data_stats").mkdir(parents=True)
    (cap / "queries" / "dfv").mkdir(parents=True)
    (cap / "fragments" / "f1.json").write_text('{"a": 1}\n', encoding="utf-8")
    (cap / "data_stats" / "s1.json").write_text('{"rows": 1}\n', encoding="utf-8")
    (cap / "queries" / "dfv" / "q1.sql").write_text("SELECT 1;\n", encoding="utf-8")

    # Simulate a legacy seal written with non-alphabetical subdir order:
    # root -> queries -> fragments -> data_stats
    h = hashlib.sha256()
    for rel in ("queries/dfv/q1.sql", "fragments/f1.json", "data_stats/s1.json"):
        h.update(rel.encode("utf-8"))
        h.update((cap / rel).read_bytes())
    legacy_seal = h.hexdigest()

    canonical_seal = compute_integrity_seal(str(cap))
    assert legacy_seal != canonical_seal

    (cap / "integrity.seal").write_text(legacy_seal, encoding="utf-8")
    res_legacy = verify_capsule_target(str(cap))
    assert res_legacy.valid is True
    assert res_legacy.integrity_ok is True

    # Tampering with 1 byte must STILL fail even under legacy fallback
    (cap / "fragments" / "f1.json").write_text('{"a": 2}\n', encoding="utf-8")
    res_tampered = verify_capsule_target(str(cap))
    assert res_tampered.valid is False
    assert res_tampered.integrity_ok is False


def _build_tarball_from_capsule(cap_dir: Path, exp_id: str, extra_members=None) -> bytes:
    import io
    import tarfile

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for p in sorted(cap_dir.rglob("*")):
            if p.is_file():
                rel = p.relative_to(cap_dir).as_posix()
                arcname = f"repo-main/sql_benchmarks/experiments/results/{exp_id}/{rel}"
                tf.add(p, arcname=arcname)
        for info, data in (extra_members or []):
            tf.addfile(info, io.BytesIO(data) if data is not None else None)
    return buf.getvalue()


def test_verify_fetches_remote_capsule_when_absent_locally(tmp_path: Path, monkeypatch) -> None:
    """Zero-clone UX: bare 8-hex ID not present locally fetches from GitHub archive,
    verifies SHA-256 seal, and detects tampering, TarSlip, or --offline."""
    import tarfile
    from sql_benchmarks.utils import verify as verify_mod

    cap = _make_sealed_capsule(tmp_path / "upstream", "75e5b5b8")
    good_tar = _build_tarball_from_capsule(cap, "75e5b5b8")

    empty_results = tmp_path / "empty_results"
    empty_results.mkdir()

    monkeypatch.setattr(verify_mod, "_download_github_archive", lambda repo, ref: good_tar)

    res = verify_capsule_target("75e5b5b8", results_dir=str(empty_results))
    assert res.valid is True
    assert res.integrity_ok is True
    assert res.source == "github:rctruta/sql-benchmarks-dagster@main"
    assert any("FETCHED" in m for m in res.messages)

    # --offline (allow_remote=False) must NOT hit network
    called = []
    monkeypatch.setattr(
        verify_mod,
        "_download_github_archive",
        lambda repo, ref: called.append((repo, ref)) or good_tar,
    )
    res_off = verify_capsule_target("75e5b5b8", results_dir=str(empty_results), allow_remote=False)
    assert res_off.valid is False
    assert called == []

    # Actionable hint when user pastes legacy `path/to/<8hex>` verbatim
    res_hint = verify_capsule_target("path/to/75e5b5b8", results_dir=str(empty_results))
    assert res_hint.valid is False
    assert any("uvx sqlbenchdag verify 75e5b5b8" in m for m in res_hint.messages)

    # TarSlip traversal inside archive must be rejected
    evil = tarfile.TarInfo(name="repo-main/sql_benchmarks/experiments/results/75e5b5b8/../../evil.txt")
    evil.size = 4
    evil_tar = _build_tarball_from_capsule(cap, "75e5b5b8", extra_members=[(evil, b"boom")])
    monkeypatch.setattr(verify_mod, "_download_github_archive", lambda repo, ref: evil_tar)
    res_evil = verify_capsule_target("75e5b5b8", results_dir=str(empty_results))
    assert res_evil.valid is False
    assert any("Unsafe archive member" in m for m in res_evil.messages)

    # Invalid repo/ref rejected cleanly
    res_bad_repo = verify_capsule_target(
        "75e5b5b8", results_dir=str(empty_results), repo="../evil", ref="main"
    )
    assert res_bad_repo.valid is False
    assert any("Invalid GitHub repository" in m for m in res_bad_repo.messages)
