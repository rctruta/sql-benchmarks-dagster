"""Pre-flight host quietness metrology gate for reproducible benchmark runs.

Measures host CPU utilization, 1/5/15-minute load averages, and available RAM
before a benchmark starts so publication-grade (``tier: verified``) capsules
are not silently skewed by background CPU contention or memory pressure.

Policy by tier (default ``SB_QUIET_GATE=auto``):
- ``verified``: blocks execution when the host exceeds quiet thresholds unless
  explicitly overridden (``--allow-busy-host``, ``SB_ALLOW_BUSY_HOST=1``, or
  ``allow_busy_host=True`` in REST/MCP). Overrides are permanently disclosed
  in ``metadata_<id>.json`` (``override_used: true``).
- ``exploratory`` / undeclared: advisory warning only (never blocks rapid
  iteration), while still stamping the pre-flight reading into capsule metadata.
"""
from __future__ import annotations

import datetime
import os
from typing import Any, Dict, List, Optional

import psutil
from pydantic import BaseModel, ConfigDict, Field

DEFAULT_MAX_CPU_PERCENT = 25.0
DEFAULT_MAX_LOAD_PER_CORE = 0.75
DEFAULT_MIN_AVAILABLE_RAM_GB = 2.0
DEFAULT_SAMPLE_SECONDS = 0.5

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_VALID_GATE_MODES = frozenset({"auto", "strict", "warn", "off"})


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        val = float(raw.strip())
    except ValueError:
        return default
    return val if val >= 0.0 else default


def _env_bool(name: str) -> bool:
    raw = os.getenv(name)
    return bool(raw and raw.strip().lower() in _TRUTHY)


def _normalize_gate_mode(mode: Optional[str]) -> str:
    candidate = (mode if mode is not None else os.getenv("SB_QUIET_GATE", "auto")).strip().lower()
    return candidate if candidate in _VALID_GATE_MODES else "auto"


class HostQuietnessReport(BaseModel):
    """Frozen pre-flight host quietness snapshot (machine- and human-readable)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: str  # "quiet" | "busy"
    quiet: bool
    cpu_percent: float = Field(ge=0.0)
    load_1m: Optional[float] = Field(default=None, ge=0.0)
    load_5m: Optional[float] = Field(default=None, ge=0.0)
    load_15m: Optional[float] = Field(default=None, ge=0.0)
    cpu_count_logical: Optional[int] = Field(default=None, ge=1)
    cpu_count_physical: Optional[int] = Field(default=None, ge=1)
    load_per_core: Optional[float] = Field(default=None, ge=0.0)
    ram_available_gb: float = Field(ge=0.0)
    thresholds: Dict[str, float]
    reasons: List[str] = Field(default_factory=list)
    remediation: List[str] = Field(default_factory=list)
    sampled_at_utc: str

    def to_summary(self) -> str:
        parts: List[str] = [f"CPU {self.cpu_percent:.1f}%"]
        if self.load_1m is not None and self.cpu_count_logical:
            parts.append(
                f"load {self.load_1m:.2f}/{self.cpu_count_logical} cores "
                f"({self.load_per_core:.2f}/core)"
            )
        elif self.load_1m is not None:
            parts.append(f"load {self.load_1m:.2f}")
        parts.append(f"{self.ram_available_gb:.1f} GB RAM free")
        return f"{self.status} ({', '.join(parts)})"


class QuietnessGateDecision(BaseModel):
    """Result of evaluating host quietness against an experiment tier & policy."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    allowed: bool
    policy: str  # "enforce" | "warn" | "warn_override" | "off"
    tier: str
    override_used: bool = False
    report: HostQuietnessReport
    message: str

    def to_metadata_dict(self) -> Dict[str, Any]:
        """Serialize compactly for ``metadata_<id>.json``."""
        return {
            "status": self.report.status,
            "quiet": self.report.quiet,
            "policy": self.policy,
            "override_used": self.override_used,
            "cpu_percent": self.report.cpu_percent,
            "load_1m": self.report.load_1m,
            "load_5m": self.report.load_5m,
            "load_15m": self.report.load_15m,
            "load_per_core": self.report.load_per_core,
            "ram_available_gb": self.report.ram_available_gb,
            "thresholds": dict(self.report.thresholds),
            "reasons": list(self.report.reasons),
            "sampled_at_utc": self.report.sampled_at_utc,
        }

    def to_rejection_payload(self, experiment_id: Optional[str] = None) -> Dict[str, Any]:
        """Structured payload returned to REST/MCP agents when a run is blocked."""
        payload: Dict[str, Any] = {
            "error": "host_busy",
            "stage": "host_quietness",
            "tier": self.tier,
            "policy": self.policy,
            "message": self.message,
            "host_quietness": self.report.model_dump(),
            "remediation": list(self.report.remediation),
        }
        if experiment_id:
            payload["experiment_id"] = experiment_id
        return payload


