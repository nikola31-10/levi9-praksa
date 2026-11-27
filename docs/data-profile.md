# Data profile — Lviv

Profile of the data sources for the location **Lviv** (`1979 - Zelena 27, Lviv, Ukraine`).

| Source | Location |
|---|---|
| Pollution | `s3://levi9-praksa-2026-data/pollution/1979 - Zelena 27, Lviv, Ukraine/` |
| Weather | `s3://levi9-praksa-2026-data/weather/1979 - Zelena 27, Lviv, Ukraine/` |
| Tourist estimation API | `GET https://c4frojrhvq24ycydp5s2xxiytq0qjzop.lambda-url.eu-north-1.on.aws/?date=YYYY-MM-DD` |

**Scope of the analysis:** **all** Lviv files were analysed (2059 pollution + 2060 weather, downloaded
with `aws s3 sync` into `data/full/`, which is in `.gitignore`), not just the sample in `data/raw/`.
The Tourist API was called for every day in the range of the S3 data (2022-03-30 – 2022-05-16, 48 days)
plus a few edge cases.

> Lviv exists only in `pollution/` and `weather/`. The prefixes `pollution-reduced/` and `sensor/` in
> the same bucket do **not** contain Lviv.

---

## 1. Format

### Pollution and weather (S3)

- Path: `<dataset>/<location>/<DD-MM-YYYY>/levi9-hack9-<dataset>-firehose-2-<YYYY-MM-DD-HH-MM-SS>-<uuid>`
  - the day folder is in `DD-MM-YYYY` format → lexicographic sorting is **not** chronological;
  - the timestamp in the file name is the Kinesis Firehose delivery time (UTC), not the measurement time.
- The file has **no extension**, but it is **CSV** (UTF-8, separator `,`, strings containing a comma are
  quoted).
- Each file = **1 header row + exactly 1 data row** (checked on all 4119 files).
- The header is identical in all files of a dataset (1 schema variant).
- Size: ~277 B (pollution), ~390 B (weather); ~570 KB / ~809 KB in total.

### Tourist estimation API

- HTTP `GET`, query parameter `date` (mandatory, `YYYY-MM-DD`).
- Authentication: `Authorization: Bearer <token>`; the token is a plain string in AWS Secrets Manager
  (`tourist_estimate_token`, region `eu-north-1`).
- Response: a **JSON object**:

```json
{
  "for_date": "2022-04-01",
  "info": [
    {"name": "Beograd",  "estimated_no_people": 38143},
    {"name": "Novi Sad", "estimated_no_people": 18989},
    {"name": "Iași",     "estimated_no_people": 12369},
    {"name": "Kyiv",     "estimated_no_people": 30714},
    {"name": "Lviv",     "estimated_no_people": 19709}
  ]
}
```

- Errors: `400 {"message": "Parameter 'date' is required, format YYYY-MM-DD"}` for a wrong/empty date;
  `503 {"message": "Service temporarily unavailable, try again"}` at random (see §4).
- **In the data lake (DP-5):** the raw response (all 5 cities, bytes unchanged) for each of the 48 days
  is in `bronze/tourist/YYYY-MM-DD.json` (Lambda `BronzeTouristFunction`, backfill
  `src/backfill_tourist.py`; since DP-9 the daily 06:00 UTC schedule runs its catch-up, which fetches every
  source pollution date that has no file yet). Lviv in bronze: 18 412 – 43 348, mean 27 109 (same as above).
  **In silver (DP-7):** one row per city and day in `nikola_lviv.tourist` (§6, quality checks §7).
  **In gold (DP-8):** the Lviv count is the `tourists` column of `dp_nikola.city_daily` (§8).

---

## 2. Columns / fields and types

All values in the CSV are text; the types below are the real types determined from all values.
For the cleaned, typed version see §6 (silver).

### Common columns (pollution and weather)

