-- Q3: Sparse unshredded Parquet Variant tail filter (~0.2%) + wide FLBA vector hydration.
SELECT id, vec
FROM {{ mm_table }}
WHERE meta:rare_flag::VARCHAR = 'hit' AND meta:score::DOUBLE >= 0.5;
