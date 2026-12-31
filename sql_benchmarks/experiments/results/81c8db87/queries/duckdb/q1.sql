-- Official ClickBench hits Q1 (105-column real web analytics table)
SELECT COUNT(*) FROM {{ hits_table }} WHERE "AdvEngineID" <> 0;
