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

- [ ] Three `AWS::Events::Rule` resources in `NikolaDataLakeStack`: `cron(0 6 * * ? *)` → bronze ingest +
      bronze tourist, `cron(30 6 * * ? *)` → silver, `cron(0 7 * * ? *)` → gold; CDK unit tests check the
      schedules, the targets and the `lambda:InvokeFunction` permissions (principal `events.amazonaws.com`,
      source = the matching rule).
- [ ] `BronzeTouristFunction` invoked with an EventBridge scheduled event (no `date`) succeeds and fetches only
      the missing dates; invoked with `{"date": "YYYY-MM-DD"}` it behaves exactly as before. Unit tests (moto)
      cover both, including one failing date.
- [ ] The other three Lambdas succeed with an EventBridge scheduled event (handlers ignore the event; covered by
      a test).
- [ ] Test from zero (with confirmation): `cdk destroy` and `cdk deploy` succeed, `cdk diff` touched only our
      resources, the secret still exists; after the manual run Athena `SELECT * FROM dp_nikola.city_daily ORDER
      BY date` → 48 rows, one per date.
- [ ] The schedule runs on its own at least once after the deploy (CloudWatch logs of all four Lambdas at
      06:00 / 06:30 / 07:00 UTC, no errors; gold still 48 rows).
- [ ] `README.md` (English, Mermaid data-flow diagram, deploy/run/destroy from zero) and one ADR in `docs/adr/`.
- [ ] `ruff check`, `ruff format --check` and `pytest` pass.
- [ ] Commit messages are `DP-9: ...`; the PR to `develop` is open with the review report and the
      control-question answer.

## Git and skills

- Branch `feature/DP-9-orkestracija`; commit messages in English, starting with `DP-9:`
  (e.g. `DP-9: Add EventBridge schedule`). PR to `develop`, merged only after the mentor approves.
- Cycle: `tasks/DP-9.md` → `/plan` → plan review → `/build` step by step (red → green for the tourist
  scheduled mode and the CDK rules) → `security-and-hardening` pass → `/agent-skills:review` (report ready to
  post as a PR comment) → `documentation-and-adrs` (README + ADR) → PR. On any unexpected error:
  `debugging-and-error-recovery`.
