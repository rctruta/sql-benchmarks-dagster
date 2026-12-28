<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Remote Object-Store Cliff: DataFusion vs DuckDB vs Lance (ABBA Interleaved, n=6)

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `bee450ef` |
| **Tier** | `verified` |
| **Test Suite** | `remote_object_store_cliff` |
| **Engines** | `datafusion`, `duckdb_2_0`, `lance` |
| **Replications** | `6` |
| **Partitions** | `12` |
| **Run (UTC)** | `2026-12-21 03:20:22 UTC` |
| **Build** | `sqlbenchdag@84308ca` |
| **DNF Runs** | `1` / `180` |

## Objective

Cross-engine remote object-store boundary experiment combining Apache DataFusion, DuckDB 2.0 (httpfs), and Lance v2.2 (S3) over a single loopback HTTP/1.1 + S3 Range-Read proxy under counterbalanced ABBA interleaved execution (n=6 rounds for exact distribution-free 95% CIs). Crosses cloud latency/bandwidth profiles (local_zero -> s3 -> wan_edge) x Parquet schema width (32 -> 1,024 columns) x row-group size (4,096 vs 65,536 rows) across 5 queries (narrow projection, aggregation, selective point lookup, 24-column wide projection, and sorted-key range pushdown) while recording Duration, Init_Seconds, Peak_RSS_MB, HTTP_Requests, HTTP_Range_Requests, HTTP_Bytes_Transferred, and paired speedup ratios with 95% confidence intervals.

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.wide_storage_gen`
- **Parquet scan mode:** `external_parquet=true`
- **Dataset seed:** `42`
- **Matrix dimensions:**
  - `num_cols`: `c32`, `c1024`
  - `object_store.profile`: `local_zero`, `s3`, `wan_edge`
  - `row_group_size`: `rg4k`, `rg64k`
  - `rows`: `n50k`
- **Environment:** Darwin 24.4.0 arm64 · 8 cores · 16.0 GB RAM · Python 3.11.14 · DuckDB 1.5.3 · Dagster 1.13.31
- **Host quietness:** quiet (CPU 12.1%, load 2.44 (0.30/core), 3.7 GB RAM free)

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Output Size | Status |
| :--- | :--- | :--- | ---: | ---: | ---: | :---: |
| `c1024_local_zero_rg4k_n50k` | `datafusion` | `q1_narrow_proj_4cols` | 0.064 | 0.014–0.174 | — | OK |
| `c1024_local_zero_rg64k_n50k` | `datafusion` | `q1_narrow_proj_4cols` | 0.012 | 0.011–0.017 | — | OK |
| `c1024_s3_rg4k_n50k` | `datafusion` | `q1_narrow_proj_4cols` | — | — | — | DNF |
| `c1024_s3_rg64k_n50k` | `datafusion` | `q1_narrow_proj_4cols` | 0.078 | 0.074–0.082 | — | OK |
| `c1024_wan_edge_rg4k_n50k` | `datafusion` | `q1_narrow_proj_4cols` | 0.393 | 0.367–0.468 | — | OK |
| `c1024_wan_edge_rg64k_n50k` | `datafusion` | `q1_narrow_proj_4cols` | 0.278 | 0.272–0.287 | — | OK |
| `c32_local_zero_rg4k_n50k` | `datafusion` | `q1_narrow_proj_4cols` | 0.108 | 0.008–0.109 | — | OK |
| `c32_local_zero_rg64k_n50k` | `datafusion` | `q1_narrow_proj_4cols` | 0.007 | 0.007–0.008 | — | OK |
| `c32_s3_rg4k_n50k` | `datafusion` | `q1_narrow_proj_4cols` | 0.185 | 0.152–0.186 | — | OK |
| `c32_s3_rg64k_n50k` | `datafusion` | `q1_narrow_proj_4cols` | 0.064 | 0.062–0.065 | — | OK |
| `c32_wan_edge_rg4k_n50k` | `datafusion` | `q1_narrow_proj_4cols` | 0.366 | 0.349–0.432 | — | OK |
| `c32_wan_edge_rg64k_n50k` | `datafusion` | `q1_narrow_proj_4cols` | 0.265 | 0.250–0.274 | — | OK |
| `c1024_local_zero_rg4k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.159 | 0.147–0.200 | — | OK |
| `c1024_local_zero_rg64k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.043 | 0.043–0.053 | — | OK |
| `c1024_s3_rg4k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.231 | 0.208–0.246 | — | OK |
| `c1024_s3_rg64k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.104 | 0.099–0.116 | — | OK |
| `c1024_wan_edge_rg4k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.380 | 0.369–0.399 | — | OK |
| `c1024_wan_edge_rg64k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.307 | 0.302–0.322 | — | OK |
| `c32_local_zero_rg4k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.097 | 0.070–0.116 | — | OK |
| `c32_local_zero_rg64k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.010 | 0.010–0.010 | — | OK |
| `c32_s3_rg4k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.142 | 0.085–0.158 | — | OK |
| `c32_s3_rg64k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.064 | 0.064–0.100 | — | OK |
| `c32_wan_edge_rg4k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.302 | 0.287–0.324 | — | OK |
| `c32_wan_edge_rg64k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.274 | 0.272–0.279 | — | OK |
| `c1024_local_zero_rg4k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.018 | 0.017–0.124 | 179.9 MiB | OK |
| `c1024_local_zero_rg64k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.018 | 0.017–0.020 | 179.9 MiB | OK |
| `c1024_s3_rg4k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.155 | 0.147–0.156 | 179.9 MiB | OK |
| `c1024_s3_rg64k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.165 | 0.161–0.184 | 179.9 MiB | OK |
| `c1024_wan_edge_rg4k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.587 | 0.584–0.603 | 179.9 MiB | OK |
| `c1024_wan_edge_rg64k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.585 | 0.571–0.599 | 179.9 MiB | OK |
| `c32_local_zero_rg4k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.007 | 0.007–0.008 | 5.6 MiB | OK |
| `c32_local_zero_rg64k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.007 | 0.007–0.011 | 5.6 MiB | OK |
| `c32_s3_rg4k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.108 | 0.105–0.122 | 5.6 MiB | OK |
| `c32_s3_rg64k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.105 | 0.101–0.109 | 5.6 MiB | OK |
| `c32_wan_edge_rg4k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.434 | 0.427–0.439 | 5.6 MiB | OK |
| `c32_wan_edge_rg64k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.447 | 0.436–0.462 | 5.6 MiB | OK |
| `c1024_local_zero_rg4k_n50k` | `datafusion` | `q2_agg_2cols` | 0.013 | 0.013–0.049 | — | OK |
| `c1024_local_zero_rg64k_n50k` | `datafusion` | `q2_agg_2cols` | 0.010 | 0.009–0.046 | — | OK |
| `c1024_s3_rg4k_n50k` | `datafusion` | `q2_agg_2cols` | 0.157 | 0.121–0.192 | — | OK |
| `c1024_s3_rg64k_n50k` | `datafusion` | `q2_agg_2cols` | 0.072 | 0.065–0.101 | — | OK |
| `c1024_wan_edge_rg4k_n50k` | `datafusion` | `q2_agg_2cols` | 0.416 | 0.352–0.478 | — | OK |
| `c1024_wan_edge_rg64k_n50k` | `datafusion` | `q2_agg_2cols` | 0.260 | 0.247–0.295 | — | OK |
| `c32_local_zero_rg4k_n50k` | `datafusion` | `q2_agg_2cols` | 0.107 | 0.008–0.140 | — | OK |
| `c32_local_zero_rg64k_n50k` | `datafusion` | `q2_agg_2cols` | 0.005 | 0.005–0.041 | — | OK |
| `c32_s3_rg4k_n50k` | `datafusion` | `q2_agg_2cols` | 0.184 | 0.179–0.210 | — | OK |
| `c32_s3_rg64k_n50k` | `datafusion` | `q2_agg_2cols` | 0.057 | 0.055–0.096 | — | OK |
| `c32_wan_edge_rg4k_n50k` | `datafusion` | `q2_agg_2cols` | 0.382 | 0.365–0.442 | — | OK |
| `c32_wan_edge_rg64k_n50k` | `datafusion` | `q2_agg_2cols` | 0.250 | 0.247–0.301 | — | OK |
| `c1024_local_zero_rg4k_n50k` | `duckdb_2_0` | `q2_agg_2cols` | 0.214 | 0.189–0.225 | — | OK |
| `c1024_local_zero_rg64k_n50k` | `duckdb_2_0` | `q2_agg_2cols` | 0.039 | 0.038–0.047 | — | OK |

*Showing 50 of 180 rows. See the complete dataset in [`bee450ef.csv`](./bee450ef.csv) or raw per-replication timings in [`fragments/`](./fragments/).*

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_bee450ef.json`](./metadata_bee450ef.json) | Run timestamp, software/hardware environment, and build SHA |
| [`bee450ef.csv`](./bee450ef.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`bee450ef.html`](./bee450ef.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Verify & Reproduce

### Verify integrity (zero install, zero clone)

Verify this capsule's byte-level SHA-256 integrity seal (and OpenTimestamps proof, if present) from **any directory** without cloning the repository or creating a virtual environment:

```bash
# Standalone (fetches published capsule directly from GitHub when not found locally):
uvx sqlbenchdag verify bee450ef

# Or, inside a local checkout / installed environment:
sqlbench verify bee450ef
```

### Reproduce (re-run this experiment locally)

```bash
git clone https://github.com/rctruta/sql-benchmarks-dagster.git
cd sql-benchmarks-dagster
./setup.sh && source .venv/bin/activate
./run.sh sql_benchmarks/experiments/results/bee450ef/experiment_config.yaml --auto
```
