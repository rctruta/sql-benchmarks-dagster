<!-- The MCP registry matches this string against the server name in
     server.json to confirm the repo owner is the one publishing.
     Do not remove: a release whose README lacks it is rejected.
     scripts/dev/check_server_manifest.py enforces it. -->
<!-- mcp-name: io.github.rctruta/sqlbenchdag -->

# SQL Benchmarking Laboratory (`sqlbenchdag`)

[![CI](https://github.com/rctruta/sql-benchmarks-dagster/actions/workflows/test.yaml/badge.svg?branch=main)](https://github.com/rctruta/sql-benchmarks-dagster/actions/workflows/test.yaml)
[![MCP smoke](https://github.com/rctruta/sql-benchmarks-dagster/actions/workflows/published_mcp.yml/badge.svg)](https://github.com/rctruta/sql-benchmarks-dagster/actions/workflows/published_mcp.yml)
[![Security Posture](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/rctruta/sql-benchmarks-dagster/badges/sec-posture.json)](https://github.com/rctruta/sql-benchmarks-dagster/actions/workflows/test.yaml)
[![PyPI](https://img.shields.io/pypi/v/sqlbenchdag)](https://pypi.org/project/sqlbenchdag/)
[![MCP Registry](https://img.shields.io/badge/MCP_Registry-official-7c3aed)](https://registry.modelcontextprotocol.io/v0/servers/io.github.rctruta%2Fsqlbenchdag/versions/latest)
[![Python](https://img.shields.io/pypi/pyversions/sqlbenchdag)](https://pypi.org/project/sqlbenchdag/)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)

> **A deterministic, Dagster-orchestrated SQL benchmarking laboratory that produces cryptographically sealed, reproducible experiment capsules.**
> Developed by Ramona C. Truta

[![SQL Benchmarks Lab MCP server](https://mcprush.com/badge/sql-benchmarks-lab-mcp/card.svg)](https://mcprush.com/to/sql-benchmarks-lab-mcp?ref=badge)

---

## The Mission: "Ground Truth" as Code

`sqlbenchdag` turns database performance measurement from ad-hoc scripts into verifiable, content-addressed experiments. Every run produces an immutable **capsule** — verbatim config, exact dialect SQL, hardware/runtime metadata, raw per-replication timings, an auto-generated Pydantic-validated `README.md`, and a canonical cross-OS SHA-256 `integrity.seal`.

**Scope:** supports **seeded synthetic generators** (`declarative_gen`), **canonical TPC-H** (`dbgen`), and **zero-copy real-data Parquet ingestion** (`passthrough_parquet_loader`, O(1) PyArrow footer + hardlink) for open-format benchmarks such as Bluesky Parquet Variant. See the [FAQ](FAQ.md) and [docs/README.md](docs/README.md) for methodology details.

---

## Architecture

```mermaid
flowchart TD
    CFG["Experiment YAML<br/>(dataset, engines, matrix)"] --> HASH["Semantic Hasher<br/>AST Python + normalized SQL + YAML<br/>-> 8-char Experiment ID"]
    HASH --> DAG["Dagster Matrix Partitioner<br/>Cartesian product of dimensions"]

    subgraph DATA["Data Ingestion (O(1) or Seeded)"]
        SYN["Seeded Synthetic / TPC-H<br/>(declarative_gen / dbgen)"]
        PQ["Zero-Copy Parquet Passthrough<br/>(PyArrow footer + os.link)"]
    end

    DAG --> DATA
    DATA --> ENG

    subgraph ENG["Isolated Engine Workers (Process / Container Reset per Run)"]
        DUCK["DuckDB<br/>(1.5.3 / 2.0.0 isolated uv workers)"]
        DFV["DataFusion Variant<br/>(dfv CLI, query-only Elapsed)"]
        PG["PostgreSQL / Quack /<br/>TypeDB / Actian"]
    end

    ENG --> SEAL["Capsule Finalizer & Sealer<br/>Pydantic README.md + CSV + raw JSON fragments<br/>+ canonical SHA-256 integrity.seal"]

    SEAL --> CLI["CLI Verify, Plot & Host Check<br/>sqlbench verify / plot / host-check (uvx)"]
    SEAL --> API["FastAPI REST Surface<br/>/v1/catalog, /v1/results, /v1/host/quietness"]
    API --> MCP["Standalone MCP Server<br/>sqlbench-mcp (16 tools, in-process ASGI)"]
```

---

## Key Capabilities

1. **Content-Addressed Semantic Hashing (`Experiment ID`):** An 8-character SHA-256 fingerprint over the parsed YAML config, comment/whitespace-normalized SQL, and AST-normalized Python harness (`assets/`, `resources/`, `plugins/`). Formatting edits keep the same ID; any logic change yields a new ID.
2. **Engine-Level Cache Isolation & Timing Parity:**
   - **PostgreSQL / TypeDB:** Docker SDK container restarts clear shared buffers between queries.
   - **Versioned DuckDB (`duckdb_1_5`, `duckdb_2_0`):** Fresh isolated `uv` worker subprocess per iteration (`duckdb_worker.py`); `external_parquet: true` registers a zero-copy `read_parquet` `VIEW` for apples-to-apples external Parquet scans, while `external_parquet: false` tests native `.duckdb` storage.
   - **DataFusion Variant (`dfv`):** Fresh `dfv` subprocess per iteration parsing DataFusion's internal query-only `Elapsed` timer (matching `duckdb_worker.py` 1:1) and recording exact `output_bytes` on `COPY` write benchmarks.
   - *OS page-cache note:* On macOS, OS page-cache eviction is not guaranteed; DuckDB and `dfv` enforce an explicit `cold=False` contract (and optional `fsync_output=True` durability checks) rather than claiming unverified OS-cold runs.
3. **Self-Documenting, Tamper-Evident Capsules:** Every finalized capsule writes a frozen Pydantic-validated `README.md` (`extra="forbid"`) and seals every file under a canonical cross-OS SHA-256 digest (`integrity.seal`).
4. **Standalone MCP Server & REST API:** `sqlbench-mcp` mounts the FastAPI read surface in-process over ASGI (zero background server required), exposing 16 agent tools including `check_host_quietness` (pre-flight CPU/load/RAM check), `list_published_capsules` (sorted newest-first with `suite`/`engine`/`tier`/`tracked_only` filters), `verify_capsule`, `get_capsule_readme`, `analyze_experiment`, `compare_experiments`, and read-only inline `plot_capsule` (returns in-memory PNG `ImageContent`). See [AGENTS.md](AGENTS.md).
5. **Pre-Flight Host Quietness Gate:** Before running `tier: verified` experiments, the coordinator and `/v1/experiments` sample host CPU%, 1-min load per logical core, and available RAM (`sqlbench host-check` / `GET /v1/host/quietness` / MCP `check_host_quietness`). Busy hosts block `verified` runs (HTTP `503` / `[BLOCKED]` with actionable remediation) unless explicitly overridden (`--allow-busy-host` / `allow_busy_host=True` / `SB_ALLOW_BUSY_HOST=1`), and every run stamps its pre-flight reading and override flag into `metadata_<id>.json`.

---

## Usage & Technical Setup

### Prerequisites
- **[uv](https://docs.astral.sh/uv/)** (Python environment & tool runner; provisions Python 3.11+ automatically)
- **Python 3.11–3.13**
- **Docker** (only needed for containerized engines such as PostgreSQL and TypeDB — *not* required for DuckDB or `dfv`)
- **DataFusion Variant (`dfv`) binary** *(optional, for `variant_write` / `variant_read` suites)*: build `dfv` in release mode from `datafusion-contrib/datafusion-variant` and export `DFV_BIN=/path/to/dfv` (or put `dfv` on `PATH`).

### 1. Zero-Install Verification, Plotting & MCP (via `uvx` / PyPI)

```bash
# Verify any published capsule directly from GitHub (no repo clone or venv):
uvx sqlbenchdag verify 75e5b5b8

# Generate a publication-grade figure from any published or local capsule:
uvx sqlbenchdag plot c6fdb60a -o ./figures/
uvx sqlbenchdag plot --compare 014fb8f6 75e5b5b8 --partition snappy_rg64k_sparse -o ./figures/

# Run the standalone MCP server over stdio (used by .mcp.json / MCP Registry):
uvx sqlbench-mcp

# Or install the CLI into an existing environment:
pip install sqlbenchdag
# Optional alpha ADBC Quack driver (only for quack_adbc transport capsules):
uv pip install --prerelease=allow 'sqlbenchdag[quack-adbc]'
```

### 2. Full Laboratory Setup (From Source)

Clone the repository to access all **19 published capsules** (`sql_benchmarks/experiments/results/`), all **18 scenario suites**, and the Dagster execution harness:

```bash
git clone https://github.com/rctruta/sql-benchmarks-dagster.git
cd sql-benchmarks-dagster
chmod +x setup.sh && ./setup.sh
source .venv/bin/activate
```

### 3. Running & Reproducing Experiments

```bash
# Quickstart: DuckDB only, no Docker required (~seconds)
./run.sh sql_benchmarks/experiments/queue/quickstart.yaml --auto

# Run a specific experiment config
./run.sh sql_benchmarks/experiments/queue/quack_execution_modes.yaml --auto

# Reproduce any published capsule verbatim from its archived config
./run.sh sql_benchmarks/experiments/results/014fb8f6/experiment_config.yaml --auto

# Verify a capsule by ID inside the checkout
sqlbench verify 014fb8f6

# DataFusion Variant suites (set DFV_BIN + input Parquet path/dir)
export DFV_BIN=/path/to/datafusion-variant/target/release/dfv
export DFV_VARIANT_INPUT=/path/to/file_0001.parquet
export DFV_VARIANT_DIR="$PWD/data/dfv_outputs"
./run.sh sql_benchmarks/experiments/queue/variant_write_matrix.yaml --auto
```

### 4. Starting the REST API or Local MCP Server

```bash
# Local standalone MCP server (no REST server needed for read/verify/compare tools)
sqlbench-mcp                     # stdio (default)
sqlbench-mcp --transport http    # Streamable HTTP on 127.0.0.1:8765

# REST API (needed only if submitting new experiments remotely via MCP)
python serve.py                  # http://127.0.0.1:8000
```

---

## Published Studies

All **19 published, sealed capsules** are indexed automatically in **[docs/experiments.md](docs/experiments.md)**.

### Study 2 — Parquet Variant Cross-Engine Evaluation (Dec 2026)

1M real Bluesky firehose events (`file_0001.parquet`), evaluating Apache Parquet Variant shredding, compression, storage mode, and row-group sizing across DataFusion (`dfv`), DuckDB `1.5.3`, and DuckDB `2.0.0` (`0` DNFs across 1,443 query executions):

| Act | Question | Capsule | Finding |
| :--- | :--- | :--- | :--- |
| **I** | What does writing & shredding Variant cost? | [`c6fdb60a`](sql_benchmarks/experiments/results/c6fdb60a/) · [`1776d796`](sql_benchmarks/experiments/results/1776d796/) | Under `zstd(3)`, 7-field `sparse` is **faster and smaller** than 5-field `envelope` (`1.639s` / `107.0 MiB` vs. `1.932s` / `115.0 MiB`, `3.34×` smaller than uncompressed unshredded); NVMe `fsync=true` adds `< 35 ms`. |
| **II** | Does Parquet shredding speed up external reads? | [`014fb8f6`](sql_benchmarks/experiments/results/014fb8f6/) | `dfv` gains **2.2×–4.1×** from shredding (**20×–42× faster** than `duckdb_2_0` on the exact same Parquet bytes); DuckDB gets `0×` external Parquet shredding benefit, and `2.0.0` regresses `1.3×–2.0×` vs. `1.5.3` on Q2–Q7. |
| **III** | Is that fair to DuckDB 2.0? (Native `.duckdb` anchor) | [`75e5b5b8`](sql_benchmarks/experiments/results/75e5b5b8/) | In native `.duckdb` auto-shredded storage, DuckDB 2.0 runs Q1/Q3–Q6 in **14–39 ms** (`3×–6×` faster than `dfv`), *except* Q2 (`6.408s`) & Q7 (`4.310s`) hit a **180×–450×** `COUNT(DISTINCT)` CTE pushdown cliff. |
| **IV** | How does row-group size affect single-file reads? | [`02c9a581`](sql_benchmarks/experiments/results/02c9a581/) · [`d60c474a`](sql_benchmarks/experiments/results/d60c474a/) | Moving `rg64k` → `rg1m` saves only `2.3%` disk (`108.8 → 106.3 MiB`) while degrading read latency **3.1×–4.7×** on `dfv` and **2.2×–3.8×** on `duckdb_2_0` due to 8-core starvation. |

### Study 1 — DuckDB Quack Client-Server Protocol (Jun 2026)

Independent measurement of DuckDB's **Quack** protocol (beta, v1.5.3):

| Act | Question | Config | Capsule | Finding |
| :--- | :--- | :--- | :--- | :--- |
| **I** | What does the protocol cost? | [quack_execution_modes.yaml](sql_benchmarks/experiments/queue/quack_execution_modes.yaml) | [`b8e2bfaf`](sql_benchmarks/experiments/results/b8e2bfaf/) | Attach-mode overhead grows with scan size (2.6× → **9.5×** at 10M rows); pushdown stays flat at ~2×. |
| **II** | Why is pushdown ~2× and not 1×? | [quack_residual_threads.yaml](sql_benchmarks/experiments/queue/quack_residual_threads.yaml) | [`25b0e134`](sql_benchmarks/experiments/results/25b0e134/) | The residual tracks reduced server-side parallelism (~2–4 of 8 threads), not transport. |
| **III** | Does it generalize to joins? | [tpch_quack_validation.yaml](sql_benchmarks/experiments/queue/tpch_quack_validation.yaml) | [`b198363e`](sql_benchmarks/experiments/results/b198363e/) | On canonical TPC-H Q3, pushdown holds (~1.9×); attach mode **cannot run the join at all** (DNF). |
| **IV** | Does it beat the incumbent? | [quack_vs_postgres.yaml](sql_benchmarks/experiments/queue/quack_vs_postgres.yaml) | [`902d1277`](sql_benchmarks/experiments/results/902d1277/) | DuckDB-over-Quack (pushdown) beats PostgreSQL by up to **13.2×**, widening with scale. |

*(Act 0 exploratory scout: [`b82b4eae`](sql_benchmarks/experiments/results/b82b4eae/).)*

---

## Project Structure

```text
.
├── docs/
│   ├── README.md               # Capsule contract, trust chain, & verification guide
│   ├── experiments.md          # Auto-generated catalog of all 19 published capsules
│   └── figures/                # Reproducible study charts
├── sql_benchmarks/
│   ├── api/                    # FastAPI REST endpoints, projections, & published library
│   ├── assets/                 # Dagster asset factories, ingestion, & reporting
│   ├── mcp/                    # Standalone FastMCP server (`sqlbench-mcp`, 16 tools)
│   ├── plugins/data_sources/   # Seeded synthetic, TPC-H, & zero-copy Parquet loaders
│   ├── resources/              # Engine adapters (DuckDB 1.5/2.0, dfv, Postgres, Quack, TypeDB, Actian)
│   ├── scripts/sql/            # 18 benchmark suites across 12 taxonomy categories
│   ├── templates/              # Sandboxed Jinja2 template for capsule README.md
│   ├── utils/                  # AST/SQL semantic hasher, Pydantic capsule card, & verifier
│   └── experiments/
│       ├── queue/              # Curated runnable experiment configs
│       ├── templates/          # Annotated starter config (`experiment_template.yaml`)
│       ├── configs/            # Archived configs for published capsules
│       └── results/            # Sealed capsules: README.md, CSV, fragments, queries, integrity.seal
├── sql_benchmarks_tests/       # Unit, contract, projection, verify, & MCP test suite
├── scripts/                    # Catalog generator, doc-claim verifier, & plotting utilities
├── AGENTS.md                   # Agentic benchmarking protocol
└── FAQ.md                      # Methodology & architecture FAQ
```

---

## Naming & Provenance

| Layer | What it is | Named by | Example |
| :--- | :--- | :--- | :--- |
| **Capsule** | One experiment's complete results | 8-char SHA-256 **Experiment ID** (config + SQL + measurement code) | `48c92f31` |
| **Release** | A versioned/signed set of capsules | Human tag (e.g. `v0.3.2` or `sqlbenchdag-<topic>-v<N>-<YYYYMMDD>`) | `sqlbenchdag-quack-v1-20260614` |

See [docs/README.md](docs/README.md) for the full four-guarantee trust chain (reproducibility, SHA-256 integrity, optional OpenTimestamps proof, optional signed tag).

---

## Security & Supply-Chain Gate

Every push and pull request runs the central reusable **Level 4** security gate (`ai-sec-gate` with Ruff Bandit `S` SAST linting, `gitleaks` secret scanning, active pre-commit hook probes, 40-char SHA-pinned GitHub Actions, and `pip-audit` dependency checks) plus **CodeQL** (`python` and `actions`) in [test.yaml](.github/workflows/test.yaml) — with zero baseline file and zero rule suppressions.

---

## License

Copyright 2025-2026 Ramona C. Truta. Licensed under the [Apache License 2.0](LICENSE).

Built with **Dagster**, **Apache DataFusion (`dfv`)**, **DuckDB**, **Postgres**, **Polars**, **PyArrow**, and **Docker**.
