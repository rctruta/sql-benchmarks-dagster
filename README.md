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

> **A reproducible, content-addressed SQL engine and storage benchmarking laboratory producing tamper-evident, SHA-256 sealed experiment capsules.**
> **[Interactive Field Manual](https://ramonactruta.com/studies/sqlbenchdag-manual/)** · **[Interactive Capsule Explorer (`benchplot`)](https://ramonactruta.com/studies/explorer/)** · **[All Published Studies](https://ramonactruta.com/studies.html)** · **[Capsule Catalog](docs/experiments.md)**

[![SQL Benchmarks Lab MCP server](https://mcprush.com/badge/sql-benchmarks-lab-mcp/card.svg)](https://mcprush.com/to/sql-benchmarks-lab-mcp?ref=badge)

---

## Why `sqlbenchdag` Exists

`sqlbenchdag` was built around two questions that ad-hoc benchmark scripts routinely ignore:

1. **How can you trust benchmark numbers you cannot verify?** Every experiment compiles to an immutable **12-file sealed capsule** addressed by an 8-character SHA-256 fingerprint over its canonicalized YAML config, normalized SQL, and AST-normalized measurement Python. Every capsule ships raw per-replication timings (`raw_runs.csv`), aggregated medians/IQRs, verbatim `EXPLAIN ANALYZE` plans, physical layout audits, `cube.json`, a Pydantic-validated `README.md`, and a canonical cross-OS SHA-256 `integrity.seal` verifiable offline with zero repo clone (`uvx sqlbenchdag verify <id>`).
2. **What if you need to sweep interacting settings at once — not one global setting for every query?** Real engine and storage cliffs live at intersections (`scale × row_group × codec × shredding × storage_regime × engine`). Declarative YAML contracts expand into full **Cartesian parameter matrices** executed with cold-cache isolation, mirrored ABBA interleaving, cross-engine SHA-256 result parity, and Linux `VmHWM` peak RSS.

See the **[Interactive Field Manual (v0.4.0)](https://ramonactruta.com/studies/sqlbenchdag-manual/)**, [FAQ](FAQ.md), and [docs/README.md](docs/README.md) for the full contract and trust chain.

---

## Architecture: Contract-to-Page Pipeline

```mermaid
flowchart TD
    CFG["01 · Declarative YAML Contract<br/>(dataset, layout_assertions, engines, Cartesian matrix)"] --> HASH["02 · Content-Addressed Identity<br/>SHA-256(YAML excl. meta + norm SQL + AST .py) → 8-hex ID"]
    HASH --> DAG["03 · Dagster Matrix Engine<br/>Isolated uv workers / subprocesses / Docker<br/>Local NVMe (drop_caches=3) & live AWS S3 · Mirrored ABBA"]

    DAG --> GATES["04 · Fail-Closed Metrology Gates<br/>Host Quietness · Layout Audit · Cross-Engine SHA-256 Parity<br/>Pilot Anomaly Detector (--pilot) · Verbatim EXPLAIN ANALYZE"]

    GATES --> SEAL["05 · Tamper-Evident Sealed Capsule (12 canonical files)<br/>CSV · raw_runs.csv · explain/ · fragments/ · metadata · cube.json<br/>Pydantic README.md · canonical SHA-256 integrity.seal (+ OTS)"]

    SEAL --> CLI["Offline CLI (uvx sqlbenchdag)<br/>verify · plot · export-cube · host-check"]
    SEAL --> BP["benchplot Web Component<br/>Interactive slicing, permalinks & SVG/CSV export"]
    SEAL --> MCP["Standalone FastMCP Server (sqlbench-mcp)<br/>16 tools (15 in-process ASGI read + 1 live-API submit)"]
```

---

## Key Capabilities

- **Content-Addressed Semantic Hashing (`Experiment ID`):** An 8-hex SHA-256 digest over canonicalized YAML (excluding `meta` prose), normalized `.sql`, and AST-normalized measurement Python (`sql_benchmarks/`, excluding `api/` and `experiments/`). Shuffling matrix order or editing prose keeps the same ID; changing logic, SQL, or replication mints a new ID automatically.
- **Pluggable 4-Method Engine Contract (`IBenchmarkEngine`):** All **14 registered engine resources** (`datafusion`, `dfv`, `duckdb`, `duckdb_1_5`, `duckdb_2_0`, `lance`, `postgres`, `postgres_transport`, `quack`, `quack_pushdown`, `quack_arrow`, `quack_adbc`, `malloy`, `typedb`) implement one 4-method Protocol (`get_engine_name`, `clear_cache`, `bulk_load`, `run_query`) and inherit the identical cold ABBA, S3, parity, `EXPLAIN`, and sealing pipeline.
- **True Cold Isolation on Local NVMe & Live AWS S3:** Isolated `uv` workers, fresh Rust subprocesses (`dfv`), or Docker containers; Linux `cache_mode: cold_os` (`drop_caches=3`) + mirrored ABBA ordering; symmetric `init_seconds` vs. query `duration_seconds` separation; Linux `VmHWM` peak RSS; streaming Lance v2.2 builds (`lance_shared_dims`); and single-terminal EC2 orchestration in [`cloud/ec2/`](cloud/ec2/README.md).
- **5 Fail-Closed Metrology & Verification Gates:**
  1. **Pre-Flight Host Quietness Gate** (`host-check` / MCP `check_host_quietness`): blocks `tier: verified` runs when `CPU > 25%`, `load > 0.75/core`, or free `RAM < 2.0 GB` unless explicitly overridden (permanently disclosed in `metadata_<id>.json`).
  2. **Physical Layout Assertions:** validates row counts, row-group counts, and Parquet footer sizes before timing.
  3. **Cross-Engine Result Parity (`parity: row_and_value` / `row_count`):** type-normalizes, sorts, and SHA-256 hashes output rows across engines; raises on any mismatch (`0` mismatches across 1,728 runs in `81c8db87`).
  4. **Pilot Anomaly Detector (`--pilot`):** runs boundary slices first and flags `UV_CACHE_DIR` off-NVMe paging, Parquet stub RG fragmentation, `> 150 ms` local `COUNT(*)` floors, and asymmetric `init_seconds` before committing cloud compute.
  5. **Zero-Clone SHA-256 Verification (`uvx sqlbenchdag verify <id>`):** verifies canonical cross-OS `integrity.seal` digests (and optional Bitcoin OpenTimestamps proofs) directly from GitHub archives with strict size and path-traversal caps.
- **Companion Visualization (`benchplot`) & 16-Tool FastMCP Server:** Every sealed capsule exports a typed `cube.json` rendered by [`benchplot`](https://github.com/rctruta/benchplot) (`pip install benchplot`) in the [Interactive Capsule Explorer](https://ramonactruta.com/studies/explorer/). `sqlbench-mcp` serves 15 read/verify/compare/plot tools in-process over ASGI (zero daemon required) plus `submit_experiment` against a live REST API. See [AGENTS.md](AGENTS.md).

---

## Published Empirical Studies & Field Manual

All **23 published, SHA-256 sealed capsules** are indexed automatically in **[docs/experiments.md](docs/experiments.md)** and explorable interactively in the **[Capsule Explorer](https://ramonactruta.com/studies/explorer/)**.

| # | Study / Manual | Scope & Storage Regime | Sealed Capsule(s) | Headline Verified Finding |
| :--- | :--- | :--- | :--- | :--- |
| **Manual 02** | **[sqlbenchdag Interactive Field Manual (v0.4.0)](https://ramonactruta.com/studies/sqlbenchdag-manual/)** | Architecture, 6 fail-closed gates, 14 engines, 16 MCP tools | Live reference artifacts | End-to-end contract-to-page pipeline, YAML & `IBenchmarkEngine` contracts, and zero-clone verification (`31.8–46.0 ms`). |
| **Study 04** | **[ClickBench 16M (105 Cols): Parquet Row Groups vs. Lance v2.2](https://ramonactruta.com/studies/clickbench-parquet-vs-lance/)** | AWS EC2 `c7gd.2xlarge` · Cold NVMe vs. Same-Region S3 (`8.68 ms` RTT) · 1,728 runs · 576 `EXPLAIN` plans · 0 parity mismatches | [`81c8db87`](sql_benchmarks/experiments/results/81c8db87/) | S3 exposes a **4.2×–8.5×** small-RG (`rg64k`) penalty in DataFusion 56 invisible on NVMe; DuckDB 2.0 pays a **9.5× NVMe / 5.5× S3** pure Thrift-footer tax on `Q0 COUNT(*)`; tuned DataFusion `rg1m` beats Lance v2.2 on **6/7** narrow queries at half disk size (`1,482` vs `2,837 MiB`); DuckDB 2.0 leads all 8 S3 regimes including **5.0×–10.2×** on 105-col `Q23 SELECT *`. |
| **Study 03** | **[Bluesky 16M Parquet Variant Scaling (All 7 Queries)](https://ramonactruta.com/studies/bluesky-row-group-scaling/)** | AWS EC2 `c7gd.2xlarge` · Cold NVMe vs. Same-Region S3 (`8.92 ms` RTT) · 1,008 runs · 336 `EXPLAIN` plans · 0 DNFs | [`04495d5c`](sql_benchmarks/experiments/results/04495d5c/) | Confirms Andrew Lamb's row-group parallelism prediction: `rg1m` suffers a **4.6×–5.5×** single-partition cliff at 1M S3 and **flips into the winner** at 8M–16M S3. Captures the 16M before-baseline for `datafusion-variant#204`: without leaf projection pushdown yet, all 7 queries scan **99.93%** of `1.63 GiB` (`Q6` & `Q7` tie at `3.46 s`). `dfv` beats DuckDB 2.0 **4.3×–10.6×** on S3 while DuckDB pays `+1.65–1.92 GB` `httpfs` S3 Peak RSS. |
| **Study 02** | **[Parquet Variant Cross-Engine Evaluation (1M Bluesky)](https://ramonactruta.com/studies/parquet-variant/)** | Local NVMe · Shredding × Codec × RG × Native `.duckdb` control | [`014fb8f6`](sql_benchmarks/experiments/results/014fb8f6/) · [`75e5b5b8`](sql_benchmarks/experiments/results/75e5b5b8/) · [`5dd448c0`](sql_benchmarks/experiments/results/5dd448c0/) · [`7c48de15`](sql_benchmarks/experiments/results/7c48de15/) · [`d60c474a`](sql_benchmarks/experiments/results/d60c474a/) · [`02c9a581`](sql_benchmarks/experiments/results/02c9a581/) | `dfv` gains **2.2×–4.1×** from Parquet Variant shredding (`0×` on DuckDB 2.0 external Parquet); native `.duckdb` runs Q1/Q3–Q6 in 14–39 ms but hits a **180×–450×** `COUNT(DISTINCT)` cliff on Q2/Q7. Accompanied merged upstream PR [`datafusion-variant#226`](https://github.com/datafusion-contrib/datafusion-variant/pull/226). |
| **Study 01** | **[DuckDB Quack Client-Server Protocol vs. PostgreSQL](https://ramonactruta.com/studies/quack-protocol/)** | Local NVMe · Attach vs. Pushdown × Scale × Threads × Selectivity (Bitcoin OTS) | [`902d1277`](sql_benchmarks/experiments/results/902d1277/) · [`b8e2bfaf`](sql_benchmarks/experiments/results/b8e2bfaf/) · [`25b0e134`](sql_benchmarks/experiments/results/25b0e134/) · [`461beee8`](sql_benchmarks/experiments/results/461beee8/) | Attach-mode overhead grows **2.6× → 9.5×** with scan size; pushdown holds flat at **~2×** (server thread cap, not wire cost) and beats PostgreSQL by up to **13.2×**. |

---

## Quickstart & CLI

### 1. Zero-Install Verification, Plotting, Cube Export & MCP (via `uvx` / PyPI)

```bash
# Verify any published capsule directly from GitHub (no repo clone or venv)
uvx sqlbenchdag verify 81c8db87
uvx sqlbenchdag verify 04495d5c

# Generate a publication PNG chart or export a benchplot cube.json
uvx sqlbenchdag plot 81c8db87 -o ./figures/
uvx sqlbenchdag export-cube 81c8db87 -o cube.json

# Check host CPU / load / RAM quietness before running a verified matrix
uvx sqlbenchdag host-check

# Serve all 16 FastMCP tools over stdio (15 read tools run in-process ASGI)
uvx sqlbench-mcp

# Or install into an existing Python 3.11–3.13 environment
pip install sqlbenchdag
```

### 2. Run & Reproduce Experiments From Source

```bash
git clone https://github.com/rctruta/sql-benchmarks-dagster.git
cd sql-benchmarks-dagster
chmod +x setup.sh && ./setup.sh
source .venv/bin/activate

# Fast local quickstart (DuckDB only, no Docker required)
sqlbenchdag run sql_benchmarks/experiments/queue/quickstart.yaml --headless

# Run a boundary pilot first (runs detect_pilot_anomalies before committing full compute)
sqlbenchdag run sql_benchmarks/experiments/queue/study_b_ec2.yaml --headless --pilot

# Single-terminal AWS EC2 cold NVMe + same-region S3 workflow (see cloud/ec2/README.md)
bash cloud/ec2/run_remote.sh set-host <EC2_PUBLIC_IP>
bash cloud/ec2/run_remote.sh s4-pilot
bash cloud/ec2/run_remote.sh s4-full
```

---

## Project Structure

```text
.
├── cloud/ec2/                  # Native EC2 bootstrap, dataset prep, and run_remote.sh presets
├── docs/
│   ├── README.md               # Capsule contract, trust chain, & verification guide
│   ├── experiments.md          # Auto-generated catalog of all 23 published capsules
│   └── figures/                # Reproducible study charts
├── sql_benchmarks/
│   ├── api/                    # FastAPI REST endpoints, projections, & published library
│   ├── assets/                 # Dagster asset factories, ingestion, semantic gates, & reporting
│   ├── mcp/                    # Standalone FastMCP server (`sqlbench-mcp`, 16 tools)
│   ├── plugins/data_sources/   # Seeded synthetic, TPC-H, & zero-copy Parquet loaders
│   ├── resources/              # 14 IBenchmarkEngine adapters (DataFusion, dfv, DuckDB, Lance, Postgres, Quack, Malloy, TypeDB)
│   ├── scripts/sql/            # 20 benchmark suites across 12 taxonomy categories
│   ├── templates/              # Sandboxed Jinja2 template for capsule README.md
│   ├── utils/                  # AST/SQL hasher, host quietness, parity, cloud_bench, cube_export, & verify
│   └── experiments/
│       ├── queue/              # Curated runnable experiment configs (local & EC2/S3)
│       ├── templates/          # Annotated starter config (`experiment_template.yaml`)
│       └── results/            # 23 sealed capsules: CSV, raw_runs, explain/, cube.json, integrity.seal
├── sql_benchmarks_tests/       # 726+ unit, contract, parity, cloud, verify, & MCP tests
├── scripts/                    # Catalog generator, doc-claim verifier, & plotting utilities
├── AGENTS.md                   # Agentic benchmarking protocol
└── FAQ.md                      # Methodology & architecture FAQ
```

---

## Security & Supply-Chain Gate

Every push and pull request runs the central reusable **Level 4** security gate (`ai-sec-gate` with Ruff Bandit `S` SAST linting, `gitleaks` secret scanning, active pre-commit hook probes, 40-char SHA-pinned GitHub Actions, and `pip-audit` dependency checks) plus **CodeQL** (`python` and `actions`) in [test.yaml](.github/workflows/test.yaml).

---

## License

Copyright 2025-2026 Ramona C. Truta. Licensed under the [Apache License 2.0](LICENSE).

Built with **Dagster**, **Apache DataFusion (`dfv`)**, **DuckDB**, **Lance**, **PostgreSQL**, **PyArrow**, and **[`benchplot`](https://github.com/rctruta/benchplot)**.

---

*Workspace bootstrapped and hardened with [`ai-agent-utils`](https://github.com/rctruta/ai-agent-utils).*
