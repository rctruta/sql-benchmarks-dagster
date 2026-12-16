<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Parquet Variant Write Matrix (6-Field Sparse)

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `5dd448c0` |
| **Tier** | `verified` |
| **Test Suite** | `variant_write` |
| **Engines** | `dfv` |
| **Replications** | `3` |
| **Partitions** | `18` |
| **Run (UTC)** | `2026-12-16 00:08:44 UTC` |
| **Build** | `sqlbenchdag@076e18c` |
| **DNF Runs** | `0` / `18` |

## Objective

3x3x2 matrix measuring Parquet Variant batch write latency and output file size across shredding depth (unshredded, 5-field envelope, 6-field sparse adding commit.record.text ~9% non-null, matching datafusion-variant#226), compression codec (uncompressed, snappy, zstd(3)), and Parquet max_row_group_size (65536, 262144) on real Bluesky Parquet Variant input via dfv. Process-cold per run; OS page cache warm on macOS.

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
| `snappy_rg256k_envelope` | `dfv` | `variant_write` | 1.338 | 1.269–1.643 | 185.7 MiB | OK |
| `snappy_rg256k_sparse` | `dfv` | `variant_write` | 1.665 | 1.608–1.822 | 181.0 MiB | OK |
| `snappy_rg256k_unshredded` | `dfv` | `variant_write` | 0.709 | 0.674–0.717 | 192.0 MiB | OK |
| `snappy_rg64k_envelope` | `dfv` | `variant_write` | 1.135 | 1.092–1.505 | 183.8 MiB | OK |
| `snappy_rg64k_sparse` | `dfv` | `variant_write` | 1.377 | 1.298–1.426 | 179.5 MiB | OK |
| `snappy_rg64k_unshredded` | `dfv` | `variant_write` | 0.563 | 0.538–0.614 | 192.0 MiB | OK |
| `uncompressed_rg256k_envelope` | `dfv` | `variant_write` | 1.017 | 1.015–1.152 | 306.0 MiB | OK |
| `uncompressed_rg256k_sparse` | `dfv` | `variant_write` | 1.267 | 1.248–1.393 | 305.4 MiB | OK |
| `uncompressed_rg256k_unshredded` | `dfv` | `variant_write` | 0.254 | 0.240–0.316 | 357.2 MiB | OK |
| `uncompressed_rg64k_envelope` | `dfv` | `variant_write` | 1.054 | 1.038–1.200 | 300.6 MiB | OK |
| `uncompressed_rg64k_sparse` | `dfv` | `variant_write` | 1.331 | 1.238–1.342 | 300.3 MiB | OK |
| `uncompressed_rg64k_unshredded` | `dfv` | `variant_write` | 0.398 | 0.355–0.492 | 357.4 MiB | OK |
| `zstd3_rg256k_envelope` | `dfv` | `variant_write` | 2.159 | 2.113–2.220 | 114.9 MiB | OK |
| `zstd3_rg256k_sparse` | `dfv` | `variant_write` | 1.634 | 1.603–1.782 | 109.1 MiB | OK |
| `zstd3_rg256k_unshredded` | `dfv` | `variant_write` | 1.443 | 1.439–1.449 | 121.8 MiB | OK |
| `zstd3_rg64k_envelope` | `dfv` | `variant_write` | 1.648 | 1.626–1.728 | 116.0 MiB | OK |
| `zstd3_rg64k_sparse` | `dfv` | `variant_write` | 1.631 | 1.628–1.637 | 110.5 MiB | OK |
| `zstd3_rg64k_unshredded` | `dfv` | `variant_write` | 1.139 | 1.114–1.172 | 121.9 MiB | OK |

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_5dd448c0.json`](./metadata_5dd448c0.json) | Run timestamp, software/hardware environment, and build SHA |
| [`5dd448c0.csv`](./5dd448c0.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`5dd448c0.html`](./5dd448c0.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Verify & Reproduce

### Verify integrity (zero install, zero clone)

Verify this capsule's byte-level SHA-256 integrity seal (and OpenTimestamps proof, if present) from **any directory** without cloning the repository or creating a virtual environment:

```bash
# Standalone (fetches published capsule directly from GitHub when not found locally):
uvx sqlbenchdag verify 5dd448c0

# Or, inside a local checkout / installed environment:
sqlbench verify 5dd448c0
```

### Reproduce (re-run this experiment locally)

```bash
git clone https://github.com/rctruta/sql-benchmarks-dagster.git
cd sql-benchmarks-dagster
./setup.sh && source .venv/bin/activate
./run.sh sql_benchmarks/experiments/results/5dd448c0/experiment_config.yaml --auto
```