| Column | Type | Example | Note |
|---|---|---|---|
| `name` | string | `1979 - Zelena 27, Lviv, Ukraine` | `<sensor_id> - <address>`; constant |
| `time_nano` | int64 | `1648771620000000000` | Unix epoch in **nanoseconds, UTC** |
| `time_date` | string → datetime | `2022-04-01 02:07:00` | `YYYY-MM-DD HH:MM:SS`, **no zone, UTC+2** (see §3) |
| `location_latitude` | float | `49.833325` | constant |
| `location_longitude` | float | `24.039184` | constant |
| `location_name` | string | `Zelena 27, Lviv, Ukraine` | constant; city = second-to-last comma-separated part |

### Pollution — additional columns

| Column | Type | Values (all 2059 rows) | Note |
|---|---|---|---|
| `measurement_pm10Atmo` | float (nullable) | always the string `"None"` | 100 % empty |
| `measurement_pm25Atmo` | float | always `28.43` | constant |
| `measurement_pm100Atmo` | float | always `40.4` | constant |

> The naming follows the Plantower/PurpleAir convention: `pm10` = **PM1.0**, `pm25` = **PM2.5**,
> `pm100` = **PM10**. It is easy to confuse `pm10Atmo` (PM1.0) with PM10.
> The unit is probably µg/m³ (not stated in the data).

### Weather — additional columns

| Column | Type | Min | Max | Mean | Assumed unit |
|---|---|---|---|---|---|
| `weather_temperature` | float | -4.31 | 25.32 | 8.78 | °C |
| `weather_feelsLike` | float | -10.18 | 25.34 | 6.89 | °C |
| `weather_pressure` | int | 993 | 1027 | 1014.67 | hPa |
| `weather_humidity` | int | 37 | 99 | 74.27 | % |
| `weather_dewPoint` | float | -7.72 | 15.94 | 4.15 | °C |
| `weather_clouds` | int | 0 | 100 | 71.91 | % |
| `weather_windSpeed` | float | 0.03 | 10.71 | 3.62 | m/s |
| `weather_windDeg` | int | 0 | 360 | 194.99 | ° |
| `weather_windGust` | float | 0.4 | 18.12 | 5.86 | m/s |

No weather column has empty or non-numeric values; all ranges are physically plausible for
April–May in Lviv.

### Tourist estimation API

| Field | Type | Note |
|---|---|---|
| `for_date` | string (`YYYY-MM-DD`) | always equal to the requested `date` |
| `info` | array of objects | always 5 elements, no duplicate names |
| `info[].name` | string | `Beograd`, `Novi Sad`, `Iași`, `Kyiv`, `Lviv` (UTF-8, `ș`) |
| `info[].estimated_no_people` | int | always > 0; Lviv: 18 412 – 43 348, mean ≈ 27 109 |

---

## 3. Time column and frequency

### Pollution and weather

- The source of truth for time is **`time_nano` (UTC)**.
- `time_date` = `time_nano` **+ 2 h** in all 4119 rows. This is not Lviv local time
  (Ukraine has been on EEST = **UTC+3** since 2022-03-27), but a fixed UTC+2 (probably CEST).
  The date in the S3 folder name matches the date in `time_date` (0 mismatches).
- **Measurements are hourly**, always at minute **:07** (UTC and local).
- **Files arrive every ~30 min** (Firehose deliveries at ~HH:20 and ~HH:50 UTC), so every measured hour
  arrives in **two files** (~14 min and ~44 min after the measurement) → ~2 files/hour.
- Range: `2022-03-30 13:07` – `2022-05-16 12:07` (`time_date`), 48 folders/days,
  **1031 unique hours** in both datasets.
- A full day has **22**, not 24 measurements (see §4 — 2 hours are missing every night).

### Tourist estimation API

- Granularity: **one number per day per city** (`for_date`).
- The response is deterministic (same date → same response on repeated calls).
- It is not stated in which time zone the "day" is computed; the assumption is the local calendar day.

---

## 4. Observed issues

### Pollution

1. **The sensor is "frozen" — all values are constant.** In all 2059 rows:
   `pm10Atmo = None`, `pm25Atmo = 28.43`, `pm100Atmo = 40.4`. This data carries no information about how
   pollution changes over time; correlating it with weather/tourists is meaningless until this is
   clarified with the mentors (broken sensor? replace with another location?).
