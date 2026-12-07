<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Parquet Variant Write Durability Spot-Check (fsync=true)

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `b833cf71` |
| **Tier** | `verified` |
| **Test Suite** | `variant_write` |
| **Engines** | `dfv` |
| **Replications** | `3` |
| **Partitions** | `3` |
| **Run (UTC)** | `2026-12-07 17:59:02 UTC` |
| **Build** | `sqlbenchdag@23d7ab0` |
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
| `zstd3_rg64k_envelope` | `dfv` | `variant_write` | 1.741 | 1.688–1.802 | 115.9 MiB | OK |
| `zstd3_rg64k_sparse` | `dfv` | `variant_write` | 1.698 | 1.661–1.856 | 108.8 MiB | OK |
| `zstd3_rg64k_unshredded` | `dfv` | `variant_write` | 1.173 | 1.155–1.260 | 121.9 MiB | OK |

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_b833cf71.json`](./metadata_b833cf71.json) | Run timestamp, software/hardware environment, and build SHA |
| [`b833cf71.csv`](./b833cf71.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`b833cf71.html`](./b833cf71.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Reproduce & Verify

Verify this capsule's byte-level integrity seal (and OpenTimestamps proof, if present) without trusting the author:

```bash
python scripts/dev/verify_capsule.py b833cf71
```
