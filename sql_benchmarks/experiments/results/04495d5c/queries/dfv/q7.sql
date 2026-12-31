-- Diagnostic Q7: Shredded filter + unshredded fallback fields (commit.cid, commit.rkey)
-- Measures the cost of reaching back into the unshredded Variant value blob after filtering.
SELECT data:did::VARCHAR AS user_id,
       COUNT(DISTINCT data:commit.cid::VARCHAR) AS distinct_cids,
       MIN(data:commit.rkey::VARCHAR) AS first_rkey
FROM {{ bluesky_table }}
WHERE data:kind::VARCHAR = 'commit'
  AND data:commit.operation::VARCHAR = 'create'
  AND data:commit.collection::VARCHAR = 'app.bsky.feed.post'
GROUP BY user_id
ORDER BY distinct_cids DESC, user_id ASC NULLS FIRST
LIMIT 10;
