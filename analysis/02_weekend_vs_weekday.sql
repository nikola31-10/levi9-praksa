-- DP-11 Q2: Does pollution differ between weekends and weekdays?
-- Weekend = Saturday/Sunday of the Lviv local date (ISO day_of_week: Monday = 1, Sunday = 7).
-- Tourists and temperature are context only.
SELECT
    CASE WHEN day_of_week(date) IN (6, 7) THEN 'weekend' ELSE 'weekday' END AS day_type,
    COUNT(*) AS days,
    COUNT_IF(NOT is_complete_day) AS incomplete_days,
    AVG(pm25_avg) AS avg_pm25,
    MIN(pm25_avg) AS min_pm25,
    MAX(pm25_avg) AS max_pm25,
    AVG(pm10_avg) AS avg_pm10,
    MIN(pm10_avg) AS min_pm10,
    MAX(pm10_avg) AS max_pm10,
    COUNT_IF(pm25_above_who) AS days_above_who,
    AVG(tourists) AS avg_tourists,
    AVG(temperature_avg) AS avg_temperature
FROM dp_nikola.city_daily
GROUP BY 1
ORDER BY 1
