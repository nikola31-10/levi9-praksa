# DP-6 plan: Silver pollution and weather (pandas layer, Parquet, Glue)

Source spec: `tasks/DP-6.md` (decisions 1–9 confirmed by the user). Task list: `tasks/todo.md`.
The DP-5 plan is in git history (`git show 57fdc34:tasks/plan.md`).

## Context

**Goal:** a Lambda in `NikolaDataLakeStack` that reads all Lviv files from `bronze/pollution/` and
`bronze/weather/`, cleans them with small pure functions, and writes `silver/<dataset>/date=YYYY-MM-DD/*.parquet`
with `wr.s3.to_parquet(dataset=True, partition_cols=["date"], database="nikola_lviv", table=<dataset>)`.

**Starting point:** the DP-4/DP-5 patterns: one package per Lambda in `src/<name>/` (`handler="handler.handler"`,
asset = the folder, `ASSET_EXCLUDE`), own log group per Lambda, moto fixtures with fake credentials,
CDK tests with `assertions.Template`.

## Dependency graph

```
dev deps pinned to layer :32 (awswrangler, pandas, pyarrow, numpy, moto[glue])
        │
        ├── transforms.py (pure)                       ← unit tests, red → green per function
        │     ms_to_kmh · parse_delivery_time · cast_pollution / cast_weather
        │     add_time_columns (UTC ts, ISO 8601, Lviv local date) · keep_latest_delivery
        │     to_silver (composition)
        │
        ├── handler.py (I/O)                           ← moto S3 + Glue integration test
        │     list + parallel get of bronze CSVs → transforms → wr.s3.to_parquet (+ Glue)
        │
        └── data_lake_stack.py                         ← CDK assertion tests
              Glue DB nikola_lviv · layer ARN · Lambda · least-privilege IAM · output
                    │
                    └── cdk diff → deploy (confirm) → invoke → Athena checks → docs → review → PR
```

## Architecture decisions

- **Module layout:** `src/silver_transform/transforms.py` (pure, pandas only, no boto3/awswrangler import)
  and `src/silver_transform/handler.py` (boto3 + awswrangler). In Lambda the asset root is the folder, so the
  handler does `import transforms`; for tests, `pyproject.toml` adds `src/silver_transform` to `pythonpath`
  (tests import `transforms` and `silver_transform.handler`). Ruff isort first-party gets both names.
- **Pure functions (`transforms.py`):**
  - `ms_to_kmh(speed: pd.Series) -> pd.Series` — `× 3.6`, NaN stays NaN.
  - `parse_delivery_time(key: str) -> pd.Timestamp` — UTC timestamp from `...-firehose-2-YYYY-MM-DD-HH-MM-SS-<uuid>`;
    `ValueError` for a name without it (fail loudly instead of silently mis-ordering duplicates).
  - `cast_pollution(raw) / cast_weather(raw) -> DataFrame` — rename to the snake_case schema from decision 1,
    cast dtypes (`"None"` → NaN via `pd.to_numeric(errors="raise")` after mapping `"None"`), convert wind
    columns with `ms_to_kmh`; unknown/missing columns raise (schema drift must not pass silently).
  - `add_time_columns(df) -> DataFrame` — from `time_nano`: `measured_at` (tz-aware UTC),
    `measured_at_iso` (`%Y-%m-%dT%H:%M:%SZ`), `date` (Lviv local date via `tz_convert("Europe/Kyiv")`).
  - `keep_latest_delivery(df) -> DataFrame` — sort by `delivered_at`, `drop_duplicates(["location", "time_nano"],
    keep="last")`, drop `delivered_at`, stable order by `time_nano`, fresh index.
  - `to_silver(raw, dataset) -> DataFrame` — cast → time columns → dedup; fixed output column order.
  Inputs are never mutated (tests check this).
- **Handler:** lists `bronze/<dataset>/<location>/` (paginated), reads objects with a `ThreadPoolExecutor`
  (16 workers; ~2 060 tiny GETs) via boto3 and `pd.read_csv(dtype=str, keep_default_na=False)` (raw text in,
  so all typing happens in tested pure code), adds `delivered_at` from the key, then calls `to_silver` and
  `wr.s3.to_parquet(df, path=f"s3://{bucket}/silver/{dataset}/", dataset=True, mode="overwrite",
  partition_cols=["date"], database=..., table=dataset, dtype={"date": "date"})`. Returns
  `{dataset: {"files": n, "rows": m, "partitions": k}}` and logs the same. An empty bronze prefix raises
  (overwriting silver with nothing must not happen silently).
- **CDK:**
  - `glue.CfnDatabase` `nikola_lviv` (`catalog_id=Aws.ACCOUNT_ID`, no hard-coded account), removed by `cdk destroy`.
  - `lambda_.LayerVersion.from_layer_version_arn(..., AWS_SDK_PANDAS_LAYER_ARN)` — ARN constant with a comment
    (AWS-owned publisher account, version 32 = awswrangler 3.18.0).
  - Lambda: Python 3.12 x86_64, 1024 MB, 5 min, own log group, env from decision 7, output `SilverTransformFunctionName`.
  - IAM: `bucket.grant_read` on `bronze/pollution/*` and `bronze/weather/*` (List is needed for the paginator);
    `grant_read_write` + `grant_delete` on `silver/pollution/*` and `silver/weather/*`; one policy statement with
    the Glue actions awswrangler needs (`GetDatabase`, `GetTable`, `CreateTable`, `UpdateTable`, `DeleteTable`,
    `GetPartition(s)`, `BatchCreatePartition`, `CreatePartition`, `BatchDeletePartition`, `DeletePartition`,
    `UpdatePartition`, `BatchGetPartition`) on `catalog`, `database/nikola_lviv`, `table/nikola_lviv/*`.
    The exact set is confirmed by the moto test and the first real run; anything missing is added
    explicitly (no `glue:*`).
