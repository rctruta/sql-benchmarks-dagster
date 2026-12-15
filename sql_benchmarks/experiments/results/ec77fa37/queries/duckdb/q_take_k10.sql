SELECT row_idx, country, points, price, hv
FROM {{ vec_table }}
WHERE row_idx IN (4297, 4461, 4708, 10073, 21648, 21941, 32723, 34867, 38691, 42926)
ORDER BY row_idx;
