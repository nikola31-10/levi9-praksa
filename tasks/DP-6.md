# DP-6: Silver layer — clean pollution and weather data

**Role:** Data Engineer
**Branch:** `feature/DP-6-silver-pollution-weather` (from `develop`)
**Depends on:** DP-4 (`bronze/pollution/` and `bronze/weather/` are populated)

## Goal

This is the first ticket that changes data. Turn the raw bronze files into clean data in the silver
layer, with correct types and units.

## What to do

- Build a Lambda that reads the pollution and weather files from bronze.
- Cast columns to the correct types: numbers are numbers, dates are dates.
- Write time in ISO 8601 format and convert wind speed from m/s to km/h (multiply by 3.6).
- Remove duplicates.
- Save the result to `silver/pollution/` and `silver/weather/` with `wr.s3.to_parquet` from
  AWS SDK for pandas, using `dataset=True`, `partition_cols` (date), `database` and `table`. This writes
  the Parquet files and registers the table in the Glue Data Catalog in one step, so the table is
  immediately queryable in Athena.
- Use the official AWS SDK for pandas Lambda layer for pandas; do not package the libraries yourself.
- First ticket with strict TDD: write the transformation logic as small pure functions (e.g. m/s → km/h,
  duplicate removal) and, for each one, write a failing test first (red), then the code (green).

## Glossary

- **Silver layer:** cleaned data, ready to be joined.
- **ISO 8601:** standard time notation, e.g. `2026-11-17T14:30:00`.
- **Parquet:** columnar file format for tables; smaller than CSV and faster to read.
- **Partitioning:** files are split into folders by a column value, e.g. `date=2026-11-17/`; a query
  for one day reads only that folder.
- **Pure function:** same input always gives the same output and it calls no external services; the
  easiest kind of code to test.
- **Glue Data Catalog:** the list of tables that tells Athena where the files are and which columns they have.
- **pandas:** Python library for working with tables.
- **Lambda layer:** a package of libraries attached to a Lambda so you don't install them yourself.

## Known facts (checked before the plan)

- **Input** (`docs/data-profile.md`): `bronze/<pollution|weather>/1979 - Zelena 27, Lviv, Ukraine/<DD-MM-YYYY>/<file>`,
  2059 pollution + 2060 weather files. Each file is a CSV without an extension: 1 header row + exactly 1
  data row. The file name holds the Firehose delivery time (UTC):
  `levi9-hack9-<dataset>-firehose-2-<YYYY-MM-DD-HH-MM-SS>-<uuid>`.
- **Time:** `time_nano` (Unix epoch in ns, UTC) is the source of truth. `time_date` is a fixed UTC+2 and is
  **not** Lviv local time (`Europe/Kyiv`, UTC+3 in April–May 2022).
- **Duplicates:** every hour arrives in two files. Pollution pairs are identical; weather pairs differ (1028 of
  1029). The agreed rule is to keep the latest delivery (timestamp from the file name). After deduplication,
  both datasets should have **1031 rows** (one per hour).
- **Pollution:** `measurement_pm10Atmo` is always the string `"None"` → null; `pm25Atmo` = 28.43 and
  `pm100Atmo` = 40.4 are constants (known data issue, not fixed here).
- **Weather:** `windSpeed` and `windGust` are in m/s; `pressure`, `humidity`, `clouds` and `windDeg` are integers.
- **Layer:** AWS SDK for pandas 3.18.0, `arn:aws:lambda:eu-north-1:336392948345:layer:AWSSDKPandas-Python312:32`
  (x86_64; `336392948345` is the AWS-owned publisher account, not ours).

## Proposed decisions (confirm before `/build`)

1. **Columns (snake_case, unit in the name where it changed):**
   - common: `location` (← `name`), `location_name`, `latitude`, `longitude` (float64), `time_nano` (int64);
   - pollution: `pm1_0`, `pm2_5`, `pm10` (float64; ← `measurement_pm10Atmo` / `pm25Atmo` / `pm100Atmo`,
     Plantower naming resolved; `"None"` → null);
   - weather: `temperature`, `feels_like`, `dew_point` (float64), `pressure`, `humidity`, `clouds`,
     `wind_deg` (int64), `wind_speed_kmh`, `wind_gust_kmh` (float64, **both** converted from m/s ×3.6).
   Without explicit renaming, Glue would turn `measurement_pm10Atmo` into a confusing `measurement_pm10_atmo`.
2. **Time columns:** `measured_at` = UTC timestamp (Parquet/Glue `timestamp`, "dates are dates") and
   `measured_at_iso` = ISO 8601 string with an explicit zone, e.g. `2022-04-01T00:07:00Z`. The misleading
   `time_date` (fixed UTC+2) is dropped.
3. **Partition `date`:** Lviv **local** calendar date (`Europe/Kyiv`) of the measurement, `YYYY-MM-DD`,
   registered in Glue as type `date`. This matches the tourist `for_date` used for the gold join
   (`docs/data-profile.md` §5). The only difference from the folder date is the 21:07 UTC measurement,
   which belongs to the next local day.
