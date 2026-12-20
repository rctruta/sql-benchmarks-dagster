SELECT id, group_key, filter_val,
       metric_0, metric_1, metric_2, metric_3, metric_4, metric_5, metric_6, metric_7,
       metric_8, metric_9, metric_10, metric_11, metric_12, metric_13, metric_14, metric_15,
       metric_16, metric_17, metric_18, metric_19, metric_20, metric_21, metric_22, metric_23,
       metric_24, metric_25, metric_26, metric_27, metric_28
FROM {{ wide_table }}
WHERE filter_val < 0.05;
