# Live AWS S3 (us-east-1) Calibration Anchor for `bee450ef` (`61848032`)

| Field | Value |
| :--- | :--- |
| **Capsule ID** | `61848032` |
| **Anchor Capsule** | [`bee450ef`](../bee450ef/) (`c1024_rg64k_n50k`, `seed=42`) |
| **Tier** | `exploratory` (live WAN AWS S3 `us-east-1`; pre-run CPU `28.8%` post-upload, post-run `11.8%` quiet) |
| **Engines** | `datafusion==56.0.0`, `duckdb==2.0.0`, `pylance==15.0.0` |
| **Replications** | `6` (counterbalanced ABBA, 90 cold-subprocess runs, 100% row-count parity) |
| **Measured S3 RTT** | `49.08 ms` warm HEAD median (`43.27–57.75 ms`), `126.44 ms` TCP+TLS connect |
| **Uploaded Artifacts** | `wide.parquet` `265.9 MiB` (`211.4 KiB` footer) · `wide.lance` `195.8 MiB` (`4` files) |

## Summary (Query Medians & Cold Totals, `n=6`)

| Query (Rows) | DataFusion 56.0 (query / total) | DuckDB 2.0 (query / total) | Lance 15.0 (query / total) |
| :--- | :---: | :---: | :---: |
| `q1_narrow_proj_4cols` (`2,485`) | **186.5 ms** / 621.1 ms | 254.2 ms / **612.1 ms** | 564.0 ms / 888.2 ms |
| `q2_agg_2cols` (`64`) | **175.8 ms** / **622.8 ms** | 292.2 ms / 647.7 ms | 427.0 ms / 730.8 ms |
| `q3_selective_point_lookup` (`4`) | **181.8 ms** / **641.2 ms** | 341.5 ms / 693.4 ms | 498.9 ms / 796.2 ms |
| `q4_wide_proj_24cols` (`12,415`) | **365.8 ms** / **814.0 ms** | 573.4 ms / 914.4 ms | 757.3 ms / 1,067.0 ms |
| `q5_range_filter_pushdown` (`1,000`) | **186.5 ms** / **636.4 ms** | 374.4 ms / 727.0 ms | 509.9 ms / 818.4 ms |

## Verify Integrity

```bash
uvx sqlbenchdag verify 61848032
```
