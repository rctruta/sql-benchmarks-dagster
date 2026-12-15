<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Multimodal Hybrid Storage Frontier: Flat Parquet vs Lance v2.2

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `2be8ce91` |
| **Tier** | `verified` |
| **Test Suite** | `multimodal_hybrid_flat` |
| **Engines** | `dfv`, `duckdb_2_0`, `lance` |
| **Replications** | `3` |
| **Partitions** | `4` |
| **Run (UTC)** | `2026-12-15 05:31:55 UTC` |
| **Build** | `sqlbenchdag@daa04e9` |
| **DNF Runs** | `0` / `36` |

## Objective

Isolated subprocess benchmark comparing dfv (DataFusion), duckdb_2_0 (external Parquet), and lance (v2.2, DataFusion-backed) on a multimodal dataset pairing typed hot metadata + JSON sparse tail with wide FLBA float16 vectors (dim 768 and 4096) across RG=4096 and RG=65536. Tests column pruning next to 400 MB vector payloads (Q1), selective filtered vector hydration (Q2, ~1%), and sparse JSON tail vector retrieval (Q3, ~0.2%).

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.wide_storage_gen`
- **Parquet scan mode:** `external_parquet=true`
- **Dataset seed:** `42`
- **Matrix dimensions:**
  - `dim`: `d768`, `d4096`
  - `row_group_size`: `rg4k`, `rg64k`
  - `rows`: `n50k`
- **Environment:** Darwin 24.4.0 arm64 · 8 cores · 16.0 GB RAM · Python 3.11.14 · DuckDB 1.5.3 · Dagster 1.13.31

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Output Size | Status |
| :--- | :--- | :--- | ---: | ---: | ---: | :---: |
| `d4096_rg4k_n50k` | `dfv` | `q1_meta_only_agg` | 0.005 | 0.005–0.072 | — | OK |
| `d4096_rg64k_n50k` | `dfv` | `q1_meta_only_agg` | 0.005 | 0.005–0.066 | — | OK |
| `d768_rg4k_n50k` | `dfv` | `q1_meta_only_agg` | 0.004 | 0.004–0.072 | — | OK |
| `d768_rg64k_n50k` | `dfv` | `q1_meta_only_agg` | 0.005 | 0.005–0.069 | — | OK |
| `d4096_rg4k_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.006 | 0.006–0.023 | — | OK |
| `d4096_rg64k_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.007 | 0.007–0.023 | — | OK |
| `d768_rg4k_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.006 | 0.006–0.016 | — | OK |
| `d768_rg64k_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.007 | 0.007–0.020 | — | OK |
| `d4096_rg4k_n50k` | `lance` | `q1_meta_only_agg` | 0.008 | 0.008–0.134 | 392.0 MiB | OK |
| `d4096_rg64k_n50k` | `lance` | `q1_meta_only_agg` | 0.012 | 0.008–0.422 | 392.0 MiB | OK |
| `d768_rg4k_n50k` | `lance` | `q1_meta_only_agg` | 0.008 | 0.008–0.135 | 74.6 MiB | OK |
| `d768_rg64k_n50k` | `lance` | `q1_meta_only_agg` | 0.008 | 0.008–0.134 | 74.6 MiB | OK |
| `d4096_rg4k_n50k` | `dfv` | `q2_filtered_vec_1pct` | 0.229 | 0.201–0.311 | — | OK |
| `d4096_rg64k_n50k` | `dfv` | `q2_filtered_vec_1pct` | 0.731 | 0.715–0.895 | — | OK |
| `d768_rg4k_n50k` | `dfv` | `q2_filtered_vec_1pct` | 0.040 | 0.040 | — | OK |
| `d768_rg64k_n50k` | `dfv` | `q2_filtered_vec_1pct` | 0.138 | 0.136–0.143 | — | OK |
| `d4096_rg4k_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.177 | 0.167–0.199 | — | OK |
| `d4096_rg64k_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.757 | 0.710–0.798 | — | OK |
| `d768_rg4k_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.047 | 0.044–0.086 | — | OK |
| `d768_rg64k_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.145 | 0.142–0.168 | — | OK |
| `d4096_rg4k_n50k` | `lance` | `q2_filtered_vec_1pct` | 0.014 | 0.013–0.027 | 392.0 MiB | OK |
| `d4096_rg64k_n50k` | `lance` | `q2_filtered_vec_1pct` | 0.017 | 0.013–0.033 | 392.0 MiB | OK |
| `d768_rg4k_n50k` | `lance` | `q2_filtered_vec_1pct` | 0.013 | 0.013–0.037 | 74.6 MiB | OK |
| `d768_rg64k_n50k` | `lance` | `q2_filtered_vec_1pct` | 0.012 | 0.012–0.038 | 74.6 MiB | OK |
| `d4096_rg4k_n50k` | `dfv` | `q3_sparse_tail_vec_02pct` | 0.240 | 0.209–0.264 | — | OK |
| `d4096_rg64k_n50k` | `dfv` | `q3_sparse_tail_vec_02pct` | 0.722 | 0.715–0.743 | — | OK |
| `d768_rg4k_n50k` | `dfv` | `q3_sparse_tail_vec_02pct` | 0.043 | 0.041–0.045 | — | OK |
| `d768_rg64k_n50k` | `dfv` | `q3_sparse_tail_vec_02pct` | 0.143 | 0.143–0.148 | — | OK |
| `d4096_rg4k_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.199 | 0.168–0.205 | — | OK |
| `d4096_rg64k_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.766 | 0.704–0.850 | — | OK |
| `d768_rg4k_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.042 | 0.039–0.049 | — | OK |
| `d768_rg64k_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.148 | 0.147–0.149 | — | OK |
| `d4096_rg4k_n50k` | `lance` | `q3_sparse_tail_vec_02pct` | 0.015 | 0.014–0.019 | 392.0 MiB | OK |
| `d4096_rg64k_n50k` | `lance` | `q3_sparse_tail_vec_02pct` | 0.014 | 0.014–0.022 | 392.0 MiB | OK |
| `d768_rg4k_n50k` | `lance` | `q3_sparse_tail_vec_02pct` | 0.014 | 0.014–0.020 | 74.6 MiB | OK |
| `d768_rg64k_n50k` | `lance` | `q3_sparse_tail_vec_02pct` | 0.015 | 0.014–0.020 | 74.6 MiB | OK |

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_2be8ce91.json`](./metadata_2be8ce91.json) | Run timestamp, software/hardware environment, and build SHA |
| [`2be8ce91.csv`](./2be8ce91.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`2be8ce91.html`](./2be8ce91.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Verify & Reproduce

### Verify integrity (zero install, zero clone)

Verify this capsule's byte-level SHA-256 integrity seal (and OpenTimestamps proof, if present) from **any directory** without cloning the repository or creating a virtual environment:

```bash
# Standalone (fetches published capsule directly from GitHub when not found locally):
uvx sqlbenchdag verify 2be8ce91

# Or, inside a local checkout / installed environment:
sqlbench verify 2be8ce91
```

### Reproduce (re-run this experiment locally)

```bash
git clone https://github.com/rctruta/sql-benchmarks-dagster.git
cd sql-benchmarks-dagster
./setup.sh && source .venv/bin/activate
./run.sh sql_benchmarks/experiments/results/2be8ce91/experiment_config.yaml --auto
```
