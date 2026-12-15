<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Wide-Vector Random Take: Native DuckDB 2.0 Control

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `ec77fa37` |
| **Tier** | `verified` |
| **Test Suite** | `wide_vector_take` |
| **Engines** | `duckdb_2_0` |
| **Replications** | `3` |
| **Partitions** | `6` |
| **Run (UTC)** | `2026-12-15 05:55:51 UTC` |
| **Build** | `sqlbenchdag@e2391ef` |
| **DNF Runs** | `0` / `24` |

## Objective

Fairness control paired with wide_vector_take_encoding (2510cefb): materializes the exact same 50k x {768, 4096, 8192} float16 datasets (FSL and FLBA) into native .duckdb tables (external_parquet: false) so ingested DuckDB 2.0 is compared apples-to-apples against ingested Lance v2.2 with Write_Seconds and per-process Peak_RSS_MB recorded on every cell.

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.wide_storage_gen`
- **Parquet scan mode:** `external_parquet=false`
- **Dataset seed:** `42`
- **Matrix dimensions:**
  - `dim`: `d768`, `d4096`, `d8192`
  - `encoding`: `fsl`, `flba`
  - `rows`: `n50k`
- **Environment:** Darwin 24.4.0 arm64 · 8 cores · 16.0 GB RAM · Python 3.11.14 · DuckDB 1.5.3 · Dagster 1.13.31

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Status |
| :--- | :--- | :--- | ---: | ---: | :---: |
| `d4096_flba_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 0.126 | 0.115–0.148 | OK |
| `d4096_fsl_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 0.419 | 0.397–0.462 | OK |
| `d768_flba_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 0.027 | 0.027–0.028 | OK |
| `d768_fsl_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 0.068 | 0.068–0.068 | OK |
| `d8192_flba_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 1.472 | 1.454–1.493 | OK |
| `d8192_fsl_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 0.798 | 0.774–0.891 | OK |
| `d4096_flba_n50k` | `duckdb_2_0` | `q_take_k10` | 0.112 | 0.111–0.113 | OK |
| `d4096_fsl_n50k` | `duckdb_2_0` | `q_take_k10` | 0.366 | 0.357–0.412 | OK |
| `d768_flba_n50k` | `duckdb_2_0` | `q_take_k10` | 0.025 | 0.025–0.025 | OK |
| `d768_fsl_n50k` | `duckdb_2_0` | `q_take_k10` | 0.057 | 0.057–0.058 | OK |
| `d8192_flba_n50k` | `duckdb_2_0` | `q_take_k10` | 1.464 | 1.451–1.545 | OK |
| `d8192_fsl_n50k` | `duckdb_2_0` | `q_take_k10` | 0.695 | 0.686–0.696 | OK |
| `d4096_flba_n50k` | `duckdb_2_0` | `q_take_k100` | 0.127 | 0.113–0.188 | OK |
| `d4096_fsl_n50k` | `duckdb_2_0` | `q_take_k100` | 0.434 | 0.412–0.444 | OK |
| `d768_flba_n50k` | `duckdb_2_0` | `q_take_k100` | 0.027 | 0.027–0.027 | OK |
| `d768_fsl_n50k` | `duckdb_2_0` | `q_take_k100` | 0.069 | 0.068–0.074 | OK |
| `d8192_flba_n50k` | `duckdb_2_0` | `q_take_k100` | 1.464 | 1.463–1.469 | OK |
| `d8192_fsl_n50k` | `duckdb_2_0` | `q_take_k100` | 0.806 | 0.773–0.830 | OK |
| `d4096_flba_n50k` | `duckdb_2_0` | `q_take_k1000` | 0.140 | 0.138–0.216 | OK |
| `d4096_fsl_n50k` | `duckdb_2_0` | `q_take_k1000` | 0.901 | 0.897–0.907 | OK |
| `d768_flba_n50k` | `duckdb_2_0` | `q_take_k1000` | 0.045 | 0.045–0.045 | OK |
| `d768_fsl_n50k` | `duckdb_2_0` | `q_take_k1000` | 0.177 | 0.176–0.180 | OK |
| `d8192_flba_n50k` | `duckdb_2_0` | `q_take_k1000` | 1.486 | 1.485–1.495 | OK |
| `d8192_fsl_n50k` | `duckdb_2_0` | `q_take_k1000` | 1.786 | 1.702–1.815 | OK |

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_ec77fa37.json`](./metadata_ec77fa37.json) | Run timestamp, software/hardware environment, and build SHA |
| [`ec77fa37.csv`](./ec77fa37.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`ec77fa37.html`](./ec77fa37.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Verify & Reproduce

### Verify integrity (zero install, zero clone)

Verify this capsule's byte-level SHA-256 integrity seal (and OpenTimestamps proof, if present) from **any directory** without cloning the repository or creating a virtual environment:

```bash
# Standalone (fetches published capsule directly from GitHub when not found locally):
uvx sqlbenchdag verify ec77fa37

# Or, inside a local checkout / installed environment:
sqlbench verify ec77fa37
```

### Reproduce (re-run this experiment locally)

```bash
git clone https://github.com/rctruta/sql-benchmarks-dagster.git
cd sql-benchmarks-dagster
./setup.sh && source .venv/bin/activate
./run.sh sql_benchmarks/experiments/results/ec77fa37/experiment_config.yaml --auto
```
