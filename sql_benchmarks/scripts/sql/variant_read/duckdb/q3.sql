-- JSONBench Q3: Hourly event counts for posts, reposts, and likes (UTC)
SELECT data.commit.collection::VARCHAR AS event,
       EXTRACT(HOUR FROM make_timestamp(data.time_us::BIGINT)) AS hour_of_day,
       COUNT(*) AS count
FROM {{ bluesky_table }}
WHERE data.kind::VARCHAR = 'commit'
  AND data.commit.operation::VARCHAR = 'create'
  AND data.commit.collection::VARCHAR IN (
      'app.bsky.feed.post', 'app.bsky.feed.repost', 'app.bsky.feed.like'
  )
GROUP BY event, hour_of_day
ORDER BY hour_of_day ASC NULLS FIRST, event;
