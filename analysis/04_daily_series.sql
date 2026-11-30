-- DP-11 chart data: one row per day for the daily charts (Q1–Q3).
-- Weekend = Saturday/Sunday of the Lviv local date (ISO day_of_week: Monday = 1, Sunday = 7).
SELECT
    date,
    CASE WHEN day_of_week(date) IN (6, 7) THEN 'weekend' ELSE 'weekday' END AS day_type,
    tourists,
    pm25_avg,
    pm10_avg,
    temperature_avg,
    hours_measured,
    is_complete_day
FROM dp_nikola.city_daily
ORDER BY date
