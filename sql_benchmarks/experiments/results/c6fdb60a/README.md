<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Parquet Variant Write Matrix

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `c6fdb60a` |
| **Tier** | `verified` |
| **Test Suite** | `variant_write` |
| **Engines** | `dfv` |
| **Replications** | `3` |
| **Partitions** | `18` |
| **Run (UTC)** | `2026-12-07 18:47:58 UTC` |
| **Build** | `sqlbenchdag@63978a6` |
| **DNF Runs** | `0` / `18` |

## Objective

3x3x2 matrix measuring Parquet Variant batch write latency and output file size across shredding depth (unshredded, 5-field envelope, 7-field sparse with camelCase createdAt + text), compression codec (uncompressed, snappy, zstd(3)), and Parquet max_row_group_size (65536, 262144) on real Bluesky Parquet Variant input via dfv. Process-cold per run; OS page cache warm on macOS (see README cache note).

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.passthrough_parquet_loader`
- **Dataset seed:** `42`
- **Matrix dimensions:**
  - `dfv.compression`: `uncompressed`, `snappy`, `zstd3`
  - `dfv.max_row_group_size`: `rg64k`, `rg256k`
  - `shredding`: `unshredded`, `envelope`, `sparse`
- **Static engine parameters:**
  - `dfv`: `{"fsync_output": false}`
- **Environment:** Darwin 24.4.0 arm64 · 8 cores · 16.0 GB RAM · Python 3.11.14 · DuckDB 1.5.3 · Dagster 1.13.31

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Output Size | Status |
| :--- | :--- | :--- | ---: | ---: | ---: | :---: |
| `snappy_rg256k_envelope` | `dfv` | `variant_write` | 1.292 | 1.287–1.965 | 185.7 MiB | OK |
| `snappy_rg256k_sparse` | `dfv` | `variant_write` | 1.444 | 1.354–1.638 | 179.0 MiB | OK |
| `snappy_rg256k_unshredded` | `dfv` | `variant_write` | 0.702 | 0.679–0.728 | 192.0 MiB | OK |
| `snappy_rg64k_envelope` | `dfv` | `variant_write` | 1.112 | 1.069–1.210 | 183.8 MiB | OK |
| `snappy_rg64k_sparse` | `dfv` | `variant_write` | 1.544 | 1.540–1.694 | 177.6 MiB | OK |
| `snappy_rg64k_unshredded` | `dfv` | `variant_write` | 0.691 | 0.593–0.819 | 192.0 MiB | OK |
| `uncompressed_rg256k_envelope` | `dfv` | `variant_write` | 1.131 | 1.046–1.357 | 305.9 MiB | OK |
| `uncompressed_rg256k_sparse` | `dfv` | `variant_write` | 1.347 | 1.230–1.398 | 305.8 MiB | OK |
| `uncompressed_rg256k_unshredded` | `dfv` | `variant_write` | 0.289 | 0.255–0.366 | 357.2 MiB | OK |
| `uncompressed_rg64k_envelope` | `dfv` | `variant_write` | 1.245 | 1.018–1.676 | 300.6 MiB | OK |
| `uncompressed_rg64k_sparse` | `dfv` | `variant_write` | 1.372 | 1.372–1.377 | 298.5 MiB | OK |
| `uncompressed_rg64k_unshredded` | `dfv` | `variant_write` | 0.257 | 0.227–0.289 | 357.4 MiB | OK |
| `zstd3_rg256k_envelope` | `dfv` | `variant_write` | 1.932 | 1.842–2.069 | 115.0 MiB | OK |
| `zstd3_rg256k_sparse` | `dfv` | `variant_write` | 1.639 | 1.615–1.780 | 107.0 MiB | OK |
| `zstd3_rg256k_unshredded` | `dfv` | `variant_write` | 1.466 | 1.432–1.475 | 121.8 MiB | OK |
| `zstd3_rg64k_envelope` | `dfv` | `variant_write` | 1.707 | 1.680–1.729 | 116.0 MiB | OK |
| `zstd3_rg64k_sparse` | `dfv` | `variant_write` | 1.609 | 1.577–1.781 | 108.9 MiB | OK |
| `zstd3_rg64k_unshredded` | `dfv` | `variant_write` | 1.182 | 1.167–1.195 | 121.9 MiB | OK |

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_c6fdb60a.json`](./metadata_c6fdb60a.json) | Run timestamp, software/hardware environment, and build SHA |
| [`c6fdb60a.csv`](./c6fdb60a.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`c6fdb60a.html`](./c6fdb60a.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Reproduce & Verify

Verify this capsule's byte-level integrity seal (and OpenTimestamps proof, if present) from **any directory** without a repository checkout or virtual environment:

```bash
# Standalone (zero install, any working directory):
uvx sqlbenchdag verify path/to/c6fdb60a

# Or, if sqlbenchdag is already installed:
sqlbench verify c6fdb60a
```
