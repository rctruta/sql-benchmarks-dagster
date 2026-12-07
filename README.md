<!-- The MCP registry matches this string against the server name in
     server.json to confirm the repo owner is the one publishing.
     Do not remove: a release whose README lacks it is rejected.
     scripts/dev/check_server_manifest.py enforces it. -->
<!-- mcp-name: io.github.rctruta/sqlbenchdag -->

# SQL Benchmarking Laboratory

[![CI](https://img.shields.io/github/actions/workflow/status/rctruta/sql-benchmarks-dagster/test.yaml?branch=main&label=CI)](https://github.com/rctruta/sql-benchmarks-dagster/actions/workflows/test.yaml)
[![Security Posture](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/rctruta/sql-benchmarks-dagster/badges/sec-posture.json)](https://github.com/rctruta/sql-benchmarks-dagster/actions/workflows/test.yaml)
[![Published MCP](https://img.shields.io/github/actions/workflow/status/rctruta/sql-benchmarks-dagster/published_mcp.yml?label=MCP%20smoke)](https://github.com/rctruta/sql-benchmarks-dagster/actions/workflows/published_mcp.yml)
[![PyPI](https://img.shields.io/pypi/v/sqlbenchdag)](https://pypi.org/project/sqlbenchdag/)
[![Python](https://img.shields.io/pypi/pyversions/sqlbenchdag)](https://pypi.org/project/sqlbenchdag/)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)

> **A deterministic, orchestrated harness for verifying database performance at scale.**
> Developed by Ramona C. Truta

[![SQL Benchmarks Lab MCP server](https://mcprush.com/badge/sql-benchmarks-lab-mcp/card.svg)](https://mcprush.com/to/sql-benchmarks-lab-mcp?ref=badge)

---

## The Mission: "Ground Truth" as Code

This platform is a specialized laboratory for testing SQL performance hypotheses. It transforms query tuning from intuition into a reproducible science. 

The core of the system is a **Deterministic Orchestration Harness** that guarantees that if the logic or the environment changes, the benchmark result changes. If they do not, the result is addressable and cached.

**Scope:** the lab supports both **synthetic / canonical (TPC-H) generators**—the
right instrument for controlled *mechanism* experiments—and **zero-copy real-data
Parquet ingestion** (`passthrough_parquet_loader`, O(1) PyArrow footer + hardlink)
for open-format benchmarks such as Bluesky Parquet Variant. See the
[FAQ](FAQ.md) for the synthetic-vs-real rationale, the container model, and the
input-checksum provenance roadmap.

---

## Key Features & Innovations

### 1. Context-Aware Semantic Hashing (The Experiment ID)
The Heart of the system is the **Experiment ID**, an 8-character hash that governs the entire lifecycle. This hash is a SHA-256 fingerprint generated from:
*   **The Config**: Every dimension in your YAML (rows, skew, parameters).
*   **The SQL Logic**: The actual content of the benchmarked scripts.
*   **The Code**: All measurement-relevant Python — orchestration (`assets/`), engine clients (`resources/`), and data generators (`plugins/`).

**Semantic Normalization**: The hashing engine distinguishes between a logic change and a formatting change. 
*   **SQL**: Comments, whitespace, and case are normalized before hashing.
*   **Python**: Orchestration scripts are parsed into an **Abstract Syntax Tree (AST)** to strip docstrings and formatting variations, ensuring the Experiment ID only changes when execution logic changes.

### 2. Multi-Layer Cold-Cache Isolation & Cross-Engine Timing Parity
To ensure IO-bound performance is not masked by memory buffers, engine-level buffers are cleared before every query:
*   **Postgres**: Mandatory **Docker Container Restarts** clear shared buffers.
*   **Versioned DuckDB** (`duckdb_1_5`, `duckdb_2_0`): every query runs in a fresh isolated `uv` worker process (`duckdb_worker.py`), so DuckDB's buffer pool starts empty; `external_parquet: true` registers a zero-copy `read_parquet` `VIEW` for apples-to-apples external Parquet scans.
*   **DataFusion Variant (`dfv`)**: every query runs in a fresh `dfv` subprocess with empty metadata/statistics caches, using query-only `Elapsed` timing matching `duckdb_worker.py` (excluding CLI startup and `CREATE EXTERNAL TABLE` registration) and capturing exact `output_bytes` on `COPY` write benchmarks.

**OS page cache: not evicted.** Engines call `thrash_os_cache`, which dirties an anonymous memory region (half of available RAM, capped at 4 GB). On macOS this was measured to leave a cached 1 GB file fully resident, so measurements should be read as warm at the OS level. DuckDB and `dfv` clients take a required `cold` argument, and `cold=True` raises until a verified eviction step exists.

### 3. Agentic AI Integration
The platform is built for the future of **Autonomous Engineering**. The Experiment ID allows AI agents to treat the laboratory as a **Deterministic Performance API**.
*   See [AGENTS.md](AGENTS.md) for the full Agentic Benchmarking Protocol.

### 4. Declarative Matrix Orchestration
Benchmarks are defined as N-dimensional matrices in YAML. The platform expands these into a Cartesian product of **Independent Dagster Partitions**. This allows for parallel dispatch and granular retries.

---

## Usage & Technical Setup

### Prerequisites
*   **[uv](https://astral.sh/uv)**: the project's Python environment & dependency manager (fast, modern). `setup.sh` uses it, and it can install Python 3.11 for you.
*   **Python 3.11+**: core runtime (uv provisions it if missing).
*   **Docker**: for the containerized engines (Postgres, TypeDB), which the harness manages itself — *not* required for the DuckDB-only quickstart.

### Installation & Setup

**From PyPI** — the lab is installable, which gives you the tooling and the `sqlbench` CLI:
```bash
pip install sqlbenchdag
```

**From source** — clone the repo to also get the published capsules (`sql_benchmarks/experiments/results/`) and the full harness. The laboratory includes a comprehensive setup script that manages virtual environments, dependencies, and directory initialization.

```bash
# 1. Automate Setup
chmod +x setup.sh && ./setup.sh

# 2. Activate Laboratory
source .venv/bin/activate
```

*(For DataFusion Variant suites, also point `SB_DFV_BIN` at a release `dfv` binary or place `dfv` on `PATH`.)*

### The Execution Workflow (CLI)
While the system is powered by Dagster, the primary interface is the CLI for automated workflows.

```bash
# QUICKSTART: DuckDB only, no Docker required — runs in seconds
./run.sh sql_benchmarks/experiments/queue/quickstart.yaml --auto

# FULL BENCHMARK: Run all queued experiments (requires Docker for Postgres)
./run.sh queue --auto

# SINGLE EXPERIMENT: Pass a specific config path
./run.sh sql_benchmarks/experiments/queue/quack_execution_modes.yaml --auto
```

To write your own experiment, start from the annotated template and see the
catalog of published runs in **[docs/experiments.md](docs/experiments.md)**.

---

## Project Structure
Managed with a strict separation between Harness and Scenario:

```text
/sql_benchmarks
├── /assets                 # THE HARNESS: Dagster factories & pipeline logic
├── /resources              # THE INFRASTRUCTURE: DB drivers & Docker management
├── /scripts/sql            # THE SCENARIOS: Raw SQL partitioned by scenario
├── /plugins                # THE DATA: Declarative generators & zero-copy Parquet loaders
├── /templates              # CAPSULE CARDS: Sandboxed Jinja2 template for capsule README.md
├── /utils                  # THE BRAIN: AST-hashing, Pydantic capsule README, & system primitives
└── /experiments            # THE LABORATORY
    ├── active.yaml         # LOCAL runtime staging — the coordinator overwrites
    │                       #   this on every run (gitignored; not shared state)
    ├── /queue              # Staging area for new experiment configs
    ├── /archive            # Library of previously defined experiment templates
    ├── /configs            # Registry of immutable, hash-addressed experiment capsules
    └── /results            # Sealed capsules: README.md, CSV, raw fragments, queries, & integrity.seal
```

---

## Published Experiments — the Quack investigation

The first published study with this lab: an independent measurement of DuckDB's
**Quack** client-server protocol (beta, v1.5.3). Each row links the runnable
config to its committed, verifiable capsule. Full numbers, scaling exponents,
and verification steps in [docs/published_capsules.md](docs/published_capsules.md).

| Act | Question | Config | Capsule | Finding |
| :--- | :--- | :--- | :--- | :--- |
| **I** | What does the protocol cost? | [quack_execution_modes.yaml](sql_benchmarks/experiments/queue/quack_execution_modes.yaml) | `b8e2bfaf` | Attach-mode overhead grows with scan size (2.6× → **9.5×** at 10M rows); pushdown stays flat at ~2×. |
| **II** | Why is pushdown ~2× and not 1×? | [quack_residual_threads.yaml](sql_benchmarks/experiments/queue/quack_residual_threads.yaml) | `25b0e134` | The residual tracks reduced server-side parallelism (~2–4 of 8 threads), not transport. |
| **III** | Does it generalize to joins? | [tpch_quack_validation.yaml](sql_benchmarks/experiments/queue/tpch_quack_validation.yaml) | `b198363e` | On canonical TPC-H Q3, pushdown holds (~1.9×); attach mode **cannot run the join at all** (DNF). |
| **IV** | Does it beat the incumbent? | [quack_vs_postgres.yaml](sql_benchmarks/experiments/queue/quack_vs_postgres.yaml) | `902d1277` | DuckDB-over-Quack (pushdown) beats PostgreSQL by up to **13.2×**, and the gap widens with scale. |

*Act 0 (`b82b4eae`) is the exploratory scout that started it — see [docs/published_capsules.md](docs/published_capsules.md).*

The lab ships **18 scenario suites across 12 taxonomy categories** (`sql_benchmarks/experiments/taxonomy.yaml`)—including `variant_write/` and `variant_read/` (Parquet Variant shredding, codec, and row-group benchmarks across `dfv`, `duckdb_1_5`, and `duckdb_2_0`), `selectivity/`, `null_logic/`, `null_sentinel/`, `recursion/`, `sort_spill/`, and `tpch/`. See the derived, always-up-to-date catalog of all published capsules in **[docs/experiments.md](docs/experiments.md)**.

---

## Naming & Provenance

The lab works at two layers, named two different ways. Keeping them distinct is
the difference between a number you can trace and a number you have to trust.

| Layer | What it is | Named by | Example |
| :--- | :--- | :--- | :--- |
| **Capsule** | one experiment's complete results | its **Experiment ID** — an 8-char SHA-256 of the *question* (config + SQL + measurement code), assigned by the machine | `48c92f31` |
| **Release** | a signed set of capsules backing a publication | a human name: **`sqlbenchdag-<topic>-v<N>-<YYYYMMDD>`** | `sqlbenchdag-quack-v1-20260614` |

A release *contains* capsules; a capsule is one experiment. The machine names
capsules (hashes you can't forge); the author names releases (words that mean
something). `sqlbenchdag` is the lab's maker's mark — `sql` + `bench` +
`dag` (Dagster, the orchestration that distinguishes this lab from a bare query
timer). It is carried on every release this lab produces.

**Two hashes, two jobs** (a capsule contains both — they are not the same thing):
- the **Experiment ID** (8 chars) is an *address* — it *names* the capsule, and
  the same question always produces the same address;
- the **integrity seal** (64 chars, in `integrity.seal`) is a *checksum* — it
  *verifies* the capsule's contents are untouched. You file by the address; the
  seal is the tamper-evident lid.

**Reproducibility is pinned to the release.** Because the Experiment ID hashes
the measurement code, it is stable only at a fixed code revision — which is
exactly what the signed release tag freezes. To reproduce a published capsule,
check out its release tag and re-run its config; the same question yields the
same ID, or the comparison is refused by construction.

**Self-documenting capsules (`v0.3.1`).** Every finalized capsule records its
exact build (`generator: sqlbenchdag@<commit>` in `metadata_<id>.json`) and
automatically renders a strict Pydantic-validated `README.md` (objective,
hardware/runtime environment, capped Markdown results summary, verified links
to every artifact inside the capsule, and the integrity verification command)
sealed directly inside `integrity.seal`. Preview or schema-validate any capsule
offline with `python scripts/tools/render_capsule_readme.py <id>`.

See [docs/published_capsules.md](docs/published_capsules.md) for the full trust
chain (reproducibility, integrity, timestamp, authorship) and how to verify each.
Reproducibility and integrity are **automatic** on every run; timestamp and
signature are **optional** steps you add only when publishing — the producer
workflow is [docs/PUBLISHING.md](docs/PUBLISHING.md).

---

## Security & Supply-Chain Gate

Every push and pull request runs the central reusable **Level 4** security gate (`ai-sec-gate` with Ruff Bandit `S` SAST linting, `gitleaks` secret scanning, active pre-commit hook probes, 40-char SHA-pinned GitHub Actions, and `pip-audit` dependency checks) plus **CodeQL** (`python` and `actions`) in [test.yaml](.github/workflows/test.yaml)—with zero baseline file and zero rule suppressions.

---

## License

Copyright 2025-2026 Ramona C. Truta. Licensed under the [Apache License 2.0](LICENSE).

Built with **Dagster**, **Apache DataFusion (`dfv`)**, **DuckDB**, **Postgres**, **Polars**, **PyArrow**, and **Docker**.