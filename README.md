# levi9-praksa — Lviv air quality, weather and tourists data pipeline

A small data engineering pipeline on AWS (Levi9 internship 2026). Every day it collects the raw hourly
**pollution** and **weather** measurements of one sensor station in **Lviv, Ukraine** from a shared S3 bucket,
adds the daily **tourist estimate** from the Tourist estimation API, and turns them into one analysis-ready
table, `dp_nikola.city_daily`: one row per day with PM2.5/PM10, temperature, humidity, wind, the number of
tourists and an exposure index, queryable in Amazon Athena.

The data follows the medallion layers **bronze → silver → gold** in one S3 bucket. All infrastructure is one
AWS CDK stack, `NikolaDataLakeStack`, which can be destroyed and rebuilt from zero.

| | |
|---|---|
| City / station | Lviv, station `1979 - Zelena 27, Lviv, Ukraine` |
| Data range | 2022-03-30 – 2022-05-16 (48 days) |
| Region | `eu-north-1` |
| Result | Athena: `SELECT * FROM dp_nikola.city_daily ORDER BY date` → 48 rows |
| Stack | Python 3.12, boto3, AWS SDK for pandas (awswrangler), AWS CDK (Python), pytest, ruff |

## Architecture

```mermaid
flowchart LR
    subgraph sources["Sources (not ours, read-only)"]
        SRC[("S3 levi9-praksa-2026-data<br/>pollution/ and weather/<br/>CSV, 1 row per file")]
        API["Tourist estimation API<br/>(random 503s)"]
        SM["Secrets Manager<br/>tourist_estimate_token"]
    end

    subgraph schedule["EventBridge rules (UTC, daily)"]
        R1["06:00 bronze"]
        R2["06:30 silver"]
        R3["07:00 gold"]
    end

    subgraph lake["S3 data lake bucket (NikolaDataLakeStack)"]
        BR[("bronze/<br/>raw copies + tourist JSON")]
        SV[("silver/<br/>Parquet, partitioned by date")]
        GD[("gold/city_daily/<br/>Parquet, 1 row per day")]
    end

    ING["BronzeIngestFunction"]
    TOU["BronzeTouristFunction"]
    SIL["SilverTransformFunction<br/>(pandas)"]
    GOL["GoldTransformFunction<br/>(pandas)"]
    GLUE["Glue Data Catalog<br/>nikola_lviv (silver)<br/>dp_nikola (gold)"]
    ATH["Amazon Athena"]

    R1 --> ING
    R1 --> TOU
    R2 --> SIL
    R3 --> GOL

    SRC -- "copy new files" --> ING --> BR
    SRC -. "list day folders" .-> TOU
    SM -. "token" .-> TOU
    API -- "JSON per date" --> TOU --> BR
    BR --> SIL --> SV
    SV --> GOL --> GD
    SIL -- "register tables" --> GLUE
    GOL -- "register table" --> GLUE
    GLUE --> ATH
    SV -.-> ATH
    GD -.-> ATH
```

### Layers

| Layer | S3 prefix | Written by | Content |
|---|---|---|---|
| Bronze | `bronze/pollution/<location>/<DD-MM-YYYY>/<file>`<br/>`bronze/weather/<location>/<DD-MM-YYYY>/<file>` | `BronzeIngestFunction` | Unchanged server-side copies of the source files. Existing files are skipped. |
| Bronze | `bronze/tourist/<YYYY-MM-DD>.json` | `BronzeTouristFunction` | Raw Tourist API response per date (all cities). Existing files are skipped. |
| Silver | `silver/pollution/`, `silver/weather/`, `silver/tourist/` | `SilverTransformFunction` | Typed Parquet tables partitioned by the **Lviv local** `date`, registered in Glue `nikola_lviv`. Hourly duplicates are removed (the latest delivery wins), wind is converted to km/h, bad rows are dropped and counted by reason. |
| Gold | `gold/city_daily/` | `GoldTransformFunction` | One row per local day (48 rows), 15 columns with fixed names, order and types, registered in Glue `dp_nikola` as `city_daily`. |

Silver and gold are rebuilt from scratch on every run (`mode="overwrite"`), so every step is idempotent and
can be re-run at any time. Schemas, quality rules and metric definitions: [`docs/data-profile.md`](docs/data-profile.md).
Why the transformations run in pandas inside Lambda and not in AWS Glue ETL:
[ADR 0001](docs/adr/0001-pandas-in-lambda-instead-of-glue-etl.md).

### Lambdas

