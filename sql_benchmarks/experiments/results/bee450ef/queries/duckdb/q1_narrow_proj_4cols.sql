SELECT id, group_key, metric_0, metric_1
FROM {{ wide_table }}
WHERE filter_val < 0.05;
