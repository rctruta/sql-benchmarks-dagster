# Capsule `c928f745` — Multi-Million Bluesky Parquet Variant Row-Group Scaling

- **Tier:** `verified` (`576` runs across `144` cells, `n=4` symmetric ABBA, `0` DNFs, `100%` row-count parity)
- **Host:** AWS `c7gd.2xlarge` (`Linux 7.0.0-1021-aws aarch64`, 8 Graviton3 vCPUs, 15.3 GiB RAM, 474 GB local NVMe, `us-east-1`)
- **Storage Arms:** True-cold local NVMe (`sync; echo 3 > /proc/sys/vm/drop_caches`) and live same-region AWS S3 (`8.42 ms` median warm HEAD RTT)
- **Engines:** `dfv` (`datafusion-variant` `dcb3870`, release build) and `duckdb_2_0` (`2.0.0` external Parquet)
- **Dataset:** Real ClickHouse JSONBench Bluesky archive (`file_0001..file_0016.json.gz`, `1M`, `4M`, `8M`, `16M` rows; `zstd(3)`, 6-field sparse shredding)
- **Queries:** JSONBench `q1`, `q3`, `q4` (plus verbatim `dfv` `EXPLAIN ANALYZE` snapshots under `explain/`)

## Key Observations
- **`EXPLAIN ANALYZE` (`projection=[data]`):** On `16m q1`, `dfv` scans `1,708.3 MB` (`99.93%` of the `1,709.45 MB` file) and materializes `15.8 GB` of Arrow output bytes even when `commit.collection` is shredded, causing a `6.64x` S3 cliff at `1m @ rg1m` (`1` S3 stream vs `8`) and a `1.74x-2.64x` S3 penalty at `16m`.
- **Core Parallelism & `rg256k` NVMe Sweet Spot:** `dfv` `output_rows_skew` drops from `100%` (`1m @ rg1m`) to `1.86%` (`8m/16m @ rg1m`) and `0.03%` (`16m @ rg64k`). At `16m` cold NVMe, `rg256k` (`62` RGs) beats both `rg64k` and `rg1m` on all 3 queries (`1.88-1.90s`).
- **Same-Region S3:** At `8m` (`8` RGs = `1x` cores), `rg1m` beats `rg64k` across all 3 `dfv` queries (`-7.2%` to `-9.2%`); at `16m`, `rg1m` beats `rg64k` on `q4` (`-8.5%`) and ties `q1`/`q3` within `2-4%`.
- **Peak RSS Tax:** `dfv` `rg1m` requires `2.0x-2.6x` higher Peak RSS (`1,268-1,664 MB` vs `511-825 MB` for `rg64k`); DuckDB `httpfs` adds `+1.9-2.0 GB` Peak RSS moving from NVMe to S3.
