-- Official ClickBench hits Q6 (high-cardinality string distinct count)
SELECT COUNT(DISTINCT "SearchPhrase") FROM {{ hits_table }};
