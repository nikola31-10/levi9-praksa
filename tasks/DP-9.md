# DP-9: Orchestration and MVP

**Role:** Data Engineer
**Branch:** `feature/DP-9-orkestracija` (from `develop`, which already contains DP-8 and the DP-5 cleanup)
**Depends on:** DP-4 – DP-8 (bronze ingest, bronze tourist, silver, gold Lambdas in `NikolaDataLakeStack`)

## Goal

The whole pipeline runs by itself, every day, without anyone invoking it, and it can be rebuilt from zero
(`cdk destroy` → `cdk deploy` → run → the same 48 gold rows).

## What to do

1. **Schedules.** Three EventBridge rules (`aws_events.Rule` in CDK) start the steps every day, in order:
   - **bronze at 06:00 UTC** — one rule with two targets: `BronzeIngestFunction` and `BronzeTouristFunction`;
   - **silver at 06:30 UTC** — `SilverTransformFunction`;
   - **gold at 07:00 UTC** — `GoldTransformFunction`.

   All times are **UTC**: `aws_events.Rule` cron expressions have no time zone. In Lviv (`Europe/Kyiv`) that is
   08:00 / 08:30 / 09:00 in winter (EET, UTC+2) and 09:00 / 09:30 / 10:00 in summer (EEST, UTC+3).
2. **Scheduled invocation must work.** A scheduled rule sends an EventBridge "Scheduled Event" (no `date` key).
   Today `BronzeTouristFunction` rejects such an event (`ValueError: date must be a YYYY-MM-DD string, got
   NoneType`), so the tourist step must get a defined behaviour for an event without `date` (see the plan).
   The other three Lambdas ignore their event and need no change.
3. **Test from zero** (each AWS step only after the user's explicit confirmation):
   `cdk diff` → `cdk destroy NikolaDataLakeStack` → `cdk deploy NikolaDataLakeStack` → run bronze ingest,
   tourist backfill, silver, gold by hand → Athena `SELECT * FROM dp_nikola.city_daily ORDER BY date` returns
   **48 rows** (2022-03-30 – 2022-05-16).
4. **Documentation** (with the `documentation-and-adrs` skill, once the pipeline works):
   - a complete `README.md` in English: what the project does, architecture, how to deploy and run it from
     zero, how to delete it, and a Mermaid diagram of the data flow;
   - one ADR: transformations in pandas inside AWS Lambda instead of AWS Glue ETL (decision, reasons,
     rejected alternatives).
5. Open a PR to `develop` with the review report and the answer to the control question.

**Control question:** Draw/describe the data flow without looking at the code.

## Safety rules

- **Never** write to or delete from the source bucket `levi9-praksa-2026-data`; any new access to it is
  read/list only, limited to `pollution/1979 - Zelena 27, Lviv, Ukraine/`.
- **Never** touch other interns' resources (stacks, buckets, Lambdas, rules, Glue databases `dp_*`,
  `levi9_*`, `silver`, the Athena `primary` workgroup settings). Our stack is `NikolaDataLakeStack`, our Glue
  databases are `nikola_lviv` and `dp_nikola`.
- **Never** run `cdk destroy` or `cdk deploy` without the user's explicit confirmation, each time. Always run
  `cdk diff` first and stop if it changes or deletes (`[-]`/`[~]`) anything that is not ours.
- The Secrets Manager secret `tourist_estimate_token` is not ours: it is only imported (read), never created,
  changed or deleted, and `cdk destroy` must leave it in place. The token is never logged.
- No secrets, tokens or the AWS account ID in code, configuration, tests, the README or the ADR.
- IAM stays least privilege: EventBridge may invoke only the four target functions, each through its own rule;
  no wildcard actions.

## Acceptance criteria

- [x] Three `AWS::Events::Rule` resources in `NikolaDataLakeStack`: `cron(0 6 * * ? *)` → bronze ingest +
      bronze tourist, `cron(30 6 * * ? *)` → silver, `cron(0 7 * * ? *)` → gold; CDK unit tests check the
      schedules, the targets and the `lambda:InvokeFunction` permissions (principal `events.amazonaws.com`,
      source = the matching rule).
