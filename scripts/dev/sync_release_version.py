#!/usr/bin/env python3
"""Synchronize release version across pyproject.toml, server.json, and CITATION.cff.

Stdlib-only (runs in release.yml before project dependencies are installed).

Usage:
    python3 scripts/dev/sync_release_version.py 0.4.0
    python3 scripts/dev/sync_release_version.py v0.4.0
    RELEASE_TAG=v0.4.0 python3 scripts/dev/sync_release_version.py --from-env RELEASE_TAG
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
VERSION_RE = re.compile(r"^v?(\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?)$")


def parse_version(raw: str) -> str:
    """Validate a version string or ``vX.Y.Z`` git tag and return bare ``X.Y.Z``."""
    cleaned = raw.strip()
    match = VERSION_RE.fullmatch(cleaned)
    if not match:
        raise ValueError(
            f"Invalid release version/tag {raw!r} "
            "(expected 'X.Y.Z' or 'vX.Y.Z', optionally with aN/bN/rcN)."
        )
    return match.group(1)


def _rewrite_pyproject_version(text: str, ver: str) -> tuple[str, str | None]:
    """Update the first top-level ``version = "..."`` line in ``pyproject.toml``."""
    lines = text.splitlines(keepends=True)
    for idx, line in enumerate(lines):
        if line.startswith("version") and "=" in line:
            key, rest = line.split("=", 1)
            if key.strip() != "version":
                continue
            stripped = rest.strip()
            if len(stripped) >= 2 and stripped[0] == '"' and '"' in stripped[1:]:
                end_quote = stripped.index('"', 1)
                old_ver = stripped[1:end_quote]
                if old_ver == ver:
                    return text, None
                newline = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
                suffix = stripped[end_quote + 1 :]
                lines[idx] = f'version = "{ver}"{suffix}{newline}'
                return "".join(lines), old_ver
    raise ValueError("Could not find top-level version in pyproject.toml")


def _rewrite_citation_version(text: str, ver: str) -> tuple[str, str | None]:
    """Update the top-level ``version: ...`` line in ``CITATION.cff``."""
    lines = text.splitlines(keepends=True)
    for idx, line in enumerate(lines):
        if line.startswith("version:"):
            newline = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
            raw_val = line[len("version:") :].strip()
            comment = ""
            if "#" in raw_val:
                raw_val, comment_part = raw_val.split("#", 1)
                raw_val = raw_val.strip()
                comment = f" #{comment_part}"
            quote = raw_val[0] if len(raw_val) >= 2 and raw_val[0] in ("'", '"') and raw_val[-1] == raw_val[0] else ""
            old_ver = raw_val[1:-1] if quote else raw_val
            if old_ver == ver:
                return text, None
            lines[idx] = f"version: {quote}{ver}{quote}{comment}{newline}"
            return "".join(lines), old_ver
    raise ValueError("Could not find top-level version in CITATION.cff")


def sync_versions(version: str, root: Path = ROOT) -> list[str]:
    """Rewrite version declarations in pyproject.toml, server.json, and CITATION.cff.

    Returns a list of human-readable change descriptions (empty if already synced).
    """
    ver = parse_version(version)
    changes: list[str] = []

    # 1. pyproject.toml ([project] version — first top-level version = "..." line)
    pyproject = root / "pyproject.toml"
    py_text = pyproject.read_text(encoding="utf-8")
    new_py, old_py = _rewrite_pyproject_version(py_text, ver)
    if old_py is not None:
        pyproject.write_text(new_py, encoding="utf-8")
        changes.append(f"pyproject.toml: {old_py} -> {ver}")

    # 2. server.json (top-level version + packages[].version)
    server_json = root / "server.json"
    try:
        raw_manifest = server_json.read_text(encoding="utf-8")
    except FileNotFoundError:
        raw_manifest = None
    if raw_manifest is not None:
        manifest = json.loads(raw_manifest)
        man_changed = False
        if manifest.get("version") != ver:
            changes.append(f"server.json version: {manifest.get('version')} -> {ver}")
            manifest["version"] = ver
            man_changed = True
        for idx, pkg in enumerate(manifest.get("packages") or []):
            if pkg.get("version") != ver:
                changes.append(
                    f"server.json packages[{idx}].version: {pkg.get('version')} -> {ver}"
                )
                pkg["version"] = ver
                man_changed = True
        if man_changed:
            server_json.write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

    # 3. CITATION.cff (top-level version: ...)
    citation = root / "CITATION.cff"
    try:
        cit_text = citation.read_text(encoding="utf-8")
    except FileNotFoundError:
        cit_text = None
    if cit_text is not None:
        new_cit, old_cit = _rewrite_citation_version(cit_text, ver)
        if old_cit is not None:
            citation.write_text(new_cit, encoding="utf-8")
            changes.append(f"CITATION.cff: {old_cit} -> {ver}")

    return changes


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Sync version across pyproject.toml, server.json, and CITATION.cff."
    )
    ap.add_argument(
        "version",
        nargs="?",
        help="Target version or git tag (e.g. 0.4.0 or v0.4.0)",
    )
    ap.add_argument(
        "--from-env",
        dest="env_var",
        help="Read target version/tag from this environment variable (e.g. RELEASE_TAG)",
    )
    args = ap.parse_args(argv)

    raw = os.getenv(args.env_var, "") if args.env_var else (args.version or "")
    if not raw:
        ap.error("Provide a version argument or --from-env VAR with a non-empty value.")

    try:
        ver = parse_version(raw)
        changes = sync_versions(ver)
    except ValueError as exc:
        print(f"sync_release_version: {exc}", file=sys.stderr)
        return 1

    if changes:
        for line in changes:
            print(f"  {line}")
        print(f"sync_release_version: synced all release manifests to {ver}.")
    else:
        print(f"sync_release_version: all release manifests already at {ver}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
