<!-- Generated automatically by sqlbenchdag from this capsule's sealed artifacts. Do not edit by hand. -->
# Wide-Vector Random Take: Lance v2.2 vs Parquet FSL vs FLBA

| Field | Value |
| :--- | :--- |
| **Experiment ID** | `2510cefb` |
| **Tier** | `verified` |
| **Test Suite** | `wide_vector_take` |
| **Engines** | `lance`, `duckdb_2_0` |
| **Replications** | `3` |
| **Partitions** | `12` |
| **Run (UTC)** | `2026-12-15 05:26:50 UTC` |
| **Build** | `sqlbenchdag@11d9a1d` |
| **DNF Runs** | `0` / `96` |

## Objective

Isolated subprocess boundary benchmark decomposing wide hypervector random lookups (k=10, 100, 1000) across dimensionality (768, 4096, 8192 float16), Parquet physical encoding (FixedSizeList vs FIXED_LEN_BYTE_ARRAY), and page tuning (default vs Onehouse-style 50 KiB pages + RG=4096 + page index). Captures query-only latency, dataset init time, write time, disk bytes, and true per-process Peak RSS (ru_maxrss) across lance (positional LANCE_TAKE + SQL IN control) and duckdb_2_0 (external Parquet).

## Experimental Setup

- **Dataset source:** `sql_benchmarks.plugins.data_sources.wide_storage_gen`
- **Parquet scan mode:** `external_parquet=true`
- **Dataset seed:** `42`
- **Matrix dimensions:**
  - `dim`: `d768`, `d4096`, `d8192`
  - `encoding`: `fsl`, `flba`
  - `page_layout`: `default`, `tuned50k`
  - `rows`: `n50k`
- **Environment:** Darwin 24.4.0 arm64 · 8 cores · 16.0 GB RAM · Python 3.11.14 · DuckDB 1.5.3 · Dagster 1.13.31

## Results Summary