- [x] `BronzeTouristFunction` invoked with an EventBridge scheduled event (no `date`) succeeds and fetches only
      the missing dates; invoked with `{"date": "YYYY-MM-DD"}` it behaves exactly as before. Unit tests (moto)
      cover both, including one failing date.
- [x] The other three Lambdas succeed with an EventBridge scheduled event (handlers ignore the event; covered by
      a test).
- [x] Test from zero (with confirmation): `cdk destroy` and `cdk deploy` succeed, `cdk diff` touched only our
      resources, the secret still exists; after the manual run Athena `SELECT * FROM dp_nikola.city_daily ORDER
      BY date` → 48 rows, one per date.
- [x] The schedule runs on its own at least once after the deploy (CloudWatch logs of all four Lambdas at
      06:00 / 06:30 / 07:00 UTC, no errors; gold still 48 rows). *(Checked in DP-10 on 2026-11-30: three
      scheduled runs, 2026-11-28 / 29 / 30, every one complete — see Result.)*
- [x] `README.md` (English, Mermaid data-flow diagram, deploy/run/destroy from zero) and one ADR in `docs/adr/`.
- [x] `ruff check`, `ruff format --check` and `pytest` pass.
- [x] Commit messages are `DP-9: ...`; the PR to `develop` is open with the review report and the
      control-question answer. *(PR #9, merged into `develop` after the mentor's approval.)*

## Git and skills

- Branch `feature/DP-9-orkestracija`; commit messages in English, starting with `DP-9:`
  (e.g. `DP-9: Add EventBridge schedule`). PR to `develop`, merged only after the mentor approves.
- Cycle: `tasks/DP-9.md` → `/plan` → plan review → `/build` step by step (red → green for the tourist
  scheduled mode and the CDK rules) → `security-and-hardening` pass → `/agent-skills:review` (report ready to
  post as a PR comment) → `documentation-and-adrs` (README + ADR) → PR. On any unexpected error:
  `debugging-and-error-recovery`.

## Decisions (confirmed by the user, 2026-11-27)

1. **Tourist without `date` → catch-up:** every pollution day folder of the Lviv location in the **source**
   bucket that has no `bronze/tourist/<date>.json` yet is fetched. Dates come from the source, not from
   `bronze/pollution/`, because the ingest starts at the same moment (06:00) and needs ~6 min on a fresh stack.
   Rejected: "today/yesterday" from `event.time` (the data is from 2022, 2026 dates join nothing, a missed day
   is never repaired) and a constant date in the rule input. Manual `{"date": ...}` calls and
   `backfill_tourist.py` are unchanged.
2. Silver and gold: `max_event_age = 25 min`, `retry_attempts = 2`, on both async hops (EventBridge target
   `RetryPolicy` — whose default would be 24 h — and Lambda `EventInvokeConfig`). Bronze keeps the defaults.
3. Tourist Lambda timeout 90 s → 15 min (a from-zero catch-up of 48 dates).
4. ADR at `docs/adr/0001-pandas-in-lambda-instead-of-glue-etl.md`.

## Result

- **Code (TDD):** `bronze_tourist/handler.py` — `parse_event` returns no date when the key is absent
  (`{"overwrite": true}` without a date and a bad `date` value still raise); `source_dates` lists the source day
  folders (`Delimiter="/"`, only our location, chronological); `catch_up` skips existing files, reads the token
  once and only if something is missing, keeps going after a failing date and raises at the end listing the
  failed dates. New tests with moto (missing/existing dates, scheduled event and `{}`, one failing date, token
  read once / not at all, never logged, no source dates, `{"date": ...}` without source config). The handler
  tests of ingest, silver and gold now run with a real-shaped scheduled event (`tests/conftest.py`).
- **CDK:** `BronzeSchedule` `cron(0 6 * * ? *)` → ingest + tourist, `SilverSchedule` `cron(30 6 * * ? *)`,
  `GoldSchedule` `cron(0 7 * * ? *)`; one `lambda:InvokeFunction` permission per target, limited to its rule;
  no custom input (the targets get the scheduled event); silver/gold async config as in decision 2. Tourist
  role: `s3:ListBucket` on `levi9-praksa-2026-data` with `s3:prefix` = `pollution/1979 - Zelena 27, Lviv,
  Ukraine/*` only (no object read, no write); env `SOURCE_BUCKET`, `CITY_LOCATION`; timeout 15 min.
- **Checks:** `ruff check`, `ruff format --check` clean; `pytest` 342 passed; `cdk synth` OK.
  `security-and-hardening` pass: no findings (folder names are parsed strictly before they reach a key or the
  API; catch-up never overwrites; token not logged; only a fake `000000000000` account in tests; no new
  dependencies).
- **Test from zero (2026-11-27, each step confirmed by the user):**
  - `cdk diff` on the old stack: only our new rules, permissions, invoke configs and the tourist
    policy/env/timeout/code.
  - `cdk destroy`: stack, bucket, `nikola_lviv`, `dp_nikola`, Lambdas and log groups gone; the secret
    `tourist_estimate_token`, the other 6 stacks and 8 Glue databases unchanged.
  - `cdk diff` before deploy: all `[+]`; `cdk deploy` in 130 s; new bucket name; the three rules `ENABLED`,
    the bronze rule with both targets.
  - Manual run: bronze ingest 5.5 min (2 059 pollution + 2 060 weather files); `backfill_tourist.py --run`
    48 written / 0 failed; catch-up with a scheduled-event payload after removing
    `bronze/tourist/2022-04-20.json` from our bucket → `{"dates": 48, "written": ["2022-04-20"], "skipped": 47,
    "failed": []}` in 4 s (the source listing works with the narrow IAM), rerun → 48 skipped; silver 81 s
    (1 031 / 1 031 / 240 rows, only `duplicate` drops, 48 partitions each); gold 15 s (48 rows, 45 complete
    days, no day without a source).
  - Athena (results to the new bucket via `OutputLocation`, shared workgroup untouched):
    `SELECT * FROM dp_nikola.city_daily ORDER BY date` → **48 rows**, 48 dates 2022-03-30 – 2022-05-16,
    15 columns; same numbers as DP-8 (incomplete days 10 / 19 / 12 hours).
- **Docs:** `README.md` (what, architecture, Mermaid data flow, schedule in UTC, deploy/fill/verify from zero,
  destroy), ADR 0001 (pandas in Lambda instead of Glue ETL), `CLAUDE.md`, `docs/data-profile.md`.
- **Found on the way:** Windows PowerShell 5.1 `Get-Content`/`Set-Content` corrupts UTF-8 (`—`, `→`) — caught
  before push and fixed; the Windows AWS CLI cannot read Git Bash `/tmp` paths. Both noted in `CLAUDE.md`.
- **Code review** (independent agent, at `b329d66`): **approve**, no critical or required findings. Fixed in
  `30cffe3`: the source bucket is imported once and shared by the ingest and tourist Lambdas (synthesized
  template unchanged); "a late retry never overlaps the next step" softened in README/CLAUDE.md/stack comment
  (the 25-min event age counts per async hop, so it bounds late retries but is no hard guarantee; Step Functions
  would chain by success); ADR: only silver and gold use the pandas layer; run durations aligned (5.5 min,
  10–15 s). Mutation check of the new code (in a separate worktree): 10/10 mutants of the catch-up logic
  (overwrite guard, skip check, raise on failure, continue after failure, token once, `Delimiter`, trailing
  slash, sorting, empty listing, `date` key check) and 3/3 CDK mutants (`s3:prefix` condition, target
  `RetryPolicy`, tourist target) are caught by the tests. After the fixes: `ruff` clean, `pytest` 342 passed,
  `cdk synth` OK.
- **Scheduled runs (checked 2026-11-30, in DP-10):** CloudWatch Logs Insights over the four log groups from
  2026-11-28 00:00 UTC: every day (28, 29, 30 Nov) one invocation per Lambda at the planned time — tourist
  catch-up and bronze ingest at 06:00 (≈5 s / ≈9–10 s, nothing new to copy or fetch), silver at 06:30 (≈77 s;
  1 031 / 1 031 / 240 rows, only `duplicate` drops, 0 rejected files), gold at 07:00 (≈10 s; `gold_summary`
  48 rows, 48 dates, 45 complete days). 0 log lines with `WARNING`, `ERROR`, `Traceback` or `timed out`.
  Athena: `dp_nikola.city_daily` → 48 rows, 48 distinct dates, 2022-03-30 – 2022-05-16.
