-- Official ClickBench hits Q19 (105-column real web analytics table)
SELECT "UserID" FROM {{ hits_table }} WHERE "UserID" = 435090932899640449;
