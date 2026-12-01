# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Data engineering pipeline on AWS (Levi9 internship 2026) for the city of **Lviv**: pollution and weather
measurements from S3 are combined with the Tourist estimation API through the medallion layers
`bronze/` → `silver/` → `gold/`.

| Item | Value |
|---|---|
| City / S3 location | Lviv / `1979 - Zelena 27, Lviv, Ukraine` |
| Working region | `eu-north-1` |
| Source bucket | `levi9-praksa-2026-data` (`pollution/`, `weather/`) — **read-only** |
| Tourist API token | Secrets Manager `tourist_estimate_token` (`eu-north-1`) |
| Glue database (silver tables) | `nikola_lviv` (tables `pollution`, `weather`, `tourist`; queryable in Athena) |
| Glue database (gold table) | `dp_nikola` (table `city_daily`, the DP-13 contract; queryable in Athena) |
| Stack | Python 3.12, boto3, AWS SDK for pandas (awswrangler), AWS CDK (Python), pytest, ruff |

Before working with the data, read `docs/data-profile.md` (schemas, time zones, duplicates, gaps,
silver and gold schemas, proposed JOIN). The spec of the current task is in `tasks/DP-<number>.md`.
`README.md` describes the architecture, the daily schedule and how to deploy/run/destroy from zero;
architecture decisions are in `docs/adr/` (`0001`: pandas in Lambda instead of Glue ETL).

**Orchestration (DP-9):** three EventBridge rules in the stack start the pipeline every day, in **UTC**
(`aws_events.Rule` has no time zone): 06:00 bronze ingest + bronze tourist, 06:30 silver, 07:00 gold. The
steps are chained by time, not by success (all idempotent, 30-min gaps). Silver and gold drop events older
than 25 min on both async hops (rule `RetryPolicy` + Lambda `EventInvokeConfig`); retries normally come after
1–2 min, so a retried run finishes long before the next step (not a hard guarantee: the age counts per hop).

## Structure

- `src/` — pipeline code:
  - `download_sample.py` — sample from S3 + Tourist API with retry;
  - `bronze_ingest/handler.py` — Lambda that copies the Lviv `pollution/` and `weather/` files to
    `bronze/<folder>/<location>/<DD-MM-YYYY>/<file>` and skips existing ones (config via env variables);
  - `bronze_tourist/handler.py` — Lambda that, for the event `{"date": "YYYY-MM-DD"}`, calls the Tourist API
    (token from Secrets Manager, 4 attempts with backoff) and stores the raw response as
    `bronze/tourist/YYYY-MM-DD.json`; an existing file is skipped unless `"overwrite": true`. **Any event
    without a `date` key** (the EventBridge scheduled event, or `{}`) runs the **catch-up**: it lists the Lviv
    day folders of `pollution/<location>/` in the **source** bucket (only `s3:ListBucket` with an `s3:prefix`
    condition; not `bronze/pollution/`, which the ingest started at the same moment may not have filled yet)
    and fetches every date without a bronze file (token read once, never overwrites; a failing date does not
    stop the others, the run fails at the end listing them). `{"overwrite": true}` without a date is rejected;
    a `date` key with a bad value (incl. `null`) still raises. Timeout 15 min;
  - `backfill_tourist.py` — invokes the tourist Lambda for every date in `bronze/pollution/`
    (dry run by default, `--run` to execute);
  - `silver_transform/` — Lambda that rebuilds `silver/pollution/`, `silver/weather/` and
    `silver/tourist/` from bronze. Pure, unit-tested modules: `transforms.py` (pollution/weather: types,
    ISO 8601 time, m/s → km/h, latest-delivery dedup, Lviv local `date`), `tourist.py` (bronze tourist
    JSON → one row per city + day) and `quality.py` (shared checks and `QualityReport`: bad rows are
    dropped and counted by reason — rules in `docs/data-profile.md` §7). `handler.py` does the I/O, logs
    one JSON `silver_quality` line per table (rows in/out/dropped), skips unreadable tourist files, refuses
    to write a table with no valid row, and writes Parquet partitioned by `date` with
    `wr.s3.to_parquet(dataset=True, mode="overwrite", database=..., table=...)`, which also registers the
    Glue table. pandas/awswrangler come from the official AWS SDK for pandas layer
    (`AWSSDKPandas-Python312:32`), never from the asset. In Lambda the handler imports its siblings as
    `transforms`/`tourist`/`quality`, so `pyproject.toml` puts `src/silver_transform` on the pytest path.
  - `gold_transform/` — Lambda that rebuilds `gold/city_daily/` (one row = one city and local day,
    2022-03-30 – 2022-05-16 → 48 rows) from the three silver tables, read straight from S3 with
    `wr.s3.read_parquet`. Pure, unit-tested `city_daily.py`: `GOLD_SCHEMA` (the 15-column contract for DP-13:
    names, order, Glue types), daily pollution/weather aggregates joined on `date`, Lviv tourists joined by
    NFC city name, a date spine so every date has a row, no rounding. `handler.py` fails before writing on a
    missing/empty silver table or no Lviv tourist row in the range (uniqueness is silver's guarantee and is
    not re-checked), logs one JSON `gold_summary`
    line (counts only) and writes one unpartitioned Parquet dataset with
    `wr.s3.to_parquet(dataset=True, mode="overwrite", database="dp_nikola", table="city_daily",
    dtype=GOLD_SCHEMA)`. Same pandas layer; `src/gold_transform` is on the pytest path as well.
