# DP-7: Silver tourist table and data quality checks

**Role:** Data Engineer
**Branch:** `feature/DP-7-silver-tourist-kvalitet` (from `develop`)
**Depends on:** DP-5 (`bronze/tourist/` has 48 files), DP-6 (silver pollution/weather Lambda and Glue database)

## Goal

Move the tourist data into silver and add data quality checks, so that bad data does not travel further.

## What to do

- Turn the JSON files from `bronze/tourist/` into a table where one row = city + day and save it to
  `silver/tourist/` with `wr.s3.to_parquet`, the same way as in DP-6.
- For all three sources (pollution, weather, tourist) add checks for: empty values, values that make no
  sense (e.g. a negative number of visitors) and duplicates.
- Drop bad rows, and log how many rows came in, how many went out and how many were dropped.
- Write a test with at least one deliberately bad row for each source.

## Glossary

- **Data quality:** checking that data makes sense before you use it.
- **Log:** a record of what a program did. For a Lambda you see it in CloudWatch.
- **CloudWatch:** the AWS service that stores the logs and metrics of services.

## Known facts (checked before the plan)

- **Tourist bronze** (`docs/data-profile.md` §1, §2, §4): `bronze/tourist/YYYY-MM-DD.json`, 48 files
  (2022-03-30 – 2022-05-16), each the unchanged API response
  `{"for_date": "YYYY-MM-DD", "info": [{"name": str, "estimated_no_people": int}, ...]}` with 5 cities
  (`Beograd`, `Novi Sad`, `Iași`, `Kyiv`, `Lviv`). Today: no zeros, negatives, duplicates or empty values;
  `for_date` always equals the file name date. Expected silver: 48 × 5 = **240 rows**.
- **Pollution/weather silver** (DP-6, `src/silver_transform/`): today any bad value (empty, non-numeric)
  **fails the whole run** — DP-7 changes this to "drop the row and count it". Duplicates are already removed
  by `keep_latest_delivery` (2059 → 1031 and 2060 → 1031 rows) but not counted or logged.
- **Gap found while reading the DP-6 code:** the `"None"` marker becomes null in **every** numeric column,
  not only in `pm1_0`. A weather row with `temperature = "None"` would reach silver with a null temperature.
- `pm1_0` is null in all 1031 rows (sensor never reports PM1.0) — a "no empty values" check must not drop
  every pollution row because of it.

## Proposed decisions (confirm before `/build`)

1. **Drop vs. fail.** Row-level problems drop the row and are counted. Contract problems still fail the
   run before anything is written: an empty bronze prefix, an unknown or completely missing column, and
   **zero valid rows left** (never overwrite a silver table with nothing).
2. **Drop vs. fix (control question).** Fix only when the correct value is known without guessing:
   `"None"` → null in the nullable `pm1_0`, units (m/s → km/h), whitespace around a city name, identical
   duplicates collapsed to one, weather duplicates resolved by the agreed "latest delivery" rule. Drop when
   the true value is unknown: empty/missing required value, unparseable value, out-of-range value,
   conflicting duplicates without an ordering rule (tourist).
3. **Rules per source** (all ranges are inclusive and physically possible, not "typical for Lviv"):

   | Source | Empty (dropped) | Makes no sense (dropped) | Duplicates |
   |---|---|---|---|
   | pollution | any column except `pm1_0` empty, missing or `"None"` | non-numeric; `pm*` < 0 or > 1000 µg/m³; latitude ∉ [-90, 90], longitude ∉ [-180, 180] | same `(location, time_nano)` → latest delivery kept (DP-6), the rest counted as `duplicate` |
   | weather | any column empty, missing or `"None"` | non-numeric or non-integer where an int is expected; temperature/feels-like/dew point ∉ [-90, 60] °C; pressure ∉ [870, 1085] hPa; humidity, clouds ∉ [0, 100] %; wind_deg ∉ [0, 360]; wind speed/gust < 0; lat/lon as above | as pollution |
   | tourist | `name` empty or missing, `estimated_no_people` missing/null | count not an integer (bool, float, text) or < 0; `for_date` not a valid `YYYY-MM-DD` or ≠ file name date | same `(city, date)`: identical → one kept; different counts → all of them dropped (no rule says which is right) |

   A zero visitor count is allowed (a real count can be 0); only negatives make no sense.
4. **Tourist silver schema:** `city` (string), `estimated_no_people` (bigint), `date` (partition, Glue `date`,
   = `for_date`), table `nikola_lviv.tourist`, `silver/tourist/date=YYYY-MM-DD/*.parquet`. All 5 cities are
   kept (silver = cleaned, not filtered; gold picks Lviv). Partitioned by `date` like DP-6, so the gold join
   `pollution/weather.date = tourist.date` reads matching partitions.
5. **A bad tourist file** (invalid JSON, not an object, no `info` list, over the 64 KiB cap) is skipped and
   counted in `files_rejected` (its key is logged); it does not fail the run. Bad files are rare and the
   others are still good.
6. **Code layout:** same Lambda `SilverTransformFunction` (one manual invoke rebuilds all three tables), new
   pure modules next to `transforms.py`: `quality.py` (shared checks + `QualityReport`) and `tourist.py`
   (JSON → rows). `DATASETS` becomes `pollution,weather,tourist`; IAM adds read on `bronze/tourist/*` and
   put/delete on `silver/tourist/*` only.
