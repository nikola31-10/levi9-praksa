-- DP-11 data check: run first. Expected: 48 rows, 48 dates, 2022-03-30 – 2022-05-16, no NULLs,
-- 3 incomplete days, one distinct PM2.5 and PM10 value (the Lviv sensor feed is constant).
-- Distinct values are counted after rounding to 9 decimals: gold has no rounding, so averages of the
-- same reading differ in the last digits (28.429999999999993 vs 28.43, docs/data-profile.md §8).
SELECT
    COUNT(*) AS days,
    COUNT(DISTINCT date) AS distinct_dates,
    MIN(date) AS first_date,
    MAX(date) AS last_date,
    COUNT_IF(NOT is_complete_day) AS incomplete_days,
    COUNT_IF(pm25_avg IS NULL) AS null_pm25,
    COUNT_IF(pm10_avg IS NULL) AS null_pm10,
    COUNT_IF(tourists IS NULL) AS null_tourists,
    COUNT_IF(temperature_avg IS NULL) AS null_temperature,
    COUNT(DISTINCT round(pm25_avg, 9)) AS distinct_pm25_values,
    COUNT(DISTINCT round(pm10_avg, 9)) AS distinct_pm10_values,
    MAX(pm25_avg) - MIN(pm25_avg) AS pm25_spread,
    MAX(pm10_avg) - MIN(pm10_avg) AS pm10_spread,
    COUNT_IF(pm25_above_who) AS days_above_who
FROM dp_nikola.city_daily
