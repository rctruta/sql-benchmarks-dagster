-- Official ClickBench hits Q23 (105-column real web analytics table)
SELECT * FROM hits WHERE "URL" LIKE '%google%' ORDER BY "EventTime" LIMIT 10;
