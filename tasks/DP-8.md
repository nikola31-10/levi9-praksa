# DP-8: Gold table `city_daily`

**Role:** Data Engineer
**Branch:** `feature/DP-8-gold` (from `develop`)
**Depends on:** DP-6 and DP-7 (silver `pollution`, `weather`, `tourist` in `nikola_lviv`, 48 dates each)

## Goal

Combine all sources into one table ready for analysis: one row = one city, one day.

## What to do

- The gold table schema and the metric definitions are below, under **Gold schema**. Follow them exactly
  (column names, order and types), because in DP-13 the tables of all cities will be combined.
- Build a Lambda that combines the silver pollution, weather and tourist data by city and date.
- Compute the metrics and save the table in `gold/` with `wr.s3.to_parquet`, as in DP-6. This puts the table
  in the Glue catalog right away.
- In Athena run `SELECT * FROM dp_nikola.city_daily ORDER BY date` and check: **48 rows, one per date**.
- Open a PR, move the card to the Code review list and tell the mentor. The PR is merged only after the
  mentor approves.

## Gold schema (contract for DP-13)

Table **`city_daily`** in the Glue database **`dp_nikola`**, Parquet in `s3://<our bucket>/gold/city_daily/`,
**no partitions**, written with `mode="overwrite"`. One row = one city and one **local** day. The columns
come in exactly this order, with these names and types (set through `dtype` in `wr.s3.to_parquet`):

| # | Column | Type | Definition |
|---|---|---|---|
| 1 | `city` | string | city name as in the Tourist API (`Beograd`, `Novi Sad`, `Iași`, `Kyiv`, `Lviv`), in **NFC** form |
| 2 | `country` | string | `Serbia`, `Romania` or `Ukraine` |
| 3 | `station_id` | bigint | station ID |
| 4 | `date` | date | local date of the city |
| 5 | `pm25_avg` | double | mean of the hourly `measurement_pm25Atmo` values, µg/m³ |
| 6 | `pm10_avg` | double | mean of the hourly `measurement_pm100Atmo` values (that is PM10; `measurement_pm10Atmo` is PM1.0 and is empty) |
| 7 | `pm25_max` | double | highest hourly PM2.5 value of the day |
| 8 | `pm25_above_who` | boolean | `pm25_avg > 15` (WHO 2021 daily guideline) |
| 9 | `temperature_avg` | double | °C |
| 10 | `humidity_avg` | double | % |
| 11 | `wind_speed_avg` | double | km/h, as in the silver layer |
| 12 | `hours_measured` | bigint | number of unique hourly pollution measurements that day |
| 13 | `is_complete_day` | boolean | `hours_measured >= 20` |
| 14 | `tourists` | bigint | `estimated_no_people` from the tourist data, NULL if there is none |
| 15 | `exposure_index` | double | `tourists × pm25_avg`, NULL if either of them is NULL |

**Our values:** `city = 'Lviv'`, `country = 'Ukraine'`, `station_id = 1979`, time zone `Europe/Kyiv`,
Glue database `dp_nikola`.

## Calculation rules (the same numbers for everyone are a condition for DP-13)

- **Local day:** convert the measurement time in UTC to the city's time zone, then take the date.
  Beograd and Novi Sad: `Europe/Belgrade`; Iași: `Europe/Bucharest`; Kyiv and Lviv: `Europe/Kyiv`.
- **Every measurement counts once before averaging.** Weather can have several rows for the same time with
  different values; keep the last one written. If silver already does this, do not do it again.
- **Aggregate pollution and weather per day separately, then join them on date.** Add tourist by city and
  date so that the row exists even when there is no tourist data.
- **Only dates from 2022-03-30 to 2022-05-16**, i.e. 48 rows.
- **Incomplete days stay in the table;** `is_complete_day` tells the analyst whether to use them.
- **Averages skip empty values. No rounding in the gold layer.**

