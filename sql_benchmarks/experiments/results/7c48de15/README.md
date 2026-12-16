<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Parquet Variant Write Durability Spot-Check (6-Field Sparse, fsync=true)

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `7c48de15` |
| **Tier** | `verified` |
| **Test Suite** | `variant_write` |
| **Engines** | `dfv` |
| **Replications** | `3` |
| **Partitions** | `3` |
| **Run (UTC)** | `2026-12-16 00:09:11 UTC` |
| **Build** | `sqlbenchdag@076e18c` |
| **DNF Runs** | `0` / `3` |

## Objective

3-cell NVMe durability verification for dfv Parquet Variant writes with fsync_output=true across unshredded, 5-field envelope, and 6-field sparse shredding (adding commit.record.text ~9% non-null, matching datafusion-variant#226) on zstd(3) + rg64k (1M Bluesky rows, replication=3).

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
| `zstd3_rg64k_envelope` | `dfv` | `variant_write` | 1.695 | 1.660–1.709 | 116.0 MiB | OK |
| `zstd3_rg64k_sparse` | `dfv` | `variant_write` | 1.532 | 1.523–1.586 | 110.4 MiB | OK |
| `zstd3_rg64k_unshredded` | `dfv` | `variant_write` | 1.146 | 1.133–1.168 | 121.9 MiB | OK |

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_7c48de15.json`](./metadata_7c48de15.json) | Run timestamp, software/hardware environment, and build SHA |
| [`7c48de15.csv`](./7c48de15.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`7c48de15.html`](./7c48de15.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Verify & Reproduce

### Verify integrity (zero install, zero clone)

Verify this capsule's byte-level SHA-256 integrity seal (and OpenTimestamps proof, if present) from **any directory** without cloning the repository or creating a virtual environment:

```bash
# Standalone (fetches published capsule directly from GitHub when not found locally):
uvx sqlbenchdag verify 7c48de15

# Or, inside a local checkout / installed environment:
sqlbench verify 7c48de15
```

### Reproduce (re-run this experiment locally)

```bash
git clone https://github.com/rctruta/sql-benchmarks-dagster.git
cd sql-benchmarks-dagster
./setup.sh && source .venv/bin/activate
./run.sh sql_benchmarks/experiments/results/7c48de15/experiment_config.yaml --auto
```
