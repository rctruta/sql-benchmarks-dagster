-- Official ClickBench hits Q20 (105-column real web analytics table)
SELECT COUNT(*) FROM {{ hits_table }} WHERE "URL" LIKE '%google%';
