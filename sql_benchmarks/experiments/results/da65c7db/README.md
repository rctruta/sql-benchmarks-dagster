<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Parquet Variant Write Matrix

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `da65c7db` |
| **Tier** | `verified` |
| **Test Suite** | `variant_write` |
| **Engines** | `dfv` |
| **Replications** | `3` |
| **Partitions** | `18` |
| **Run (UTC)** | `2026-12-07 17:57:56 UTC` |
| **Build** | `sqlbenchdag@23d7ab0` |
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
| `snappy_rg256k_envelope` | `dfv` | `variant_write` | 1.309 | 1.206–1.597 | 185.7 MiB | OK |
| `snappy_rg256k_sparse` | `dfv` | `variant_write` | 1.435 | 1.313–1.438 | 179.1 MiB | OK |
| `snappy_rg256k_unshredded` | `dfv` | `variant_write` | 0.708 | 0.682–0.713 | 192.0 MiB | OK |
| `snappy_rg64k_envelope` | `dfv` | `variant_write` | 1.217 | 1.153–1.227 | 183.9 MiB | OK |
| `snappy_rg64k_sparse` | `dfv` | `variant_write` | 1.457 | 1.375–3.254 | 177.8 MiB | OK |
| `snappy_rg64k_unshredded` | `dfv` | `variant_write` | 0.555 | 0.548–0.614 | 192.0 MiB | OK |
| `uncompressed_rg256k_envelope` | `dfv` | `variant_write` | 1.094 | 1.069–1.547 | 305.9 MiB | OK |
| `uncompressed_rg256k_sparse` | `dfv` | `variant_write` | 1.316 | 1.267–1.572 | 305.7 MiB | OK |
| `uncompressed_rg256k_unshredded` | `dfv` | `variant_write` | 0.304 | 0.261–0.397 | 357.2 MiB | OK |
| `uncompressed_rg64k_envelope` | `dfv` | `variant_write` | 1.113 | 1.097–1.232 | 300.7 MiB | OK |
| `uncompressed_rg64k_sparse` | `dfv` | `variant_write` | 1.473 | 1.468–1.491 | 298.5 MiB | OK |
| `uncompressed_rg64k_unshredded` | `dfv` | `variant_write` | 0.296 | 0.261–0.314 | 357.4 MiB | OK |
| `zstd3_rg256k_envelope` | `dfv` | `variant_write` | 2.515 | 2.401–2.748 | 114.9 MiB | OK |
| `zstd3_rg256k_sparse` | `dfv` | `variant_write` | 1.896 | 1.858–2.005 | 107.0 MiB | OK |
| `zstd3_rg256k_unshredded` | `dfv` | `variant_write` | 1.555 | 1.482–1.563 | 121.8 MiB | OK |
| `zstd3_rg64k_envelope` | `dfv` | `variant_write` | 1.936 | 1.856–1.957 | 116.0 MiB | OK |
| `zstd3_rg64k_sparse` | `dfv` | `variant_write` | 1.962 | 1.909–1.968 | 108.7 MiB | OK |
| `zstd3_rg64k_unshredded` | `dfv` | `variant_write` | 1.186 | 1.145–1.257 | 121.9 MiB | OK |

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_da65c7db.json`](./metadata_da65c7db.json) | Run timestamp, software/hardware environment, and build SHA |
| [`da65c7db.csv`](./da65c7db.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`da65c7db.html`](./da65c7db.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Reproduce & Verify

Verify this capsule's byte-level integrity seal (and OpenTimestamps proof, if present) without trusting the author:

```bash
python scripts/dev/verify_capsule.py da65c7db
```
