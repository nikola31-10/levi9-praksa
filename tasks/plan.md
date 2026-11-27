# DP-9 plan: Orchestration and MVP

Source spec: `tasks/DP-9.md`. Task list: `tasks/todo.md`.
The DP-8 plan is in git history (`git show 2f9dd17:tasks/plan.md`).

## Overview

Three EventBridge rules in `NikolaDataLakeStack` start the existing Lambdas every day at 06:00 / 06:30 /
07:00 **UTC**. The only code change is in `BronzeTouristFunction`, which today cannot be started by a schedule.
Then the stack is destroyed and rebuilt from zero (with confirmation), the pipeline is run by hand and checked
in Athena (48 rows), and the project gets a README and an ADR.

## What EventBridge sends, and how each Lambda reacts (checked in the code)

A scheduled `aws_events.Rule` with a `LambdaFunction` target and no custom input invokes the function
**asynchronously** with the scheduled event itself:

```json
{"version": "0", "id": "…", "detail-type": "Scheduled Event", "source": "aws.events",
 "account": "<account>", "time": "2026-11-28T06:00:00Z", "region": "eu-north-1",
 "resources": ["arn:aws:events:eu-north-1:<account>:rule/<rule-name>"], "detail": {}}
```

| Lambda | Uses the event? | With the scheduled event today |
|---|---|---|
| `BronzeIngestFunction` (`src/bronze_ingest/handler.py`) | no — config from env | works: copies new files, skips existing ones |
| `BronzeTouristFunction` (`src/bronze_tourist/handler.py`) | yes — `parse_event` needs `date` | **fails**: `parse_date(None)` → `ValueError: date must be a YYYY-MM-DD string, got NoneType` |
| `SilverTransformFunction` | no | works: rebuilds the three silver tables |
| `GoldTransformFunction` | no | works: rebuilds `city_daily` |

**There is no default date for the tourist Lambda.** `event.get("date")` is `None` and the handler raises. An
async invocation that raises is retried by Lambda twice (≈1 and ≈2 min later), fails the same way three
times and the event is dropped — the tourist step would never run on its own.

### Decision needed: what the tourist step fetches when there is no `date`

| Option | What it does | Verdict |
|---|---|---|
| **A. Catch-up (recommended)** | No `date` key → list the day folders of `pollution/<Lviv location>/` in the **source** bucket, convert `DD-MM-YYYY` → `YYYY-MM-DD`, and fetch each date whose `bronze/tourist/<date>.json` does not exist yet (existing ones are skipped, as today). One failing date does not stop the others; the invocation fails at the end if any date failed, so the error is visible and the async retry fetches only what is still missing. | Tourist data exists for exactly the dates that have measurements, which is what silver and gold join on. A new day in the source gets its tourist file the same morning; a missed day is fixed by the next run. A from-zero deploy fills all 48 dates by itself. |
| B. "Today"/"yesterday" from `event["time"]` | Fetch one date derived from the event time (UTC). | Rejected: the source data is 2022-03-30 – 2022-05-16, so 2026 dates never join anything; it is unknown whether the API answers for 2026; a missed day is never repaired. |
| C. Constant input in the rule (`RuleTargetInput.from_object({"date": …})`) | The rule always sends the same date. | Rejected: one fixed date is not a daily pipeline. EventBridge input transformers cannot cut `YYYY-MM-DD` out of `$.time` either. |

Why the dates come from the **source** bucket and not from `bronze/pollution/`: the ingest and the tourist
targets start at the same moment (06:00). On a from-zero day the ingest needs ~6 min, so `bronze/pollution/`
would still be (partly) empty when the tourist step lists it. Listing the source has no such race. The tourist
role gets only `s3:ListBucket` on the source bucket with the condition `s3:prefix` =
`pollution/1979 - Zelena 27, Lviv, Ukraine/*` — no `GetObject`, no write. Manual `{"date": …}` calls and
`src/backfill_tourist.py` keep working unchanged.

## Time zone

`aws_events.Rule` schedules are always **UTC** (`events.Schedule.cron(minute="0", hour="6")` →
`cron(0 6 * * ? *)`). Rules have no time-zone option (only EventBridge *Scheduler* has one, and the ticket
asks for `aws_events.Rule`). Local times: Lviv 08:00/08:30/09:00 (winter, UTC+2) and 09:00/09:30/10:00
(summer, UTC+3); Belgrade one hour earlier. The UTC schedule never shifts with daylight saving, so the 30-min
gaps stay exactly 30 min all year.