- **Athena checks after deploy** (read-only queries; results go to `s3://<data-lake>/athena-results/`, outside
  the medallion prefixes): row counts (1031/1031), `count(DISTINCT time_nano)`, `count(DISTINCT date)` (48),
  `DESCRIBE` types, and one weather row compared by hand with bronze (×3.6).

## Risks and unknowns

| Risk | Mitigation |
|---|---|
| Local pandas/pyarrow differ from the layer → green tests, broken Lambda | Read the versions from the layer zip (`get-layer-version-by-arn`, read-only) and pin them in step 1 |
| moto Glue does not support every call awswrangler makes | Step 8 shows it early; fallback: assert the S3 Parquet output with moto and inject the catalog write, verify the catalog in the real run |
| `Europe/Kyiv` unknown to the tz database in the layer | A unit test locally; first real run checks `date` values (fallback `Europe/Kiev`) |
| Missing Glue IAM action → `AccessDenied` in the first run | Debug with `debugging-and-error-recovery`, add the action + a CDK test, redeploy |
| `mode="overwrite"` deletes silver objects | Path is built only from fixed `silver/<dataset>/` prefixes; IAM delete limited to those prefixes |
| Shared account | Glue DB and stack prefixed `Nikola`/`nikola_`; `cdk diff` before deploy |

## Steps

Every step: `ruff check .`, `ruff format --check .`, `pytest` green → one `DP-6: ...` commit.
Steps 2–8 are strict TDD: show the failing run (red) and then the passing run (green).

1. **Dev dependencies (XS, no behavior)** — read the layer's pandas/pyarrow/numpy versions; pin
   `awswrangler==3.18.0` + those in `infra/requirements-dev.txt`, `moto[s3,secretsmanager,glue]`; pytest
   pythonpath + isort first-party. Commit `DP-6: Add pandas dev dependencies matching the Lambda layer`.
2. **`ms_to_kmh` (XS)** — tests: 1 m/s → 3.6, 10.71 → 38.556, 0 → 0, NaN stays NaN.
   `DP-6: Add wind speed conversion to km/h`.
3. **`parse_delivery_time` (XS)** — tests: a real bronze key → `2022-04-01 00:21:13+00:00`, a key without a
   timestamp → `ValueError`. `DP-6: Parse Firehose delivery time from file names`.
4. **`cast_pollution` / `cast_weather` (S)** — tests: names and dtypes per decision 1, `"None"` → NaN, wind in
   km/h, integers are int64, a missing column raises, input not mutated. `DP-6: Cast bronze columns to typed silver schema`.
5. **`add_time_columns` (S)** — tests: `1648771620000000000` → `measured_at` 2022-04-01 00:07 UTC,
   ISO `2022-04-01T00:07:00Z`, `date` 2022-04-01; 21:07 UTC → next local date.
   `DP-6: Add ISO 8601 time and Lviv local date columns`.
6. **`keep_latest_delivery` (S)** — tests: differing weather pair keeps the later delivery regardless of input
   order, identical pollution pair → one row, distinct hours untouched, `delivered_at` removed.
   `DP-6: Remove duplicate measurements keeping the latest delivery`.
7. **`to_silver` (S)** — test: two raw files of the same hour + one other hour → 2 rows with the final
   column order and types. `DP-6: Compose silver transformation`.
   **Checkpoint A:** full suite green; show the user a `to_silver` output on a sample from `data/full/`.
8. **Handler I/O (M)** — moto S3 + Glue test: bronze CSVs → handler → Parquet under
   `silver/<dataset>/date=YYYY-MM-DD/`, Glue table with the expected columns/partition, summary counts,
   empty prefix raises. `DP-6: Add silver transform Lambda handler`.
9. **CDK (M)** — tests first: Glue DB, layer ARN on the function, no bundled pandas in the asset, env,
   IAM scoped to the prefixes/DB, output. `DP-6: Add silver transform Lambda to data lake stack`.
   **Checkpoint B:** `cdk synth`, `security-and-hardening` pass (threat model + Common Rationalizations),
   review with the user.
10. **Deploy and verify (confirm first)** — `cdk diff` (stop on `[-]`/`[~]` of resources that are not ours) →
    `cdk deploy NikolaDataLakeStack` → invoke → Athena checks.
11. **Docs** — `CLAUDE.md` and `docs/data-profile.md` translated to English and updated (silver schema,
    commands, decisions). `DP-6: Update docs after silver transform`.
12. **Review and PR** — `/agent-skills:review` + security pass → report as a PR comment; reread TDD
    Common Rationalizations; push; PR to `develop` with the control-question answer (`gh` is not installed,
    so the user opens the PR from the prepared title/description, or installs `gh`).
