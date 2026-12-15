-- Q2: Selective hot-field metadata filter (~1%) + wide FLBA vector hydration.
SELECT id, vec
FROM {{ mm_table }}
WHERE kind = 'alert' AND score >= 0.5;
