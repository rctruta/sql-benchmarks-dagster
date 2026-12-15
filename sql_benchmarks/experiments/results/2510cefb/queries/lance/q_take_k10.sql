-- LANCE_TAKE: table={{ vec_table }} columns=row_idx,country,points,price,hv count=10 seed=42
SELECT row_idx, country, points, price, hv FROM {{ vec_table }} LIMIT 10;