## Ordering and timing

The steps are chained by **time**, not by success: silver at 06:30 does not know whether bronze succeeded.
That is acceptable here because every step is idempotent (bronze skips existing files, silver and gold rebuild
from scratch), and the gaps are larger than the runtimes:

| Step | Runtime (measured) | Window until the next step |
|---|---|---|
| Bronze ingest | ~6 min first run, seconds afterwards (timeout 10 min) | 30 min |
| Bronze tourist (catch-up) | ~1 s per missing date; 48 dates ≈ 1 min with occasional 503 retries | 30 min |
| Silver | ~1.5 min (timeout 5 min) | 30 min |
| Gold | ~10 s (timeout 2 min) | — |

- Async retries: Lambda retries a failed async invocation twice. For silver and gold set
  `max_event_age = 25 min` (`configure_async_invoke`), so a late retry or a throttled event (both have
  `reserved_concurrent_executions=1`) is dropped instead of running into the next step.
- Step Functions (one state machine: bronze → silver → gold, on success) would chain by success instead of
  time; rejected for this ticket because the spec asks for three `aws_events.Rule`s. Noted in the README as a
  possible next step.

## Architecture decisions

- **One rule per layer**, three rules: `BronzeSchedule` (two targets), `SilverSchedule`, `GoldSchedule`, CDK
  generated names (prefixed by the stack name, so unique in the shared account), on the default event bus,
  `description` with the UTC time. `targets.LambdaFunction` adds the `lambda:InvokeFunction` permission with
  `SourceArn` = that rule only.
- **Tourist handler:** `parse_event` returns `date = None` when the key is absent (the key present with a bad
  value still raises, as today). `handler` then calls a new `catch_up(...)` that lists the source dates and
  calls the existing `ingest_date` for each; the Secrets Manager token is read once per invocation, not per
  date. Return value: `{"dates": n, "written": [...], "skipped": k, "failed": [...]}`; non-empty `failed` →
  raise at the end (message lists the dates and the error text, never the token).
- **Tourist Lambda config:** new env vars `SOURCE_BUCKET`, `CITY_LOCATION`; timeout 90 s → **15 min** (the
  maximum): a from-zero catch-up of 48 dates usually takes ~1 min, but in the worst case (every call 503
  four times) one date takes ~47 s. If a run is cut off, the next run continues — files written are kept.
- **No change** to `BronzeIngestFunction`, silver, gold or `backfill_tourist.py`; a parametrized test confirms
  their handlers accept the scheduled event (the event is not read).

## Task list

### Phase 1: Tourist scheduled mode (TDD)

- [x] **1. Spec, plan, todo + tick DP-8** — this file, `tasks/DP-9.md`, `tasks/todo.md`, DP-8 PR item ticked.
  Commit `DP-9: Add DP-9 spec and plan`.
- [ ] **2. `source_dates` + catch-up** — red → green. Tests (moto S3 + patched `fetch_estimate`): scheduled
  event → lists the source day folders (only our location, `Delimiter="/"`), skips existing bronze files,
  writes the missing ones; `{}` behaves the same; a failing date does not stop the others and the run raises
  at the end with that date; `{"date": "2022-04-01"}` unchanged; `{"date": null}` still raises; the token is
  read once and never appears in logs. Commit `DP-9: Fetch missing tourist dates when invoked without a date`.

### Checkpoint A
`pytest` green, scheduled-event test output shown to the user.

### Phase 2: Infrastructure

- [ ] **3. Tourist Lambda IAM/env/timeout** — red → green (CDK assertions): `s3:ListBucket` on the source
  bucket with the `s3:prefix` condition, no `s3:GetObject`/`PutObject` on the source, new env vars, 15 min.
  Commit `DP-9: Let the tourist Lambda list source dates`.
- [ ] **4. EventBridge rules** — red → green: three rules with the exact cron expressions, the bronze rule
  targets exactly ingest + tourist, silver/gold rules one target each, four `AWS::Lambda::Permission` with
  principal `events.amazonaws.com` and the matching rule as source, `MaximumEventAgeInSeconds = 1500` for
  silver and gold. Handlers-ignore-event test for ingest/silver/gold. Commit
  `DP-9: Add EventBridge schedules for bronze, silver and gold`.

### Checkpoint B
`ruff check`, `ruff format --check`, `pytest`, `cdk synth` green; `security-and-hardening` pass (new IAM, new
trigger surface); review with the user.

### Phase 3: Test from zero (every AWS step only after explicit confirmation)

