-- Official ClickBench hits Q2 (3-column full-scan aggregate, no filter)
SELECT SUM("AdvEngineID"), COUNT(*), AVG("ResolutionWidth") FROM {{ hits_table }};
