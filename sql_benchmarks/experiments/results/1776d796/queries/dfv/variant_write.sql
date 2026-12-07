-- Parquet Variant write matrix benchmark for DataFusion Variant CLI (dfv).
-- Session settings (compression, max_row_group_size, target_partitions) are
-- injected automatically by DfvClient from `engine_params.dfv`.
-- Output files are written per partition so file sizes can be compared across
-- every matrix cell after the run.
COPY {{ bluesky_table }}
TO 'data/dfv_outputs/{{ bluesky_table }}.parquet'
STORED AS PARQUET
{{ shredding }};