- [ ] **5. Before destroy:** `cdk diff` (expected: only our new rules, permissions, tourist policy/env/timeout,
  silver/gold `EventInvokeConfig`; stop on anything else). Note the current bucket name and the row count in
  Athena for comparison. Pick a time outside 05:50–07:15 UTC so the new rules do not fire during the test.
- [ ] **6. `cdk destroy NikolaDataLakeStack`** (confirm). Check: stack gone, our bucket gone, Glue databases
  `nikola_lviv` and `dp_nikola` gone, the secret `tourist_estimate_token` and all other interns' resources
  still there.
- [ ] **7. `cdk deploy NikolaDataLakeStack`** (confirm). New bucket name from the stack outputs (it changes).
- [ ] **8. Manual run in order:** bronze ingest (`--cli-read-timeout 0`, ~6 min) → tourist: `python
  src/backfill_tourist.py --run` (48 dates; also try one invoke with a scheduled-style event to show catch-up
  reports all 48 as skipped) → silver → gold. Check the `silver_quality` (only `duplicate`) and `gold_summary`
  lines.
- [ ] **9. Athena:** `SELECT * FROM dp_nikola.city_daily ORDER BY date` → 48 rows, 2022-03-30 – 2022-05-16.
  Query results go to the **new** bucket via `aws athena start-query-execution --result-configuration
  OutputLocation=s3://<new bucket>/athena-results/` (we never change the shared `primary` workgroup).
- [ ] **10. Scheduled run:** the next morning check CloudWatch logs of all four Lambdas at 06:00/06:30/07:00
  UTC (no errors; tourist catch-up: 48 skipped) and Athena again (48 rows).

### Phase 4: Document and ship

- [ ] **11. README.md** (`documentation-and-adrs`): what the project does, architecture (layers, Lambdas,
  schedule in UTC, Glue/Athena), Mermaid data-flow diagram, prerequisites, deploy and run from zero, verify in
  Athena, destroy, repository layout. Commit `DP-9: Add project README`.
- [ ] **12. ADR** `docs/adr/0001-pandas-in-lambda-instead-of-glue-etl.md`: context (≈4 200 tiny CSV files,
  ~2.5k silver rows, 48 gold rows, shared sandbox account), decision, reasons (cost per run, cold start vs.
  Glue job start-up, unit-testable pure pandas, one deploy tool, AWS SDK for pandas layer), rejected
  alternatives (Glue ETL/PySpark, Glue Python shell, Athena CTAS/dbt, EMR), consequences and when to revisit
  (15-min / memory limits, data growth). Commit `DP-9: Add ADR for pandas in Lambda`.
- [ ] **13. Docs:** `CLAUDE.md` (schedules, tourist modes, commands), `docs/data-profile.md` if needed,
  `tasks/DP-9.md` result. Commit `DP-9: Update docs after orchestration`.
- [ ] **14.** `/agent-skills:review` + report, push, PR to `develop` with the control-question answer.

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| A rule fires during the from-zero test | Test outside 05:50–07:15 UTC; all steps are idempotent and silver/gold have reserved concurrency 1 anyway. |
| Silver runs before bronze finished (time chaining) | 30-min gaps vs. ≤6-min runtimes; idempotent steps; the next day repairs a bad run. |
| Tourist catch-up hits the 15-min timeout (API down) | Files written so far are kept; next run continues; manual backfill still available. |
| `cdk destroy` touches something not ours | `cdk diff`/`cdk destroy` only on `NikolaDataLakeStack`; the secret is imported (`from_secret_partial_arn`), not owned; check the list of remaining resources after destroy. |
| Athena results location points to the deleted bucket | Pass `OutputLocation` per query (new bucket); the shared workgroup is not changed. |
| Unexpected daily cost | 4 short Lambda runs/day; ~4 200 S3 list/head calls per ingest run — negligible. |

## Decisions (confirmed by the user, 2026-11-27)

1. Tourist without `date`: **option A** — catch-up of the source dates of the Lviv location that have no
   `bronze/tourist/<date>.json` yet; manual `{"date": …}` calls and `backfill_tourist.py` stay unchanged.
2. `max_event_age = 25 min` on silver and gold (`configure_async_invoke`), with the retry setting made
   explicit (`retry_attempts = 2`, the Lambda default).
3. Tourist Lambda timeout 90 s → 15 min.
4. ADR at `docs/adr/0001-pandas-in-lambda-instead-of-glue-etl.md`.