| Partition | Engine | Query / Asset | Median (s) | Min–Max (s) | Output Size | Status |
| :--- | :--- | :--- | ---: | ---: | ---: | :---: |
| `d4096_flba_default_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 0.756 | 0.733–0.761 | — | OK |
| `d4096_flba_tuned50k_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 0.176 | 0.171–0.199 | — | OK |
| `d4096_fsl_default_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 2.073 | 2.059–2.102 | — | OK |
| `d4096_fsl_tuned50k_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 0.430 | 0.424–0.466 | — | OK |
| `d768_flba_default_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 0.149 | 0.144–0.178 | — | OK |
| `d768_flba_tuned50k_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 0.044 | 0.043–0.051 | — | OK |
| `d768_fsl_default_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 0.406 | 0.396–0.519 | — | OK |
| `d768_fsl_tuned50k_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 0.105 | 0.105–0.107 | — | OK |
| `d8192_flba_default_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 1.480 | 1.450–1.496 | — | OK |
| `d8192_flba_tuned50k_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 0.311 | 0.311–0.457 | — | OK |
| `d8192_fsl_default_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 4.098 | 4.089–4.113 | — | OK |
| `d8192_fsl_tuned50k_n50k` | `duckdb_2_0` | `q_sql_in_k100` | 1.099 | 1.057–1.236 | — | OK |
| `d4096_flba_default_n50k` | `lance` | `q_sql_in_k100` | 0.008 | 0.008–0.125 | 391.1 MiB | OK |
| `d4096_flba_tuned50k_n50k` | `lance` | `q_sql_in_k100` | 0.009 | 0.008–0.127 | 391.1 MiB | OK |
| `d4096_fsl_default_n50k` | `lance` | `q_sql_in_k100` | 0.008 | 0.008–0.152 | 391.1 MiB | OK |
| `d4096_fsl_tuned50k_n50k` | `lance` | `q_sql_in_k100` | 0.009 | 0.008–0.132 | 391.1 MiB | OK |
| `d768_flba_default_n50k` | `lance` | `q_sql_in_k100` | 0.008 | 0.008–0.132 | 73.7 MiB | OK |
| `d768_flba_tuned50k_n50k` | `lance` | `q_sql_in_k100` | 0.010 | 0.008–0.011 | 73.7 MiB | OK |
| `d768_fsl_default_n50k` | `lance` | `q_sql_in_k100` | 0.008 | 0.008–0.132 | 73.7 MiB | OK |
| `d768_fsl_tuned50k_n50k` | `lance` | `q_sql_in_k100` | 0.008 | 0.008–0.127 | 73.7 MiB | OK |
| `d8192_flba_default_n50k` | `lance` | `q_sql_in_k100` | 0.008 | 0.008–0.134 | 781.7 MiB | OK |
| `d8192_flba_tuned50k_n50k` | `lance` | `q_sql_in_k100` | 0.010 | 0.008–0.133 | 781.7 MiB | OK |
| `d8192_fsl_default_n50k` | `lance` | `q_sql_in_k100` | 0.008 | 0.008–0.134 | 781.7 MiB | OK |
| `d8192_fsl_tuned50k_n50k` | `lance` | `q_sql_in_k100` | 0.009 | 0.009–0.132 | 781.7 MiB | OK |
| `d4096_flba_default_n50k` | `duckdb_2_0` | `q_take_k10` | 0.728 | 0.727–0.795 | — | OK |
| `d4096_flba_tuned50k_n50k` | `duckdb_2_0` | `q_take_k10` | 0.102 | 0.099–0.109 | — | OK |
| `d4096_fsl_default_n50k` | `duckdb_2_0` | `q_take_k10` | 2.003 | 2.001–2.008 | — | OK |
| `d4096_fsl_tuned50k_n50k` | `duckdb_2_0` | `q_take_k10` | 0.235 | 0.214–0.255 | — | OK |
| `d768_flba_default_n50k` | `duckdb_2_0` | `q_take_k10` | 0.143 | 0.142–0.170 | — | OK |
| `d768_flba_tuned50k_n50k` | `duckdb_2_0` | `q_take_k10` | 0.026 | 0.024–0.029 | — | OK |
| `d768_fsl_default_n50k` | `duckdb_2_0` | `q_take_k10` | 0.383 | 0.382–0.388 | — | OK |
| `d768_fsl_tuned50k_n50k` | `duckdb_2_0` | `q_take_k10` | 0.054 | 0.053–0.068 | — | OK |
| `d8192_flba_default_n50k` | `duckdb_2_0` | `q_take_k10` | 1.445 | 1.433–1.595 | — | OK |
| `d8192_flba_tuned50k_n50k` | `duckdb_2_0` | `q_take_k10` | 0.190 | 0.176–0.251 | — | OK |
| `d8192_fsl_default_n50k` | `duckdb_2_0` | `q_take_k10` | 3.994 | 3.992–3.995 | — | OK |
| `d8192_fsl_tuned50k_n50k` | `duckdb_2_0` | `q_take_k10` | 0.485 | 0.465–0.514 | — | OK |
| `d4096_flba_default_n50k` | `lance` | `q_take_k10` | 0.002 | 0.002–0.003 | 391.1 MiB | OK |
| `d4096_flba_tuned50k_n50k` | `lance` | `q_take_k10` | 0.002 | 0.002–0.006 | 391.1 MiB | OK |
| `d4096_fsl_default_n50k` | `lance` | `q_take_k10` | 0.002 | 0.002–0.004 | 391.1 MiB | OK |
| `d4096_fsl_tuned50k_n50k` | `lance` | `q_take_k10` | 0.002 | 0.002–0.004 | 391.1 MiB | OK |
| `d768_flba_default_n50k` | `lance` | `q_take_k10` | 0.002 | 0.002–0.004 | 73.7 MiB | OK |
| `d768_flba_tuned50k_n50k` | `lance` | `q_take_k10` | 0.002 | 0.002–0.002 | 73.7 MiB | OK |
| `d768_fsl_default_n50k` | `lance` | `q_take_k10` | 0.002 | 0.002–0.003 | 73.7 MiB | OK |
| `d768_fsl_tuned50k_n50k` | `lance` | `q_take_k10` | 0.002 | 0.002–0.003 | 73.7 MiB | OK |
| `d8192_flba_default_n50k` | `lance` | `q_take_k10` | 0.002 | 0.002–0.003 | 781.7 MiB | OK |
| `d8192_flba_tuned50k_n50k` | `lance` | `q_take_k10` | 0.002 | 0.002–0.004 | 781.7 MiB | OK |
| `d8192_fsl_default_n50k` | `lance` | `q_take_k10` | 0.002 | 0.002–0.003 | 781.7 MiB | OK |
| `d8192_fsl_tuned50k_n50k` | `lance` | `q_take_k10` | 0.002 | 0.002–0.004 | 781.7 MiB | OK |
| `d4096_flba_default_n50k` | `duckdb_2_0` | `q_take_k100` | 0.735 | 0.723–0.757 | — | OK |
| `d4096_flba_tuned50k_n50k` | `duckdb_2_0` | `q_take_k100` | 0.167 | 0.165–0.173 | — | OK |

*Showing 50 of 96 rows. See the complete dataset in [`2510cefb.csv`](./2510cefb.csv) or raw per-replication timings in [`fragments/`](./fragments/).*

## Capsule Contents

| Artifact | Description |
| :--- | :--- |
| [`experiment_config.yaml`](./experiment_config.yaml) | Byte-faithful source experiment contract archived verbatim |
| [`metadata_2510cefb.json`](./metadata_2510cefb.json) | Run timestamp, software/hardware environment, and build SHA |
| [`2510cefb.csv`](./2510cefb.csv) | Authoritative flattened benchmark summary table (CSV) |
| [`fragments/`](./fragments/) | Raw per-(engine, query, partition) JSON fragments with per-replication timings |
| [`queries/`](./queries/) | Exact dialect SQL queries executed by the selected engines |
| [`data_stats/`](./data_stats/) | Input dataset quality and schema profile artifacts |
| [`2510cefb.html`](./2510cefb.html) | WIP — experimental Plotly charts (use the CSV and fragments above as authoritative) |
| [`integrity.seal`](./integrity.seal) | SHA-256 tamper-evidence seal covering every file in this capsule |

## Verify & Reproduce

### Verify integrity (zero install, zero clone)

Verify this capsule's byte-level SHA-256 integrity seal (and OpenTimestamps proof, if present) from **any directory** without cloning the repository or creating a virtual environment:

```bash
# Standalone (fetches published capsule directly from GitHub when not found locally):
uvx sqlbenchdag verify 2510cefb

# Or, inside a local checkout / installed environment:
sqlbench verify 2510cefb
```

### Reproduce (re-run this experiment locally)

```bash
git clone https://github.com/rctruta/sql-benchmarks-dagster.git
cd sql-benchmarks-dagster
./setup.sh && source .venv/bin/activate
./run.sh sql_benchmarks/experiments/results/2510cefb/experiment_config.yaml --auto
```