def measure_host_quietness(
    *,
    sample_seconds: float = DEFAULT_SAMPLE_SECONDS,
    max_cpu_percent: Optional[float] = None,
    max_load_per_core: Optional[float] = None,
    min_available_ram_gb: Optional[float] = None,
) -> HostQuietnessReport:
    """Sample live host CPU, load average, and free RAM against quiet thresholds."""
    cpu_limit = (
        float(max_cpu_percent)
        if max_cpu_percent is not None
        else _env_float("SB_QUIET_MAX_CPU_PCT", DEFAULT_MAX_CPU_PERCENT)
    )
    load_limit = (
        float(max_load_per_core)
        if max_load_per_core is not None
        else _env_float("SB_QUIET_MAX_LOAD_PER_CORE", DEFAULT_MAX_LOAD_PER_CORE)
    )
    ram_limit = (
        float(min_available_ram_gb)
        if min_available_ram_gb is not None
        else _env_float("SB_QUIET_MIN_RAM_GB", DEFAULT_MIN_AVAILABLE_RAM_GB)
    )

    interval = max(0.0, float(sample_seconds))
    cpu_pct = round(float(psutil.cpu_percent(interval=interval)), 1)
    logical = psutil.cpu_count(logical=True)
    physical = psutil.cpu_count(logical=False)
    ram_avail_gb = round(psutil.virtual_memory().available / (1024 ** 3), 2)

    load_1m: Optional[float] = None
    load_5m: Optional[float] = None
    load_15m: Optional[float] = None
    load_per_core: Optional[float] = None
    if hasattr(os, "getloadavg"):
        try:
            l1, l5, l15 = os.getloadavg()
            load_1m = round(float(l1), 2)
            load_5m = round(float(l5), 2)
            load_15m = round(float(l15), 2)
            if logical and logical > 0:
                load_per_core = round(load_1m / logical, 3)
        except OSError:
            pass

    reasons: List[str] = []
    if cpu_pct > cpu_limit:
        reasons.append(
            f"CPU utilization {cpu_pct:.1f}% exceeds quiet threshold {cpu_limit:.1f}%"
        )
    if load_per_core is not None and load_per_core > load_limit:
        reasons.append(
            f"1-min load {load_1m:.2f} across {logical} logical cores "
            f"({load_per_core:.2f}/core) exceeds threshold {load_limit:.2f}/core"
        )
    if ram_avail_gb < ram_limit:
        reasons.append(
            f"Available RAM {ram_avail_gb:.2f} GB is below minimum {ram_limit:.2f} GB"
        )

    quiet = len(reasons) == 0
    remediation: List[str] = []
    if not quiet:
        remediation = [
            "Close heavy background apps/builds or wait 30-60s and re-check via "
            "`sqlbench host-check` (or MCP `check_host_quietness()`).",
            "For exploratory / dev runs, set `meta.tier: exploratory` (advisory only) "
            "or pass `--allow-busy-host` / `allow_busy_host=True` / `SB_ALLOW_BUSY_HOST=1` "
            "(the override is recorded in capsule metadata).",
            "For zero-contention publication measurements, run on an idle dedicated or "
            "bare-metal host.",
        ]

    sampled_at = datetime.datetime.now(tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return HostQuietnessReport(
        status="quiet" if quiet else "busy",
        quiet=quiet,
        cpu_percent=cpu_pct,
        load_1m=load_1m,
        load_5m=load_5m,
        load_15m=load_15m,
        cpu_count_logical=logical,
        cpu_count_physical=physical,
        load_per_core=load_per_core,
        ram_available_gb=ram_avail_gb,
        thresholds={
            "max_cpu_percent": cpu_limit,
            "max_load_per_core": load_limit,
            "min_available_ram_gb": ram_limit,
        },
        reasons=reasons,
        remediation=remediation,
        sampled_at_utc=sampled_at,
    )


def evaluate_quietness_gate(
    tier: Optional[str],
    *,
    allow_busy_host: bool = False,
    gate_mode: Optional[str] = None,
    sample_seconds: float = DEFAULT_SAMPLE_SECONDS,
    max_cpu_percent: Optional[float] = None,
    max_load_per_core: Optional[float] = None,
    min_available_ram_gb: Optional[float] = None,
    report: Optional[HostQuietnessReport] = None,
) -> QuietnessGateDecision:
    """Evaluate whether an experiment of ``tier`` should proceed on this host."""
    norm_tier = str(tier).strip().lower() if tier else "undeclared"
    mode = _normalize_gate_mode(gate_mode)
    override_requested = bool(allow_busy_host) or _env_bool("SB_ALLOW_BUSY_HOST")

    measured = report or measure_host_quietness(
        sample_seconds=0.0 if mode == "off" else sample_seconds,
        max_cpu_percent=max_cpu_percent,
        max_load_per_core=max_load_per_core,
        min_available_ram_gb=min_available_ram_gb,
    )

    if mode == "off":
        return QuietnessGateDecision(
            allowed=True,
            policy="off",
            tier=norm_tier,
            override_used=False,
            report=measured,
            message=f"Host quietness gate disabled (SB_QUIET_GATE=off); snapshot: {measured.to_summary()}.",
        )

    should_enforce = mode == "strict" or (mode == "auto" and norm_tier == "verified")

    if measured.quiet:
        return QuietnessGateDecision(
            allowed=True,
            policy="enforce" if should_enforce else "warn",
            tier=norm_tier,
            override_used=False,
            report=measured,
            message=f"Host quietness check passed: {measured.to_summary()}.",
        )

    reason_text = "; ".join(measured.reasons)
    if should_enforce and not override_requested:
        return QuietnessGateDecision(
            allowed=False,
            policy="enforce",
            tier=norm_tier,
            override_used=False,
            report=measured,
            message=(
                f"Host too busy for tier='{norm_tier}' benchmark: {reason_text}. "
                f"Snapshot: {measured.to_summary()}. "
                "Wait for host load to settle (check via `sqlbench host-check` or "
                "`check_host_quietness()`), or override explicitly with "
                "`--allow-busy-host` / `allow_busy_host=True` / `SB_ALLOW_BUSY_HOST=1`."
            ),
        )

    if should_enforce and override_requested:
        return QuietnessGateDecision(
            allowed=True,
            policy="warn_override",
            tier=norm_tier,
            override_used=True,
            report=measured,
            message=(
                f"Host busy ({reason_text}), proceeding for tier='{norm_tier}' because "
                "busy-host override is enabled (recorded in capsule metadata)."
            ),
        )

    return QuietnessGateDecision(
        allowed=True,
        policy="warn",
        tier=norm_tier,
        override_used=False,
        report=measured,
        message=(
            f"Advisory: host is busy ({reason_text}); continuing because "
            f"tier='{norm_tier}' is non-verified (snapshot recorded in capsule metadata)."
        ),
    )