7. **Logging:** one structured JSON line per dataset (searchable in CloudWatch Logs Insights), e.g.
   `{"event": "silver_quality", "dataset": "weather", "rows_in": 2060, "rows_out": 1031, "rows_dropped": 1029,
   "dropped": {"duplicate": 1029}, ...}` with `rows_in == rows_out + rows_dropped` always true. Counts and keys
   only — row values are not logged. The handler also returns the same summary.
8. **TDD order:** the bad-row tests for all three sources are written first and shown failing, then the checks.

## Git and skills

- Branch `feature/DP-7-silver-tourist-kvalitet`; commit messages in English, starting with `DP-7:`.
- PR to `develop`; it is not merged until the mentor approves.
- Cycle: `tasks/DP-7.md` → `/plan` → plan review → `/build` step by step (red → green for every check)
  → `security-and-hardening` pass → `/agent-skills:review` (report ready to post as a PR comment) → PR.
  On any unexpected error: `debugging-and-error-recovery`.
- `cdk deploy` only with explicit confirmation, after `cdk diff` (stop on `[-]`/`[~]` of resources that are not ours).
- The PR description includes the answer to the control question.

**Control question:** When should a bad row be dropped, and when should it be fixed?

## Acceptance criteria

- [x] `silver/tourist/` holds one row per city + day, written with `wr.s3.to_parquet(dataset=True,
      partition_cols=["date"], database="nikola_lviv", table="tourist")`; Athena shows 240 rows, 48 dates, no
      duplicate `(city, date)`.
- [x] Pollution, weather and tourist are checked for empty values, values that make no sense and duplicates;
      bad rows are dropped, not written.
- [x] Every run logs, per dataset, rows in / rows out / rows dropped (by reason) in CloudWatch.
- [x] Tests contain at least one deliberately bad row for each source, written (and shown failing) before the checks.
- [x] Least-privilege IAM for the new tourist paths; `cdk diff` touches only our resources.
- [x] `ruff check`, `ruff format --check` and `pytest` pass.
- [ ] Commit messages are `DP-7: ...`; the PR to `develop` is open with the review report and the control-question answer.
      *(Ticked in the first commit of the next ticket, once the PR is open.)*

## Result

- `SilverTransformFunction` now rebuilds `pollution`, `weather` and the new `tourist` table in one invoke
  (`DATASETS=pollution,weather,tourist`). `cdk diff` changed only our Lambda (code + env) and its IAM policy
  (`bronze/tourist/*` read, `silver/tourist/*` put/delete).
- First run (2026-11-25): 81 s, 360 MB of 1024 MB, no warnings. CloudWatch `silver_quality` lines:
  pollution 2059 → 1031 (`duplicate: 1028`), weather 2060 → 1031 (`duplicate: 1029`), tourist 48 files,
  240 → 240 (nothing dropped, 0 files rejected). No real row is bad today.
- Athena: `tourist` 240 rows, 48 dates, 5 cities, `count(DISTINCT city, date) = 240`, types
  `varchar`/`bigint`/`date`; Lviv 18 412 – 43 348 (43 348 on 2022-04-24, as in the API profile);
  `pollution`/`weather` still 1031 rows = 1031 distinct hours, 48 dates; all 48 Lviv weather dates join a
  tourist row.
- Behavior change from DP-6: a bad value no longer fails the whole run — the row is dropped and counted
  (rules, drop-vs-fix table and log format in `docs/data-profile.md` §7). Contract problems and "no valid row
  left" still fail before writing. A gap found in DP-6: `"None"` became null in every numeric column; now only
  in `pm1_0`.
- Security pass: three ways a single hostile value could still fail the whole run were found and fixed
  test-first (deeply nested tourist JSON → `RecursionError`; integers outside int64 in tourist counts and in
  CSV int columns → `OverflowError`). Follow-ups: L4 from DP-6 (`s3:List*` on the bucket) and an optional
  "too many rows dropped" threshold (today only the `WARNING` log line).
- Code review + security audit (independent agents): fixed test-first — a lone UTF-16 surrogate in a
  tourist string crashed the run (now `invalid_type`; city names must be printable text ≤ 100 characters);
  `time_nano` had no range (`0` → a 1970 partition, year 2262 → overflow; now 2015–2100); tourist files in a
  sub-folder of `bronze/tourist/` and S3 read errors are now rejected files; Python's own JSON error text no
  longer reaches the log. Documented: a bad latest weather delivery falls back to the earlier valid one; a
  blank `pm1_0` is `non_numeric`. Not fixed (unchanged design, needs bronze write access): a planted CSV with
  a later file-name timestamp wins dedup; no cap on the number of tourist files.
- Redeploy with the review fixes (confirmed): `cdk diff` changed only the `SilverTransformFunction` code.
  Rerun: same counts (pollution 2059 → 1031, weather 2060 → 1031, tourist 240 → 240, only duplicates dropped),
  three `silver_quality` lines at INFO, 0 warnings/errors, 81 s, 355 MB; Athena tourist 240 rows / 48 dates /
  240 distinct city-days, pollution and weather 1031 rows / 48 dates.