- `analysis/` — DP-11 read-only analysis of `dp_nikola.city_daily`: `NN_*.sql` (`00` data check, `01`–`03` the
  three questions, `04` daily chart data), `run_queries.py` (runs the SQL in Athena with the result location
  `s3://<bucket>/athena-results/` resolved from the stack output at runtime — never commit the bucket name;
  `--verify` recomputes every column of every query in pandas and writes the CSVs only if all match), `make_charts.py` (CSV → `charts/*.png`, no AWS), `results/*.csv`
  and the one-page `report.md`. `analysis/requirements.txt` adds `matplotlib` only. Pollution is constant in
  the Lviv feed, so the report says no pollution conclusion is possible.
  DP-12 forecast: `forecast.ipynb` (committed with outputs; never print the bucket) compares the naive baseline
  *tomorrow = today* with an OLS model on day-*t* features for PM2.5/PM10 (last 14 pairs = test) — verdict
  "not assessable (constant target)"; a tourist sanity check adds a *same day last week* baseline. Pure,
  unit-tested logic in `forecast.py` (`analysis/` is on the pytest path); `analysis/requirements.txt` adds
  `nbconvert`/`ipykernel` to execute it headless.
- `tests/` — tests for the code in `src/` (unit tests for pure functions, moto for S3/Secrets Manager/Glue);
  `tests/conftest.py` has the `scheduled_event` fixture (what an EventBridge rule sends), used by the handler
  tests of all four Lambdas.
- `infra/` — CDK app: stack `NikolaDataLakeStack` (`infra/infra/data_lake_stack.py`) with the S3
  data lake bucket (`bronze/`, `silver/`, `gold/`), the Glue databases `nikola_lviv` (silver) and `dp_nikola`
  (gold), the bronze ingest, bronze tourist, silver transform and gold transform Lambdas, and the three daily
  EventBridge rules (`BronzeSchedule`, `SilverSchedule`, `GoldSchedule`); tests in `infra/tests/unit/`.
- `pyproject.toml` (root) — ruff and pytest configuration; a single `.venv/` in the repo root.
- `infra/requirements-dev.txt` pins awswrangler/pandas/pyarrow/numpy to the versions inside the pandas
  layer; update both together.
- `README.md` — project overview, architecture, Mermaid data-flow diagram, deploy/run/destroy from zero.
- `docs/` — data documentation (`data-profile.md`) and ADRs (`docs/adr/NNNN-title.md`); `tasks/` — task specs,
  `plan.md` and `todo.md` of the current ticket.
- `data/` — local cache of downloaded data, not in git.

## Commands

```bash
python -m venv .venv                    # once, in the repo root
.venv\Scripts\activate                  # Windows (PowerShell); Linux/macOS: source .venv/bin/activate
pip install -r infra/requirements.txt -r infra/requirements-dev.txt
pytest                                  # all tests (from the root)
pytest infra/tests/unit/test_data_lake_stack.py::test_name   # a single test
ruff check .                            # lint (--fix for automatic fixes)
ruff format .                           # formatting (--check in CI-style checks)
$env:AWS_PROFILE = "nikola"             # PowerShell; bash: export AWS_PROFILE=nikola
aws sso login --profile nikola          # when the SSO token has expired
cdk synth                               # from infra/ (PowerShell; in Git Bash activate breaks PATH)
cdk diff                                # from infra/ — mandatory before deploy/destroy
cdk deploy NikolaDataLakeStack          # from infra/
cdk destroy NikolaDataLakeStack         # from infra/
python src/download_sample.py [-n 10] [--date 2022-04-01]
# Manual run of the bronze ingest Lambda (function name = stack output BronzeIngestFunctionName);
# the first run takes ~5.5 min, hence --cli-read-timeout 0
aws cloudformation describe-stacks --stack-name NikolaDataLakeStack --query "Stacks[0].Outputs"
aws lambda invoke --function-name <BronzeIngestFunctionName> --cli-read-timeout 0 out.json
# Tourist Lambda for one date (output BronzeTouristFunctionName), then backfill all pollution dates
aws lambda invoke --function-name <BronzeTouristFunctionName> --cli-binary-format raw-in-base64-out --payload '{"date":"2022-04-01"}' out.json
python src/backfill_tourist.py          # dry run: list of dates
python src/backfill_tourist.py --run    # invokes the Lambda per date; existing files are skipped
# Or the catch-up the schedule runs (every missing source date in one call): --payload '{}'
# Silver: rebuild all three tables (~1.5 min, idempotent), then query them in Athena (database nikola_lviv);
# Athena query results go to s3://<DataLakeBucketName>/athena-results/ (outside the medallion prefixes).
# Quality counts: CloudWatch Logs Insights on SilverTransformLogs, filter event = "silver_quality"
aws lambda invoke --function-name <SilverTransformFunctionName> --cli-read-timeout 0 out.json
# Gold: run after silver (~10–15 s, idempotent); check in Athena: SELECT * FROM dp_nikola.city_daily ORDER BY date
# (48 rows). Summary: CloudWatch Logs Insights on GoldTransformLogs, filter event = "gold_summary"
aws lambda invoke --function-name <GoldTransformFunctionName> --cli-read-timeout 0 out.json
# Analysis (DP-11): rerun the queries (+ pandas cross-check), then the charts (pip install -r analysis/requirements.txt)
python analysis/run_queries.py --verify
python analysis/make_charts.py
# Forecast (DP-12): execute the notebook in place (read-only Athena query), then grep it for the bucket name
python -m nbconvert --to notebook --execute --inplace analysis/forecast.ipynb
# After a fresh deploy the bucket name changes: pass the Athena result location per query
# (--result-configuration OutputLocation=s3://<DataLakeBucketName>/athena-results/); never change the shared
# primary workgroup. Daily runs: list the rules with aws events list-rules --name-prefix NikolaDataLakeStack
```

