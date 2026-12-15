<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Multimodal Hybrid Parquet Variant: Native DuckDB 2.0 Control

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `e9087f8d` |
| **Tier** | `verified` |
| **Test Suite** | `multimodal_hybrid_variant` |
| **Engines** | `duckdb_2_0` |
| **Replications** | `3` |
| **Partitions** | `4` |
| **Run (UTC)** | `2026-12-15 05:56:59 UTC` |
| **Build** | `sqlbenchdag@e2391ef` |
| **DNF Runs** | `0` / `12` |

## Objective

Fairness control paired with multimodal_hybrid_variant (f9ee32f8) and multimodal_hybrid_flat (2be8ce91): ingests the exact same 50k x {768, 4096} Parquet Variant + FLBA vector files into native .duckdb tables (external_parquet: false) so DuckDB 2.0 Variant subcolumn pruning is measured without duckdb/duckdb#30016 alongside ingest Write_Seconds and Peak_RSS_MB.

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.wide_storage_gen`
- **Parquet scan mode:** `external_parquet=false`
- **Dataset seed:** `42`
- **Matrix dimensions:**
  - `dim`: `d768`, `d4096`
  - `metadata_format`: `unshredded`, `shredded`
  - `rows`: `n50k`
- **Environment:** Darwin 24.4.0 arm64 · 8 cores · 16.0 GB RAM · Python 3.11.14 · DuckDB 1.5.3 · Dagster 1.13.31

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Status |
| :--- | :--- | :--- | ---: | ---: | :---: |
| `d4096_shredded_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.006 | 0.006–0.018 | OK |
| `d4096_unshredded_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.006 | 0.006–0.020 | OK |
| `d768_shredded_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.006 | 0.006–0.006 | OK |
| `d768_unshredded_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.006 | 0.006–0.006 | OK |
| `d4096_shredded_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.127 | 0.112–0.159 | OK |
| `d4096_unshredded_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.112 | 0.111–0.128 | OK |
| `d768_shredded_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.024 | 0.024–0.025 | OK |
| `d768_unshredded_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.025 | 0.024–0.032 | OK |
| `d4096_shredded_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.106 | 0.105–0.106 | OK |
| `d4096_unshredded_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.106 | 0.104–0.108 | OK |
| `d768_shredded_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.023 | 0.023–0.023 | OK |
| `d768_unshredded_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.023 | 0.022–0.024 | OK |

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_e9087f8d.json`](./metadata_e9087f8d.json) | Run timestamp, software/hardware environment, and build SHA |
| [`e9087f8d.csv`](./e9087f8d.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`e9087f8d.html`](./e9087f8d.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Verify & Reproduce

### Verify integrity (zero install, zero clone)

Verify this capsule's byte-level SHA-256 integrity seal (and OpenTimestamps proof, if present) from **any directory** without cloning the repository or creating a virtual environment:

```bash
# Standalone (fetches published capsule directly from GitHub when not found locally):
uvx sqlbenchdag verify e9087f8d

# Or, inside a local checkout / installed environment:
sqlbench verify e9087f8d
```

### Reproduce (re-run this experiment locally)

```bash
git clone https://github.com/rctruta/sql-benchmarks-dagster.git
cd sql-benchmarks-dagster
./setup.sh && source .venv/bin/activate
./run.sh sql_benchmarks/experiments/results/e9087f8d/experiment_config.yaml --auto
```
