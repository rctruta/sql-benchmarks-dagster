<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# ClickBench hits (105 Real Columns): Parquet Row Groups vs Lance v2.2 (NVMe Cold vs Same-Region S3, n=4 ABBA)

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `47cc581c` |
| **Tier** | `verified` |
| **Test Suite** | `clickbench_hits` |
| **Engines** | `datafusion`, `duckdb_2_0`, `lance` |
| **Replications** | `4` |
| **Partitions** | `32` |
| **Run (UTC)** | `2026-12-30T00:50:12.870722+00:00` |
| **Build** | `sqlbenchdag (ec2-c7gd.2xlarge)` |
| **DNF Runs** | `0` / `280` |

## Objective

Dedicated AWS c7gd.2xlarge (8 vCPU Graviton3 ARM64, 15.3 GiB RAM, 474 GB local NVMe, us-east-1) controlled 2-axis study over real ClickBench hits (105 heterogeneous columns, hits_0..hits_15, 1M to 16M rows, UTF-8 normalized per apache/datafusion#16591). Compares DataFusion 56.0.0 (Parquet rg64k/rg256k/rg1m), DuckDB 2.0.0 (byte-identical external Parquet), and Lance 15.0.0 (Lance v2.2 native format) across 5 official ClickBench queries (q1, q9, q19, q20, q23 SELECT *) on true-cold local NVMe (drop_caches) and live same-region AWS S3 (9.51 ms warm HEAD RTT). 1,120 runs (280 cells x n=4 mirrored-cyclic ABBA), 100% row+value parity, exact child VmHWM RSS.

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.passthrough_parquet_loader`
- **Parquet scan mode:** `external_parquet=true`
- **Matrix dimensions:**
  - `arm`: `nvme_cold`, `s3_same_region`
  - `layout`: `rg64k`, `rg256k`, `rg1m`, `lance_v2`
  - `scale`: `1m`, `4m`, `8m`, `16m`
- **Environment:** Linux 7.0.0-1021-aws aarch64 · 8 logical CPUs · 15.3 GB RAM
- **Cloud Object Store:** `us-east-1` · warm HEAD RTT median `9.51 ms`
- **Host quietness:** before: quiet (CPU 0.0%, load 0.24 (0.03/core), 14.8 GB RAM free) · after: quiet (CPU 0.0%, load 2.52 (0.32/core), 14.6 GB RAM free)

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Status |
| :--- | :--- | :--- | ---: | ---: | :---: |
| `nvme_cold_16m_rg1m` | `datafusion` | `q1` | 0.082 | 0.081–0.088 | OK |
| `nvme_cold_16m_rg256k` | `datafusion` | `q1` | 0.083 | 0.082–0.083 | OK |
| `nvme_cold_16m_rg64k` | `datafusion` | `q1` | 0.089 | 0.088–0.090 | OK |
| `nvme_cold_1m_rg1m` | `datafusion` | `q1` | 0.078 | 0.078–0.081 | OK |
| `nvme_cold_1m_rg256k` | `datafusion` | `q1` | 0.078 | 0.077–0.080 | OK |
| `nvme_cold_1m_rg64k` | `datafusion` | `q1` | 0.080 | 0.079–0.081 | OK |
| `nvme_cold_4m_rg1m` | `datafusion` | `q1` | 0.080 | 0.079–0.082 | OK |
| `nvme_cold_4m_rg256k` | `datafusion` | `q1` | 0.081 | 0.081–0.086 | OK |
| `nvme_cold_4m_rg64k` | `datafusion` | `q1` | 0.082 | 0.081–0.083 | OK |
| `nvme_cold_8m_rg1m` | `datafusion` | `q1` | 0.082 | 0.081–0.086 | OK |
| `nvme_cold_8m_rg256k` | `datafusion` | `q1` | 0.082 | 0.080–0.083 | OK |
| `nvme_cold_8m_rg64k` | `datafusion` | `q1` | 0.083 | 0.083–0.084 | OK |
| `s3_same_region_16m_rg1m` | `datafusion` | `q1` | 0.128 | 0.109–0.303 | OK |
| `s3_same_region_16m_rg256k` | `datafusion` | `q1` | 0.318 | 0.237–0.849 | OK |
| `s3_same_region_16m_rg64k` | `datafusion` | `q1` | 0.832 | 0.826–2.385 | OK |
| `s3_same_region_1m_rg1m` | `datafusion` | `q1` | 0.046 | 0.044–0.114 | OK |
| `s3_same_region_1m_rg256k` | `datafusion` | `q1` | 0.055 | 0.047–0.123 | OK |
| `s3_same_region_1m_rg64k` | `datafusion` | `q1` | 0.103 | 0.091–0.240 | OK |
| `s3_same_region_4m_rg1m` | `datafusion` | `q1` | 0.058 | 0.050–0.177 | OK |
| `s3_same_region_4m_rg256k` | `datafusion` | `q1` | 0.104 | 0.095–0.291 | OK |
| `s3_same_region_4m_rg64k` | `datafusion` | `q1` | 0.339 | 0.305–0.910 | OK |
| `s3_same_region_8m_rg1m` | `datafusion` | `q1` | 0.125 | 0.065–0.221 | OK |
| `s3_same_region_8m_rg256k` | `datafusion` | `q1` | 0.169 | 0.144–0.412 | OK |
| `s3_same_region_8m_rg64k` | `datafusion` | `q1` | 0.490 | 0.469–1.425 | OK |
| `nvme_cold_16m_rg1m` | `duckdb_2_0` | `q1` | 0.019 | 0.019–0.019 | OK |
| `nvme_cold_16m_rg256k` | `duckdb_2_0` | `q1` | 0.033 | 0.032–0.034 | OK |
| `nvme_cold_16m_rg64k` | `duckdb_2_0` | `q1` | 0.089 | 0.088–0.089 | OK |
| `nvme_cold_1m_rg1m` | `duckdb_2_0` | `q1` | 0.011 | 0.011–0.011 | OK |
| `nvme_cold_1m_rg256k` | `duckdb_2_0` | `q1` | 0.010 | 0.010–0.013 | OK |
| `nvme_cold_1m_rg64k` | `duckdb_2_0` | `q1` | 0.014 | 0.013–0.015 | OK |
| `nvme_cold_4m_rg1m` | `duckdb_2_0` | `q1` | 0.012 | 0.012–0.013 | OK |
| `nvme_cold_4m_rg256k` | `duckdb_2_0` | `q1` | 0.015 | 0.015–0.015 | OK |
| `nvme_cold_4m_rg64k` | `duckdb_2_0` | `q1` | 0.029 | 0.029–0.030 | OK |
| `nvme_cold_8m_rg1m` | `duckdb_2_0` | `q1` | 0.014 | 0.014–0.014 | OK |
| `nvme_cold_8m_rg256k` | `duckdb_2_0` | `q1` | 0.021 | 0.020–0.022 | OK |
| `nvme_cold_8m_rg64k` | `duckdb_2_0` | `q1` | 0.049 | 0.048–0.050 | OK |
| `s3_same_region_16m_rg1m` | `duckdb_2_0` | `q1` | 0.080 | 0.069–0.111 | OK |
| `s3_same_region_16m_rg256k` | `duckdb_2_0` | `q1` | 0.148 | 0.123–0.222 | OK |
| `s3_same_region_16m_rg64k` | `duckdb_2_0` | `q1` | 0.349 | 0.314–0.472 | OK |
| `s3_same_region_1m_rg1m` | `duckdb_2_0` | `q1` | 0.042 | 0.036–0.051 | OK |
| `s3_same_region_1m_rg256k` | `duckdb_2_0` | `q1` | 0.061 | 0.059–0.102 | OK |
| `s3_same_region_1m_rg64k` | `duckdb_2_0` | `q1` | 0.073 | 0.072–0.093 | OK |
| `s3_same_region_4m_rg1m` | `duckdb_2_0` | `q1` | 0.066 | 0.058–0.071 | OK |
| `s3_same_region_4m_rg256k` | `duckdb_2_0` | `q1` | 0.076 | 0.069–0.099 | OK |
| `s3_same_region_4m_rg64k` | `duckdb_2_0` | `q1` | 0.134 | 0.113–0.352 | OK |
| `s3_same_region_8m_rg1m` | `duckdb_2_0` | `q1` | 0.065 | 0.061–0.087 | OK |
| `s3_same_region_8m_rg256k` | `duckdb_2_0` | `q1` | 0.107 | 0.101–0.115 | OK |
| `s3_same_region_8m_rg64k` | `duckdb_2_0` | `q1` | 0.204 | 0.191–0.227 | OK |
| `nvme_cold_16m_lance_v2` | `lance` | `q1` | 0.196 | 0.191–0.197 | OK |
| `nvme_cold_1m_lance_v2` | `lance` | `q1` | 0.138 | 0.136–0.141 | OK |

*Showing 50 of 280 rows. See the complete dataset in [`47cc581c.csv`](./47cc581c.csv) or raw per-replication timings in [`fragments/`](./fragments/).*

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_47cc581c.json`](./metadata_47cc581c.json) | Run timestamp, software/hardware environment, and build SHA |
| [`47cc581c.csv`](./47cc581c.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`raw_runs.csv`](./raw_runs.csv) | Per-replication raw execution log across all runs |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Verify & Reproduce

### Verify integrity (zero install, zero clone)

Verify this capsule's byte-level SHA-256 integrity seal (and OpenTimestamps proof, if present) from **any directory** without cloning the repository or creating a virtual environment:

```bash
# Standalone (fetches published capsule directly from GitHub when not found locally):
uvx sqlbenchdag verify 47cc581c

# Or, inside a local checkout / installed environment:
sqlbench verify 47cc581c
```

### Reproduce (re-run this cloud EC2 + S3 experiment)

See the parameterized AWS EC2 runner kit in [`cloud/ec2/README.md`](../../../../cloud/ec2/README.md) for IAM setup, upfront wall-clock/cost budgets, Pilot Gate, and single-command full-matrix reproduction.
