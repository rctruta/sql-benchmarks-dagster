-- Diagnostic Q6: Sparse-shredded fields (commit.record.createdAt + commit.record.text)
-- Tests whether deeper sparse shredding beats 5-field envelope shredding on reads.
SELECT SUBSTRING(data:commit.record['createdAt']::VARCHAR, 1, 13) AS post_hour,
       COUNT(*) AS posts,
       SUM(CHARACTER_LENGTH(data:commit.record.text::VARCHAR)) AS total_text_len
FROM {{ bluesky_table }}
WHERE data:kind::VARCHAR = 'commit'
  AND data:commit.operation::VARCHAR = 'create'
  AND data:commit.collection::VARCHAR = 'app.bsky.feed.post'
  AND data:commit.record['createdAt']::VARCHAR IS NOT NULL
GROUP BY post_hour
ORDER BY posts DESC, post_hour ASC NULLS FIRST
LIMIT 10;