2. **`measurement_pm10Atmo` is 100 % empty** — as the string `"None"` (a Python repr), not an empty
   field. On load it must be mapped to `NaN`/`null` (silver does this, see §6).
3. **Duplicates:** 1028 hours appear in two files; the pairs are **fully identical**
   → safe to deduplicate by `time_nano`.

### Weather

4. **"Duplicates" with different values:** 1029 hours have two rows with the **same**
   `time_nano`/`time_date`, but in 1028 pairs the values **differ** (e.g. temperature
   5.68 vs 6.02 for `2022-04-01 02:07`). Only 1 pair is identical. The second delivery (~:50) seems to
   carry fresher weather data with the old timestamp.
   **Decision (DP-6):** keep the latest delivery per `time_nano` (ordered by the timestamp in the file
   name).

### Both datasets

5. **2 hours are missing every night:** `time_date` hours `00` and `01` (UTC 22:07 and 23:07,
   Lviv 01:07 and 02:07) do not exist on any day (47 nights → 94 missing hours).
6. **Additional gaps on 2022-04-20** (corrected in DP-8 from the silver tables; the DP-1 profile listed
   only the first one): three hours in total are missing in both datasets — UTC 12:07, 19:07 and 20:07
   (`time_date` 14:07, 21:07, 22:07; Lviv 15:07, 22:07, 23:07). Together with the nightly gaps that is
   97 missing hours in the range. `2022-04-20 15:07` and `2022-04-20 23:07` (`time_date`) have only one
   delivery. Pollution for `2022-05-16 12:07` has only one delivery (hence 2059 vs 2060 files).
7. **Measurements per Lviv local day** (the silver/gold `date`): a full day has **22**; 45 of the 48
   days are full. Incomplete: **2022-03-30 = 10** (from Lviv 14:07; the 21:07 UTC measurement already
   belongs to 31 March in Lviv), **2022-04-20 = 19** (item 6) and **2022-05-16 = 12** (until Lviv 15:07,
   including the 21:07 UTC measurement of 15 May). Counted by `time_date` (UTC+2) the first and last
   days would have 11 each — that is not the local day.
8. **Time zone:** `time_date` has no zone marker and is not Lviv local time (UTC+2 instead of
   UTC+3) → do not use `time_date` directly for local analyses (day of week, time of day).
9. Empty fields: there are no empty strings in any column; the only "empty" value is `"None"`
   from item 2.

### Tourist estimation API

10. **Random `503`** (~15 % of calls: 8 of 48 during profiling) → retry with backoff is mandatory
    (implemented in `src/download_sample.py` and in `src/bronze_tourist/handler.py`:
    4 attempts, 1/2/4 s; during the DP-5 backfill `503` happened 5 times, all covered by the retry).
11. **No validation of the date range:** the API returns estimates for `2021-01-01` and `2030-01-01` too
    → the data is synthetic/modelled; the API cannot be relied on to report "no data".
12. **Wrong date format** (`01-04-2022`, empty string) → `400`. Note: S3 folders are
    `DD-MM-YYYY`, the API expects `YYYY-MM-DD`.
13. **City names differ from S3:** the API uses `Lviv`, S3 `1979 - Zelena 27, Lviv, Ukraine`;
    `Iași` contains a diacritic (it crashes printing on the Windows console without UTF-8). Amsterdam
    exists in S3 `weather/` but **not** in the API (irrelevant for Lviv).
14. Values are as expected: no zeros, negatives or duplicates. For Lviv the peaks are on weekends and
    holidays — max 43 348 on `2022-04-24` (Orthodox Easter), 43 136 on `2022-05-01`.

---

## 5. Proposed join of the sources (Lviv)

```
pollution (hour) ──┐
                   ├─ JOIN on (location, time_nano) ──► hourly (hour) ──┐
weather   (hour) ──┘                                                     ├─ JOIN on (city, local date) ──► final
                                                     tourist API (day) ──┘
```

