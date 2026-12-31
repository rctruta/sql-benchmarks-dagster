-- Official ClickBench hits Q9 (105-column real web analytics table)
SELECT "RegionID", SUM("AdvEngineID"), COUNT(*) AS c, AVG("ResolutionWidth"), COUNT(DISTINCT "UserID") FROM {{ hits_table }} GROUP BY "RegionID" ORDER BY c DESC LIMIT 10;
