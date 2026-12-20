-- Sort Spill: Multi-column Top-N sort (LIMIT 1000) on wide rows (Apache DataFusion).
-- Isolates TopK heap optimization vs full external sort under bounded memory.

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
    quantity DESC
LIMIT 1000;
