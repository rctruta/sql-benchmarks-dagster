SELECT id, group_key, metric_0, metric_1
FROM {{ wide_table }}
WHERE id BETWEEN 24000 AND 24999
ORDER BY id;
