<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Parquet Variant Write Durability Spot-Check (fsync=true)

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `1776d796` |
| **Tier** | `verified` |
| **Test Suite** | `variant_write` |
| **Engines** | `dfv` |
| **Replications** | `3` |
| **Partitions** | `3` |
| **Run (UTC)** | `2026-12-07 18:48:46 UTC` |
| **Build** | `sqlbenchdag@63978a6` |
| **DNF Runs** | `0` / `3` |

## Objective

3-cell NVMe durability verification for dfv Parquet Variant writes with fsync_output=true across unshredded, 5-field envelope, and 7-field sparse shredding on zstd(3) + rg64k (1M Bluesky rows, replication=3). Pairs with variant_write_matrix.yaml to quantify OS page-cache vs. flushed-to-disk write latency (~15 seconds total).

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.passthrough_parquet_loader`
- **Dataset seed:** `42`
- **Matrix dimensions:**
  - `dfv.compression`: `zstd3`
  - `dfv.max_row_group_size`: `rg64k`
  - `shredding`: `unshredded`, `envelope`, `sparse`
- **Static engine parameters:**
  - `dfv`: `{"fsync_output": true}`
- **Environment:** Darwin 24.4.0 arm64 · 8 cores · 16.0 GB RAM · Python 3.11.14 · DuckDB 1.5.3 · Dagster 1.13.31

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Output Size | Status |
| :--- | :--- | :--- | ---: | ---: | ---: | :---: |
| `zstd3_rg64k_envelope` | `dfv` | `variant_write` | 1.694 | 1.597–1.753 | 115.9 MiB | OK |
| `zstd3_rg64k_sparse` | `dfv` | `variant_write` | 1.642 | 1.541–1.710 | 108.9 MiB | OK |
| `zstd3_rg64k_unshredded` | `dfv` | `variant_write` | 1.186 | 1.121–1.431 | 121.9 MiB | OK |

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_1776d796.json`](./metadata_1776d796.json) | Run timestamp, software/hardware environment, and build SHA |
| [`1776d796.csv`](./1776d796.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`1776d796.html`](./1776d796.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Reproduce & Verify

Verify this capsule's byte-level integrity seal (and OpenTimestamps proof, if present) from **any directory** without a repository checkout or virtual environment:

```bash
# Standalone (zero install, any working directory):
uvx sqlbenchdag verify path/to/1776d796

# Or, if sqlbenchdag is already installed:
sqlbench verify 1776d796
```
