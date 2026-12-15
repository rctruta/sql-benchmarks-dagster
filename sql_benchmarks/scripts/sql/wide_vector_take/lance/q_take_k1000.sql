-- LANCE_TAKE: table={{ vec_table }} columns=row_idx,country,points,price,hv count=1000 seed=42
SELECT row_idx, country, points, price, hv FROM {{ vec_table }} LIMIT 1000;