1. **Load and clean** — done in the silver layer (DP-6, §6):
   - `measured_at = to_datetime(time_nano, unit="ns", utc=True)` — the only reliable timestamp.
   - `"None"` → `null` in `measurement_pm10Atmo` (silver `pm1_0`).
   - Deduplication by `(location, time_nano)`, keeping the latest delivery (largest timestamp from the
     file name); for pollution any row would do (they are identical).
2. **Pollution ⨝ weather** (hour, 1:1)
   - Key: `location` + `time_nano`. Both datasets have the same 1031 timestamps, so after deduplication
     the join is 1:1 without losing rows.
   - Gaps (night hours, 2022-04-20 14:07) stay gaps — do not interpolate without agreement.
3. **City key**
   - Extract the city from `location_name`: `"Zelena 27, Lviv, Ukraine".split(", ")[-2]` → `Lviv`,
     or keep a small mapping table `name → city` (recommended, because of the other cities and
     diacritics, e.g. `Iași`).
4. **Hourly ⨝ Tourist API** (day, N:1)
   - The **Lviv local date** is the silver partition column `date`
     (`measured_at.tz_convert("Europe/Kyiv").date()`, same format as `for_date`).
   - Key: `city == info[].name` and `date == for_date`.
   - One daily tourist number is attached to all (≤ 22) hourly rows of that day; alternatively, first
     aggregate the hourly data per day (e.g. mean/min/max), then join 1:1.
5. **Differences in granularity and date format — watch out**
   - S3 folder `DD-MM-YYYY` ≠ API `YYYY-MM-DD` ≠ `time_date` `YYYY-MM-DD HH:MM:SS`.
   - The date from `time_date`/the folder (UTC+2) and the Lviv local date (UTC+3) differ only for the
     measurement at **UTC 21:07** (`time_date` 23:07, while in Lviv it is already 00:07 of the next day).
     That is why one convention must be chosen — the Lviv local date (used by silver).
   - The API returns all 5 cities in one call → the whole range needs 48 calls (one per day), not one
     per city; the response is deterministic, so it is cached (`bronze/tourist/`).

---

## 6. Silver layer (DP-6, DP-7)

Built by the Lambda `SilverTransformFunction` (`src/silver_transform/`) from all bronze files;
every run rebuilds all three tables (`mode="overwrite"`, idempotent). Written with `wr.s3.to_parquet` as
Parquet partitioned by `date`, and registered in the Glue database **`nikola_lviv`** in the same call,
so the tables are queryable in Athena right away. Every table passes the data quality checks of §7 first.

| Table | Path | Rows | Partitions |
|---|---|---|---|
| `nikola_lviv.pollution` | `silver/pollution/date=YYYY-MM-DD/*.parquet` | 1031 (from 2059 files) | 48 (`2022-03-30` – `2022-05-16`) |
| `nikola_lviv.weather` | `silver/weather/date=YYYY-MM-DD/*.parquet` | 1031 (from 2060 files) | 48 |
| `nikola_lviv.tourist` | `silver/tourist/date=YYYY-MM-DD/*.parquet` | 240 (from 48 files: 5 cities × 48 days) | 48 |

Verified in Athena after the first run: `count(*) = count(DISTINCT time_nano) = 1031` in both tables,
48 distinct `date` values, `pm1_0` null in all 1031 rows, and a weather row compared by hand with bronze
(2022-05-08 00:07 UTC, later delivery: 0.56 m/s → 2.016 km/h, gust 0.8 m/s → 2.88 km/h).
After DP-7: `tourist` has 240 rows, 48 dates, 5 cities and `count(DISTINCT city, date) = 240`; Lviv
18 412 – 43 348 (mean 27 109, 43 348 on 2022-04-24), the same as the API profile; all 48 Lviv dates of
`weather` find their tourist row (`t.date = w.date AND t.city = 'Lviv'`).

### Schema — pollution and weather