| Function | What it does | Event | Limits |
|---|---|---|---|
| `BronzeIngestFunction` | Copies new Lviv `pollution/` and `weather/` files from the source bucket to `bronze/`. | ignored | 10 min, 256 MB |
| `BronzeTouristFunction` | `{"date": "YYYY-MM-DD"}` (optional `"overwrite": true`): fetches that date. **Any event without `date`** (e.g. the scheduled event): *catch-up* — lists the Lviv pollution day folders in the source bucket and fetches every date that has no `bronze/tourist/<date>.json` yet. 4 attempts per call with exponential backoff; the token is read from Secrets Manager at runtime and never logged. | see left | 15 min, 128 MB |
| `SilverTransformFunction` | Rebuilds the three silver tables; logs one `silver_quality` JSON line per table. | ignored | 5 min, 1024 MB, 1 concurrent run |
| `GoldTransformFunction` | Rebuilds `city_daily` from silver; logs one `gold_summary` JSON line. | ignored | 2 min, 512 MB, 1 concurrent run |

The silver and gold Lambdas use the official AWS SDK for pandas layer (`AWSSDKPandas-Python312:32`); local
dev dependencies are pinned to the same versions in `infra/requirements-dev.txt`.

### Orchestration

Three EventBridge rules start the steps every day. Rule schedules are always in **UTC**:

| Rule | Schedule (UTC) | Lviv time (winter / summer) | Targets |
|---|---|---|---|
| `BronzeSchedule` | `cron(0 6 * * ? *)` — 06:00 | 08:00 / 09:00 | bronze ingest + bronze tourist (catch-up) |
| `SilverSchedule` | `cron(30 6 * * ? *)` — 06:30 | 08:30 / 09:30 | silver transform |
| `GoldSchedule` | `cron(0 7 * * ? *)` — 07:00 | 09:00 / 10:00 | gold transform |

- The steps are chained **by time**, not by success. Each step finishes well inside its 30-minute window
  (bronze ≈ 5.5 min on the first run and much less afterwards, silver ≈ 1.5 min, gold ≈ 10–15 s), and every step
  is idempotent, so a failed day is repaired by the next run.
- The tourist step reads its dates from the **source** bucket, not from `bronze/pollution/`, because the ingest
  starts at the same moment and may not have copied them yet.
- EventBridge invokes the Lambdas asynchronously. For silver and gold, an event older than 25 minutes (late
  retry or throttled run) is dropped on both hops (EventBridge retry policy and Lambda async config). Retries
  normally come 1–2 minutes after a failure, so a retried silver run finishes long before gold starts. The age
  is counted per hop, so a strong overlap guarantee would need chaining by success (e.g. Step Functions), a
  possible next step.
- The source data is historical (2022), so a daily run normally copies, fetches and changes nothing; the gold
  table keeps its 48 rows. New source days would be picked up automatically by bronze and silver; gold only
  covers its configured range (`GOLD_DATE_FROM`/`GOLD_DATE_TO` in the stack).

### Security

- The source bucket `levi9-praksa-2026-data` is only read: the ingest reads the Lviv folders, the tourist Lambda
  may only list `pollution/<Lviv location>/`. Nothing ever writes to it.
- Least-privilege IAM per Lambda: each role reaches only its own prefixes and Glue database, with explicit
  actions. EventBridge may invoke each function only through its own rule.
- The Tourist API token lives in Secrets Manager (`tourist_estimate_token`, not created by this stack); only its
  name is in the configuration. No account ID, keys or tokens are stored in the repository.
- The bucket is encrypted (SSE-S3), blocks public access, enforces TLS and is versioned.

## Run it from zero

The AWS account is shared with other interns: all our resources live in the stack `NikolaDataLakeStack` and the
Glue databases `nikola_lviv` and `dp_nikola`. Always run `cdk diff` before `cdk deploy`/`cdk destroy` and stop
if it changes or deletes anything that is not ours.

### Prerequisites

- Python 3.12, Node.js and the AWS CDK CLI v2 (`npm install -g aws-cdk`), AWS CLI v2.
- An AWS SSO profile for the account (here `nikola`), and the account/region bootstrapped for CDK
  (`cdk bootstrap`, once per account and region — already done in the shared account).
- The Secrets Manager secret `tourist_estimate_token` in `eu-north-1` (provided; the stack only reads it).

### 1. Set up the project

```powershell
git clone <repository-url>; cd levi9-praksa
python -m venv .venv
.venv\Scripts\activate                     # Linux/macOS: source .venv/bin/activate
pip install -r infra/requirements.txt -r infra/requirements-dev.txt
ruff check .; ruff format --check .; pytest  # all must pass
```

### 2. Deploy

```powershell
$env:AWS_PROFILE = "nikola"                # bash: export AWS_PROFILE=nikola
aws sso login --profile nikola
cd infra
cdk diff NikolaDataLakeStack               # review: only [+] for a fresh deploy
cdk deploy NikolaDataLakeStack             # ~2 min
aws cloudformation describe-stacks --stack-name NikolaDataLakeStack --query "Stacks[0].Outputs"
```

The outputs give the bucket name (`DataLakeBucketName`, new on every fresh deploy) and the four function names.
From now on the pipeline runs by itself every day at 06:00 / 06:30 / 07:00 UTC.

### 3. Fill the pipeline now (optional, instead of waiting for the schedule)

Run the steps in order, each after the previous one has finished (from the repository root):

