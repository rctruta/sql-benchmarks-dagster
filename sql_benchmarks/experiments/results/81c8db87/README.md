<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# ClickBench hits (105 Real Columns): Parquet Row Groups vs Lance v2.2 (8 Regimes, NVMe cold_os vs S3, n=3 ABBA)

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `81c8db87` |
| **Tier** | `verified` |
| **Test Suite** | `clickbench_hits` |
| **Engines** | `datafusion`, `duckdb_2_0`, `lance` |
| **Replications** | `3` |
| **Partitions** | `24` |
| **Run (UTC)** | `2026-12-31 03:35:37 UTC` |
| **Build** | `sqlbenchdag@2764a5b` |
| **DNF Runs** | `0` / `576` |

## Objective

Native sqlbenchdag contract for Study B: controlled 2x2 Format-vs-Engine study over real ClickBench hits (105 heterogeneous columns, UTF-8 normalized per apache/datafusion#16591) from 1M to 16M rows comparing DataFusion 56 (Parquet rg64k/rg256k/rg1m), DuckDB 2.0 (byte-identical external Parquet), and Lance 15 (Lance v2.2 native format, shared per scale) across 8 official ClickBench query regimes (q0, q1, q2, q6, q9, q19, q20, q23) on true-cold local NVMe (cold_os) and live same-region AWS S3 with ABBA interleaving, SHA-256 cross-engine parity, verbatim EXPLAIN ANALYZE capture, physical Parquet layout audit, raw_runs.csv, and sealed cube.json.

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.passthrough_parquet_loader`
- **Parquet scan mode:** `external_parquet=true`
- **Dataset seed:** `42`
- **Matrix dimensions:**
  - `object_store.mode`: `nvme_cold`, `s3_same_region`
  - `row_group`: `rg64k`, `rg256k`, `rg1m`
  - `scale`: `1m`, `4m`, `8m`, `16m`
- **Static engine parameters:**
  - `object_store`: `{"auto_upload": true, "bucket": "${SBD_S3_BUCKET}", "prefix": "study_b_native", "region": "us-east-1"}`
- **Engine workers:** `datafusion 56.0.0` · `duckdb_2_0 2.0.0` · `lance 15.0.0`
- **Environment:** Linux 7.0.0-1021-aws aarch64 · 8 cores · 15.3 GB RAM · Python 3.12.3 · DuckDB 1.5.3 · Dagster 1.13.31
- **Cloud Object Store:** `us-east-1` · warm HEAD RTT median `8.68 ms`
- **Host quietness:** quiet (CPU 0.0%, load 0.14 (0.02/core), 14.6 GB RAM free)

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Output Size | Status |
| :--- | :--- | :--- | ---: | ---: | ---: | :---: |
| `nvme_cold_rg1m_16m` | `datafusion` | `q0` | 0.019 | 0.019–0.021 | — | OK |
| `nvme_cold_rg1m_1m` | `datafusion` | `q0` | 0.019 | 0.019–0.019 | — | OK |
| `nvme_cold_rg1m_4m` | `datafusion` | `q0` | 0.019 | 0.019–0.020 | — | OK |
| `nvme_cold_rg1m_8m` | `datafusion` | `q0` | 0.019 | 0.019–0.021 | — | OK |
| `nvme_cold_rg256k_16m` | `datafusion` | `q0` | 0.020 | 0.020–0.020 | — | OK |
| `nvme_cold_rg256k_1m` | `datafusion` | `q0` | 0.019 | 0.019–0.019 | — | OK |
| `nvme_cold_rg256k_4m` | `datafusion` | `q0` | 0.019 | 0.019–0.020 | — | OK |
| `nvme_cold_rg256k_8m` | `datafusion` | `q0` | 0.020 | 0.020–0.020 | — | OK |
| `nvme_cold_rg64k_16m` | `datafusion` | `q0` | 0.021 | 0.021–0.021 | — | OK |
| `nvme_cold_rg64k_1m` | `datafusion` | `q0` | 0.019 | 0.019–0.019 | — | OK |
| `nvme_cold_rg64k_4m` | `datafusion` | `q0` | 0.019 | 0.019–0.019 | — | OK |
| `nvme_cold_rg64k_8m` | `datafusion` | `q0` | 0.020 | 0.020–0.020 | — | OK |
| `s3_same_region_rg1m_16m` | `datafusion` | `q0` | 0.030 | 0.030–0.031 | — | OK |
| `s3_same_region_rg1m_1m` | `datafusion` | `q0` | 0.028 | 0.026–0.029 | — | OK |
| `s3_same_region_rg1m_4m` | `datafusion` | `q0` | 0.030 | 0.028–0.034 | — | OK |
| `s3_same_region_rg1m_8m` | `datafusion` | `q0` | 0.032 | 0.030–0.038 | — | OK |
| `s3_same_region_rg256k_16m` | `datafusion` | `q0` | 0.031 | 0.029–0.034 | — | OK |
| `s3_same_region_rg256k_1m` | `datafusion` | `q0` | 0.030 | 0.029–0.034 | — | OK |
| `s3_same_region_rg256k_4m` | `datafusion` | `q0` | 0.031 | 0.030–0.031 | — | OK |
| `s3_same_region_rg256k_8m` | `datafusion` | `q0` | 0.031 | 0.028–0.031 | — | OK |
| `s3_same_region_rg64k_16m` | `datafusion` | `q0` | 0.030 | 0.029–0.032 | — | OK |
| `s3_same_region_rg64k_1m` | `datafusion` | `q0` | 0.030 | 0.029–0.030 | — | OK |
| `s3_same_region_rg64k_4m` | `datafusion` | `q0` | 0.029 | 0.028–0.029 | — | OK |
| `s3_same_region_rg64k_8m` | `datafusion` | `q0` | 0.029 | 0.028–0.031 | — | OK |
| `nvme_cold_rg1m_16m` | `duckdb_2_0` | `q0` | 0.013 | 0.013–0.014 | — | OK |
| `nvme_cold_rg1m_1m` | `duckdb_2_0` | `q0` | 0.005 | 0.005–0.005 | — | OK |
| `nvme_cold_rg1m_4m` | `duckdb_2_0` | `q0` | 0.007 | 0.007–0.007 | — | OK |
| `nvme_cold_rg1m_8m` | `duckdb_2_0` | `q0` | 0.009 | 0.009–0.009 | — | OK |
| `nvme_cold_rg256k_16m` | `duckdb_2_0` | `q0` | 0.037 | 0.037–0.037 | — | OK |
| `nvme_cold_rg256k_1m` | `duckdb_2_0` | `q0` | 0.007 | 0.007–0.007 | — | OK |
| `nvme_cold_rg256k_4m` | `duckdb_2_0` | `q0` | 0.013 | 0.013–0.013 | — | OK |
| `nvme_cold_rg256k_8m` | `duckdb_2_0` | `q0` | 0.021 | 0.021–0.021 | — | OK |
| `nvme_cold_rg64k_16m` | `duckdb_2_0` | `q0` | 0.126 | 0.126–0.127 | — | OK |
| `nvme_cold_rg64k_1m` | `duckdb_2_0` | `q0` | 0.013 | 0.013–0.013 | — | OK |
| `nvme_cold_rg64k_4m` | `duckdb_2_0` | `q0` | 0.037 | 0.037–0.037 | — | OK |
| `nvme_cold_rg64k_8m` | `duckdb_2_0` | `q0` | 0.066 | 0.066–0.066 | — | OK |
| `s3_same_region_rg1m_16m` | `duckdb_2_0` | `q0` | 0.025 | 0.024–0.039 | — | OK |
| `s3_same_region_rg1m_1m` | `duckdb_2_0` | `q0` | 0.016 | 0.016–0.016 | — | OK |
| `s3_same_region_rg1m_4m` | `duckdb_2_0` | `q0` | 0.018 | 0.017–0.022 | — | OK |
| `s3_same_region_rg1m_8m` | `duckdb_2_0` | `q0` | 0.020 | 0.019–0.022 | — | OK |
| `s3_same_region_rg256k_16m` | `duckdb_2_0` | `q0` | 0.046 | 0.045–0.047 | — | OK |
| `s3_same_region_rg256k_1m` | `duckdb_2_0` | `q0` | 0.017 | 0.017–0.020 | — | OK |
| `s3_same_region_rg256k_4m` | `duckdb_2_0` | `q0` | 0.025 | 0.023–0.027 | — | OK |
| `s3_same_region_rg256k_8m` | `duckdb_2_0` | `q0` | 0.030 | 0.028–0.067 | — | OK |
| `s3_same_region_rg64k_16m` | `duckdb_2_0` | `q0` | 0.135 | 0.134–0.137 | — | OK |
| `s3_same_region_rg64k_1m` | `duckdb_2_0` | `q0` | 0.023 | 0.022–0.023 | — | OK |
| `s3_same_region_rg64k_4m` | `duckdb_2_0` | `q0` | 0.046 | 0.046–0.047 | — | OK |
| `s3_same_region_rg64k_8m` | `duckdb_2_0` | `q0` | 0.076 | 0.075–0.077 | — | OK |
| `nvme_cold_rg1m_16m` | `lance` | `q0` | 0.029 | 0.028–0.029 | 2837.4 MiB | OK |
| `nvme_cold_rg1m_1m` | `lance` | `q0` | 0.029 | 0.029–0.029 | 129.9 MiB | OK |

*Showing 50 of 576 rows. See the complete dataset in [`81c8db87.csv`](./81c8db87.csv) or raw per-replication timings in [`fragments/`](./fragments/).*

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_81c8db87.json`](./metadata_81c8db87.json) | Run timestamp, software/hardware environment, and build SHA |
| [`81c8db87.csv`](./81c8db87.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`raw_runs.csv`](./raw_runs.csv) | Per-replication raw execution log across all runs |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`cube.json`](./cube.json) | Pydantic-validated BenchPlot interactive cube (`benchplot` schema v1.0) |
| [`explain/`](./explain/) | Verbatim engine `EXPLAIN ANALYZE` execution plans and scan metrics |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`81c8db87.html`](./81c8db87.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Verify & Reproduce

### Verify integrity (zero install, zero clone)

Verify this capsule's byte-level SHA-256 integrity seal (and OpenTimestamps proof, if present) from **any directory** without cloning the repository or creating a virtual environment:

```bash
# Standalone (fetches published capsule directly from GitHub when not found locally):
uvx sqlbenchdag verify 81c8db87

# Or, inside a local checkout / installed environment:
sqlbench verify 81c8db87
```

### Reproduce (re-run this cloud EC2 + S3 experiment)

See the parameterized AWS EC2 runner kit in [`cloud/ec2/README.md`](../../../../cloud/ec2/README.md) for IAM setup, upfront wall-clock/cost budgets, Pilot Gate, and single-command full-matrix reproduction.
