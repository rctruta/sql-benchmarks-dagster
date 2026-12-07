#!/usr/bin/env python3
"""Preview or validate the Pydantic-driven README.md for a result capsule.

Strictly read-only by default: prints rendered Markdown to stdout without
touching sealed capsule bytes (mutating an already-sealed capsule breaks
``integrity.seal``). New capsules generate and seal ``README.md`` automatically
inside ``ExperimentCoordinator``.

Usage:
  python scripts/tools/render_capsule_readme.py <experiment_id> [--max-rows 50]
  python scripts/tools/render_capsule_readme.py <experiment_id> --check-only
"""
from __future__ import annotations

import argparse
import os
import re
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO_ROOT)

from sql_benchmarks.constants import RESULTS_DIR
from sql_benchmarks.utils.capsule_readme import (
    DEFAULT_MAX_SUMMARY_ROWS,
    build_capsule_card,
    render_capsule_readme,
)
from sql_benchmarks.utils.paths import safe_join

_EXP_ID_RE = re.compile(r"^[0-9a-f]{8}$")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Preview or validate a capsule's auto-generated README.md."
    )
    parser.add_argument("exp_id", help="8-hex Experiment ID")
    parser.add_argument(
        "--max-rows",
        type=int,
        default=DEFAULT_MAX_SUMMARY_ROWS,
        help=f"Maximum rows in the Results Summary table (default: {DEFAULT_MAX_SUMMARY_ROWS})",
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Validate the capsule against the CapsuleCard Pydantic schema without printing Markdown.",
    )
    args = parser.parse_args()

    if not _EXP_ID_RE.match(args.exp_id):
        print(f"[ERROR] Invalid Experiment ID {args.exp_id!r} (expected 8 lowercase hex chars)", file=sys.stderr)
        return 2

    capsule_dir = safe_join(RESULTS_DIR, args.exp_id)
    if not os.path.isdir(capsule_dir):
        print(f"[ERROR] Capsule directory not found: {capsule_dir}", file=sys.stderr)
        return 1

    card = build_capsule_card(capsule_dir, max_summary_rows=args.max_rows)
    if args.check_only:
        print(
            f"[OK] CapsuleCard validated for {card.experiment_id}: "
            f"suite={card.test_suite} engines={card.engines} "
            f"rows={card.total_result_rows} artifacts={len(card.artifacts)}"
        )
        return 0

    print(render_capsule_readme(card), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
