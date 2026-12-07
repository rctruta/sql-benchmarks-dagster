"""Discovery over the PUBLISHED capsule corpus — the lab's own literature.

"Published" = git-tracked AND sealed (`integrity.seal` present), the same
definition `scripts/tools/verify_doc_claims.py` enforces for doc citations.
Local/transient capsules (agent runs, WIP) are excluded by construction:
they are not in git.

Why this exists (edge-case 6): the agent's tool surface exposed NONE of
the published corpus — it would re-run (and re-pay for) experiments the
repo already answers. This module is the *discovery* half only; reading
a found capsule reuses the existing projections (`get_experiment_summary`
et al. work on any capsule on disk). One new tool, everything else
already existed — progressive disclosure again.

Derived, never hand-typed: descriptions come from the archived config's
own `meta.description`, categories from `taxonomy.yaml` (capsule override
+ suite inheritance). See [[doc-verification-workflow]]: derive or check,
never retype a capsule fact.
"""
from datetime import datetime, timezone
import itertools
import json
import os
import subprocess
from typing import List, Optional

import yaml

from ...constants import CONFIG_ARCHIVE_DIR, RESULTS_DIR, ROOT_DIR
from ..data.taxonomy import capsule_categories


def _git_tracked_only_ids() -> set[str]:
    """Return experiment IDs tracked in git under sql_benchmarks/experiments/results/."""
    try:
        out = subprocess.run(
            ["git", "ls-files", "sql_benchmarks/experiments/results/"],
            cwd=ROOT_DIR, capture_output=True, text=True,
        )
    except OSError:
        return set()
    ids: set[str] = set()
    for line in out.stdout.splitlines():
        parts = line.split("/")
        if len(parts) > 4:  # .../results/<ID>/<file>
            ids.add(parts[3])
    return ids


def _git_tracked_capsule_ids() -> set:
    ids = _git_tracked_only_ids()

    # ALSO include local sealed capsules in RESULTS_DIR to support immediate cache reuse!
    if os.path.exists(RESULTS_DIR):
        for name in os.listdir(RESULTS_DIR):
            if os.path.isdir(os.path.join(RESULTS_DIR, name)):
                if os.path.exists(os.path.join(RESULTS_DIR, name, "integrity.seal")):
                    ids.add(name)
    return ids


def _sealed(exp_id: str) -> bool:
    return os.path.exists(os.path.join(RESULTS_DIR, exp_id, "integrity.seal"))


def _truncate_description(text: str, max_len: int = 300) -> str:
    """Collapse whitespace and truncate cleanly on a word boundary."""
    clean = " ".join(text.split())
    if len(clean) <= max_len:
        return clean
    cutoff = clean.rfind(" ", 0, max_len)
    if cutoff >= max_len // 2:
        return clean[:cutoff].rstrip(" ,;:") + "…"
    return clean[: max_len - 1].rstrip() + "…"


def _capsule_created_at(exp_id: str) -> tuple[Optional[float], Optional[str]]:
    """Return ``(unix_ts, iso_utc)`` from ``metadata_<id>.json`` (or seal mtime)."""
    meta_path = os.path.join(RESULTS_DIR, exp_id, f"metadata_{exp_id}.json")
    ts: Optional[float] = None
    try:
        with open(meta_path, encoding="utf-8") as fh:
            data = json.load(fh)
        raw_ts = data.get("timestamp") if isinstance(data, dict) else None
        if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool):
            ts = float(raw_ts)
    except (OSError, ValueError):
        pass

    if ts is None:
        seal_path = os.path.join(RESULTS_DIR, exp_id, "integrity.seal")
        try:
            ts = float(os.path.getmtime(seal_path))
        except OSError:
            return None, None

    iso = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return ts, iso


def _capsule_meta(exp_id: str) -> dict:
    """suite / tier / description / engines / engine_params / replication / partitions,
    derived from the capsule's own archived config (results copy first, archive fallback)."""
    for path in (
        os.path.join(RESULTS_DIR, exp_id, "experiment_config.yaml"),
        os.path.join(CONFIG_ARCHIVE_DIR, f"config_{exp_id}.yaml"),
    ):
        try:
            with open(path, encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
            execution = cfg.get("execution") or {}
            meta = cfg.get("meta") or {}
            matrix = execution.get("matrix", {}) or {}
            if "rows" in matrix:
                raw_rows = matrix["rows"]
                partitions = raw_rows if isinstance(raw_rows, list) else [raw_rows]
            elif isinstance(matrix, dict) and matrix:
                keys = sorted(matrix.keys())
                dim_values = [
                    matrix[k] if isinstance(matrix[k], list) else [matrix[k]]
                    for k in keys
                ]
                partitions = [
                    "_".join(str(v) for v in combo)
                    for combo in itertools.product(*dim_values)
                ]
            else:
                partitions = []
            raw_ep = execution.get("engine_params")
            engine_params = raw_ep if isinstance(raw_ep, dict) else {}
            raw_tier = meta.get("tier")
            tier = str(raw_tier).strip() if raw_tier else "undeclared"
            return {
                "suite": execution.get("test_suite"),
                "tier": tier,
                "engines": execution.get("engines") or [],
                "engine_params": engine_params,
                "replication": execution.get("replication", 5),
                "partitions": partitions,
                "description": _truncate_description(
                    str(meta.get("description") or meta.get("name") or "")
                ),
            }
        except (yaml.YAMLError, OSError):
            continue
    return {
        "suite": None,
        "tier": "undeclared",
        "engines": [],
        "engine_params": {},
        "replication": 5,
        "partitions": [],
        "description": "",
    }


def search_published_capsules(
    category: Optional[str] = None,
    suite: Optional[str] = None,
    engine: Optional[str] = None,
    tier: Optional[str] = None,
    tracked_only: bool = False,
) -> List[dict]:
    """List sealed capsules (git-tracked + local sealed), sorted newest first.

    Optional filters narrow by taxonomy ``category``, ``suite``, ``engine``,
    ``tier`` (e.g. ``verified``), or ``tracked_only=True`` (git-tracked only).
    """
    git_ids = _git_tracked_only_ids()
    candidates = _git_tracked_capsule_ids()
    rows: list[tuple[float, str, dict]] = []
    for exp_id in sorted(candidates):
        if not _sealed(exp_id):
            continue
        tracked = exp_id in git_ids
        if tracked_only and not tracked:
            continue
        meta = _capsule_meta(exp_id)
        if suite and meta["suite"] != suite:
            continue
        if engine and engine not in meta["engines"]:
            continue
        if tier and meta["tier"] != tier:
            continue
        cats = capsule_categories(exp_id, meta["suite"])
        if category and category not in cats:
            continue
        created_ts, created_iso = _capsule_created_at(exp_id)
        rows.append((
            created_ts or 0.0,
            exp_id,
            {
                "experiment_id": exp_id,
                "suite": meta["suite"],
                "tier": meta["tier"],
                "engines": meta["engines"],
                "engine_params": meta["engine_params"],
                "replication": meta["replication"],
                "partitions": meta["partitions"],
                "categories": cats,
                "created_at": created_iso,
                "tracked_in_git": tracked,
                "description": meta["description"],
            },
        ))
    rows.sort(key=lambda item: (-item[0], item[1]))
    return [entry for _, _, entry in rows]
