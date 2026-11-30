# Lviv, spring 2022: visitors, air quality and weather

**Data:** 48 days (30 March – 16 May 2022), one row per day in `dp_nikola.city_daily`. Visitors are daily
Tourist API estimates; air quality comes from one sensor (station 1979, Zelena 27); weather is a daily average.

> **Read this first.** The air sensor reported **the same value in every measured hour of all 48 days** (PM2.5
> 28.43 µg/m³, PM10 40.4 µg/m³; `docs/data-profile.md` §4.1). The data **cannot tell** whether visitors,
> weekends or weather change the air: "no difference" below describes the sensor feed, not the real air.

## 1. Which days had the most visitors, and what was the air like?

- Busiest: **Sun 24 April (Orthodox Easter), 43 348 visitors**, 1.6× the average of 27 109; then **Sun 1 May
  (43 136)** and **14–15 May (≈ 39 200 each)**. **8 of the 10 busiest days** were weekends; the other two
  were the Mondays right after them (25 April, 2 May). *(10 busiest of 48 days.)*
- PM2.5 on those days: 28.43, almost **twice the WHO daily guideline of 15**, exactly as on every other day.
  *(48 of 48 days above the guideline.)*

![Visitors per day and PM2.5](charts/1_daily_visitors_and_pm25.png)

## 2. Is the air different on weekends?

- **No difference in the data:** PM2.5 28.43 and PM10 40.4 on both, because the sensor value never changes.
  This is not evidence that weekends have the same air. *(34 weekdays, 14 weekend days.)*
- *Context:* weekends have **37 % more visitors** (33 510 vs 24 473 per day) at similar temperatures
  (8.1 vs 9.1 °C). *(Same 34 + 14 days.)*

![Weekend vs weekday](charts/2_weekend_vs_weekday.png)

## 3. How did things change over the period?

- **Visitors rose every week**, from 23 020 to 31 062 per day (week of 4 April → week of 9 May, **+35 %**).
  *(6 full weeks = 42 days.)*
- **It got warmer, but not in step:** 7.7 → 13.6 °C over the same weeks, yet it cooled to 5.2 °C in mid-April
  while visitors kept rising, and weekends were cooler than weekdays but busier. Overall busier days are only
  moderately warmer (correlation 0.40 of a possible 1). *(48 days.)*
- **Air quality stayed flat** at 28.43 µg/m³. *(48 days.)*
- The first week has 5 days; the last point (16 May) is **one Monday**, so its lower value is not a drop.

![Weekly trend](charts/3_weekly_trend.png)

## Limits

- **Correlation is not causation:** visitors and temperature rose together, but Easter, the May holidays and
  the season may drive both.
- **Constant sensor:** no conclusion about pollution and visitors is possible without a sensor that varies.
- **Incomplete days:** 3 days have fewer than 20 measured hours (30 March 10 h, 20 April 19 h, 16 May 12 h);
  they are included and hatched in chart 1, and their weather averages cover only part of the day.
- **Short period:** one spring of 48 days; no seasonal or yearly patterns.

*Reproduce:* `python analysis/run_queries.py --verify`, then `python analysis/make_charts.py`. Every number
here is in `analysis/results/*.csv` or printed by `make_charts.py`.
