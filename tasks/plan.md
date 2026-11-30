# DP-11 plan: Analysis of the gold table

Source spec: `tasks/DP-11.md`. Task list: `tasks/todo.md`.
The DP-9 plan is in git history (`git show c13145b:tasks/plan.md`); DP-10 had no plan file.

## Overview

Read-only analysis of `dp_nikola.city_daily` (48 rows, one per Lviv local day, 2022-03-30 – 2022-05-16) in
Athena. Three questions, one SQL file each, plus one data-check query that runs first. A small Python runner
executes the SQL in Athena and saves the results as CSV; a second script draws the charts from those CSVs; the
report is written by hand from the checked numbers. No change to `infra/`, `src/` or the data, no deploy.

## What the data looks like (checked in Athena before planning, 2026-11-30)

| Column | Over the 48 days |
|---|---|
| `pm25_avg`, `pm25_max` | **28.43 every day** (std 0) — above the WHO daily guideline of 15 every day |
| `pm10_avg` | **40.4 every day** (std 0) |
| `tourists` | 18 412 – 43 348, mean 27 109 |
| `temperature_avg` | −0.07 – 18.08 °C, mean 8.8 |
| `humidity_avg` / `wind_speed_avg` | 57 – 97 % / 3.5 – 28.2 km/h |
| `hours_measured` | 22 on 45 days; 10 (03-30), 19 (04-20), 12 (05-16) → 3 incomplete days |

**The pollution values are constant** (`docs/data-profile.md` §4.1: the Lviv sensor delivers the same reading
every hour). Consequences the report must say plainly, not hide:

- **Q1:** the top visitor days had exactly the same PM2.5/PM10 as every other day; the data cannot show any link
  between visitors and pollution (in either direction).
- **Q2:** weekend and weekday pollution are identical *by construction*; "no difference" here is a property of
  the sensor feed, not evidence that traffic or visitors don't affect the air. To still give the reader a useful
  weekend comparison, Q2 also shows tourists and weather by day type (clearly labelled as context).
- **Q3:** only tourists and weather change over time; pollution is a flat line.

## Definitions (fixed before running the queries)

- **Weekend** = Saturday and Sunday of the Lviv local `date` (Trino `day_of_week(date) IN (6, 7)`, ISO:
  Monday = 1). Holidays (e.g. Orthodox Easter 2022-04-24, 1 May) are **not** reclassified; they can be named as
  context only.
- **Day counts:** every result carries the number of days it is based on (`COUNT(*) AS days`).
- **Incomplete days** (`is_complete_day = false`, 3 days) are kept — their tourist counts are full-day API
  values and pollution is constant — but every query shows `is_complete_day`/`hours_measured` so the reader can
  see them, and the data-check query reports how many there are.
- **Trend period:** ISO week (`date_trunc('week', date)`, starts Monday). The first (03-30 – 04-03, 5 days) and
  last (05-16, 1 day) weeks are partial; their day count is shown and the report says so.
- No rounding in SQL (gold has none, `docs/data-profile.md` §8); rounding only in the report text and charts.

## Files

```
analysis/
  00_data_check.sql            row count, distinct dates, date range, NULL counts, complete days,
                               distinct pm25/pm10 values (proves the "constant" claim)
  01_top_visitor_days.sql      Q1: top 10 days by tourists + pollution, WHO flag, weather, completeness,
                               weekday name, and the 48-day averages next to them for comparison
  02_weekend_vs_weekday.sql    Q2: per day type — days, avg/min/max PM2.5 and PM10, days above WHO,
                               plus avg tourists / temperature as context
  03_weekly_trend.sql          Q3: per ISO week — days, avg tourists, avg PM2.5/PM10, avg temperature,
                               humidity, wind
  run_queries.py               runs every *.sql in Athena, prints sample rows, saves results/<name>.csv
  make_charts.py               draws 3 PNG charts into charts/ from results/*.csv
  requirements.txt             matplotlib (pinned); everything else is already in the root .venv
  results/*.csv                query outputs (small, no account data) — committed so the report is reproducible
  charts/*.png                 the 3 charts used by the report
  report.md                    one-page report for a non-technical reader
```

