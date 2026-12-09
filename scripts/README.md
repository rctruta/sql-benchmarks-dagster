# Scripts

Auxiliary tooling — nothing here is required by the core Dagster execution harness.

## Top-level — agent orchestrators
- `autonomous_agent.py` — single-agent empirical benchmark loop
- `multi_agent.py` — multi-agent evaluation harness
- `run_study.py` — batch runner for declarative agent studies (`sql_benchmarks/experiments/studies/`)

## `tools/` — analysis, catalog & figure utilities
- `regen_figures.sh` — wrapper over `sqlbench plot` (`sql_benchmarks.plotting`) to regenerate standard figures for specific capsule IDs or `--all` into `scratch/figures/`
- `publish_figure.py` — promote a generated figure from `scratch/figures/` to tracked `docs/figures/`
- `gen_experiment_catalog.py` — regenerate `docs/experiments.md` from sealed published capsules (enforced in pre-commit)
- `render_capsule_readme.py` — regenerate Pydantic-validated capsule `README.md` files from sealed artifacts
- `verify_doc_claims.py` — verify every capsule ID cited in docs resolves to a sealed tracked capsule (enforced in pre-commit)
- `analyze_scaling.py`, `find_kink.py`, `xfactor.py`, `article_pack.py` — scaling-exponent, kink-detection, and article numbers-pack utilities
- `analyze_agent_traces.py`, `grade_analyses.py` — agent study trace analysis and rubric grading
- `plot_scaling.py`, `plot_threads.py`, `plot_transport.py`, `plot_execution_modes.py`, `plot_selectivity.py`, `_plotlib.py` — legacy study-specific matplotlib scripts (prefer `sqlbench plot` / `uvx sqlbenchdag plot` for new capsules)

## `dev/` — verification, lifecycle & release helpers
- `verify_capsule.py` — thin wrapper over `sqlbench verify` (`sql_benchmarks/utils/verify.py`)
- `verify_malloy_equivalence.py` — cross-dialect row-for-row equivalence gate between DuckDB SQL and Malloy (`analytical_wall`)
- `verify_portability.py` — local environment & Dagster definition portability audit
- `publish_capsule.py`, `remove_capsule.py`, `timestamp_capsule.py`, `upgrade_capsule.py`, `backfill_queries.py` — published capsule lifecycle utilities
- `check_deps.py`, `check_taxonomy.py`, `check_wheel.py`, `check_server_manifest.py`, `sync_release_version.py`, `smoke_published_mcp.py` — CI & release contract guards
