-- Q2: Selective hot-field Parquet Variant filter (~1%) + wide FLBA vector hydration.
SELECT id, vec
FROM {{ mm_table }}
WHERE meta:kind::VARCHAR = 'alert' AND meta:score::DOUBLE >= 0.5;
