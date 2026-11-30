# Lviv, spring 2022: visitors, air quality and weather

**Data:** 48 days (30 March – 16 May 2022) from the table `dp_nikola.city_daily`, one row per day.
Visitors are the daily estimates from the Tourist API. Air quality comes from one sensor (station 1979,
Zelena 27). Weather is the daily average.

> **Read this first.** The air sensor reported **the same value every hour of all 48 days**: PM2.5
> 28.43 µg/m³ and PM10 40.4 µg/m³. So the data **cannot tell us** whether visitors, weekends or weather change
> the air quality. "No difference" below describes the sensor feed, not the real air in Lviv.

## 1. Which days had the most visitors, and what was the air like?

- The busiest day was **Sunday 24 April (Orthodox Easter), with 43 348 visitors**. That is 1.6 times the
  average of 27 109. Next came **Sunday 1 May (43 136)** and the weekend of **14–15 May (≈ 39 200 each)**.
  *(10 busiest of 48 days.)*
- **8 of the 10 busiest days were Saturdays or Sundays.** The other two were the Mondays right after them
  (25 April and 2 May). *(10 days.)*
- On every one of these days PM2.5 was 28.43 µg/m³, almost **twice the WHO daily guideline of 15**. Every
  other day had exactly the same value. *(48 of 48 days above the guideline.)*

![Visitors per day and PM2.5](charts/1_daily_visitors_and_pm25.png)

## 2. Is the air different on weekends?

- **No difference in the data:** the average PM2.5 is 28.43 and PM10 is 40.4 both on weekdays and on
  weekends. This is because the sensor value never changes, not evidence that weekends have the same air.
  *(34 weekdays, 14 weekend days.)*
- *Context:* weekends bring **37 % more visitors** (33 510 vs 24 473 per day on average). Temperatures were
  similar (8.1 °C vs 9.1 °C). *(Same 34 + 14 days.)*

![Weekend vs weekday](charts/2_weekend_vs_weekday.png)

## 3. How did things change over the period?

- **Visitors rose steadily:** from 23 020 per day in the week of 4 April to 31 062 in the week of 9 May
  (**+35 %**). *(6 full weeks = 42 days.)*
- **It got warmer:** the weekly average went from 7.7 °C to 13.6 °C over the same weeks. Busier days tend to
  be warmer days, but the link is only moderate (correlation 0.40 out of a possible 1). *(42 days for the
  weekly change, 48 days for the correlation.)*
- **Air quality was flat** at 28.43 µg/m³ the whole time (the sensor value). *(48 days.)*
- The last point on the chart (16 May) is **one Monday**, not a week. Its lower value is not a drop in the
  trend. The first week has only 5 days.

![Weekly trend](charts/3_weekly_trend.png)

## Limits of this analysis

- **Correlation is not causation.** Visitors and temperature rose together, but that does not show that warm
  weather brings visitors. Easter, the May holidays and the season may drive both.
- **Constant sensor:** without real variation in PM2.5/PM10, no conclusion about pollution and visitors
  is possible. A second sensor or another data source would be needed.
- **Incomplete days:** on 3 days the sensor reported fewer than 20 hours (30 March 10 h, 20 April 19 h,
  16 May 12 h). They are included and marked in the first chart. Their weather averages cover only part of
  the day.
- **Short period:** 48 days in one spring, so seasonal or yearly patterns cannot be judged.

*How to reproduce:* `python analysis/run_queries.py --verify` (Athena; SQL in `analysis/*.sql`), then
`python analysis/make_charts.py`. Every number above is in `analysis/results/*.csv` or printed by
`make_charts.py`.
