# DP-8 plan: Gold table `city_daily`

Source spec: `tasks/DP-8.md` (gold schema = contract for DP-13). Task list: `tasks/todo.md`.
The DP-7 plan is in git history (`git show e74d584:tasks/plan.md`).

## Overview

A new Lambda `GoldTransformFunction` reads the three silver tables, aggregates pollution and weather per Lviv
local day separately, joins them on `date`, left-joins the Lviv tourist count, computes the metrics and writes
`gold/city_daily/` (one Parquet dataset, no partitions, `mode="overwrite"`) registered as
`dp_nikola.city_daily` with the exact 15-column contract. Expected result: 48 rows, one per date
2022-03-30 – 2022-05-16.

## Dependency graph

```
city_daily.py (pure, pandas only)                 ← unit tests, red → green
  daily_pollution · daily_weather · daily_tourists · build_city_daily · GOLD_SCHEMA (names/order/types)
        │
        └── handler.py (I/O)                      ← moto S3 + Glue
              wr.s3.read_parquet(silver/<dataset>/) → build_city_daily → wr.s3.to_parquet(gold, dtype=GOLD_SCHEMA)
                    │
                    └── data_lake_stack.py        ← CDK assertions: Glue DB dp_nikola, Lambda, IAM
                          │
                          └── cdk diff → deploy (confirm) → invoke → Athena → docs → review → PR
```

## Architecture decisions

- **Glue database `dp_nikola`, created by our stack** (`glue.CfnDatabase`, like `nikola_lviv`), so
  `cdk destroy` removes it. Silver stays in `nikola_lviv`; only the gold table lives in `dp_nikola` (the name
  the ticket and DP-13 use). Checked 2026-11-26: `dp_nikola` does not exist; other interns already use the same
  `dp_<name>` pattern (`dp_filip`, `dp_katarina`, `dp_mateja`), so the name is ours and follows the convention.
- **Silver is read straight from S3**: `wr.s3.read_parquet("s3://<bucket>/silver/<dataset>/", dataset=True,
  columns=[...])`. No Glue/Athena call for reading → the gold Lambda needs no Glue rights on `nikola_lviv`
  and no Athena workgroup/result bucket; the partition `date` comes back as text and is parsed to a date.
- **Separate Lambda** (`src/gold_transform/`, same pandas layer `AWSSDKPandas-Python312:32`), not a fourth
  dataset in the silver Lambda: different inputs/outputs and IAM, and it runs after silver (manual invoke for
  now; orchestration is a later ticket).
- **`city_daily.py` (pure):**
  - `GOLD_SCHEMA`: ordered dict `column → Glue type` (the contract); `GOLD_COLUMNS = list(GOLD_SCHEMA)`.
  - `daily_pollution(pollution) -> [date, pm25_avg, pm10_avg, pm25_max, hours_measured]`:
    `mean`/`max` skip nulls; `hours_measured = nunique(time_nano)`.
  - `daily_weather(weather) -> [date, temperature_avg, humidity_avg, wind_speed_avg]` from `temperature`,
    `humidity` (bigint → double), `wind_speed_kmh`.
  - `daily_tourists(tourist, city) -> [date, tourists]`: rows where `NFC(city) == NFC("Lviv")`.
  - `build_city_daily(pollution, weather, tourist, *, city, country, station_id, date_from, date_to)`:
    date spine `date_from..date_to` ← left join pollution daily ← left join weather daily ← left join
    tourists; `pm25_above_who = pm25_avg > 15` (null if `pm25_avg` is null), `is_complete_day =
    hours_measured >= 20`, `exposure_index = tourists * pm25_avg` (null if either is null); `city` NFC;
    columns in contract order, nullable dtypes (`Int64`, `boolean`, `Float64`→`float64` with NaN).
    No rounding.
  - **"Each measurement once":** silver already deduplicates (weather keeps the latest delivery), so gold does
    not deduplicate again; a duplicate `time_nano` (or a duplicate tourist `(city, date)`) in silver is a
    broken contract → `ValueError`, nothing written.
- **`handler.py` (I/O):** config from env (`DATA_LAKE_BUCKET`, `SILVER_PREFIX`, `GOLD_PREFIX`,
  `GLUE_DATABASE=dp_nikola`, `GOLD_TABLE=city_daily`, `CITY=Lviv`, `COUNTRY=Ukraine`, `STATION_ID=1979`,
  `CITY_LOCATION`, `DATE_FROM=2022-03-30`, `DATE_TO=2022-05-16`). Fails before writing if a silver table is
  empty in the range or contains a `location` other than `CITY_LOCATION`. Writes
  `wr.s3.to_parquet(df, "s3://<bucket>/gold/city_daily/", dataset=True, mode="overwrite",
  database="dp_nikola", table="city_daily", dtype=GOLD_SCHEMA)` (no `partition_cols`). Logs one JSON line
  `{"event": "gold_summary", "rows": 48, "complete_days": .., "days_without_tourists": .., ...}` (counts only)
  and returns it.
- **CDK:** `GoldTransformFunction` (pandas layer, 512 MB, 2 min, reserved concurrency 1, own log group with
  1-week retention). IAM least privilege: `grant_read` on `silver/{pollution,weather,tourist}/*`;
  plain `s3:PutObject`/`s3:DeleteObject` on `gold/city_daily/*`; Glue `GetTable`/`CreateTable`/`UpdateTable`
  (plus whatever awswrangler proves to need for an unpartitioned overwrite — checked in moto and on the first
  real run) only on `catalog`, `database/dp_nikola`, `table/dp_nikola/*`. Output `GoldTransformFunctionName`.
  `station_id` is derived from `CITY_LOCATION` (`"1979 - ..."` → `1979`) in one place.
