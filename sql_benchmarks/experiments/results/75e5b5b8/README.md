<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# DuckDB 2.0 Native VARIANT Storage Baseline

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `75e5b5b8` |
| **Tier** | `verified` |
| **Test Suite** | `variant_read` |
| **Engines** | `duckdb_2_0` |
| **Replications** | `3` |
| **Partitions** | `1` |
| **Run (UTC)** | `2026-12-07 23:00:07 UTC` |
| **Build** | `sqlbenchdag@5bafa9e` |
| **DNF Runs** | `0` / `7` |

## Objective

Fairness anchor contrasting external Parquet Variant scans against DuckDB 2.0.0's native auto-shredded .duckdb VARIANT table (external_parquet=false). Ingests the 1M-row Bluesky Parquet Variant file once into native storage, then runs q1-q7 with replication=3 (~1.5 minutes total).

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.passthrough_parquet_loader`
- **Parquet scan mode:** `external_parquet=false`
- **Dataset seed:** `42`
- **Matrix dimensions:**
  - `codec`: `snappy`
  - `row_group`: `rg64k`
  - `shredding`: `unshredded`
- **Environment:** Darwin 24.4.0 arm64 · 8 cores · 16.0 GB RAM · Python 3.11.14 · DuckDB 1.5.3 · Dagster 1.13.31

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Status |
| :--- | :--- | :--- | ---: | ---: | :---: |
| `snappy_rg64k_unshredded` | `duckdb_2_0` | `q1` | 0.014 | 0.014–0.023 | OK |
| `snappy_rg64k_unshredded` | `duckdb_2_0` | `q2` | 6.408 | 6.365–6.506 | OK |
| `snappy_rg64k_unshredded` | `duckdb_2_0` | `q3` | 0.031 | 0.030–0.037 | OK |
| `snappy_rg64k_unshredded` | `duckdb_2_0` | `q4` | 0.033 | 0.033–0.037 | OK |
| `snappy_rg64k_unshredded` | `duckdb_2_0` | `q5` | 0.035 | 0.034–0.036 | OK |
| `snappy_rg64k_unshredded` | `duckdb_2_0` | `q6` | 0.039 | 0.038–0.043 | OK |
| `snappy_rg64k_unshredded` | `duckdb_2_0` | `q7` | 4.310 | 4.028–5.187 | OK |

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_75e5b5b8.json`](./metadata_75e5b5b8.json) | Run timestamp, software/hardware environment, and build SHA |
| [`75e5b5b8.csv`](./75e5b5b8.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`75e5b5b8.html`](./75e5b5b8.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Reproduce & Verify

Verify this capsule's byte-level integrity seal (and OpenTimestamps proof, if present) from **any directory** without a repository checkout or virtual environment:

```bash
# Standalone (zero install, any working directory):
uvx sqlbenchdag verify path/to/75e5b5b8

# Or, if sqlbenchdag is already installed:
sqlbench verify 75e5b5b8
```