## Glossary

- **Gold layer:** data ready for use: joined, computed and easy to query.
- **Schema:** the list of a table's columns and their types.
- **Metric:** a number that measures something, e.g. average pollution per day.
- **Join:** connecting two tables on a common column.
- **Glue catalog:** the list of tables that tells Athena where the files are and which columns they have.

## Known facts (checked before the plan)

- Silver (DP-6/DP-7, `docs/data-profile.md` §6): `nikola_lviv.pollution` and `nikola_lviv.weather` have 1031
  rows each (one per hour, already deduplicated — weather keeps the latest delivery), partition `date` =
  **Lviv local date** (`Europe/Kyiv`), 48 dates `2022-03-30` – `2022-05-16`. `nikola_lviv.tourist` has 240 rows
  (5 cities × 48 dates). Silver column names: `pm2_5` (= `measurement_pm25Atmo`), `pm10`
  (= `measurement_pm100Atmo`), `temperature`, `humidity` (bigint), `wind_speed_kmh`, `time_nano`, `location`.
- Pollution is constant (`pm2_5 = 28.43`, `pm10 = 40.4` in every row), so `pm25_avg = pm25_max = 28.43` and
  `pm25_above_who` is true every day (`docs/data-profile.md` §4.1).
- A full day has 22 hourly measurements; the first and last days (2022-03-30, 2022-05-16) are incomplete, and
  2022-04-20 misses one hour.

## Git and skills

- Branch `feature/DP-8-gold`; commit messages in English, starting with `DP-8:` (e.g. `DP-8: Add gold table`).
- PR to `develop`; it is not merged until the mentor approves.
- Cycle: `tasks/DP-8.md` → `/plan` → plan review → `/build` step by step (red → green for the metrics)
  → `security-and-hardening` pass → `/agent-skills:review` (report ready to post as a PR comment) → PR.
  On any unexpected error: `debugging-and-error-recovery`.
- `cdk deploy` only with explicit confirmation, after `cdk diff` (stop on `[-]`/`[~]` of resources that are not ours).
- The PR description includes the answer to the control question.

**Control question:** What does one row of the gold table represent?

## Acceptance criteria

- [x] A Lambda builds `gold/city_daily/` from silver pollution, weather and tourist with
      `wr.s3.to_parquet(dataset=True, mode="overwrite", database="dp_nikola", table="city_daily", dtype=...)`,
      no partitions.
- [x] The Glue table `dp_nikola.city_daily` has exactly the 15 columns of the gold schema, in that order, with
      those types.
- [x] The metrics follow the calculation rules (local day, each measurement once, separate daily aggregation,
      tourist left join, 2022-03-30 – 2022-05-16 only, incomplete days kept, nulls skipped, no rounding);
      unit tests cover every metric and the null cases.
- [x] Athena: `SELECT * FROM dp_nikola.city_daily ORDER BY date` returns 48 rows, one per date.
- [x] Least-privilege IAM for the gold Lambda; `cdk diff` touches only our resources.
- [x] `ruff check`, `ruff format --check` and `pytest` pass.
- [ ] Commit messages are `DP-8: ...`; the PR to `develop` is open with the review report and the control-question answer.
      *(Ticked in the first commit of the next ticket, once the PR is open.)*

## Decisions (confirmed before `/build`)

1. Our stack creates the Glue database `dp_nikola` (checked free on 2026-11-26; other interns use the same
   `dp_<name>` pattern) for the gold table only; silver stays in `nikola_lviv` and gold reads it straight from S3.
2. A date spine guarantees one row per date even without data (`hours_measured = 0`, NULL averages).
3. `pm25_above_who` is NULL when `pm25_avg` is NULL.
4. ~~A repeated measurement in silver stops the gold run before anything is written.~~ Dropped after the mentor
   review: silver guarantees uniqueness, so gold does not re-check it (see Result).

## Result

