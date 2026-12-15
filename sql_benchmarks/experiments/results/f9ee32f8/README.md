<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Multimodal Hybrid Storage Frontier: Parquet Variant Shredded vs Unshredded + FLBA Vectors

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `f9ee32f8` |
| **Tier** | `verified` |
| **Test Suite** | `multimodal_hybrid_variant` |
| **Engines** | `dfv`, `duckdb_2_0` |
| **Replications** | `3` |
| **Partitions** | `8` |
| **Run (UTC)** | `2026-12-15 05:34:07 UTC` |
| **Build** | `sqlbenchdag@daa04e9` |
| **DNF Runs** | `0` / `48` |

## Objective

Isolated subprocess benchmark pairing true Parquet Variant semi-structured metadata (unshredded vs shredded hot fields kind/lang/score) with wide FLBA float16 vectors (dim 768 and 4096) across dfv (DataFusion Variant) and duckdb_2_0 (external Parquet). Measures whether Parquet Variant shredding preserves column pruning (Q1) and selective vector hydration (Q2/Q3) next to 400 MB binary vector columns, directly paired with the flat/Lance baseline.

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.wide_storage_gen`
- **Parquet scan mode:** `external_parquet=true`
- **Dataset seed:** `42`
- **Matrix dimensions:**
  - `dim`: `d768`, `d4096`
  - `metadata_format`: `unshredded`, `shredded`
  - `row_group_size`: `rg4k`, `rg64k`
  - `rows`: `n50k`
- **Environment:** Darwin 24.4.0 arm64 · 8 cores · 16.0 GB RAM · Python 3.11.14 · DuckDB 1.5.3 · Dagster 1.13.31

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Status |
| :--- | :--- | :--- | ---: | ---: | :---: |
| `d4096_shredded_rg4k_n50k` | `dfv` | `q1_meta_only_agg` | 0.006 | 0.005–0.067 | OK |
| `d4096_shredded_rg64k_n50k` | `dfv` | `q1_meta_only_agg` | 0.007 | 0.007–0.052 | OK |
| `d4096_unshredded_rg4k_n50k` | `dfv` | `q1_meta_only_agg` | 0.011 | 0.009–0.054 | OK |
| `d4096_unshredded_rg64k_n50k` | `dfv` | `q1_meta_only_agg` | 0.030 | 0.030–0.077 | OK |
| `d768_shredded_rg4k_n50k` | `dfv` | `q1_meta_only_agg` | 0.005 | 0.005–0.031 | OK |
| `d768_shredded_rg64k_n50k` | `dfv` | `q1_meta_only_agg` | 0.007 | 0.007–0.008 | OK |
| `d768_unshredded_rg4k_n50k` | `dfv` | `q1_meta_only_agg` | 0.010 | 0.009–0.010 | OK |
| `d768_unshredded_rg64k_n50k` | `dfv` | `q1_meta_only_agg` | 0.030 | 0.030 | OK |
| `d4096_shredded_rg4k_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.104 | 0.083–0.113 | OK |
| `d4096_shredded_rg64k_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.345 | 0.340–0.354 | OK |
| `d4096_unshredded_rg4k_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.097 | 0.096–0.101 | OK |
| `d4096_unshredded_rg64k_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.412 | 0.411–0.412 | OK |
| `d768_shredded_rg4k_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.087 | 0.085–0.089 | OK |
| `d768_shredded_rg64k_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.345 | 0.340–0.374 | OK |
| `d768_unshredded_rg4k_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.102 | 0.100–0.156 | OK |
| `d768_unshredded_rg64k_n50k` | `duckdb_2_0` | `q1_meta_only_agg` | 0.411 | 0.410–0.411 | OK |
| `d4096_shredded_rg4k_n50k` | `dfv` | `q2_filtered_vec_1pct` | 0.280 | 0.237–0.400 | OK |
| `d4096_shredded_rg64k_n50k` | `dfv` | `q2_filtered_vec_1pct` | 0.714 | 0.701–0.728 | OK |
| `d4096_unshredded_rg4k_n50k` | `dfv` | `q2_filtered_vec_1pct` | 0.219 | 0.206–0.233 | OK |
| `d4096_unshredded_rg64k_n50k` | `dfv` | `q2_filtered_vec_1pct` | 0.726 | 0.706–0.726 | OK |
| `d768_shredded_rg4k_n50k` | `dfv` | `q2_filtered_vec_1pct` | 0.040 | 0.039–0.040 | OK |
| `d768_shredded_rg64k_n50k` | `dfv` | `q2_filtered_vec_1pct` | 0.139 | 0.138–0.139 | OK |
| `d768_unshredded_rg4k_n50k` | `dfv` | `q2_filtered_vec_1pct` | 0.043 | 0.043 | OK |
| `d768_unshredded_rg64k_n50k` | `dfv` | `q2_filtered_vec_1pct` | 0.153 | 0.151–0.155 | OK |
| `d4096_shredded_rg4k_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.220 | 0.214–0.238 | OK |
| `d4096_shredded_rg64k_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.970 | 0.959–1.010 | OK |
| `d4096_unshredded_rg4k_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.224 | 0.223–0.228 | OK |
| `d4096_unshredded_rg64k_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 1.039 | 0.992–1.045 | OK |
| `d768_shredded_rg4k_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.087 | 0.085–0.132 | OK |
| `d768_shredded_rg64k_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.366 | 0.364–0.369 | OK |
| `d768_unshredded_rg4k_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.095 | 0.095–0.101 | OK |
| `d768_unshredded_rg64k_n50k` | `duckdb_2_0` | `q2_filtered_vec_1pct` | 0.420 | 0.415–0.444 | OK |
| `d4096_shredded_rg4k_n50k` | `dfv` | `q3_sparse_tail_vec_02pct` | 0.226 | 0.221–0.251 | OK |
| `d4096_shredded_rg64k_n50k` | `dfv` | `q3_sparse_tail_vec_02pct` | 0.716 | 0.712–0.720 | OK |
| `d4096_unshredded_rg4k_n50k` | `dfv` | `q3_sparse_tail_vec_02pct` | 0.200 | 0.188–0.274 | OK |
| `d4096_unshredded_rg64k_n50k` | `dfv` | `q3_sparse_tail_vec_02pct` | 0.725 | 0.711–0.734 | OK |
| `d768_shredded_rg4k_n50k` | `dfv` | `q3_sparse_tail_vec_02pct` | 0.043 | 0.042–0.045 | OK |
| `d768_shredded_rg64k_n50k` | `dfv` | `q3_sparse_tail_vec_02pct` | 0.151 | 0.150–0.151 | OK |
| `d768_unshredded_rg4k_n50k` | `dfv` | `q3_sparse_tail_vec_02pct` | 0.042 | 0.042–0.043 | OK |
| `d768_unshredded_rg64k_n50k` | `dfv` | `q3_sparse_tail_vec_02pct` | 0.151 | 0.151–0.153 | OK |
| `d4096_shredded_rg4k_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.218 | 0.206–0.223 | OK |
| `d4096_shredded_rg64k_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.986 | 0.959–0.986 | OK |
| `d4096_unshredded_rg4k_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.229 | 0.212–0.284 | OK |
| `d4096_unshredded_rg64k_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 1.010 | 1.004–1.025 | OK |
| `d768_shredded_rg4k_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.091 | 0.087–0.095 | OK |
| `d768_shredded_rg64k_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.375 | 0.370–0.386 | OK |
| `d768_unshredded_rg4k_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.093 | 0.088–0.103 | OK |
| `d768_unshredded_rg64k_n50k` | `duckdb_2_0` | `q3_sparse_tail_vec_02pct` | 0.416 | 0.414–0.470 | OK |

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_f9ee32f8.json`](./metadata_f9ee32f8.json) | Run timestamp, software/hardware environment, and build SHA |
| [`f9ee32f8.csv`](./f9ee32f8.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`f9ee32f8.html`](./f9ee32f8.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Verify & Reproduce

### Verify integrity (zero install, zero clone)

Verify this capsule's byte-level SHA-256 integrity seal (and OpenTimestamps proof, if present) from **any directory** without cloning the repository or creating a virtual environment:

```bash
# Standalone (fetches published capsule directly from GitHub when not found locally):
uvx sqlbenchdag verify f9ee32f8

# Or, inside a local checkout / installed environment:
sqlbench verify f9ee32f8
```

### Reproduce (re-run this experiment locally)

```bash
git clone https://github.com/rctruta/sql-benchmarks-dagster.git
cd sql-benchmarks-dagster
./setup.sh && source .venv/bin/activate
./run.sh sql_benchmarks/experiments/results/f9ee32f8/experiment_config.yaml --auto
```
