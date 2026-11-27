# ADR 0001: Transformations in pandas inside AWS Lambda, not in AWS Glue ETL

## Status

Accepted

## Date

2026-11-27 (recorded in DP-9; the decision was made in DP-6 with the silver layer and kept in DP-8 for gold)

## Context

The silver and gold layers need a compute service to turn the raw bronze files into tables that Athena can
query. The facts that shaped the choice:

- **Data volume is tiny.** Bronze holds ~4 100 CSV files (2 059 pollution + 2 060 weather), each a header plus
  one row, and 48 Tourist API JSON files. Silver is 1 031 + 1 031 + 240 rows; gold is 48 rows. Everything fits in
  memory many times over.
- **Many small files, not big ones.** The cost of a run is dominated by reading thousands of tiny S3 objects,
  not by computation.
- **The logic is row/table logic that must be exact:** typing, UTC → Lviv local date (`Europe/Kyiv`),
  "latest delivery wins" deduplication using the timestamp in the file name, unit conversion, data quality
  rules with counted drop reasons, and the 15-column gold contract shared with other interns (DP-13). It has to
  be unit-tested in isolation.
- **The runs are short and rare:** one silver and one gold run per day (plus manual reruns), each rebuilding
  its tables from scratch.
- **Environment:** a sandbox AWS account shared with other interns, one developer, infrastructure in AWS CDK
  (Python), and the requirement that the whole stack can be destroyed and rebuilt from zero.
- **Output must land in the Glue Data Catalog** so Athena sees it right away.

## Decision

Run the silver and gold transformations as **Python 3.12 AWS Lambda functions using pandas**, with the
**AWS SDK for pandas (awswrangler)** for S3 I/O and catalog registration:

- pandas, pyarrow and awswrangler come from the official AWS-managed layer `AWSSDKPandas-Python312:32`; the
  Lambda assets contain only our code. The local dev environment pins the same library versions
  (`infra/requirements-dev.txt`), so tests run against what Lambda runs.
- The transformation logic lives in pure modules (`transforms.py`, `tourist.py`, `quality.py`,
  `city_daily.py`) with unit tests; `handler.py` only does I/O.
- `wr.s3.to_parquet(dataset=True, mode="overwrite", database=..., table=...)` writes Parquet and creates or
  updates the Glue table in one call — no crawler.
- One Lambda per layer (`SilverTransformFunction`, `GoldTransformFunction`), each with its own least-privilege
  role, `reserved_concurrent_executions=1`, and started daily by EventBridge (DP-9).

Measured: silver ≈ 81 s at 1 024 MB, gold ≈ 10–15 s at 512 MB (≈ 365 MB used).

## Alternatives considered

### AWS Glue ETL job (Spark / PySpark)

- Pros: the AWS-native ETL service; scales to very large data; Glue job bookmarks; integrated with the catalog.
- Cons: built for distributed processing of large datasets — here a cluster would read ~4 100 one-row files,
  the classic Spark small-files case, to produce a few thousand rows. Every run pays for a job start-up and a
  minimum number of workers (billing per DPU-hour with a minimum duration per run), which for our data is
  far more than the work itself. Local development and testing need the Glue libraries (e.g. the Glue Docker
  image) instead of plain `pytest`; the job script is a separate artifact.
- **Rejected:** heavier, slower to start and more expensive per run than the data justifies, and harder to
  unit-test, with no benefit at this scale.

### AWS Glue Python shell job

- Pros: no Spark; small capacity; can run pandas.
- Cons: still a separate job type with its own runtime and library management, a script uploaded to S3, and a
  separate trigger/permission model next to the Lambdas we already have for bronze. Nothing it offers is
  missing in Lambda for a run of 1–2 minutes.
- **Rejected:** a second compute model for no gain; Lambda keeps all four steps uniform (same runtime, same
  CDK construct, same logging, same tests; silver and gold share the pandas layer).

### SQL in Athena (CTAS / `INSERT INTO`, or dbt on Athena)

- Pros: no compute to manage; SQL is easy to read; pays only per data scanned.
- Cons: the bronze files have no extension and need path-based deduplication (latest delivery from the file
  name), time-zone conversion and per-reason quality counting — possible in SQL but much harder to express and
  to unit-test than pandas functions. Partition and table management of CTAS output, and the query result
  location in a shared account, add moving parts.
- **Rejected for now:** a reasonable option for gold-style aggregations at larger scale, but the logic is
  clearer and better tested in Python.

### Amazon EMR / EMR Serverless

- **Rejected:** a cluster platform for big data; operationally the heaviest choice and unjustified for
  kilobytes of data.

## Consequences

- Positive:
  - Cheap and fast: a daily run is a couple of minutes of Lambda time, with no idle cluster.
  - Pure functions + `pytest` + `moto`: every rule (dedup, time zone, quality checks, metrics, gold schema) is
    covered by fast unit tests that run locally and in CI-style checks.
  - One deployment tool (CDK) and one compute model for all four steps; the stack can be destroyed and rebuilt
    from zero in minutes.
  - awswrangler registers the Glue tables, so Athena can query silver and gold right after a run.
- Negative / limits we accept:
  - **Lambda limits:** 15 minutes per run, up to 10 GB memory, ephemeral `/tmp` storage. pandas holds the
    whole dataset in memory; silver already reads every bronze file on each run (full rebuild).
  - **Layer coupling:** we depend on the AWS-managed pandas layer version; the layer ARN in the stack and the
    pinned dev versions must be upgraded together.
  - **Full rebuilds:** no incremental processing (no Glue bookmarks); fine at this size, wasteful at a large one.
- When to revisit (write a new ADR that supersedes this one):
  - silver run time approaches ~10 minutes or memory use approaches the Lambda maximum;
  - the data grows by orders of magnitude (many cities/stations, years of hourly data, files in the GB range);
  - incremental processing becomes necessary. Then Glue ETL (Spark) or Athena/dbt SQL transformations, with
    incremental loads, become the better fit.
