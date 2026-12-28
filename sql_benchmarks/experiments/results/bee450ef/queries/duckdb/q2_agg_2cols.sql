SELECT group_key, COUNT(*) AS cnt, AVG(metric_0) AS avg_m0
FROM {{ wide_table }}
GROUP BY group_key
ORDER BY group_key;