| Column | Glue/Athena type | From bronze | Note |
|---|---|---|---|
| `location` | string | `name` | sensor id + address |
| `location_name` | string | `location_name` | |
| `latitude`, `longitude` | double | `location_latitude`, `location_longitude` | |
| `time_nano` | bigint | `time_nano` | epoch ns, UTC; join key |
| `measured_at` | timestamp | `time_nano` | UTC; the Parquet file stores `timestamp[ns]` without a zone marker, so always read it as UTC |
| `measured_at_iso` | string | `time_nano` | ISO 8601 in UTC, e.g. `2022-04-01T00:07:00Z` |
| `pm1_0`, `pm2_5`, `pm10` | double | `measurement_pm10Atmo`, `pm25Atmo`, `pm100Atmo` | pollution only; `"None"` → null |
| `temperature`, `feels_like`, `dew_point` | double | `weather_temperature`, `feelsLike`, `dewPoint` | weather only, °C |
| `pressure`, `humidity`, `clouds`, `wind_deg` | bigint | `weather_pressure`, `humidity`, `clouds`, `windDeg` | weather only |
| `wind_speed_kmh`, `wind_gust_kmh` | double | `weather_windSpeed`, `windGust` | weather only; m/s × 3.6 |
| `date` | date (partition) | `time_nano` | **Lviv local date** (`Europe/Kyiv`); matches tourist `for_date` |

`time_date` (fixed UTC+2) is dropped.

### Schema — tourist (DP-7)

| Column | Glue/Athena type | From bronze | Note |
|---|---|---|---|
| `city` | string | `info[].name` | all 5 cities (gold picks Lviv); whitespace trimmed; UTF-8 (`Iași`) |
| `estimated_no_people` | bigint | `info[].estimated_no_people` | ≥ 0 |
| `date` | date (partition) | file name `YYYY-MM-DD.json` (= `for_date`) | the day the estimate is for; joins `pollution`/`weather` `date` |

One row = one city on one day.

**Known limitations:** `mode="overwrite"` first deletes `silver/<dataset>/` and then writes, so a run that
fails in between leaves the table empty or partial until the next run (silver is always rebuildable from
bronze, and old versions remain in the versioned bucket). Runs never overlap (reserved concurrency 1; a
second invoke is throttled). A pollution/weather bronze object over 64 KiB fails the run before it is read
(real files are ~0.3–0.4 KB); a tourist file over 64 KiB is skipped (§7). Every run leaves noncurrent
versions behind (no lifecycle rule yet — follow-up).

---

## 7. Data quality (DP-7)

Every silver table is checked before it is written. **Bad rows are dropped and counted, not fixed by
guessing**; contract problems still stop the run. Pure, unit-tested code: `src/silver_transform/quality.py`
(shared checks and `QualityReport`), `transforms.py` (pollution, weather), `tourist.py` (tourist).

### Drop, fix or fail

| Situation | Action |
|---|---|
| The correct value is known without guessing: `"None"` in `pm1_0`, units (m/s → km/h), whitespace around a city name, identical duplicates, weather duplicates (agreed rule: latest delivery) | **fix** (keep the row) |
| The true value is unknown: empty, unparseable, physically impossible value, conflicting tourist duplicates | **drop** the row and count it |
| A tourist file that is not a tourist response (not UTF-8 JSON, no `info` list of objects, over 64 KiB, no `YYYY-MM-DD` in the key), lies in a sub-folder of `bronze/tourist/`, or cannot be fetched (S3 error) | **skip** the file, count it in `files_rejected`, log its key |
| The source changed: empty bronze prefix, unknown or fully missing CSV column, unreadable/oversized CSV file, **no valid row left** | **fail** the run before writing (the previous silver table stays) |

### Rules (drop reasons)

Checks run in this order and each dropped row is counted once, under its first failed reason.