`ruff check .`, `ruff format --check .` and `pytest` must pass before every commit.

## Strict rules

**Secrets**
- Never hardcode secrets, keys, tokens or the AWS account ID in code, configuration, tests or
  documentation. Never commit `.env` or credential files.
- AWS access only through a profile/SSO (`AWS_PROFILE`); in CDK the account comes from `CDK_DEFAULT_ACCOUNT`,
  and IAM ARNs use `${AWS::AccountId}`.
- The Tourist API token is read from Secrets Manager at runtime and never written to logs.

**AWS**
- Never write to or delete from the source bucket `levi9-praksa-2026-data`.
- Run `cdk deploy` and `cdk destroy` only after the user confirms.
- The AWS account is **shared with other interns** (e.g. their `DataLakeStack`, `StorageStack`,
  `TouristApiStack`, Glue databases `dp_*`, `levi9_*`, `silver`). Our stacks are prefixed `Nikola` and our
  Glue databases are `nikola_lviv` (silver) and `dp_nikola` (gold); before deploy/destroy run `cdk diff` and stop if the diff changes or
  deletes (`[-]`/`[~]`) resources that are not ours.
- IAM is least privilege per Lambda: only the prefixes/Glue database it needs, explicit actions
  (no `glue:*`; plain `s3:PutObject`/`s3:DeleteObject` where `grant_put`/`grant_delete` would be wider).

**Git and reviews**
- Branches: `feature/DP-<number>-<description>`, always from an up-to-date `develop`; PRs target `develop`
  and are merged only after the mentor approves.
- `main` is not touched until DP-14 (final merge) — no branches, PRs or pushes to `main` before that.
- Commit messages in English, always starting with `DP-<number>:` (e.g. `DP-3: Add CDK data lake stack`).
- Everything in the repository is in English: code, comments, docs, PR titles and descriptions.
- Workflow per ticket: `tasks/DP-<n>.md` → `/plan` → plan review → `/build` step by step (TDD red → green
  for logic) → `/agent-skills:review` with a security-and-hardening pass → PR. The first commit of a
  ticket ticks the previous ticket's PR item in `tasks/DP-<n-1>.md` and `tasks/todo.md`.
- Every review produces a clean report that can be posted as a PR comment; every PR description includes
  an answer to the ticket's control question, in our own words.

## Data pitfalls (details in `docs/data-profile.md`)

- S3 files have no extension but are CSV (header + exactly 1 row).
- The day folder is `DD-MM-YYYY` (lexicographic ≠ chronological); the API expects `YYYY-MM-DD`.
- The source of truth for time is `time_nano` (UTC); `time_date` is a fixed UTC+2, not Lviv local time
  (`Europe/Kyiv`, UTC+3 in summer). Silver drops `time_date`; its `date` partition is the Lviv local date.
- Every hour arrives in two files: pollution duplicates are identical, weather ones differ — keep the
  latest delivery (timestamp from the file name).
- `measurement_pm10Atmo` is the string `"None"` (PM1.0, Plantower naming); pollution values are constant.
- The Tourist API randomly returns `503` → retry with backoff is mandatory.
- Silver drops bad rows instead of failing, so always check the `silver_quality` log line: only
  `duplicate` is expected (every hour arrives in two files); any other reason is logged as `WARNING`.
- Gold has no rounding: pandas and Athena can differ in the last digits of an average (≈1e-14), so compare
  gold numbers (e.g. across cities in DP-13) with a tolerance, not with `=`.
- Windows console: force UTF-8 output (city name `Iași`). In Windows PowerShell 5.1 never rewrite files with
  `Get-Content`/`Set-Content` (it reads UTF-8 as ANSI and corrupts `—`, `→`); use the editor tools.
- The Windows AWS CLI cannot read Git Bash paths such as `/tmp/...` in `file://` or output arguments; use
  Windows paths.
