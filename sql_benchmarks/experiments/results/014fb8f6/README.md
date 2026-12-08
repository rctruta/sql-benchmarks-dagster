<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Cross-Engine Parquet Variant Read Matrix

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `014fb8f6` |
| **Tier** | `verified` |
| **Test Suite** | `variant_read` |
| **Engines** | `dfv`, `duckdb_1_5`, `duckdb_2_0` |
| **Replications** | `3` |
| **Partitions** | `18` |
| **Run (UTC)** | `2026-12-07 23:58:27 UTC` |
| **Build** | `sqlbenchdag@5bafa9e` |
| **DNF Runs** | `0` / `378` |

## Objective

Cross-engine read benchmark comparing DataFusion Variant (dfv) against DuckDB 1.5.3 (duckdb_1_5) and DuckDB 2.0.0 (duckdb_2_0) over the exact same dfv-written Parquet Variant files (external Parquet scan on all engines). Runs JSONBench Q1-Q5 plus diagnostic Q6 (sparse-shredded createdAt + text) and Q7 (shredded filter + unshredded cid/rkey fallback) across codec, row-group size, and shredding depth.

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.passthrough_parquet_loader`
- **Parquet scan mode:** `external_parquet=true`
- **Dataset seed:** `42`
- **Matrix dimensions:**
  - `codec`: `uncompressed`, `snappy`, `zstd3`
  - `row_group`: `rg64k`, `rg256k`
  - `shredding`: `unshredded`, `envelope`, `sparse`
- **Environment:** Darwin 24.4.0 arm64 · 8 cores · 16.0 GB RAM · Python 3.11.14 · DuckDB 1.5.3 · Dagster 1.13.31

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Status |
| :--- | :--- | :--- | ---: | ---: | :---: |
| `snappy_rg256k_envelope` | `dfv` | `q1` | 0.100 | 0.098–0.267 | OK |
| `snappy_rg256k_sparse` | `dfv` | `q1` | 0.106 | 0.106–0.220 | OK |
| `snappy_rg256k_unshredded` | `dfv` | `q1` | 0.393 | 0.254–0.472 | OK |
| `snappy_rg64k_envelope` | `dfv` | `q1` | 0.083 | 0.079–0.187 | OK |
| `snappy_rg64k_sparse` | `dfv` | `q1` | 0.086 | 0.083–0.203 | OK |
| `snappy_rg64k_unshredded` | `dfv` | `q1` | 0.243 | 0.156–0.267 | OK |
| `uncompressed_rg256k_envelope` | `dfv` | `q1` | 0.073 | 0.068–0.300 | OK |
| `uncompressed_rg256k_sparse` | `dfv` | `q1` | 0.073 | 0.067–0.368 | OK |
| `uncompressed_rg256k_unshredded` | `dfv` | `q1` | 0.189 | 0.179–0.417 | OK |
| `uncompressed_rg64k_envelope` | `dfv` | `q1` | 0.062 | 0.061–0.242 | OK |
| `uncompressed_rg64k_sparse` | `dfv` | `q1` | 0.069 | 0.064–0.183 | OK |
| `uncompressed_rg64k_unshredded` | `dfv` | `q1` | 0.237 | 0.167–0.385 | OK |
| `zstd3_rg256k_envelope` | `dfv` | `q1` | 0.212 | 0.181–0.310 | OK |
| `zstd3_rg256k_sparse` | `dfv` | `q1` | 0.225 | 0.167–0.318 | OK |
| `zstd3_rg256k_unshredded` | `dfv` | `q1` | 0.303 | 0.292–0.398 | OK |
| `zstd3_rg64k_envelope` | `dfv` | `q1` | 0.088 | 0.087–0.165 | OK |
| `zstd3_rg64k_sparse` | `dfv` | `q1` | 0.097 | 0.095–0.165 | OK |
| `zstd3_rg64k_unshredded` | `dfv` | `q1` | 0.164 | 0.161–0.306 | OK |
| `snappy_rg256k_envelope` | `duckdb_1_5` | `q1` | 3.325 | 3.242–3.506 | OK |
| `snappy_rg256k_sparse` | `duckdb_1_5` | `q1` | 3.080 | 2.939–3.525 | OK |
| `snappy_rg256k_unshredded` | `duckdb_1_5` | `q1` | 2.774 | 2.580–2.847 | OK |
| `snappy_rg64k_envelope` | `duckdb_1_5` | `q1` | 2.270 | 2.232–2.470 | OK |
| `snappy_rg64k_sparse` | `duckdb_1_5` | `q1` | 2.686 | 2.681–2.871 | OK |
| `snappy_rg64k_unshredded` | `duckdb_1_5` | `q1` | 2.298 | 2.287–2.411 | OK |
| `uncompressed_rg256k_envelope` | `duckdb_1_5` | `q1` | 3.071 | 2.893–3.432 | OK |
| `uncompressed_rg256k_sparse` | `duckdb_1_5` | `q1` | 3.774 | 3.546–3.826 | OK |
| `uncompressed_rg256k_unshredded` | `duckdb_1_5` | `q1` | 3.022 | 2.596–3.307 | OK |
| `uncompressed_rg64k_envelope` | `duckdb_1_5` | `q1` | 2.323 | 2.240–2.377 | OK |
| `uncompressed_rg64k_sparse` | `duckdb_1_5` | `q1` | 2.545 | 2.451–2.601 | OK |
| `uncompressed_rg64k_unshredded` | `duckdb_1_5` | `q1` | 2.492 | 2.129–2.610 | OK |
| `zstd3_rg256k_envelope` | `duckdb_1_5` | `q1` | 3.775 | 3.245–3.909 | OK |
| `zstd3_rg256k_sparse` | `duckdb_1_5` | `q1` | 3.189 | 3.123–3.734 | OK |
| `zstd3_rg256k_unshredded` | `duckdb_1_5` | `q1` | 2.749 | 2.587–3.006 | OK |
| `zstd3_rg64k_envelope` | `duckdb_1_5` | `q1` | 2.195 | 2.158–2.212 | OK |
| `zstd3_rg64k_sparse` | `duckdb_1_5` | `q1` | 2.643 | 2.619–2.801 | OK |
| `zstd3_rg64k_unshredded` | `duckdb_1_5` | `q1` | 2.207 | 2.179–2.480 | OK |
| `snappy_rg256k_envelope` | `duckdb_2_0` | `q1` | 2.227 | 2.216–2.272 | OK |
| `snappy_rg256k_sparse` | `duckdb_2_0` | `q1` | 2.219 | 2.185–2.312 | OK |
| `snappy_rg256k_unshredded` | `duckdb_2_0` | `q1` | 3.209 | 2.782–3.277 | OK |
| `snappy_rg64k_envelope` | `duckdb_2_0` | `q1` | 2.192 | 1.941–2.428 | OK |
| `snappy_rg64k_sparse` | `duckdb_2_0` | `q1` | 1.960 | 1.919–2.019 | OK |
| `snappy_rg64k_unshredded` | `duckdb_2_0` | `q1` | 2.303 | 2.296–2.327 | OK |
| `uncompressed_rg256k_envelope` | `duckdb_2_0` | `q1` | 2.991 | 2.598–3.110 | OK |
| `uncompressed_rg256k_sparse` | `duckdb_2_0` | `q1` | 2.513 | 2.471–2.651 | OK |
| `uncompressed_rg256k_unshredded` | `duckdb_2_0` | `q1` | 3.155 | 3.000–3.181 | OK |
| `uncompressed_rg64k_envelope` | `duckdb_2_0` | `q1` | 1.727 | 1.678–1.797 | OK |
| `uncompressed_rg64k_sparse` | `duckdb_2_0` | `q1` | 1.979 | 1.911–2.033 | OK |
| `uncompressed_rg64k_unshredded` | `duckdb_2_0` | `q1` | 2.166 | 2.118–2.334 | OK |
| `zstd3_rg256k_envelope` | `duckdb_2_0` | `q1` | 2.741 | 2.596–3.256 | OK |
| `zstd3_rg256k_sparse` | `duckdb_2_0` | `q1` | 2.269 | 2.240–2.400 | OK |

*Showing 50 of 378 rows. See the complete dataset in [`014fb8f6.csv`](./014fb8f6.csv) or raw per-replication timings in [`fragments/`](./fragments/).*

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_014fb8f6.json`](./metadata_014fb8f6.json) | Run timestamp, software/hardware environment, and build SHA |
| [`014fb8f6.csv`](./014fb8f6.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`014fb8f6.html`](./014fb8f6.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Reproduce & Verify

Verify this capsule's byte-level integrity seal (and OpenTimestamps proof, if present) from **any directory** without a repository checkout or virtual environment:

```bash
# Standalone (zero install, any working directory):
uvx sqlbenchdag verify path/to/014fb8f6

# Or, if sqlbenchdag is already installed:
sqlbench verify 014fb8f6
```