```powershell
# Bronze: copy pollution/weather (~5.5 min on the first run)
aws lambda invoke --function-name <BronzeIngestFunctionName> --cli-read-timeout 0 out.json
# Bronze: tourist data for all 48 dates (invokes the Lambda per date; existing files are skipped)
python src/backfill_tourist.py             # dry run: lists the dates
python src/backfill_tourist.py --run
# Silver (~1.5 min), then gold (~10–15 s)
aws lambda invoke --function-name <SilverTransformFunctionName> --cli-read-timeout 0 out.json
aws lambda invoke --function-name <GoldTransformFunctionName> --cli-read-timeout 0 out.json
```

Instead of the backfill script, the tourist Lambda can also be invoked with `{}` (catch-up of every missing
date). One date: `--cli-binary-format raw-in-base64-out --payload '{"date":"2022-04-01"}'`.

### 4. Verify

```sql
SELECT * FROM dp_nikola.city_daily ORDER BY date;   -- 48 rows, 2022-03-30 .. 2022-05-16
```

Send Athena results to our bucket (`s3://<DataLakeBucketName>/athena-results/`) — per query, e.g. with
`aws athena start-query-execution --result-configuration OutputLocation=...` — and do not change the shared
`primary` workgroup. Run logs: CloudWatch Logs Insights on `SilverTransformLogs` (filter
`event = "silver_quality"`; only the drop reason `duplicate` is expected) and `GoldTransformLogs`
(`event = "gold_summary"`).

### 5. Analysis (DP-11)

The analysis of the gold table — three questions for a non-technical reader, answered in the one-page
[`analysis/report.md`](analysis/report.md) — is reproducible:

```powershell
$env:AWS_PROFILE = "nikola"
pip install -r analysis/requirements.txt       # matplotlib, nbconvert, ipykernel, once
python analysis/run_queries.py --verify        # runs analysis/NN_*.sql in Athena -> analysis/results/*.csv
python analysis/make_charts.py                 # results/*.csv -> analysis/charts/*.png (no AWS access)
```

`run_queries.py` reads the bucket name from the stack output `DataLakeBucketName` and passes
`s3://<bucket>/athena-results/` per query, so the `primary` workgroup is not changed. `--verify` recomputes every
column of every query in pandas from the whole table and saves the CSVs only if everything matches.

### 6. Forecast (DP-12)

[`analysis/forecast.ipynb`](analysis/forecast.ipynb) tries to forecast tomorrow's PM2.5/PM10 from the gold table
and compares a linear regression (time features + visitors) with the naive baseline *tomorrow = today* by MAE
on the last 14 days. Result: **not assessable** — the Lviv pollution feed is constant, so both MAEs are zero up
to float rounding and there is nothing to forecast (the notebook shows this, its doubt check and limitations).
The logic is in `analysis/forecast.py` (unit-tested in `tests/test_forecast.py`). Rerun (read-only Athena query,
same result location as above):

```powershell
python -m nbconvert --to notebook --execute --inplace analysis/forecast.ipynb
```

## Delete everything

```powershell
cd infra
cdk diff NikolaDataLakeStack               # make sure only our stack is involved
cdk destroy NikolaDataLakeStack
```

This removes the data lake bucket with all bronze/silver/gold data and Athena results, the four Lambdas, their
roles and log groups, the EventBridge rules and both Glue databases with their tables. It does **not** touch
the source bucket, the Secrets Manager secret, the CDK bootstrap resources or anything of other interns. A new
deploy starts from an empty bucket with a new name; run step 3 again to refill it.

## Repository layout

```
src/
  bronze_ingest/handler.py     copy source files to bronze/
  bronze_tourist/handler.py    Tourist API -> bronze/tourist/ (single date or catch-up)
  silver_transform/            transforms.py, tourist.py, quality.py (pure) + handler.py (I/O)
  gold_transform/              city_daily.py (pure, gold schema) + handler.py (I/O)
  backfill_tourist.py          invoke the tourist Lambda for every bronze pollution date
  download_sample.py           download a local sample (S3 + API) into data/
tests/                         unit tests (moto for S3, Secrets Manager, Glue)
infra/                         CDK app: infra/data_lake_stack.py, tests in infra/tests/unit/
docs/data-profile.md           sources, schemas, quality rules, gold metric definitions
docs/adr/                      architecture decision records
analysis/                      DP-11: Athena SQL (NN_*.sql), run_queries.py, make_charts.py,
                               results/*.csv, charts/*.png and the one-page report.md;
                               DP-12: forecast.ipynb + forecast.py (baseline vs linear model)
tasks/                         ticket specs (DP-<n>.md), current plan and todo
```

## Development

```powershell
pytest                                     # all tests (root)
ruff check .; ruff format --check .        # lint and formatting
cd infra; cdk synth                        # render the CloudFormation template
```

`ruff check`, `ruff format --check` and `pytest` must pass before every commit. Branches are
`feature/DP-<n>-<description>` from `develop`; pull requests target `develop` and are merged after the mentor's
approval.
