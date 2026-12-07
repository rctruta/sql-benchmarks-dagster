#!/usr/bin/env python3
"""
Verify a published result capsule end to end:

  1. INTEGRITY  — recompute the seal over the capsule's files and compare it
                  to the stored integrity.seal (detects any byte change).
  2. TIMESTAMP  — if integrity.seal.ots is present, verify the OpenTimestamps
                  proof (the seal existed at/by a point in time; trustless,
                  Bitcoin-anchored). Requires the `ots` client; skipped with a
                  notice if unavailable.

Authorship (who produced it) is verified separately via the signed git tag:
  git verify-tag <tag>

Prefer the standalone CLI (works from any directory, no repo checkout needed):
  uvx sqlbenchdag verify path/to/<experiment_id>
  sqlbench verify <path-or-experiment_id>

Repo-local wrapper usage:
  python scripts/dev/verify_capsule.py <path-or-experiment_id>
"""
import argparse
import os
import sys

# Run standalone from anywhere: put the repo root (3 levels up) on the path.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO_ROOT)

from sql_benchmarks.constants import RESULTS_DIR
from sql_benchmarks.utils.verify import verify_capsule_target


def verify_capsule(exp_id: str) -> bool:
    """Verify a capsule by directory path or 8-hex Experiment ID."""
    res = verify_capsule_target(exp_id, results_dir=RESULTS_DIR)
    for line in res.messages:
        print(line)
    return res.valid


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Verify a result capsule (integrity + timestamp) by path or 8-hex ID."
    )
    parser.add_argument("id", help="Capsule directory path or 8-character Experiment ID")
    args = parser.parse_args()
    sys.exit(0 if verify_capsule(args.id) else 1)