4. **Deduplication:** one pure function for both datasets: per `(location, time_nano)`, keep the row with
   the latest delivery time from the file name. For pollution this is a no-op choice because the pairs are
   identical. The technical delivery-time column is not written to silver.
5. **Write mode:** each run rebuilds the whole silver table from bronze (`mode="overwrite"`). This makes runs
   idempotent and needs no state. The data is small (~1031 rows per table).
6. **Glue database:** `nikola_lviv` (prefixed because the account is shared), created by the CDK stack;
   `wr.s3.to_parquet` creates/updates the tables `pollution` and `weather` in it.
7. **Lambda:** one function for both datasets (`SilverTransformFunction`), triggered manually like the bronze
   Lambdas. The pure functions are in `src/silver_transform/transforms.py` and S3/Glue I/O is in `handler.py`.
   Bronze files are read in parallel (thread pool), timeout 5 min, 1024 MB. Config comes from env vars
   (`DATA_LAKE_BUCKET`, `CITY_LOCATION`, `DATASETS`, `BRONZE_PREFIX`, `SILVER_PREFIX`, `GLUE_DATABASE`).
8. **Least-privilege IAM:** read only `bronze/pollution/*` and `bronze/weather/*`; read/write/delete only
   `silver/pollution/*` and `silver/weather/*`; Glue actions only on the catalog, the `nikola_lviv` database
   and its tables.
9. **Local tests use the layer's versions:** `awswrangler==3.18.0` plus the pandas/pyarrow/numpy versions
   bundled in layer `:32` are pinned in `infra/requirements-dev.txt` (verified from the layer contents).
   Moto (`s3`, `glue`) is used for the handler integration test.

## Git and skills

- Branch `feature/DP-6-silver-pollution-weather`; commit messages in English, starting with `DP-6:`.
- PR to `develop`; it is not merged until the mentor approves.
- Cycle: `tasks/DP-6.md` → `/plan` → plan review → `/build` step by step (red → green shown explicitly for
  every pure function, one commit per step) → `security-and-hardening` pass → `/agent-skills:review`
  (report ready to post as a PR comment) → PR. On any unexpected error: `debugging-and-error-recovery`
  (reproduce → localize → reduce → fix → guard with a test).
- Before the PR, read the *Common Rationalizations* table in `skills/test-driven-development/SKILL.md`.
- `cdk deploy` only with explicit confirmation, after `cdk diff` (stop on `[-]`/`[~]` of resources that are not ours).
- The PR description includes the answer to the control question.

**Control question:** Why Parquet and why partitioning?

## Acceptance criteria

- [x] The CDK stack has a Lambda with the official AWS SDK for pandas layer (no bundled libraries), a Glue
      database, and least-privilege access to `bronze/{pollution,weather}/*`, `silver/{pollution,weather}/*` and that database.
- [x] Every transformation (types, ISO 8601 time, m/s → km/h, deduplication, local-date partition) is a small
      pure function with a unit test that was shown failing before the code.
- [x] The Lambda writes `silver/pollution/` and `silver/weather/` with `wr.s3.to_parquet(dataset=True,
      partition_cols=["date"], database=..., table=...)`.
- [x] In Athena, `nikola_lviv.pollution` and `nikola_lviv.weather` have 1031 rows each, no duplicate
      `time_nano`, and the expected types.
- [x] `ruff check`, `ruff format --check` and `pytest` pass.
- [ ] Commit messages are `DP-6: ...`; the PR to `develop` is open with the review report and the control-question answer.
      *(Ticked in the first commit of the next ticket, once the PR is open.)*

## Result

- `SilverTransformFunction` deployed in `NikolaDataLakeStack` (`eu-north-1`) with layer
  `AWSSDKPandas-Python312:32`; Glue database `nikola_lviv` created by the stack.
- First run: pollution 2059 files → 1031 rows, weather 2060 files → 1031 rows, 48 partitions each
  (`2022-03-30` – `2022-05-16`); 64 s, 355 MB of 1024 MB. `Europe/Kyiv` works in Lambda without `tzdata`.
- Athena: `count(*) = count(DISTINCT time_nano) = 1031` in both tables, `date` is a `date` partition,
  types as in `docs/data-profile.md` §6; a weather row matches bronze (0.56 m/s → 2.016 km/h).
- The run logged "Connection pool is full" (16 reader threads, pool of 10); fixed with a regression test
  in `DP-6: Size the S3 connection pool to the reader threads`.
- Silver schema and decisions: `docs/data-profile.md` §6.
- Code review + security audit: the per-file schema drift bug was fixed, and so were L1 (reserved
  concurrency 1) and L3 (64 KiB bronze object cap). L2 (lifecycle rule for noncurrent silver
  versions) and L4 (`s3:ListBucket` with a prefix condition for all Lambdas) are left for a follow-up ticket.
- Redeploy + rerun: same counts (1031/1031, 48 partitions per table in Athena), 0 "Connection pool is
  full" warnings, 67 s, 359 MB.
