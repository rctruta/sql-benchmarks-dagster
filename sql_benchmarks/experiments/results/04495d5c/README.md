<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Bluesky Parquet Variant Row-Group Scaling (NVMe cold_os vs Same-Region S3, All 7 Queries, n=3 ABBA)

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `04495d5c` |
| **Tier** | `verified` |
| **Test Suite** | `variant_read` |
| **Engines** | `dfv`, `duckdb_2_0` |
| **Replications** | `3` |
| **Partitions** | `24` |
| **Run (UTC)** | `2026-12-31 02:17:46 UTC` |
| **Build** | `sqlbenchdag@2764a5b` |
| **DNF Runs** | `0` / `336` |

## Objective

Native sqlbenchdag contract for Study A: scales real ClickHouse JSONBench Bluesky Parquet Variant files (zstd(3), 7-field sparse including camelCase createdAt) from 1M to 16M rows across rg64k, rg256k, and rg1m on true-cold local NVMe (cache_mode: cold_os) vs live same-region AWS S3 across DataFusion Variant (dfv) and DuckDB 2.0 over all 5 official JSONBench queries (q1-q5) plus diagnostic sparse/unshredded probes (q6-q7) with symmetric ABBA interleaving, row-count parity enforcement, verbatim EXPLAIN ANALYZE capture, physical Parquet layout audit, raw_runs.csv, and sealed BenchPlot cube.json export.

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.passthrough_parquet_loader`
- **Parquet scan mode:** `external_parquet=true`
- **Dataset seed:** `42`
- **Matrix dimensions:**
  - `object_store.mode`: `nvme_cold`, `s3_same_region`
  - `row_group`: `rg64k`, `rg256k`, `rg1m`
  - `scale`: `1m`, `4m`, `8m`, `16m`
- **Static engine parameters:**
  - `object_store`: `{"auto_upload": true, "bucket": "${SBD_S3_BUCKET}", "prefix": "study_a_native", "region": "us-east-1"}`
- **Engine workers:** `duckdb_2_0 2.0.0`
- **Environment:** Linux 7.0.0-1021-aws aarch64 · 8 cores · 15.3 GB RAM · Python 3.12.3 · DuckDB 1.5.3 · Dagster 1.13.31
- **Cloud Object Store:** `us-east-1` · warm HEAD RTT median `8.92 ms`
- **Host quietness:** quiet (CPU 0.0%, load 0.21 (0.03/core), 14.6 GB RAM free)

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Status |
| :--- | :--- | :--- | ---: | ---: | :---: |
| `nvme_cold_rg1m_16m` | `dfv` | `q1` | 2.199 | 2.132–2.628 | OK |
| `nvme_cold_rg1m_1m` | `dfv` | `q1` | 0.455 | 0.451–0.456 | OK |
| `nvme_cold_rg1m_4m` | `dfv` | `q1` | 0.559 | 0.552–0.576 | OK |
| `nvme_cold_rg1m_8m` | `dfv` | `q1` | 0.776 | 0.684–1.261 | OK |
| `nvme_cold_rg256k_16m` | `dfv` | `q1` | 1.781 | 1.530–2.642 | OK |
| `nvme_cold_rg256k_1m` | `dfv` | `q1` | 0.175 | 0.174–0.176 | OK |
| `nvme_cold_rg256k_4m` | `dfv` | `q1` | 0.373 | 0.373–0.374 | OK |
| `nvme_cold_rg256k_8m` | `dfv` | `q1` | 0.705 | 0.693–1.086 | OK |
| `nvme_cold_rg64k_16m` | `dfv` | `q1` | 1.839 | 1.813–2.674 | OK |
| `nvme_cold_rg64k_1m` | `dfv` | `q1` | 0.134 | 0.132–0.137 | OK |
| `nvme_cold_rg64k_4m` | `dfv` | `q1` | 0.368 | 0.353–0.369 | OK |
| `nvme_cold_rg64k_8m` | `dfv` | `q1` | 0.641 | 0.604–1.123 | OK |
| `s3_same_region_rg1m_16m` | `dfv` | `q1` | 3.149 | 3.148–3.166 | OK |
| `s3_same_region_rg1m_1m` | `dfv` | `q1` | 1.522 | 1.514–1.523 | OK |
| `s3_same_region_rg1m_4m` | `dfv` | `q1` | 1.602 | 1.600–1.604 | OK |
| `s3_same_region_rg1m_8m` | `dfv` | `q1` | 1.605 | 1.603–1.624 | OK |
| `s3_same_region_rg256k_16m` | `dfv` | `q1` | 3.223 | 3.206–3.296 | OK |
| `s3_same_region_rg256k_1m` | `dfv` | `q1` | 0.446 | 0.446–0.448 | OK |
| `s3_same_region_rg256k_4m` | `dfv` | `q1` | 0.872 | 0.858–0.957 | OK |
| `s3_same_region_rg256k_8m` | `dfv` | `q1` | 1.633 | 1.629–1.637 | OK |
| `s3_same_region_rg64k_16m` | `dfv` | `q1` | 3.587 | 3.356–3.606 | OK |
| `s3_same_region_rg64k_1m` | `dfv` | `q1` | 0.316 | 0.278–0.317 | OK |
| `s3_same_region_rg64k_4m` | `dfv` | `q1` | 0.924 | 0.923–0.936 | OK |
| `s3_same_region_rg64k_8m` | `dfv` | `q1` | 2.075 | 1.763–2.899 | OK |
| `nvme_cold_rg1m_16m` | `duckdb_2_0` | `q1` | 13.322 | 13.076–13.363 | OK |
| `nvme_cold_rg1m_1m` | `duckdb_2_0` | `q1` | 5.858 | 5.856–5.870 | OK |
| `nvme_cold_rg1m_4m` | `duckdb_2_0` | `q1` | 6.356 | 6.320–6.384 | OK |
| `nvme_cold_rg1m_8m` | `duckdb_2_0` | `q1` | 6.692 | 6.558–6.747 | OK |
| `nvme_cold_rg256k_16m` | `duckdb_2_0` | `q1` | 12.724 | 12.714–12.725 | OK |
| `nvme_cold_rg256k_1m` | `duckdb_2_0` | `q1` | 1.590 | 1.589–1.610 | OK |
| `nvme_cold_rg256k_4m` | `duckdb_2_0` | `q1` | 3.303 | 3.283–3.324 | OK |
| `nvme_cold_rg256k_8m` | `duckdb_2_0` | `q1` | 6.479 | 6.477–6.490 | OK |
| `nvme_cold_rg64k_16m` | `duckdb_2_0` | `q1` | 12.612 | 12.597–12.636 | OK |
| `nvme_cold_rg64k_1m` | `duckdb_2_0` | `q1` | 0.855 | 0.848–0.858 | OK |
| `nvme_cold_rg64k_4m` | `duckdb_2_0` | `q1` | 3.292 | 3.271–3.296 | OK |
| `nvme_cold_rg64k_8m` | `duckdb_2_0` | `q1` | 6.479 | 6.472–6.501 | OK |
| `s3_same_region_rg1m_16m` | `duckdb_2_0` | `q1` | 13.574 | 13.507–13.714 | OK |
| `s3_same_region_rg1m_1m` | `duckdb_2_0` | `q1` | 5.972 | 5.952–6.011 | OK |
| `s3_same_region_rg1m_4m` | `duckdb_2_0` | `q1` | 6.478 | 6.462–6.532 | OK |
| `s3_same_region_rg1m_8m` | `duckdb_2_0` | `q1` | 6.838 | 6.804–6.898 | OK |
| `s3_same_region_rg256k_16m` | `duckdb_2_0` | `q1` | 13.408 | 13.213–13.469 | OK |
| `s3_same_region_rg256k_1m` | `duckdb_2_0` | `q1` | 1.694 | 1.668–1.695 | OK |
| `s3_same_region_rg256k_4m` | `duckdb_2_0` | `q1` | 3.480 | 3.415–3.500 | OK |
| `s3_same_region_rg256k_8m` | `duckdb_2_0` | `q1` | 6.755 | 6.736–6.768 | OK |
| `s3_same_region_rg64k_16m` | `duckdb_2_0` | `q1` | 13.250 | 13.154–13.436 | OK |
| `s3_same_region_rg64k_1m` | `duckdb_2_0` | `q1` | 0.940 | 0.926–0.948 | OK |
| `s3_same_region_rg64k_4m` | `duckdb_2_0` | `q1` | 3.489 | 3.450–3.511 | OK |
| `s3_same_region_rg64k_8m` | `duckdb_2_0` | `q1` | 6.717 | 6.636–6.740 | OK |
| `nvme_cold_rg1m_16m` | `dfv` | `q2` | 2.106 | 1.856–2.605 | OK |
| `nvme_cold_rg1m_1m` | `dfv` | `q2` | 0.621 | 0.615–0.627 | OK |

*Showing 50 of 336 rows. See the complete dataset in [`04495d5c.csv`](./04495d5c.csv) or raw per-replication timings in [`fragments/`](./fragments/).*

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_04495d5c.json`](./metadata_04495d5c.json) | Run timestamp, software/hardware environment, and build SHA |
| [`04495d5c.csv`](./04495d5c.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`raw_runs.csv`](./raw_runs.csv) | Per-replication raw execution log across all runs |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`cube.json`](./cube.json) | Pydantic-validated BenchPlot interactive cube (`benchplot` schema v1.0) |
| [`explain/`](./explain/) | Verbatim engine `EXPLAIN ANALYZE` execution plans and scan metrics |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`04495d5c.html`](./04495d5c.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Verify & Reproduce

### Verify integrity (zero install, zero clone)

Verify this capsule's byte-level SHA-256 integrity seal (and OpenTimestamps proof, if present) from **any directory** without cloning the repository or creating a virtual environment:

```bash
# Standalone (fetches published capsule directly from GitHub when not found locally):
uvx sqlbenchdag verify 04495d5c

# Or, inside a local checkout / installed environment:
sqlbench verify 04495d5c
```

### Reproduce (re-run this cloud EC2 + S3 experiment)

See the parameterized AWS EC2 runner kit in [`cloud/ec2/README.md`](../../../../cloud/ec2/README.md) for IAM setup, upfront wall-clock/cost budgets, Pilot Gate, and single-command full-matrix reproduction.
