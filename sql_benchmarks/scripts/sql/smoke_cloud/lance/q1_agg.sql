-- Cloud smoke aggregation across DataFusion, DuckDB 2.0, and Lance (NVMe cold_os vs S3)
SELECT region, COUNT(*) AS cnt, SUM(amount) AS total_amount
FROM {{ smoke_data_table }}
GROUP BY region
ORDER BY region;
