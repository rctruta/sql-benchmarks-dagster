-- Q1: Metadata-only selective aggregation (column pruning next to wide FLBA vector).
SELECT kind, COUNT(*) AS cnt, AVG(score) AS avg_score
FROM {{ mm_table }}
WHERE lang = 'en' AND score > 0.8
GROUP BY kind
ORDER BY kind;
