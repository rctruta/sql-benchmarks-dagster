-- Q3: Sparse unshredded JSON attribute filter (~0.2%) + wide FLBA vector hydration.
SELECT id, vec
FROM {{ mm_table }}
WHERE meta_json LIKE '%"rare_flag":"hit"%' AND score >= 0.5;
