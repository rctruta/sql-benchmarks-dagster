-- Sort Spill: Full sort (no LIMIT) on wide rows (Apache DataFusion).
-- Runs under a bounded memory_limit (FairSpillPool + OS DiskManager) to expose
-- external spill latency and peak RSS behavior head-to-head against DuckDB.

SELECT
    id,
    region,
    category,
    department,
    sub_category,
    ROUND(price, 4)                               AS price,
    ROUND(cost, 4)                                AS cost,
    ROUND(margin, 4)                              AS margin,
    quantity,
    discount,
    ROUND(price * quantity * (1.0 - discount), 4) AS net_revenue
FROM {{ sort_data_table }}
ORDER BY
    region ASC,
    category ASC,
    department ASC,
    net_revenue DESC,
    quantity DESC;
