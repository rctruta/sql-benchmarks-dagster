"""Unit, contract, and integration tests for the pre-flight host quietness gate."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from sql_benchmarks import cli
from sql_benchmarks.api.app import create_app
from sql_benchmarks.api.routers import experiments as exp_router
from sql_benchmarks.coordinator import ExperimentCoordinator
from sql_benchmarks.failure_marker import read_failure_marker
from sql_benchmarks.mcp import server as mcp_server
from sql_benchmarks.utils import host_quietness as hq
from sql_benchmarks.utils.capsule_readme import build_capsule_card, render_capsule_readme


def _make_report(*, quiet: bool, cpu: float = 8.0, load_1m: float = 1.6, ram_gb: float = 12.0) -> hq.HostQuietnessReport:
    reasons = []
    remediation = []
    if not quiet:
        reasons = [f"CPU utilization {cpu:.1f}% exceeds quiet threshold 25.0%"]
        remediation = ["Close background apps and re-check via `sqlbench host-check`."]
    return hq.HostQuietnessReport(
        status="quiet" if quiet else "busy",
        quiet=quiet,
        cpu_percent=cpu,
        load_1m=load_1m,
        load_5m=load_1m,
        load_15m=load_1m,
        cpu_count_logical=8,
        cpu_count_physical=8,
        load_per_core=round(load_1m / 8.0, 3),
        ram_available_gb=ram_gb,
        thresholds={
            "max_cpu_percent": 25.0,
            "max_load_per_core": 0.75,
            "min_available_ram_gb": 2.0,
        },
        reasons=reasons,
        remediation=remediation,
        sampled_at_utc="2026-12-16T18:00:00Z",
    )


def test_measure_host_quietness_detects_all_three_breaches(monkeypatch):
    monkeypatch.setattr(hq.psutil, "cpu_percent", lambda interval=0.0: 68.4)
    monkeypatch.setattr(hq.psutil, "cpu_count", lambda logical=True: 8)
    monkeypatch.setattr(
        hq.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(available=int(1.2 * (1024 ** 3))),
    )
    monkeypatch.setattr(hq.os, "getloadavg", lambda: (7.2, 6.1, 5.0))

    rep = hq.measure_host_quietness(sample_seconds=0.0)
    assert rep.quiet is False
    assert rep.status == "busy"
    assert len(rep.reasons) == 3
    assert any("CPU utilization" in r for r in rep.reasons)
    assert any("1-min load" in r for r in rep.reasons)
    assert any("Available RAM" in r for r in rep.reasons)
    assert rep.remediation


def test_measure_host_quietness_handles_quiet_and_missing_loadavg(monkeypatch):
    monkeypatch.setattr(hq.psutil, "cpu_percent", lambda interval=0.0: 4.5)
    monkeypatch.setattr(hq.psutil, "cpu_count", lambda logical=True: 8)
    monkeypatch.setattr(
        hq.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(available=int(16.0 * (1024 ** 3))),
    )
    monkeypatch.delattr(hq.os, "getloadavg", raising=False)

    rep = hq.measure_host_quietness(sample_seconds=0.0)
    assert rep.quiet is True
    assert rep.status == "quiet"
    assert rep.load_1m is None
    assert rep.load_per_core is None
    assert rep.reasons == []
    assert rep.remediation == []
    assert "CPU 4.5%" in rep.to_summary()


def test_gate_policy_matrix(monkeypatch):
    monkeypatch.delenv("SB_QUIET_GATE", raising=False)
    monkeypatch.delenv("SB_ALLOW_BUSY_HOST", raising=False)
    busy = _make_report(quiet=False, cpu=72.0, load_1m=7.0)
    quiet = _make_report(quiet=True)

    # Verified + quiet -> allowed
    d_ok = hq.evaluate_quietness_gate("verified", report=quiet)
    assert d_ok.allowed is True
    assert d_ok.policy == "enforce"
    assert d_ok.override_used is False

    # Verified + busy -> blocked with structured agent payload
    d_block = hq.evaluate_quietness_gate("verified", report=busy)
    assert d_block.allowed is False
    assert d_block.policy == "enforce"
    payload = d_block.to_rejection_payload(experiment_id="deadbeef")
    assert payload["error"] == "host_busy"
    assert payload["stage"] == "host_quietness"
    assert payload["experiment_id"] == "deadbeef"
    assert payload["remediation"]

    # Verified + busy + allow_busy_host -> allowed, override permanently disclosed
    d_ov = hq.evaluate_quietness_gate("verified", allow_busy_host=True, report=busy)
    assert d_ov.allowed is True
    assert d_ov.policy == "warn_override"
    assert d_ov.override_used is True
    meta = d_ov.to_metadata_dict()
    assert meta["override_used"] is True
    assert meta["status"] == "busy"

    # Exploratory + busy -> advisory only
    d_exp = hq.evaluate_quietness_gate("exploratory", report=busy)
    assert d_exp.allowed is True
    assert d_exp.policy == "warn"
    assert d_exp.override_used is False

    # Strict mode blocks exploratory too
    d_strict = hq.evaluate_quietness_gate("exploratory", gate_mode="strict", report=busy)
    assert d_strict.allowed is False

    # Off mode bypasses enforcement
    d_off = hq.evaluate_quietness_gate("verified", gate_mode="off", report=busy)
    assert d_off.allowed is True
    assert d_off.policy == "off"


def test_coordinator_blocks_verified_run_and_writes_failure_marker(tmp_path, monkeypatch):
    cfg_path = tmp_path / "verified_exp.yaml"
    cfg_path.write_text(
        "meta:\n"
        "  name: Verified Host Gate Test\n"
        "  tier: verified\n"
        "dataset:\n"
        "  source: declarative_gen\n"
        "  tables:\n"
        "    t:\n"
        "      rows: tiny\n"
        "      columns:\n"
        "        id: int\n"
        "definitions:\n"
        "  rows:\n"
        "    tiny: 100\n"
        "execution:\n"
        "  test_suite: analytical_wall\n"
        "  replication: 1\n"
        "  engines:\n"
        "    - duckdb\n"
        "  matrix:\n"
        "    rows: [tiny]\n",
        encoding="utf-8",
    )

    from sql_benchmarks import coordinator as coord_mod

    monkeypatch.setattr(coord_mod, "RESULTS_DIR", str(tmp_path / "results"))
    monkeypatch.setattr(coord_mod, "CONFIG_ARCHIVE_DIR", str(tmp_path / "configs"))
    monkeypatch.setattr(coord_mod, "AUDIT_LOCK_PATH", str(tmp_path / "no_lock"))
    monkeypatch.setattr(coord_mod, "validate_experiment_config", lambda cfg, source_label="": True)
    monkeypatch.setattr(coord_mod, "generate_experiment_hash", lambda cfg, root: "abcd1234")
    monkeypatch.setattr(coord_mod, "check_registry", lambda *a, **kw: "new")
    monkeypatch.setattr(
        coord_mod,
        "evaluate_quietness_gate",
        lambda tier, allow_busy_host=False, gate_mode=None: hq.evaluate_quietness_gate(
            tier,
            allow_busy_host=allow_busy_host,
            gate_mode=gate_mode,
            report=_make_report(quiet=False, cpu=84.2, load_1m=7.5),
        ),
    )

    coord = ExperimentCoordinator(str(cfg_path), headless=True)
    assert coord.run() is False

    marker = read_failure_marker(str(tmp_path / "results"), "abcd1234")
    assert marker is not None
    assert marker["stage"] == "host_quietness"
    assert "84.2%" in marker["error"]
    assert "--allow-busy-host" in marker["error"]


def test_api_host_quietness_endpoint_and_submit_gate(tmp_path, monkeypatch):
    app = create_app()
    client = TestClient(app)

    # 1. GET /v1/host/quietness returns structured report
    monkeypatch.setattr(
        "sql_benchmarks.api.app.measure_host_quietness",
        lambda **kw: _make_report(quiet=True, cpu=5.1, load_1m=1.2, ram_gb=14.5),
    )
    res_q = client.get("/v1/host/quietness")
    assert res_q.status_code == 200
    body_q = res_q.json()
    assert body_q["quiet"] is True
    assert body_q["status"] == "quiet"
    assert body_q["cpu_percent"] == 5.1

    # 2. POST /v1/experiments rejects verified run on busy host with HTTP 503
    sample_yaml = (
        "meta:\n"
        "  name: API Busy Gate\n"
        "  tier: verified\n"
        "execution:\n"
        "  test_suite: analytical_wall\n"
        "  engines: [duckdb]\n"
    )
    monkeypatch.setattr(exp_router, "EXPERIMENTS_DIR", str(tmp_path))
    monkeypatch.setattr(exp_router, "validate_experiment_config", lambda cfg, source_label="": True)
    monkeypatch.setattr(exp_router, "generate_experiment_hash", lambda cfg, root: "beef1234")
    monkeypatch.setattr(exp_router, "check_registry", lambda *a, **kw: "new")
    monkeypatch.setattr(exp_router, "_run_experiment", lambda yaml_path, allow_busy_host=False: None)
    monkeypatch.setattr(
        exp_router,
        "evaluate_quietness_gate",
        lambda tier, allow_busy_host=False: hq.evaluate_quietness_gate(
            tier,
            allow_busy_host=allow_busy_host,
            report=_make_report(quiet=False, cpu=79.0, load_1m=6.8),
        ),
    )

    res_503 = client.post("/v1/experiments", json={"config_yaml": sample_yaml})
    assert res_503.status_code == 503
    detail = res_503.json()["detail"]
    assert detail["error"] == "host_busy"
    assert detail["experiment_id"] == "beef1234"
    assert detail["host_quietness"]["cpu_percent"] == 79.0
    assert detail["remediation"]

    # 3. Same submission with allow_busy_host=True succeeds (202) and surfaces warning detail
    res_202 = client.post(
        "/v1/experiments",
        json={"config_yaml": sample_yaml, "allow_busy_host": True},
    )
    assert res_202.status_code == 202
    data_202 = res_202.json()
    assert data_202["status"] == "queued"
    assert "override" in (data_202["detail"] or "").lower()


def test_mcp_check_host_quietness_works_without_server():
    fn = getattr(mcp_server.check_host_quietness, "fn", mcp_server.check_host_quietness)
    out = asyncio.run(fn())
    assert out["status"] in ("quiet", "busy")
    assert isinstance(out["quiet"], bool)
    assert "cpu_percent" in out and "thresholds" in out


def test_cli_host_check_exit_codes_and_json(monkeypatch, capsys):
    monkeypatch.setattr(hq, "measure_host_quietness", lambda **kw: _make_report(quiet=True))
    rc_ok = cli._cmd_host_check(as_json=True, sample_seconds=0.0)
    assert rc_ok == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["quiet"] is True

    monkeypatch.setattr(hq, "measure_host_quietness", lambda **kw: _make_report(quiet=False, cpu=66.0))
    rc_busy = cli._cmd_host_check(as_json=False, sample_seconds=0.0)
    assert rc_busy == 1
    out_txt = capsys.readouterr().out
    assert "[HOST BUSY]" in out_txt
    assert "Remediation:" in out_txt


def test_capsule_readme_renders_host_quietness_and_preserves_legacy(tmp_path: Path):
    cap = tmp_path / "a1b2c3d4"
    cap.mkdir()
    (cap / "experiment_config.yaml").write_text(
        "meta:\n"
        "  name: Quiet Gate Capsule\n"
        "  tier: verified\n"
        "execution:\n"
        "  test_suite: variant_write\n"
        "  replication: 3\n"
        "  engines: [dfv]\n",
        encoding="utf-8",
    )
    (cap / "metadata_a1b2c3d4.json").write_text(
        json.dumps(
            {
                "experiment_id": "a1b2c3d4",
                "timestamp": 1765840000,
                "generator": "sqlbenchdag@test",
                "environment": {
                    "os": "Darwin 24.0",
                    "machine": "arm64",
                    "cpu_count_physical": 8,
                    "cpu_count_logical": 8,
                    "ram_total_gb": 24.0,
                },
                "host_quietness": {
                    "status": "busy",
                    "quiet": False,
                    "policy": "warn_override",
                    "override_used": True,
                    "cpu_percent": 44.5,
                    "load_1m": 5.2,
                    "load_per_core": 0.65,
                    "ram_available_gb": 9.4,
                },
            }
        ),
        encoding="utf-8",
    )
    card = build_capsule_card(cap)
    md = render_capsule_readme(card)
    assert "**Host quietness:** busy [override_used=true] (CPU 44.5%, load 5.20 (0.65/core), 9.4 GB RAM free)" in md

    # Legacy metadata without host_quietness omits the line cleanly
    (cap / "metadata_a1b2c3d4.json").write_text(
        json.dumps(
            {
                "experiment_id": "a1b2c3d4",
                "timestamp": 1765840000,
                "generator": "sqlbenchdag@test",
                "environment": {"os": "Darwin 24.0", "machine": "arm64"},
            }
        ),
        encoding="utf-8",
    )
    legacy_md = render_capsule_readme(build_capsule_card(cap))
    assert "**Host quietness:**" not in legacy_md
