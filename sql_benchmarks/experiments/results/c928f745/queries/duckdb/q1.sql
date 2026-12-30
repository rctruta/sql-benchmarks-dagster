-- JSONBench Q1: Event counts by Bluesky collection (DuckDB Variant dialect)
SELECT data.commit.collection::VARCHAR AS event,
       COUNT(*) AS count
FROM {{ bluesky_table }}
GROUP BY event
ORDER BY count DESC, event ASC NULLS FIRST;