- New Lambda `GoldTransformFunction` (`src/gold_transform/`: pure `city_daily.py` + I/O `handler.py`, same pandas
  layer) and Glue database `dp_nikola`. `cdk diff` only added our resources (database, Lambda, role, policy, log
  group, output); nothing existing changed. IAM: read `silver/{pollution,weather,tourist}/*`, put/delete
  `gold/city_daily/*`, Glue `GetTable`/`CreateTable`/`UpdateTable`/`GetPartitions` on `dp_nikola` only (the exact
  calls awswrangler makes, traced with moto).
- First run (2026-11-26): 9 s, 340 MB of 512 MB, one `gold_summary` line at INFO: 48 rows, 48 dates,
  45 complete days, no day without pollution, weather or tourists.
- Athena: `SELECT * FROM dp_nikola.city_daily ORDER BY date` → **48 rows, one per date** (2022-03-30 –
  2022-05-16); Glue columns, order and types = the gold schema, no partitions. 2022-04-20 recomputed by hand from
  silver matches every column; over all 48 days `hours_measured` matches exactly, averages within 1.1e-14.
- Found on the way (documented in `docs/data-profile.md` §4.6–4.7): by Lviv local day the incomplete days have
  10 (03-30), 19 (04-20) and 12 (05-16) measurements; the DP-1 profile missed two of the three extra gaps on
  2022-04-20. No rounding → averages carry last-digit float noise (`28.429999999999993`); DP-13 comparisons need
  a tolerance (§8).
- Code review + security audit (independent agents, at `688cb83`): no critical/high findings. Fixed test-first —
  a whole-range absence of the city's tourist rows now fails the run before writing (it used to blank
  `tourists`/`exposure_index` in all 48 rows; single missing days still give NULL); a tourist row without a city
  name no longer crashes the run; new test that `dtype=GOLD_SCHEMA` reaches `wr.s3.to_parquet` (shown red with
  `dtype` removed); the log-content test only reads our module's records (botocore DEBUG timestamps such as
  `:15.000Z` made it flaky). Docs: §4.6 wording, destroy note in §8, `pyproject.toml` comment on the two
  `handler.py` files. Not changed: implausible values are range-checked in silver (§7), not again in gold;
  `s3:List*` on the bucket is the known DP-6 follow-up L4.
- Redeploy with the review fixes (confirmed): `cdk diff` changed only the `GoldTransformFunction` code
  (`Code.S3Key`). Rerun (2026-11-26): `gold_summary` at INFO (48 rows, 48 dates, 45 complete days, no day without
  a source), 0 warnings/errors, 8.8 s, 365 MB of 512 MB; Athena `SELECT * FROM dp_nikola.city_daily ORDER BY
  date` → 48 rows, 48 distinct dates.
- Mentor review of the PR: removed defensive code for cases that cannot happen in this project, with its tests —
  the foreign-`location` check (and the `CITY_LOCATION` variable of the gold Lambda), the `STATION_ID` format
  validation (now plain `int(os.environ["STATION_ID"])`, set by our own stack), the repeated-measurement /
  repeated-tourist-day checks (silver guarantees uniqueness) and `na_action="ignore"` for a tourist row without a
  city. Kept, as asked: the empty-range checks (`check_rows_in_range`), including the whole-range tourist check.
- Redeploy after the mentor review (confirmed, `75c7c38`): `cdk diff` changed only `GoldTransformFunction` (its
  `Code.S3Key` and the removed `CITY_LOCATION` variable); no other resource or IAM change. Rerun (2026-11-27):
  `gold_summary` at INFO (48 rows, 48 dates, 45 complete days, no day without a source), 0 warnings/errors,
  10.6 s, 365 MB of 512 MB; Athena `SELECT * FROM dp_nikola.city_daily ORDER BY date` → 48 rows, 48 distinct
  dates (2022-03-30 – 2022-05-16).
