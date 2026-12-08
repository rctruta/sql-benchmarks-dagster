<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Parquet Variant Row-Group U-Curve Write Sweep

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `02c9a581` |
| **Tier** | `verified` |
| **Test Suite** | `variant_write` |
| **Engines** | `dfv` |
| **Replications** | `3` |
| **Partitions** | `5` |
| **Run (UTC)** | `2026-12-07 22:41:09 UTC` |
| **Build** | `sqlbenchdag@5bafa9e` |
| **DNF Runs** | `0` / `5` |

## Objective

5-point max_row_group_size sweep (16k, 64k, 128k, 256k, 1M -> 64, 16, 8, 4, 1 row groups on 1M Bluesky rows) on zstd(3) + sparse shredding via dfv (replication=3). Generates the 5 Parquet files used by variant_rg_sweep_read.yaml (~30 seconds total).

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.passthrough_parquet_loader`
- **Dataset seed:** `42`
- **Matrix dimensions:**
  - `dfv.compression`: `zstd3`
  - `dfv.max_row_group_size`: `rg16k`, `rg64k`, `rg128k`, `rg256k`, `rg1m`
  - `shredding`: `sparse`
- **Static engine parameters:**
  - `dfv`: `{"fsync_output": false}`
- **Environment:** Darwin 24.4.0 arm64 · 8 cores · 16.0 GB RAM · Python 3.11.14 · DuckDB 1.5.3 · Dagster 1.13.31

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Output Size | Status |
| :--- | :--- | :--- | ---: | ---: | ---: | :---: |
| `zstd3_rg128k_sparse` | `dfv` | `variant_write` | 1.681 | 1.591–1.933 | 108.2 MiB | OK |
| `zstd3_rg16k_sparse` | `dfv` | `variant_write` | 1.801 | 1.596–1.883 | 111.8 MiB | OK |
| `zstd3_rg1m_sparse` | `dfv` | `variant_write` | 1.630 | 1.624–1.922 | 106.3 MiB | OK |
| `zstd3_rg256k_sparse` | `dfv` | `variant_write` | 1.747 | 1.639–1.769 | 107.0 MiB | OK |
| `zstd3_rg64k_sparse` | `dfv` | `variant_write` | 1.521 | 1.452–1.577 | 108.8 MiB | OK |

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_02c9a581.json`](./metadata_02c9a581.json) | Run timestamp, software/hardware environment, and build SHA |
| [`02c9a581.csv`](./02c9a581.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`02c9a581.html`](./02c9a581.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Reproduce & Verify

Verify this capsule's byte-level integrity seal (and OpenTimestamps proof, if present) from **any directory** without a repository checkout or virtual environment:

```bash
# Standalone (zero install, any working directory):
uvx sqlbenchdag verify path/to/02c9a581

# Or, if sqlbenchdag is already installed:
sqlbench verify 02c9a581
```
