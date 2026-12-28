SELECT id, group_key, metric_0, metric_1
FROM {{ wide_table }}
WHERE id IN (42, 420, 4200, 42000)
ORDER BY id;
