-- DP-11 Q3: How did the metrics change over the period?
-- One row per ISO week (Monday start). The first and last weeks are partial: see `days`.
SELECT
    date_trunc('week', date) AS week_start,
    COUNT(*) AS days,
    MIN(date) AS first_date,
    MAX(date) AS last_date,
    AVG(tourists) AS avg_tourists,
    SUM(tourists) AS total_tourists,
    AVG(pm25_avg) AS avg_pm25,
    AVG(pm10_avg) AS avg_pm10,
    AVG(temperature_avg) AS avg_temperature,
    AVG(humidity_avg) AS avg_humidity,
    AVG(wind_speed_avg) AS avg_wind_speed
FROM dp_nikola.city_daily
GROUP BY 1
ORDER BY 1
