<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Wide-Schema Parquet Thrift Footer Cliff vs Lance v2.2

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `ec352ccb` |
| **Tier** | `verified` |
| **Test Suite** | `wide_schema` |
| **Engines** | `lance`, `dfv`, `duckdb_2_0` |
| **Replications** | `3` |
| **Partitions** | `8` |
| **Run (UTC)** | `2026-12-15 05:16:54 UTC` |
| **Build** | `sqlbenchdag@11d9a1d` |
| **DNF Runs** | `0` / `72` |

## Objective

Boundary experiment measuring Apache Parquet's monolithic Thrift footer overhead (motivation for the 2026 Parquet FlatBuffers/Modular Footer proposals) against Lance v2.2 per-column metadata. Sweeps schema width (32 to 4,096 columns) x row-group size (4,096 vs 65,536 rows) while projecting 2, 4, or 32 columns across three isolated engines: lance (DataFusion over Lance v2.2), dfv (DataFusion over Parquet — pure format control), and duckdb_2_0 (DuckDB 2.0 over external Parquet).

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.wide_storage_gen`
- **Parquet scan mode:** `external_parquet=true`
- **Dataset seed:** `42`
- **Matrix dimensions:**
  - `num_cols`: `c32`, `c256`, `c1024`, `c4096`
  - `row_group_size`: `rg4k`, `rg64k`
  - `rows`: `n50k`
- **Environment:** Darwin 24.4.0 arm64 · 8 cores · 16.0 GB RAM · Python 3.11.14 · DuckDB 1.5.3 · Dagster 1.13.31

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Output Size | Status |
| :--- | :--- | :--- | ---: | ---: | ---: | :---: |
| `c1024_rg4k_n50k` | `dfv` | `q1_narrow_proj_4cols` | 0.008 | 0.008–0.052 | — | OK |
| `c1024_rg64k_n50k` | `dfv` | `q1_narrow_proj_4cols` | 0.010 | 0.010–0.083 | — | OK |
| `c256_rg4k_n50k` | `dfv` | `q1_narrow_proj_4cols` | 0.005 | 0.005–0.050 | — | OK |
| `c256_rg64k_n50k` | `dfv` | `q1_narrow_proj_4cols` | 0.006 | 0.006–0.007 | — | OK |
| `c32_rg4k_n50k` | `dfv` | `q1_narrow_proj_4cols` | 0.004 | 0.003–0.004 | — | OK |
| `c32_rg64k_n50k` | `dfv` | `q1_narrow_proj_4cols` | 0.005 | 0.005–0.007 | — | OK |
| `c4096_rg4k_n50k` | `dfv` | `q1_narrow_proj_4cols` | 0.019 | 0.019–0.065 | — | OK |
| `c4096_rg64k_n50k` | `dfv` | `q1_narrow_proj_4cols` | 0.021 | 0.020–0.064 | — | OK |
| `c1024_rg4k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.101 | 0.090–0.136 | — | OK |
| `c1024_rg64k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.042 | 0.042–0.052 | — | OK |
| `c256_rg4k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.024 | 0.024–0.025 | — | OK |
| `c256_rg64k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.014 | 0.014–0.015 | — | OK |
| `c32_rg4k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.008 | 0.008–0.018 | — | OK |
| `c32_rg64k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.009 | 0.009–0.019 | — | OK |
| `c4096_rg4k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.504 | 0.496–0.523 | — | OK |
| `c4096_rg64k_n50k` | `duckdb_2_0` | `q1_narrow_proj_4cols` | 0.279 | 0.273–0.287 | — | OK |
| `c1024_rg4k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.015 | 0.015–0.120 | 179.9 MiB | OK |
| `c1024_rg64k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.015 | 0.015–0.017 | 179.9 MiB | OK |
| `c256_rg4k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.007 | 0.007–0.008 | 44.9 MiB | OK |
| `c256_rg64k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.007 | 0.007–0.008 | 44.9 MiB | OK |
| `c32_rg4k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.005 | 0.005–0.006 | 5.6 MiB | OK |
| `c32_rg64k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.005 | 0.005–0.008 | 5.6 MiB | OK |
| `c4096_rg4k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.062 | 0.062–0.172 | 719.8 MiB | OK |
| `c4096_rg64k_n50k` | `lance` | `q1_narrow_proj_4cols` | 0.069 | 0.064–0.230 | 719.8 MiB | OK |
| `c1024_rg4k_n50k` | `dfv` | `q2_agg_2cols` | 0.007 | 0.007–0.025 | — | OK |
| `c1024_rg64k_n50k` | `dfv` | `q2_agg_2cols` | 0.007 | 0.007–0.024 | — | OK |
| `c256_rg4k_n50k` | `dfv` | `q2_agg_2cols` | 0.005 | 0.004–0.021 | — | OK |
| `c256_rg64k_n50k` | `dfv` | `q2_agg_2cols` | 0.005 | 0.005 | — | OK |
| `c32_rg4k_n50k` | `dfv` | `q2_agg_2cols` | 0.004 | 0.004 | — | OK |
| `c32_rg64k_n50k` | `dfv` | `q2_agg_2cols` | 0.004 | 0.004 | — | OK |
| `c4096_rg4k_n50k` | `dfv` | `q2_agg_2cols` | 0.018 | 0.017–0.033 | — | OK |
| `c4096_rg64k_n50k` | `dfv` | `q2_agg_2cols` | 0.018 | 0.017–0.033 | — | OK |
| `c1024_rg4k_n50k` | `duckdb_2_0` | `q2_agg_2cols` | 0.089 | 0.088–0.093 | — | OK |
| `c1024_rg64k_n50k` | `duckdb_2_0` | `q2_agg_2cols` | 0.038 | 0.038–0.038 | — | OK |
| `c256_rg4k_n50k` | `duckdb_2_0` | `q2_agg_2cols` | 0.023 | 0.022–0.030 | — | OK |
| `c256_rg64k_n50k` | `duckdb_2_0` | `q2_agg_2cols` | 0.011 | 0.011–0.011 | — | OK |
| `c32_rg4k_n50k` | `duckdb_2_0` | `q2_agg_2cols` | 0.007 | 0.007–0.008 | — | OK |
| `c32_rg64k_n50k` | `duckdb_2_0` | `q2_agg_2cols` | 0.006 | 0.006–0.007 | — | OK |
| `c4096_rg4k_n50k` | `duckdb_2_0` | `q2_agg_2cols` | 0.507 | 0.485–0.539 | — | OK |
| `c4096_rg64k_n50k` | `duckdb_2_0` | `q2_agg_2cols` | 0.267 | 0.265–0.275 | — | OK |
| `c1024_rg4k_n50k` | `lance` | `q2_agg_2cols` | 0.013 | 0.013–0.030 | 179.9 MiB | OK |
| `c1024_rg64k_n50k` | `lance` | `q2_agg_2cols` | 0.014 | 0.014–0.015 | 179.9 MiB | OK |
| `c256_rg4k_n50k` | `lance` | `q2_agg_2cols` | 0.007 | 0.007–0.007 | 44.9 MiB | OK |
| `c256_rg64k_n50k` | `lance` | `q2_agg_2cols` | 0.007 | 0.007–0.007 | 44.9 MiB | OK |
| `c32_rg4k_n50k` | `lance` | `q2_agg_2cols` | 0.005 | 0.005–0.005 | 5.6 MiB | OK |
| `c32_rg64k_n50k` | `lance` | `q2_agg_2cols` | 0.005 | 0.005–0.005 | 5.6 MiB | OK |
| `c4096_rg4k_n50k` | `lance` | `q2_agg_2cols` | 0.057 | 0.057–0.071 | 719.8 MiB | OK |
| `c4096_rg64k_n50k` | `lance` | `q2_agg_2cols` | 0.068 | 0.060–0.082 | 719.8 MiB | OK |
| `c1024_rg4k_n50k` | `dfv` | `q3_medium_proj_32cols` | 0.013 | 0.013 | — | OK |
| `c1024_rg64k_n50k` | `dfv` | `q3_medium_proj_32cols` | 0.026 | 0.025–0.026 | — | OK |

*Showing 50 of 72 rows. See the complete dataset in [`ec352ccb.csv`](./ec352ccb.csv) or raw per-replication timings in [`fragments/`](./fragments/).*

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_ec352ccb.json`](./metadata_ec352ccb.json) | Run timestamp, software/hardware environment, and build SHA |
| [`ec352ccb.csv`](./ec352ccb.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`ec352ccb.html`](./ec352ccb.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Verify & Reproduce

### Verify integrity (zero install, zero clone)

Verify this capsule's byte-level SHA-256 integrity seal (and OpenTimestamps proof, if present) from **any directory** without cloning the repository or creating a virtual environment:

```bash
# Standalone (fetches published capsule directly from GitHub when not found locally):
uvx sqlbenchdag verify ec352ccb

# Or, inside a local checkout / installed environment:
sqlbench verify ec352ccb
```

### Reproduce (re-run this experiment locally)

```bash
git clone https://github.com/rctruta/sql-benchmarks-dagster.git
cd sql-benchmarks-dagster
./setup.sh && source .venv/bin/activate
./run.sh sql_benchmarks/experiments/results/ec352ccb/experiment_config.yaml --auto
```
