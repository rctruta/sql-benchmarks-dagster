#!/bin/bash
set -e

echo "--- SQL Benchmarking Laboratory: Environment Setup (uv) ---"

# 0. Require uv — the project's environment & dependency manager.
if ! command -v uv >/dev/null 2>&1; then
    echo "ERROR: uv is required. Install it:"
    echo "  curl -LsSf https://astral.sh/uv/install.sh | sh"
    echo "  (see https://astral.sh/uv)"
    exit 1
fi

# 1. Create / sync the canonical .venv from pyproject.toml + uv.lock
echo "[1/3] Syncing virtual environment (.venv) with uv..."
uv sync --frozen --extra dev

# 2. Create Required Directories
echo "[2/3] Initializing filesystem..."
mkdir -p data/staging
mkdir -p data/duckdb
mkdir -p dagster_home
mkdir -p sql_benchmarks/experiments/queue
mkdir -p sql_benchmarks/experiments/archive
mkdir -p sql_benchmarks/experiments/results

# 2b. Install git hooks (keeps the experiment catalog and security gates active)
if [ -d .git ] || git rev-parse --git-dir >/dev/null 2>&1; then
    git config core.hooksPath .githooks
    echo "  Git hooks: enabled (.githooks)"
fi

# 3. Verify environment
echo "[3/3] Verifying environment..."
.venv/bin/python -c "import dagster; import duckdb; import polars; print('  Core dependencies: OK')"
docker info > /dev/null 2>&1 && echo "  Docker: OK" || echo "  Docker: not found (Postgres/TypeDB engines unavailable; DuckDB quickstart still works)"

echo "--------------------------------------------------------"
echo "SETUP COMPLETE!"
echo "To start benchmarking:"
echo "  1. source .venv/bin/activate"
echo "  2. Quick start (DuckDB only, no Docker required):"
echo "     ./run.sh sql_benchmarks/experiments/queue/quickstart.yaml --auto"
echo "  3. Full benchmark (requires Docker):"
echo "     ./run.sh queue --auto"
echo "--------------------------------------------------------"
