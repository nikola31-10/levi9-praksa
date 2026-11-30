-- DP-11 Q1: Which days had the most visitors, and what was the pollution on those days?
-- Top 10 days by estimated tourists, with the pollution and weather of that day and the
-- 48-day averages next to them for comparison.
-- Ties: RANK() gives tied days the same rank; ORDER BY ... d.date makes the LIMIT 10 cut deterministic
-- (there is no tie at rank 10 in the current data).
WITH period AS (
    SELECT
        COUNT(*) AS period_days,
        AVG(tourists) AS period_avg_tourists,
        AVG(pm25_avg) AS period_avg_pm25,
        AVG(pm10_avg) AS period_avg_pm10
    FROM dp_nikola.city_daily
)
SELECT
    RANK() OVER (ORDER BY d.tourists DESC) AS visitor_rank,
    d.date,
    date_format(d.date, '%W') AS weekday,
    d.tourists,
    d.pm25_avg,
    d.pm10_avg,
    d.pm25_above_who,
    d.temperature_avg,
    d.humidity_avg,
    d.wind_speed_avg,
    d.hours_measured,
    d.is_complete_day,
    p.period_days,
    p.period_avg_tourists,
    p.period_avg_pm25,
    p.period_avg_pm10
FROM dp_nikola.city_daily AS d
CROSS JOIN period AS p
ORDER BY d.tourists DESC, d.date
LIMIT 10