**Athena without touching `primary`:** `run_queries.py` reads the bucket name from the `NikolaDataLakeStack`
output `DataLakeBucketName` at runtime (CloudFormation `describe-stacks`) and passes
`s3_output = s3://<bucket>/athena-results/` per query (`wr.athena.read_sql_query(..., ctas_approach=False)`),
so no workgroup setting changes and nothing account-specific is committed. `ctas_approach=False` means no
temporary tables are created in `dp_nikola`. Profile via `AWS_PROFILE`.

## Verification steps (before the report is written)

1. **Data check** (`00`): 48 rows, 48 distinct dates, 2022-03-30 – 2022-05-16, 0 NULLs in the used columns,
   3 incomplete days, exactly one distinct value for `pm25_avg` and `pm10_avg`. Any deviation → stop.
2. **Independent recomputation:** `run_queries.py --verify` also loads the whole table (`SELECT *`) and recomputes
   Q1–Q3 in pandas (own weekday and ISO-week logic); every Athena number must match within `1e-9`
   (`docs/data-profile.md` §8), counts exactly. Prints `OK`/the differences.
3. **Day counts add up:** Q2 weekend + weekday days = 48; Q3 sum of week days = 48; weekend days checked
   against a calendar (2022-04-02/03, 09/10, 16/17, 23/24, 30, 05-01, 07/08, 14/15 → 14 days).
4. **Sample rows shown to the user** for every query → **Checkpoint A: the user checks them by hand** (e.g. the
   top day 2022-04-24 = 43 348 tourists, a Sunday). Only then the charts and the report.
5. **Report check:** every conclusion names its number of days; the "correlation ≠ causation" note is there;
   every number in the text exists in `results/*.csv`; fits on one page (≈ 400–500 words + 3 charts).

## Tasks

- [ ] **1. Plan + todo** (`DP-11: Add DP-11 plan`).
- [ ] **2. SQL + runner:** `00`–`03`, `run_queries.py` (with `--verify`), run against Athena, results saved.
      `ruff check .`, `ruff format --check .`, `pytest` (`DP-11: Add Athena queries for the analysis`).
- [ ] **Checkpoint A:** sample rows of every query + the verify output shown to the user; wait for approval.
- [ ] **3. Charts** (`dataviz` skill): (1) daily tourists with weekends shaded and the top days marked, PM2.5
      against the WHO line below it; (2) weekend vs weekday — tourists and PM2.5 side by side with day counts;
      (3) weekly trend — tourists and temperature per week with day counts. `make_charts.py` +
      `requirements.txt` (`DP-11: Add analysis charts`).
- [ ] **4. Report** `analysis/report.md` (one page, three answers, day counts, data limitations, correlation ≠
      causation) (`DP-11: Add analysis report`).
- [ ] **Checkpoint B:** report reviewed with the user.
- [ ] **5. Docs:** `README.md` / `CLAUDE.md` mention `analysis/` and how to rerun it
      (`DP-11: Update docs after analysis`).
- [ ] **6.** `/agent-skills:review` (+ security-and-hardening pass: no bucket name/account ID in committed files)
      → report in `tasks/DP-11.md`. **No PR until the user says so.**

## Risks

| Risk | Mitigation |
|---|---|
| Reader concludes "visitors don't affect pollution" | Report states the sensor values are constant, so the data can't answer that |
| Bucket name / account ID leaks into committed CSV or SQL | Bucket only resolved at runtime; review greps the diff |
| Daily schedule rebuilds gold during the analysis | Gold is idempotent (same 48 rows); `00` re-checks before each run |
| `day_of_week` / week start differ between Athena and pandas | `--verify` recomputes both independently |
