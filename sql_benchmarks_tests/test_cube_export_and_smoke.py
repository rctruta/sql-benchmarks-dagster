"""Tests for PR 3: BenchPlot cube.json export, provenance stamping, smoke_ec2.yaml, and EC2 scripts."""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess

from benchplot import BenchPlotCube
import pytest
import yaml

from sql_benchmarks.config_loader import ConfigLoader
from sql_benchmarks.utils.cube_export import build_capsule_cube, write_capsule_cube
from sql_benchmarks.utils.hasher import generate_experiment_hash, generate_integrity_seal
from sql_benchmarks.utils.verify import verify_capsule_target
from sql_benchmarks.validation import validate_experiment_config

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
RESULTS_ROOT = REPO_ROOT / "sql_benchmarks" / "experiments" / "results"


def test_smoke_ec2_yaml_validates_compiles_and_hashes_cleanly() -> None:
    smoke_path = REPO_ROOT / "sql_benchmarks" / "experiments" / "queue" / "smoke_ec2.yaml"
    assert smoke_path.is_file()
    cfg = yaml.safe_load(smoke_path.read_text(encoding="utf-8"))
    validate_experiment_config(cfg, "smoke_ec2.yaml")

    loader = ConfigLoader(str(smoke_path))
    keys = list(loader.scenario_config.keys())
    # 1 row scale x 2 storage arms (nvme_cold, s3_same_region) = 2 partitions
    assert len(keys) == 2
    assert any("nvme_cold" in k for k in keys)
    assert any("s3_same_region" in k for k in keys)

    exp_id = generate_experiment_hash(cfg, str(REPO_ROOT))
    assert len(exp_id) == 8


def test_clickbench_hits_queries_use_jinja_table_placeholders() -> None:
    cb_root = REPO_ROOT / "sql_benchmarks" / "scripts" / "sql" / "clickbench_hits"
    sql_files = sorted(cb_root.glob("*/*.sql"))
    assert len(sql_files) == 24
    for sf in sql_files:
        text = sf.read_text(encoding="utf-8")
        assert "{{ hits_table }}" in text, f"{sf} missing {{{{ hits_table }}}} placeholder"


@pytest.mark.parametrize("exp_id", ["014fb8f6", "c928f745", "47cc581c"])
def test_build_capsule_cube_validates_against_strict_benchplot_schema(exp_id: str) -> None:
    cdir = RESULTS_ROOT / exp_id
    if not cdir.is_dir():
        pytest.skip(f"Capsule {exp_id} not present")
    cube = build_capsule_cube(cdir)
    assert isinstance(cube, BenchPlotCube)
    assert cube.meta is not None
    assert cube.meta.cube_id == exp_id
    assert len(cube.dimensions) >= 1
    assert len(cube.series) >= 1
    assert len(cube.records) >= 1
    # Strict round-trip validation with extra='forbid'
    round_tripped = BenchPlotCube.model_validate(cube.model_dump(exclude_none=True))
    assert round_tripped == cube


def test_write_capsule_cube_covered_by_integrity_seal_and_detects_tampering(
    tmp_path: pathlib.Path,
) -> None:
    src = RESULTS_ROOT / "014fb8f6"
    if not src.is_dir():
        pytest.skip("Baseline capsule 014fb8f6 not present")
    cdir = tmp_path / "014fb8f6"
    shutil.copytree(src, cdir)

    out_path = write_capsule_cube(cdir)
    assert out_path is not None and out_path.is_file()
    parsed = json.loads(out_path.read_text(encoding="utf-8"))
    BenchPlotCube.model_validate(parsed)

    seal = generate_integrity_seal(str(cdir))
    (cdir / "integrity.seal").write_text(seal, encoding="utf-8")
    assert verify_capsule_target(str(cdir), check_ots=False, allow_remote=False).integrity_ok is True

    # Adversarial check: mutating cube.json MUST break integrity.seal verification
    parsed["title"] = "TAMPERED"
    out_path.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
    assert verify_capsule_target(str(cdir), check_ots=False, allow_remote=False).integrity_ok is False


def test_ec2_shell_scripts_pass_bash_syntax_check() -> None:
    for script in ("01_bootstrap.sh", "04_teardown.sh", "run_remote.sh"):
        p = REPO_ROOT / "cloud" / "ec2" / script
        assert p.is_file()
        res = subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True)
        assert res.returncode == 0, f"bash -n failed for {script}: {res.stderr}"


def test_run_remote_set_host_and_validation(tmp_path: pathlib.Path) -> None:
    script = REPO_ROOT / "cloud" / "ec2" / "run_remote.sh"
    cfg_file = tmp_path / "ec2.env"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "SBD_EC2_CONFIG": str(cfg_file)}

    # Rejects unsafe host characters
    bad = subprocess.run(
        ["bash", str(script), "set-host", "1.2.3.4;rm -rf /"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert bad.returncode != 0
    assert "Invalid host value" in bad.stderr

    # Saves valid host + key cleanly with 0600 permissions
    fake_key = str(tmp_path / "test.pem")
    ok = subprocess.run(
        ["bash", str(script), "set-host", "198.51.100.42", fake_key],
        env=env,
        capture_output=True,
        text=True,
    )
    assert ok.returncode == 0, ok.stderr
    assert cfg_file.is_file()
    content = cfg_file.read_text(encoding="utf-8")
    assert "SBD_EC2_HOST=198.51.100.42" in content
    assert f"SBD_EC2_KEY={fake_key}" in content
    assert (cfg_file.stat().st_mode & 0o777) == 0o600

    # Preset without configured host fails loudly with actionable message
    missing = subprocess.run(
        ["bash", str(script), "s4-full"],
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "SBD_EC2_CONFIG": str(tmp_path / "missing.env")},
        capture_output=True,
        text=True,
    )
    assert missing.returncode != 0
    assert "set-host" in missing.stderr