| Reason | pollution | weather | tourist |
|---|---|---|---|
| `empty` | any column except `pm1_0` missing, blank or `"None"` (`pm1_0` may only be `"None"`; blank there is `non_numeric`) | any column missing, blank or `"None"` | `name`, count or `for_date` missing/blank |
| `non_numeric` | not a finite number (`"abc"`, `"nan"`, `"inf"`) | same; int columns (`pressure`, `humidity`, `clouds`, `wind_deg`, `time_nano`) must be whole and fit int64 | — |
| `invalid_type` | — | — | `name` not valid printable text of ≤ 100 characters (lone surrogates, control and bidi characters); count not a JSON integer (bool, float, text) or outside int64 |
| `date_mismatch` | — | — | `for_date` ≠ date in the file name |
| `out_of_range` | `pm*` ∉ [0, 1000]; latitude ∉ [-90, 90], longitude ∉ [-180, 180]; `time_nano` outside 2015-01-01 – 2100-01-01 (it sets the partition) | temperature, feels-like, dew point ∉ [-90, 60] °C; pressure ∉ [870, 1085] hPa; humidity, clouds ∉ [0, 100] %; wind direction ∉ [0, 360]; wind speed/gust < 0; lat/lon as pollution | count < 0 (0 is valid) |
| `conflicting_duplicate` | — | — | one city with different counts on one day: **all** its rows |
| `duplicate` | same `(location, time_nano)`: latest **valid** delivery kept (a bad latest delivery is dropped first, so the earlier one is used) | same | identical `(city, date, count)`: one kept |

The ranges are physical limits (world records), not "typical for Lviv": a value outside them is an error in
the source, not unusual weather. Duplicates are expected (every hour arrives in two files).

### Log line

One JSON line per table in the Lambda's CloudWatch log group (`SilverTransformLogs`), searchable with
Logs Insights (`filter event = "silver_quality"`). Counts and keys only, never row values. The level is
`INFO` when only duplicates were dropped and `WARNING` for any other reason or a rejected file. The Lambda
returns the same counts (plus `partitions`). Always `rows_in = rows_out + rows_dropped`.

```json
{"event": "silver_quality", "dataset": "weather", "files": 2060, "files_rejected": 0,
 "rows_in": 2060, "rows_out": 1031, "rows_dropped": 1029, "dropped": {"duplicate": 1029}}
```

A skipped file adds `{"event": "silver_rejected_file", "key": "...", "reason": "..."}` (WARNING).

### Results of the first DP-7 run (2026-11-25)

| Table | files | rows_in | rows_out | dropped |
|---|---|---|---|---|
| pollution | 2059 | 2059 | 1031 | `duplicate: 1028` |
| weather | 2060 | 2060 | 1031 | `duplicate: 1029` |
| tourist | 48 (0 rejected) | 240 | 240 | — |

No real row is bad today: only the expected duplicates are dropped. 81 s, 360 MB of 1024 MB.

---

## 8. Gold layer (DP-8)

Built by the Lambda `GoldTransformFunction` (`src/gold_transform/`) from the three silver tables, which it
reads straight from S3 (`wr.s3.read_parquet(dataset=True)`, no Glue/Athena call). Every run rebuilds the whole
table (`mode="overwrite"`, idempotent); run it after silver. Pure, unit-tested logic in `city_daily.py`; the
handler only reads, checks, logs and writes.

| Table | Path | Rows | Partitions |
|---|---|---|---|
| `dp_nikola.city_daily` | `gold/city_daily/<file>.parquet` | 48 (2022-03-30 – 2022-05-16) | none |

The Glue database `dp_nikola` (the `dp_<name>` name the ticket and DP-13 use) is created by our stack and
holds only the gold table; silver stays in `nikola_lviv`. `cdk destroy` drops the database and its table
entry (the Parquet files go with the bucket).

### Schema — the contract for DP-13

**One row = one city and one local day.** Names, order and Glue types are fixed: they are passed as `dtype` to
`wr.s3.to_parquet` from `city_daily.GOLD_SCHEMA`, and a test checks the registered Glue table against them.

