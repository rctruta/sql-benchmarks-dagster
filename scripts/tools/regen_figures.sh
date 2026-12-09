#!/usr/bin/env bash
# Regenerate publication figures from sealed capsules into scratch/figures/
# (or any custom directory passed via -o / --out).
#
# Figures are derived artifacts generated strictly from sealed capsule data
# via `sqlbench plot` (no hardcoded experiment IDs).
#
# Usage:
#   scripts/tools/regen_figures.sh <exp_id> [<exp_id> ...] [sqlbench plot flags...]
#   scripts/tools/regen_figures.sh --all
#   scripts/tools/regen_figures.sh --compare 014fb8f6 75e5b5b8 --partition snappy_rg64k_sparse
#
# To promote a generated figure to docs/figures/ (tracked), run:
#   scripts/tools/publish_figure.py <name>
set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel)"
cd "$REPO_ROOT"

if [ -x "./.venv/bin/python" ]; then
  PY="./.venv/bin/python"
elif [ -x "./venv/bin/python" ]; then
  PY="./venv/bin/python"
else
  PY="python3"
fi

if [ "$#" -eq 0 ]; then
  echo "Usage: $0 <exp_id> [<exp_id> ...] | --all [extra sqlbench plot flags...]" >&2
  echo "Example: $0 c6fdb60a 014fb8f6 75e5b5b8" >&2
  echo "Example: $0 --all" >&2
  exit 2
fi

HAS_OUT=0
for arg in "$@"; do
  if [ "$arg" = "-o" ] || [ "$arg" = "--out" ] || [[ "$arg" == --out=* ]]; then
    HAS_OUT=1
    break
  fi
done

if [ "$HAS_OUT" -eq 0 ]; then
  exec "$PY" -m sql_benchmarks.cli plot -o "$REPO_ROOT/scratch/figures" "$@"
else
  exec "$PY" -m sql_benchmarks.cli plot "$@"
fi
