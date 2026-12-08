"""Stdlib-only capsule integrity and OpenTimestamps verification.

Designed to work from ANY working directory (no repository checkout or venv
required) via:
  - A local capsule directory path (``.``, ``./da65c7db``, ``/path/to/capsule``).
  - An 8-hex Experiment ID resolved inside local ``RESULTS_DIR`` /
    ``SB_RESULTS_DIR``, or fetched directly from GitHub's published archive
    (``codeload.github.com``) when not present locally.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import hashlib
import http.client
import io
import itertools
import os
import posixpath
import re
import shutil
import subprocess
import tarfile
import tempfile
from typing import Any, Dict, Iterator, List, Optional, Tuple

_EXP_ID_RE = re.compile(r"^[0-9a-f]{8}$")
_GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_GIT_REF_RE = re.compile(r"^[A-Za-z0-9_./-]+$")
_MAX_LEGACY_SUBDIRS_PER_NODE = 4
_MAX_LEGACY_PERMUTATIONS = 128

DEFAULT_CAPSULE_REPO = "rctruta/sql-benchmarks-dagster"
DEFAULT_CAPSULE_REF = "main"
_CAPSULE_ARCHIVE_SUBPATH = "sql_benchmarks/experiments/results"
_MAX_TARBALL_BYTES = 64 * 1024 * 1024
_MAX_EXTRACTED_FILES = 2_000
_MAX_EXTRACTED_BYTES = 100 * 1024 * 1024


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
    source: str = "local"

    def to_dict(self) -> Dict[str, Any]:
        payload = asdict(self)
        payload["messages"] = list(self.messages)
        return payload


def _validate_github_source(repo: str, ref: str) -> Tuple[str, str]:
    """Validate ``owner/repo`` and git ``ref`` strictly before building a request path."""
    if not _GITHUB_REPO_RE.fullmatch(repo) or ".." in repo:
        raise ValueError(f"Invalid GitHub repository '{repo}' (expected 'owner/repo').")
    if (
        not _GIT_REF_RE.fullmatch(ref)
        or ".." in ref
        or ref.startswith("/")
        or ref.endswith("/")
    ):
        raise ValueError(f"Invalid git ref '{ref}'.")
    return repo, ref


def _download_github_archive(repo: str, ref: str, *, timeout: int = 30) -> bytes:
    """Download a repository gzip tarball directly from ``codeload.github.com`` over HTTPS."""
    repo, ref = _validate_github_source(repo, ref)
    request_path = f"/{repo}/tar.gz/{ref}"
    conn = http.client.HTTPSConnection("codeload.github.com", timeout=timeout)
    try:
        conn.request(
            "GET",
            request_path,
            headers={"User-Agent": "sqlbenchdag-verify/0.3"},
        )
        resp = conn.getresponse()
        if resp.status != 200:
            raise RuntimeError(
                f"GitHub archive request failed (HTTP {resp.status}) for "
                f"github.com/{repo}@{ref}"
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > _MAX_TARBALL_BYTES:
                raise RuntimeError(
                    f"GitHub archive exceeded {_MAX_TARBALL_BYTES} byte safety cap."
                )
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        conn.close()


def _extract_capsule_from_tarball(
    tar_bytes: bytes,
    exp_id: str,
    dest_dir: str,
) -> int:
    """Safely extract only regular files under ``results/<exp_id>/`` from ``tar_bytes``.

    Rejects symlinks, hardlinks, path traversal (``..``), absolute paths, and
    excessive file counts or extracted sizes. Returns number of extracted files.
    """
    if not _EXP_ID_RE.fullmatch(exp_id):
        raise ValueError(f"Invalid experiment_id: {exp_id!r}")

    marker = f"/{_CAPSULE_ARCHIVE_SUBPATH}/{exp_id}/"
    dest_root = os.path.realpath(dest_dir)
    os.makedirs(dest_root, exist_ok=True)
    extracted_files = 0
    extracted_bytes = 0

    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            raw_name = member.name.replace("\\", "/")
            idx = raw_name.find(marker)
            if idx == -1:
                continue
            rel = raw_name[idx + len(marker) :]
            norm_rel = posixpath.normpath(rel)
            if (
                not rel
                or norm_rel in (".", "..")
                or norm_rel.startswith("/")
                or norm_rel.startswith("../")
                or "/../" in f"/{norm_rel}/"
            ):
                raise ValueError(f"Unsafe archive member path: {member.name!r}")

            parts = norm_rel.split("/")
            out_path = os.path.realpath(os.path.join(dest_root, *parts))
            if not out_path.startswith(dest_root + os.sep):
                raise ValueError(f"Archive path escapes destination: {member.name!r}")

            extracted_files += 1
            if extracted_files > _MAX_EXTRACTED_FILES:
                raise RuntimeError(
                    f"Capsule archive exceeded {_MAX_EXTRACTED_FILES} file safety cap."
                )

            src = tf.extractfile(member)
            if src is None:
                continue
            data = src.read()
            extracted_bytes += len(data)
            if extracted_bytes > _MAX_EXTRACTED_BYTES:
                raise RuntimeError(
                    f"Capsule archive exceeded {_MAX_EXTRACTED_BYTES} byte safety cap."
                )
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
            with open(out_path, "wb") as out_fh:
                out_fh.write(data)

    return extracted_files


def _verify_capsule_directory(
    target: str,
    capsule_dir: str,
    exp_id: str,
    *,
    check_ots: bool = True,
    source: str = "local",
    prefix_messages: tuple[str, ...] = (),
) -> CapsuleVerificationResult:
    """Verify an already-resolved local capsule directory."""
    messages: list[str] = list(prefix_messages)
    seal_path = os.path.join(capsule_dir, "integrity.seal")
    try:
        with open(seal_path, "r", encoding="utf-8") as fh:
            stored = fh.read().strip()
    except FileNotFoundError:
        messages.append(f"WARNING: Capsule {exp_id} is UNSEALED (no integrity.seal).")
        return CapsuleVerificationResult(
            target=target,
            capsule_dir=capsule_dir,
            experiment_id=exp_id,
            valid=False,
            integrity_ok=False,
            stored_seal=None,
            computed_seal=None,
            timestamp_status="none",
            messages=tuple(messages),
            source=source,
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
            source=source,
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
            source=source,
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
            source=source,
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
        source=source,
    )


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


@contextmanager
def open_capsule_dir(
    target: str,
    *,
    results_dir: Optional[str] = None,
    repo: str = DEFAULT_CAPSULE_REPO,
    ref: str = DEFAULT_CAPSULE_REF,
    allow_remote: bool = True,
) -> Iterator[Tuple[str, str, str]]:
    """Yield ``(capsule_dir, experiment_id, source)`` for a local or published capsule.

    Checks local paths / ``results_dir`` first. When ``target`` is a bare 8-hex
    Experiment ID not present locally and ``allow_remote=True``, downloads the
    published capsule safely from ``github.com/<repo>@<ref>`` into a temporary
    directory and cleans it up on exit.
    """
    capsule_dir = resolve_capsule_dir(target, results_dir=results_dir)
    exp_id = os.path.basename(capsule_dir)

    if os.path.isdir(capsule_dir):
        yield capsule_dir, exp_id, "local"
        return

    if allow_remote and _EXP_ID_RE.fullmatch(target):
        _validate_github_source(repo, ref)
        tar_bytes = _download_github_archive(repo, ref)
        with tempfile.TemporaryDirectory(prefix=f"sqlbench_capsule_{target}_") as tmpdir:
            extracted_dir = os.path.join(tmpdir, target)
            n_files = _extract_capsule_from_tarball(tar_bytes, target, extracted_dir)
            if n_files == 0:
                raise FileNotFoundError(
                    f"Capsule '{target}' was not found locally or in github.com/{repo}@{ref}."
                )
            yield extracted_dir, target, f"github:{repo}@{ref}"
            return

    raise FileNotFoundError(f"Result capsule not found at {capsule_dir}")


def verify_capsule_target(
    target: str,
    *,
    results_dir: Optional[str] = None,
    check_ots: bool = True,
    repo: str = DEFAULT_CAPSULE_REPO,
    ref: str = DEFAULT_CAPSULE_REF,
    allow_remote: bool = True,
) -> CapsuleVerificationResult:
    """Verify a capsule by directory path or 8-hex Experiment ID.

    Checks local paths / local ``results_dir`` first (offline). If ``target``
    is a bare 8-hex Experiment ID not found locally and ``allow_remote=True``,
    fetches the published capsule directly from ``github.com/<repo>@<ref>``
    into a temporary directory and verifies its integrity seal.
    """
    capsule_dir = resolve_capsule_dir(target, results_dir=results_dir)
    exp_id = os.path.basename(capsule_dir)

    if os.path.isdir(capsule_dir):
        return _verify_capsule_directory(
            target, capsule_dir, exp_id, check_ots=check_ots, source="local"
        )

    if allow_remote and _EXP_ID_RE.fullmatch(target):
        remote_source = f"github:{repo}@{ref}"
        try:
            _validate_github_source(repo, ref)
            tar_bytes = _download_github_archive(repo, ref)
            with tempfile.TemporaryDirectory(prefix=f"sqlbench_verify_{target}_") as tmpdir:
                extracted_dir = os.path.join(tmpdir, target)
                n_files = _extract_capsule_from_tarball(tar_bytes, target, extracted_dir)
                if n_files == 0:
                    return CapsuleVerificationResult(
                        target=target,
                        capsule_dir=f"https://github.com/{repo}/tree/{ref}/{_CAPSULE_ARCHIVE_SUBPATH}/{target}",
                        experiment_id=target,
                        valid=False,
                        integrity_ok=False,
                        stored_seal=None,
                        computed_seal=None,
                        timestamp_status="none",
                        messages=(
                            f"ERROR: Capsule '{target}' was not found locally or in "
                            f"github.com/{repo}@{ref}.",
                        ),
                        source=remote_source,
                    )
                res = _verify_capsule_directory(
                    target,
                    extracted_dir,
                    target,
                    check_ots=check_ots,
                    source=remote_source,
                    prefix_messages=(
                        f"[0/2] FETCHED    — {target} ({n_files} files) from "
                        f"github.com/{repo}@{ref}.",
                    ),
                )
                return CapsuleVerificationResult(
                    target=res.target,
                    capsule_dir=f"https://github.com/{repo}/tree/{ref}/{_CAPSULE_ARCHIVE_SUBPATH}/{target}",
                    experiment_id=res.experiment_id,
                    valid=res.valid,
                    integrity_ok=res.integrity_ok,
                    stored_seal=res.stored_seal,
                    computed_seal=res.computed_seal,
                    timestamp_status=res.timestamp_status,
                    messages=res.messages,
                    source=remote_source,
                )
        except Exception as exc:
            return CapsuleVerificationResult(
                target=target,
                capsule_dir=capsule_dir,
                experiment_id=target,
                valid=False,
                integrity_ok=False,
                stored_seal=None,
                computed_seal=None,
                timestamp_status="none",
                messages=(
                    f"ERROR: Capsule '{target}' not found locally and remote fetch "
                    f"from github.com/{repo}@{ref} failed: {exc}",
                ),
                source=remote_source,
            )

    msgs = [f"ERROR: Result capsule not found at {capsule_dir}"]
    trailing = os.path.basename(target.rstrip("/\\"))
    if _EXP_ID_RE.fullmatch(trailing) and trailing != target:
        msgs.append(
            f"Hint: To fetch and verify published capsule '{trailing}' directly from "
            f"GitHub without a local clone, run: uvx sqlbenchdag verify {trailing}"
        )
    return CapsuleVerificationResult(
        target=target,
        capsule_dir=capsule_dir,
        experiment_id=exp_id,
        valid=False,
        integrity_ok=False,
        stored_seal=None,
        computed_seal=None,
        timestamp_status="none",
        messages=tuple(msgs),
        source="local",
    )
