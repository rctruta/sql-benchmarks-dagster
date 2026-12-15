-- Q1: Metadata-only selective aggregation over Parquet Variant (column pruning next to wide FLBA vector).
SELECT meta:kind::VARCHAR AS kind, COUNT(*) AS cnt, AVG(meta:score::DOUBLE) AS avg_score
FROM {{ mm_table }}
WHERE meta:lang::VARCHAR = 'en' AND meta:score::DOUBLE > 0.8
GROUP BY kind
ORDER BY kind;
