<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Multi-Million Bluesky Parquet Variant Row-Group Scaling (NVMe Cold vs Same-Region S3, n=4 ABBA)

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `c928f745` |
| **Tier** | `verified` |
| **Test Suite** | `variant_read` |
| **Engines** | `dfv`, `duckdb_2_0` |
| **Replications** | `4` |
| **Partitions** | `24` |
| **Run (UTC)** | `2026-12-30T00:22:18.740587+00:00` |
| **Build** | `sqlbenchdag (ec2-c7gd.2xlarge)` |
| **DNF Runs** | `0` / `144` |

## Objective

Dedicated AWS c7gd.2xlarge (8 vCPU Graviton3 ARM64, 15.3 GiB RAM, 474 GB local NVMe, us-east-1) benchmark scaling real ClickHouse JSONBench Bluesky Parquet Variant files (zstd(3), 6-field sparse) from 1M to 16M rows across rg64k, rg256k, and rg1m (1, 4, 8, 16 row groups at rg1m) on both true-cold local NVMe (Linux drop_caches) and live same-region AWS S3 (8.42 ms warm HEAD RTT). 576 runs (144 cells x n=4 ABBA), 100% row-count parity, with verbatim dfv EXPLAIN ANALYZE plans.

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.passthrough_parquet_loader`
- **Parquet scan mode:** `external_parquet=true`
- **Matrix dimensions:**
  - `arm`: `nvme_cold`, `s3_same_region`
  - `row_group`: `rg64k`, `rg256k`, `rg1m`
  - `scale`: `1m`, `4m`, `8m`, `16m`
- **Environment:** Linux 7.0.0-1021-aws aarch64 · 8 logical CPUs · 15.3 GB RAM
- **Cloud Object Store:** `us-east-1` · warm HEAD RTT median `8.42 ms`
- **Host quietness:** before: quiet (CPU 0.0%, load 0.43 (0.05/core), 14.8 GB RAM free) · after: busy (CPU 0.0%, load 6.61 (0.83/core), 14.7 GB RAM free)

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Status |
| :--- | :--- | :--- | ---: | ---: | :---: |
| `nvme_cold_16m_rg1m` | `dfv` | `q1` | 2.244 | 1.696–2.279 | OK |
| `nvme_cold_16m_rg256k` | `dfv` | `q1` | 1.895 | 1.772–2.003 | OK |
| `nvme_cold_16m_rg64k` | `dfv` | `q1` | 1.938 | 1.658–2.695 | OK |
| `nvme_cold_1m_rg1m` | `dfv` | `q1` | 0.453 | 0.448–0.455 | OK |
| `nvme_cold_1m_rg256k` | `dfv` | `q1` | 0.177 | 0.177–0.180 | OK |
| `nvme_cold_1m_rg64k` | `dfv` | `q1` | 0.138 | 0.137–0.139 | OK |
| `nvme_cold_4m_rg1m` | `dfv` | `q1` | 0.556 | 0.552–0.557 | OK |
| `nvme_cold_4m_rg256k` | `dfv` | `q1` | 0.378 | 0.373–0.384 | OK |
| `nvme_cold_4m_rg64k` | `dfv` | `q1` | 0.369 | 0.362–0.373 | OK |
| `nvme_cold_8m_rg1m` | `dfv` | `q1` | 0.746 | 0.688–0.800 | OK |
| `nvme_cold_8m_rg256k` | `dfv` | `q1` | 0.688 | 0.683–0.694 | OK |
| `nvme_cold_8m_rg64k` | `dfv` | `q1` | 0.623 | 0.601–0.980 | OK |
| `s3_same_region_16m_rg1m` | `dfv` | `q1` | 3.908 | 3.142–4.745 | OK |
| `s3_same_region_16m_rg256k` | `dfv` | `q1` | 3.991 | 3.417–5.168 | OK |
| `s3_same_region_16m_rg64k` | `dfv` | `q1` | 3.757 | 3.421–5.679 | OK |
| `s3_same_region_1m_rg1m` | `dfv` | `q1` | 1.474 | 1.474–1.587 | OK |
| `s3_same_region_1m_rg256k` | `dfv` | `q1` | 0.408 | 0.407–0.559 | OK |
| `s3_same_region_1m_rg64k` | `dfv` | `q1` | 0.222 | 0.218–0.402 | OK |
| `s3_same_region_4m_rg1m` | `dfv` | `q1` | 1.575 | 1.566–2.463 | OK |
| `s3_same_region_4m_rg256k` | `dfv` | `q1` | 0.818 | 0.809–1.130 | OK |
| `s3_same_region_4m_rg64k` | `dfv` | `q1` | 0.851 | 0.840–1.362 | OK |
| `s3_same_region_8m_rg1m` | `dfv` | `q1` | 1.582 | 1.579–2.266 | OK |
| `s3_same_region_8m_rg256k` | `dfv` | `q1` | 1.605 | 1.600–2.247 | OK |
| `s3_same_region_8m_rg64k` | `dfv` | `q1` | 1.741 | 1.674–2.919 | OK |
| `nvme_cold_16m_rg1m` | `duckdb_2_0` | `q1` | 13.598 | 13.566–14.023 | OK |
| `nvme_cold_16m_rg256k` | `duckdb_2_0` | `q1` | 13.073 | 12.991–13.224 | OK |
| `nvme_cold_16m_rg64k` | `duckdb_2_0` | `q1` | 12.649 | 12.585–12.662 | OK |
| `nvme_cold_1m_rg1m` | `duckdb_2_0` | `q1` | 6.000 | 5.972–6.029 | OK |
| `nvme_cold_1m_rg256k` | `duckdb_2_0` | `q1` | 1.618 | 1.613–1.628 | OK |
| `nvme_cold_1m_rg64k` | `duckdb_2_0` | `q1` | 0.853 | 0.849–0.860 | OK |
| `nvme_cold_4m_rg1m` | `duckdb_2_0` | `q1` | 6.492 | 6.478–6.506 | OK |
| `nvme_cold_4m_rg256k` | `duckdb_2_0` | `q1` | 3.352 | 3.345–3.359 | OK |
| `nvme_cold_4m_rg64k` | `duckdb_2_0` | `q1` | 3.302 | 3.299–3.319 | OK |
| `nvme_cold_8m_rg1m` | `duckdb_2_0` | `q1` | 6.848 | 6.788–6.916 | OK |
| `nvme_cold_8m_rg256k` | `duckdb_2_0` | `q1` | 6.583 | 6.573–6.590 | OK |
| `nvme_cold_8m_rg64k` | `duckdb_2_0` | `q1` | 6.523 | 6.520–6.553 | OK |
| `s3_same_region_16m_rg1m` | `duckdb_2_0` | `q1` | 14.181 | 13.695–14.499 | OK |
| `s3_same_region_16m_rg256k` | `duckdb_2_0` | `q1` | 13.610 | 13.553–13.860 | OK |
| `s3_same_region_16m_rg64k` | `duckdb_2_0` | `q1` | 13.390 | 13.057–13.655 | OK |
| `s3_same_region_1m_rg1m` | `duckdb_2_0` | `q1` | 6.087 | 5.972–6.140 | OK |
| `s3_same_region_1m_rg256k` | `duckdb_2_0` | `q1` | 1.720 | 1.701–1.961 | OK |
| `s3_same_region_1m_rg64k` | `duckdb_2_0` | `q1` | 0.926 | 0.921–0.936 | OK |
| `s3_same_region_4m_rg1m` | `duckdb_2_0` | `q1` | 6.673 | 6.562–6.705 | OK |
| `s3_same_region_4m_rg256k` | `duckdb_2_0` | `q1` | 3.521 | 3.462–3.710 | OK |
| `s3_same_region_4m_rg64k` | `duckdb_2_0` | `q1` | 3.488 | 3.478–3.493 | OK |
| `s3_same_region_8m_rg1m` | `duckdb_2_0` | `q1` | 7.045 | 6.955–7.130 | OK |
| `s3_same_region_8m_rg256k` | `duckdb_2_0` | `q1` | 6.856 | 6.837–6.886 | OK |
| `s3_same_region_8m_rg64k` | `duckdb_2_0` | `q1` | 6.792 | 6.730–6.834 | OK |
| `nvme_cold_16m_rg1m` | `dfv` | `q3` | 2.311 | 1.635–2.347 | OK |
| `nvme_cold_16m_rg256k` | `dfv` | `q3` | 1.879 | 1.814–1.957 | OK |

*Showing 50 of 144 rows. See the complete dataset in [`c928f745.csv`](./c928f745.csv) or raw per-replication timings in [`fragments/`](./fragments/).*

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_c928f745.json`](./metadata_c928f745.json) | Run timestamp, software/hardware environment, and build SHA |
| [`c928f745.csv`](./c928f745.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`raw_runs.csv`](./raw_runs.csv) | Per-replication raw execution log across all runs |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`explain/`](./explain/) | Verbatim engine `EXPLAIN ANALYZE` execution plans and scan metrics |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Verify & Reproduce

### Verify integrity (zero install, zero clone)

Verify this capsule's byte-level SHA-256 integrity seal (and OpenTimestamps proof, if present) from **any directory** without cloning the repository or creating a virtual environment:

```bash
# Standalone (fetches published capsule directly from GitHub when not found locally):
uvx sqlbenchdag verify c928f745

# Or, inside a local checkout / installed environment:
sqlbench verify c928f745
```

### Reproduce (re-run this cloud EC2 + S3 experiment)

See the parameterized AWS EC2 runner kit in [`cloud/ec2/README.md`](../../../../cloud/ec2/README.md) for IAM setup, upfront wall-clock/cost budgets, Pilot Gate, and single-command full-matrix reproduction.