- **Tooling:** `pyproject.toml` adds `src/gold_transform` to the pytest path and `gold_transform`,
  `city_daily` to ruff's first-party list (in Lambda the handler imports `city_daily` as a sibling).

## Task list

### Phase 1: Pure logic (TDD)

**Task 1: Daily pollution and weather aggregates** — S
- Acceptance: `daily_pollution` gives mean/max of `pm2_5`, mean of `pm10`, `hours_measured` = unique
  `time_nano` per date; nulls skipped; a date with only null PM values → null averages but counted hours;
  `daily_weather` gives the three averages; a duplicate `time_nano` raises.
- Verify: `pytest tests/test_city_daily.py` (red first, then green).
- Files: `src/gold_transform/city_daily.py`, `tests/test_city_daily.py`, `pyproject.toml`.

**Task 2: Tourist join and `build_city_daily`** — S
- Acceptance: exactly one row per date in the range (dates outside are dropped, missing dates exist with
  nulls / `hours_measured = 0`); tourist matched by NFC city name, missing → `tourists` and `exposure_index`
  null; `pm25_above_who` boundary (`15.0` → false, `15.01` → true); `is_complete_day` boundary (19 / 20);
  columns and order = `GOLD_SCHEMA`; no rounding (`28.43` stays `28.43`).
- Verify: `pytest tests/test_city_daily.py`.
- Files: same as Task 1.

### Checkpoint A
- [ ] Suite green; `build_city_daily` run locally on the real silver tables (read-only, `AWS_PROFILE=nikola`)
      and the 48 rows shown to the user.

### Phase 2: Lambda and infrastructure

**Task 3: Gold handler** — M
- Acceptance (moto S3 + Glue): silver written with `wr.s3.to_parquet` as in DP-6/7 is read back; gold lands
  in `gold/city_daily/` without partition folders; Glue table `dp_nikola.city_daily` has the 15 columns in
  order with the contract types; a rerun overwrites (same row count); empty silver / foreign `location` →
  error and nothing written; the `gold_summary` log line has counts only.
- Verify: `pytest tests/test_gold_handler.py`.
- Files: `src/gold_transform/handler.py`, `src/gold_transform/__init__.py`, `tests/test_gold_handler.py`.

**Task 4: CDK — Glue DB `dp_nikola`, gold Lambda, IAM** — M
- Acceptance (CDK assertions): `AWS::Glue::Database` `dp_nikola`; Lambda with the pandas layer, env vars,
  reserved concurrency 1; IAM: read only `silver/{pollution,weather,tourist}/*`, put/delete only
  `gold/city_daily/*`, explicit Glue actions only on `dp_nikola` (no `glue:*`, no account ID in the template).
- Verify: `pytest infra/tests/unit/test_data_lake_stack.py`; `cdk synth`.
- Files: `infra/infra/data_lake_stack.py`, `infra/tests/unit/test_data_lake_stack.py`.

### Checkpoint B
- [ ] `ruff check`, `ruff format --check`, `pytest`, `cdk synth` green; `security-and-hardening` pass;
      review with the user.

### Phase 3: Deploy, verify, document, ship

**Task 5: Deploy and verify in AWS** (each AWS step with confirmation)
- `cdk diff` (only our resources: new Glue DB, Lambda, role, log group) → `cdk deploy` → invoke →
  Athena `SELECT * FROM dp_nikola.city_daily ORDER BY date` = 48 rows / 48 distinct dates;
  `SHOW COLUMNS` / Glue `get-table` = contract; spot-check one day by hand against silver
  (e.g. `avg(pm2_5)`, `count(DISTINCT time_nano)`, `avg(temperature)` for 2022-04-20).

**Task 6: Docs** — `docs/data-profile.md` §8 Gold (schema, rules, results), `CLAUDE.md` (structure, commands,
Glue databases), tick `tasks/DP-8.md`.

**Task 7: Review and PR** — `/agent-skills:review` with a security pass (report for the PR comment), push,
PR to `develop` with the control-question answer; no merge until the mentor approves.

## Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| `dp_nikola` already exists in the shared catalog (another intern / mentor) | High | Check with `aws glue get-database` before Task 4; if it exists, stop and ask instead of importing/overwriting it |
| awswrangler needs Glue actions beyond `GetTable/CreateTable/UpdateTable` for an unpartitioned overwrite | Med | Check the calls in moto during Task 3; first real run shows any `AccessDenied` (then add only that action) |
| Floating-point means: pandas `mean` vs Athena `avg` may differ in the last digit (e.g. `28.430000000000003`) | Low | No rounding by contract; document it; DP-13 comparisons should use a tolerance |
| Partition `date` read back as string/categorical from silver | Low | Parse explicitly to `date`; covered by the handler test |
| Gold runs before silver is rebuilt (stale input) | Low | Manual order documented (silver → gold); orchestration is a later ticket |

## Decisions (confirmed by the user, 2026-11-26)

1. **Glue database:** our stack creates `dp_nikola` for the gold table only; silver stays in `nikola_lviv`
   and is read straight from S3.
2. **Days without any data:** a date spine of the 48 dates guarantees exactly one row per date
   (`hours_measured = 0`, nulls elsewhere if a day had no data).
3. **`pm25_above_who`** is NULL when `pm25_avg` is NULL.
4. **Duplicates in silver** (`time_nano`, or tourist `(city, date)`) stop the gold run before anything is written.