| # | Column | Type | Lviv source / rule |
|---|---|---|---|
| 1 | `city` | string | `Lviv` (as in the Tourist API), NFC |
| 2 | `country` | string | `Ukraine` |
| 3 | `station_id` | bigint | `1979` (from `CITY_LOCATION` `1979 - Zelena 27, Lviv, Ukraine`) |
| 4 | `date` | date | Lviv local date (`Europe/Kyiv`) = the silver `date` partition |
| 5 | `pm25_avg` | double | mean of silver `pm2_5` (= `measurement_pm25Atmo`) that day |
| 6 | `pm10_avg` | double | mean of silver `pm10` (= `measurement_pm100Atmo`, PM10; **not** `pm10Atmo`, which is PM1.0) |
| 7 | `pm25_max` | double | max of silver `pm2_5` that day |
| 8 | `pm25_above_who` | boolean | `pm25_avg > 15` (WHO 2021 daily guideline, strictly greater); NULL if `pm25_avg` is NULL |
| 9 | `temperature_avg` | double | mean of silver `temperature`, °C |
| 10 | `humidity_avg` | double | mean of silver `humidity`, % |
| 11 | `wind_speed_avg` | double | mean of silver `wind_speed_kmh`, km/h |
| 12 | `hours_measured` | bigint | distinct pollution `time_nano` that day; 0 if none |
| 13 | `is_complete_day` | boolean | `hours_measured >= 20` (never NULL) |
| 14 | `tourists` | bigint | silver `tourist.estimated_no_people` for `city = 'Lviv'` (NFC match) that day; NULL if none |
| 15 | `exposure_index` | double | `tourists × pm25_avg`; NULL if either is NULL |

### Calculation rules

- **Local day:** silver already converts `time_nano` (UTC) to `Europe/Kyiv` and stores the local date as `date`,
  so gold groups by it directly.
- **Every measurement once:** silver keeps one row per hour (weather: the latest delivery) and one tourist count
  per city and day, so gold neither deduplicates again nor re-checks it.
- **Pollution and weather are aggregated per day separately, then joined on `date`; tourists are left-joined**
  by city and date, so the row exists without them.
- **Date spine:** exactly one row for every date from 2022-03-30 to 2022-05-16 (48), even if a day had no data
  at all (then `hours_measured = 0`, the averages are NULL); dates outside the range are dropped.
- **Incomplete days stay** (`is_complete_day = false`); averages skip NULLs; **nothing is rounded**.

### Checks and log line

The run fails **before writing** (the previous gold table stays) if a silver table has no files, `pollution` or
`weather` has no row in the date range, `tourist` has no row for the city in the range (a single day
without tourists is allowed and gives NULL). Guarantees silver already gives (one location per bucket prefix,
one row per measurement, one tourist count per city and day) are not checked again. One JSON line per run in `GoldTransformLogs` (counts only; `WARNING` if any day lacks a
source), also returned by the Lambda:

```json
{"event": "gold_summary", "table": "city_daily", "rows": 48, "dates": 48, "complete_days": 45,
 "days_without_pollution": 0, "days_without_weather": 0, "days_without_tourists": 0}
```

### Results of the first run (2026-11-26)

- 9 s, 340 MB of 512 MB; one Parquet file of 11 KB in `gold/city_daily/`, no partition folders.
- Athena: `SELECT * FROM dp_nikola.city_daily ORDER BY date` → **48 rows, 48 distinct dates**; Glue columns =
  the contract (Athena shows `string` as `varchar`), 0 partition keys; 45 complete days (incomplete: 2022-03-30
  = 10 h, 2022-04-20 = 19 h, 2022-05-16 = 12 h, §4.7); tourists on all 48 days.
- Values: pollution is constant (§4.1), so `pm25_avg = pm25_max ≈ 28.43`, `pm10_avg ≈ 40.4` and
  `pm25_above_who = true` every day — the exposure index only varies with the tourists (max 1 232 383.64 on
  2022-04-24, Orthodox Easter).
- Checked by hand against silver in Athena: 2022-04-20 matches in every column, and over all 48 days
  `hours_measured` matches exactly and the averages differ by at most 1.1e-14.

### Comparing gold numbers (DP-13)

There is no rounding, so floating-point averages carry their last-digit noise: pandas gives
`pm25_avg = 28.429999999999993` on most days (the mean of 22 × 28.43), and Athena's `avg()` over the same silver
rows can differ in the last digits (e.g. `40.4` vs `40.400000000000006`). **Compare gold values with a
tolerance** (e.g. `abs(a - b) < 1e-9`), never with `=`; flags (`pm25_above_who`, `is_complete_day`) and
counts (`hours_measured`, `tourists`) are exact.
