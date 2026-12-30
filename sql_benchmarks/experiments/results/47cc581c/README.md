# Capsule `47cc581c` — ClickBench `hits` (105 Real Columns): Parquet Row Groups vs. Lance v2.2

- **Tier:** `verified` (`1,120` runs across `280` cells, `n=4` mirrored-cyclic ABBA, `0` DNFs, `100%` row + scalar-value parity, `quiet: true` before & after)
- **Host:** AWS `c7gd.2xlarge` (`Linux 7.0.0-1021-aws aarch64`, 8 Graviton3 vCPUs, 15.3 GiB RAM, 474 GB local NVMe, `us-east-1`)
- **Storage Arms:** True-cold local NVMe (`sync; echo 3 > /proc/sys/vm/drop_caches`) and live same-region AWS S3 (`9.51 ms` median warm HEAD RTT)
- **Engines (2x2 Controlled Isolation):** `datafusion 56.0.0` (Parquet) vs `lance 15.0.0` (embedded DataFusion + Lance v2.2) isolates **storage format**; `datafusion 56.0.0` vs `duckdb_2_0` (`2.0.0`) on byte-identical Parquet isolates **query engine & S3 reader**
- **Dataset:** Official ClickBench partitioned `hits_0..hits_15.parquet` (`1M`, `4M`, `8M`, `16M` rows × 105 real columns; `binary -> utf8` normalized once per `apache/datafusion#16591`; projected column indices verified scattered at `4, 8, 9, 13, 20, 40 / 105`)
- **Queries:** Verbatim ClickBench `q1`, `q9`, `q19`, `q20`, `q23` (`SELECT *` all 105 columns)

## Key Observations (`16m`, Same-Region S3)
- **`6.5x-7.1x` Parquet S3 Cliff (`rg64k -> rg1m`):** On cold NVMe, DataFusion `rg64k` vs `rg1m` is nearly flat (`0.089s -> 0.082s` `q1`). On S3 (`3.16 MiB` vs `227 KiB` Thrift footer), `rg1m` beats `rg64k` by `6.50x` on `q1` (`0.128s` vs `0.832s`), `4.31x` on `q9`, `7.08x` on `q19`, and `1.77x` on `q20`; DuckDB `rg1m` beats `rg64k` `2.37x-4.36x` on `q1/q9/q19`.
- **105-Column `SELECT *` (`q23`) Engine Gap & Flip:** On DataFusion `16m` S3, `rg64k` flips to beat `rg1m` (`3.891s` / `524 MB` vs `4.975s` / `1,159 MB`). On the exact same Parquet files, DuckDB 2.0 completes `q23` in `0.473s` (`rg256k`) – `0.689s` (`rg1m`), `7x-10x` faster than DataFusion (`3.89-4.98s`) and Lance (`3.94s`, `1,587 MB` RSS).
- **Lance v2.2 Trade-Off:** Writes `5x` faster (`9.46s` vs `48-53s` Zstd Parquet) and wins cold-open `Init_Seconds` (`0.039s` NVMe / `0.102s` S3), at `2.12x` larger disk size (`3,134` vs `1,482 MiB`); tuned `rg1m` Parquet beats Lance on `q1`, `q19`, and `q20` while Lance edges DataFusion on `q9` (`0.328s` vs `0.353s`).
