"""Stdlib-only capsule integrity and OpenTimestamps verification.

Designed to work from ANY working directory (no repository checkout or venv
required) via either a capsule directory path (``.``, ``./da65c7db``,
``/path/to/capsule``) or an 8-hex Experiment ID resolved inside ``RESULTS_DIR``
/ ``SB_RESULTS_DIR``.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import os
import re
import shutil
import subprocess
from typing import Any, Dict, Optional

_EXP_ID_RE = re.compile(r"^[0-9a-f]{8}$")


def compute_integrity_seal(results_dir: str) -> str:
    """Compute the SHA-256 seal over every file in ``results_dir`` (excluding
    ``integrity.seal`` and its sidecars such as ``integrity.seal.ots``).
    """
    hasher = hashlib.sha256()
    for root, _dirs, files in os.walk(results_dir):
        for fname in sorted(files):
            if fname == "integrity.seal" or fname.startswith("integrity.seal."):
                continue
            file_path = os.path.join(root, fname)
            rel_path = os.path.relpath(file_path, results_dir)
            hasher.update(rel_path.encode("utf-8"))
            with open(file_path, "rb") as fh:
                while chunk := fh.read(8192):
                    hasher.update(chunk)
    return hasher.hexdigest()


@dataclass(frozen=True)
class CapsuleVerificationResult:
    """Structured result of verifying a capsule's integrity seal and optional OTS proof."""

    target: str
    capsule_dir: str
    experiment_id: str
    valid: bool
    integrity_ok: bool
    stored_seal: Optional[str]
    computed_seal: Optional[str]
    timestamp_status: str  # "verified" | "pending" | "none" | "unverified" | "error"
    messages: tuple[str, ...]

    def to_dict(self) -> Dict[str, Any]:
        payload = asdict(self)
        payload["messages"] = list(self.messages)
        return payload


def resolve_capsule_dir(target: str, results_dir: Optional[str] = None) -> str:
    """Resolve ``target`` to a capsule directory path.

    Accepts:
      - Any existing directory path (e.g. ``.``, ``./da65c7db``, ``/abs/path``).
      - An 8-hex Experiment ID, resolved inside ``results_dir`` (or
        ``SB_RESULTS_DIR`` / ``sql_benchmarks.constants.RESULTS_DIR``).
    """
    expanded = os.path.expanduser(target)
    if os.path.isdir(expanded):
        return os.path.realpath(expanded)

    if _EXP_ID_RE.fullmatch(target):
        base = results_dir or os.getenv("SB_RESULTS_DIR")
        if not base:
            from ..constants import RESULTS_DIR

            base = RESULTS_DIR
        candidate = os.path.realpath(os.path.join(base, target))
        base_real = os.path.realpath(base)
        if not (candidate == base_real or candidate.startswith(base_real + os.sep)):
            raise ValueError(f"Unsafe capsule target: {target!r}")
        return candidate

    return os.path.abspath(expanded)


def verify_capsule_target(
    target: str,
    *,
    results_dir: Optional[str] = None,
    check_ots: bool = True,
) -> CapsuleVerificationResult:
    """Verify a capsule by directory path or 8-hex Experiment ID."""
    capsule_dir = resolve_capsule_dir(target, results_dir=results_dir)
    exp_id = os.path.basename(capsule_dir)
    messages: list[str] = []

    if not os.path.isdir(capsule_dir):
        msg = f"ERROR: Result capsule not found at {capsule_dir}"
        return CapsuleVerificationResult(
            target=target,
            capsule_dir=capsule_dir,
            experiment_id=exp_id,
            valid=False,
            integrity_ok=False,
            stored_seal=None,
            computed_seal=None,
            timestamp_status="none",
            messages=(msg,),
        )

    seal_path = os.path.join(capsule_dir, "integrity.seal")
    try:
        with open(seal_path, "r", encoding="utf-8") as fh:
            stored = fh.read().strip()
    except FileNotFoundError:
        msg = f"WARNING: Capsule {exp_id} is UNSEALED (no integrity.seal)."
        return CapsuleVerificationResult(
            target=target,
            capsule_dir=capsule_dir,
            experiment_id=exp_id,
            valid=False,
            integrity_ok=False,
            stored_seal=None,
            computed_seal=None,
            timestamp_status="none",
            messages=(msg,),
        )

    computed = compute_integrity_seal(capsule_dir)
    if computed != stored:
        messages.extend(
            [
                f"CRITICAL: integrity violation in {exp_id}!",
                f"  stored:   {stored}",
                f"  computed: {computed}",
            ]
        )
        return CapsuleVerificationResult(
            target=target,
            capsule_dir=capsule_dir,
            experiment_id=exp_id,
            valid=False,
            integrity_ok=False,
            stored_seal=stored,
            computed_seal=computed,
            timestamp_status="none",
            messages=tuple(messages),
        )

    messages.append(f"[1/2] INTEGRITY  OK — {exp_id} bytes match the seal.")

    ots_path = seal_path + ".ots"
    if not check_ots or not os.path.isfile(ots_path):
        messages.append("[2/2] TIMESTAMP  — no integrity.seal.ots (capsule not timestamped).")
        return CapsuleVerificationResult(
            target=target,
            capsule_dir=capsule_dir,
            experiment_id=exp_id,
            valid=True,
            integrity_ok=True,
            stored_seal=stored,
            computed_seal=computed,
            timestamp_status="none",
            messages=tuple(messages),
        )

    ots_bin = shutil.which("ots")
    if not ots_bin:
        messages.append(
            "[2/2] TIMESTAMP  — integrity.seal.ots present but `ots` client not "
            "installed; skipping (pip install opentimestamps-client)."
        )
        return CapsuleVerificationResult(
            target=target,
            capsule_dir=capsule_dir,
            experiment_id=exp_id,
            valid=True,
            integrity_ok=True,
            stored_seal=stored,
            computed_seal=computed,
            timestamp_status="unverified",
            messages=tuple(messages),
        )

    proc = subprocess.run([ots_bin, "verify", ots_path], capture_output=True, text=True)
    out = (proc.stdout + proc.stderr).lower()
    if "pending" in out:
        messages.append(
            f"[2/2] TIMESTAMP  PENDING — calendars committed (submission time "
            f"attested); run `ots upgrade {ots_path}` after the next Bitcoin "
            f"block to finalize the trustless proof."
        )
        ts_status = "pending"
        valid = True
    elif "success" in out or "attests existence" in out or "bitcoin block" in out:
        messages.append("[2/2] TIMESTAMP  OK — seal anchored to the Bitcoin blockchain.")
        ts_status = "verified"
        valid = True
    else:
        messages.append(f"[2/2] TIMESTAMP  could not be verified:\n{proc.stdout}{proc.stderr}")
        ts_status = "error"
        valid = False

    return CapsuleVerificationResult(
        target=target,
        capsule_dir=capsule_dir,
        experiment_id=exp_id,
        valid=valid,
        integrity_ok=True,
        stored_seal=stored,
        computed_seal=computed,
        timestamp_status=ts_status,
        messages=tuple(messages),
    )
