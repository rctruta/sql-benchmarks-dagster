"""Stdlib-only capsule integrity and OpenTimestamps verification.

Designed to work from ANY working directory (no repository checkout or venv
required) via either a capsule directory path (``.``, ``./da65c7db``,
``/path/to/capsule``) or an 8-hex Experiment ID resolved inside ``RESULTS_DIR``
/ ``SB_RESULTS_DIR``.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import itertools
import os
import re
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Tuple

_EXP_ID_RE = re.compile(r"^[0-9a-f]{8}$")
_MAX_LEGACY_SUBDIRS_PER_NODE = 4
_MAX_LEGACY_PERMUTATIONS = 128


def compute_integrity_seal(results_dir: str) -> str:
    """Compute the canonical, OS-independent SHA-256 seal over ``results_dir``.

    Sorts subdirectories (``dirs.sort()``) and filenames (``sorted(files)``) at
    every level and normalizes relative paths to POSIX ``/``, excluding
    ``integrity.seal`` and its sidecars (e.g. ``integrity.seal.ots``).
    """
    hasher = hashlib.sha256()
    for root, dirs, files in os.walk(results_dir):
        dirs.sort()
        for fname in sorted(files):
            if fname == "integrity.seal" or fname.startswith("integrity.seal."):
                continue
            file_path = os.path.join(root, fname)
            rel_path = os.path.relpath(file_path, results_dir).replace(os.sep, "/")
            hasher.update(rel_path.encode("utf-8"))
            with open(file_path, "rb") as fh:
                while chunk := fh.read(8192):
                    hasher.update(chunk)
    return hasher.hexdigest()


def _matches_legacy_unsorted_dir_seal(results_dir: str, stored_seal: str) -> bool:
    """Backwards-compatibility check for legacy capsules sealed before ``dirs.sort()``.

    Prior versions called ``os.walk`` without sorting ``dirs``, so capsules sealed
    on one filesystem (e.g. macOS APFS) visited subdirectories in a different order
    than on another (e.g. Linux ext4). Checking bounded permutations of existing
    subdirectory names preserves cryptographic tamper-evidence over every file
    name and byte while keeping legacy Bitcoin-timestamped seals verifiable
    across OSes.
    """
    tree: Dict[str, Tuple[List[str], List[Tuple[bytes, bytes]]]] = {}
    for root, dirs, files in os.walk(results_dir):
        sorted_dirs = sorted(dirs)
        file_entries: List[Tuple[bytes, bytes]] = []
        for fname in sorted(files):
            if fname == "integrity.seal" or fname.startswith("integrity.seal."):
                continue
            file_path = os.path.join(root, fname)
            rel_bytes = os.path.relpath(file_path, results_dir).replace(os.sep, "/").encode("utf-8")
            with open(file_path, "rb") as fh:
                file_entries.append((rel_bytes, fh.read()))
        tree[root] = (sorted_dirs, file_entries)

    branch_nodes = [r for r, (ds, _) in sorted(tree.items()) if len(ds) > 1]
    if not branch_nodes:
        return False
    if any(len(tree[r][0]) > _MAX_LEGACY_SUBDIRS_PER_NODE for r in branch_nodes):
        return False

    perm_lists = [list(itertools.permutations(tree[r][0])) for r in branch_nodes]
    total = 1
    for pl in perm_lists:
        total *= len(pl)
        if total > _MAX_LEGACY_PERMUTATIONS:
            return False

    for combo in itertools.product(*perm_lists):
        order_map = dict(zip(branch_nodes, combo))
        hasher = hashlib.sha256()
        stack = [results_dir]
        while stack:
            cur = stack.pop()
            ds, file_entries = tree[cur]
            for rel_bytes, data in file_entries:
                hasher.update(rel_bytes)
                hasher.update(data)
            sub_order = order_map.get(cur, ds)
            for subdir in reversed(sub_order):
                stack.append(os.path.join(cur, subdir))
        if hasher.hexdigest() == stored_seal:
            return True
    return False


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
    legacy_match = False
    if computed != stored:
        legacy_match = _matches_legacy_unsorted_dir_seal(capsule_dir, stored)

    if computed != stored and not legacy_match:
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

    if legacy_match:
        messages.append(
            f"[1/2] INTEGRITY  OK — {exp_id} bytes match the seal (legacy directory-order seal)."
        )
    else:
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
            computed_seal=stored if legacy_match else computed,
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
            computed_seal=stored if legacy_match else computed,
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
        computed_seal=stored if legacy_match else computed,
        timestamp_status=ts_status,
        messages=tuple(messages),
    )
