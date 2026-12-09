"""Tests for tag-driven release version synchronization and release.yml ordering."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "dev" / "sync_release_version.py"


def _load_sync_module():
    spec = importlib.util.spec_from_file_location("sync_release_version", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_parse_version_accepts_semver_and_rejects_injection():
    mod = _load_sync_module()
    assert mod.parse_version("0.4.0") == "0.4.0"
    assert mod.parse_version("v0.4.0") == "0.4.0"
    assert mod.parse_version("v1.2.3rc1") == "1.2.3rc1"

    for bad in ("latest", "main", "v0.4.0; rm -rf /", "0.4", "v1.0.0\nid", ""):
        with pytest.raises(ValueError):
            mod.parse_version(bad)


def test_sync_versions_updates_all_three_manifests_atomically(tmp_path):
    mod = _load_sync_module()
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "sqlbenchdag"\nversion = "0.3.3"\n\n'
        '[project.dependencies]\nfoo = "1.0.0"\n',
        encoding="utf-8",
    )
    (tmp_path / "server.json").write_text(
        json.dumps(
            {
                "name": "io.github.rctruta/sqlbenchdag",
                "version": "0.3.3",
                "packages": [{"registryType": "pypi", "identifier": "sqlbenchdag", "version": "0.3.3"}],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (tmp_path / "CITATION.cff").write_text(
        "cff-version: 1.2.0\ntitle: sqlbenchdag\nversion: 0.3.3\n",
        encoding="utf-8",
    )

    changes = mod.sync_versions("v0.5.0", root=tmp_path)
    assert len(changes) == 4
    assert 'version = "0.5.0"' in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert 'foo = "1.0.0"' in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    srv = json.loads((tmp_path / "server.json").read_text(encoding="utf-8"))
    assert srv["version"] == "0.5.0"
    assert srv["packages"][0]["version"] == "0.5.0"
    assert "version: 0.5.0" in (tmp_path / "CITATION.cff").read_text(encoding="utf-8")

    # Idempotent on second run
    assert mod.sync_versions("v0.5.0", root=tmp_path) == []


def test_release_workflow_syncs_tag_before_prepublish_and_build():
    wf = yaml.safe_load((REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
    job = wf["jobs"]["build-and-publish"]
    assert job["permissions"] == {"id-token": "write", "contents": "read"}
    steps = job["steps"]

    sync_idx = next(
        i for i, s in enumerate(steps)
        if "sync_release_version.py" in (s.get("run") or "")
    )
    prepub_idx = next(
        i for i, s in enumerate(steps)
        if "--stage prepublish" in (s.get("run") or "")
    )
    build_idx = next(
        i for i, s in enumerate(steps)
        if "python -m build" in (s.get("run") or "")
    )
    assert sync_idx < prepub_idx < build_idx

    sync_step = steps[sync_idx]
    assert sync_step.get("env", {}).get("RELEASE_TAG") == "${{ github.ref_name }}"
    assert "${{" not in (sync_step.get("run") or "")
