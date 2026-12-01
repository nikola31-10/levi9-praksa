# DP-12 todo (spec in `tasks/DP-12.md`, plan in `tasks/plan.md`)

- [x] 0. Branch `feature/DP-12-prognoza` from an up-to-date `develop` (DP-11 merged as PR #11); spec + tick DP-11 (`DP-12: Add DP-12 task spec`)
- [x] 1. Plan + todo (`DP-12: Add DP-12 plan`)
- [x] 2. `analysis/forecast.py` + `tests/test_forecast.py` — red → green (`DP-12: Add forecast helpers for baseline and linear model`)
- [x] 3. `analysis/forecast.ipynb`: load, pairs, split, baseline, model, MAE table, sanity check, chart; outputs grepped for account data (`DP-12: Add forecast notebook ...`)
- [x] Checkpoint A: MAE table checked against the raw outputs (user asked for one continuous run; shown in the final summary)
- [x] 4. `doubt-driven-development` on "model vs baseline" — 2 cycles, fixes in `6e0a92b`; findings in the notebook and `tasks/DP-12.md`
- [x] 5. Conclusion + limitations in the notebook; docs (`README.md` / `CLAUDE.md`)
- [x] 6. ruff + pytest, `/agent-skills:review` with security-and-hardening, report in `tasks/DP-12.md`, push; no PR until the user reviews — review approve, suggestions + nits fixed; branch pushed; PR waiting for the user

---

# DP-11 todo (archive)

- [x] 0. Branch `feature/DP-11-analiza` from an up-to-date `develop` (DP-10 merged as PR #10); spec + tick DP-10 (`DP-11: Add DP-11 task spec`)
- [x] 1. Plan + todo (`DP-11: Add DP-11 plan`)
- [x] 2. SQL `00`–`03` + `run_queries.py --verify`, run in Athena, results saved — verify OK (48 rows recomputed, 0 differences); ruff clean, pytest 342 passed (`DP-11: Add Athena queries for the analysis`)
- [x] Checkpoint A: sample rows + verify output shown to the user, checked by hand (approved)
- [x] 3. Three charts with `make_charts.py` (`DP-11: Add analysis charts`) — plus `04_daily_series.sql` (chart data, included in `--verify`)
- [x] 4. One-page `analysis/report.md` (`DP-11: Add analysis report`) — numbers cross-checked against `results/*.csv` and the `make_charts.py` output
- [x] Checkpoint B: report reviewed with the user (approved; condensed to 475 words to fit one page)
- [x] 5. Docs: `README.md` / `CLAUDE.md` (`DP-11: Update docs after analysis`)
- [x] 6. `/agent-skills:review` + report in `tasks/DP-11.md`; PR only after the user's go-ahead — review: request changes (small), 3 Required fixed in `45554f8`; report recorded; PR #11 merged

---

# DP-10 todo (archive)

- [x] 1. Branch `feature/DP-10-code-simplify` from an up-to-date `develop` (DP-9 merged as PR #9)
- [x] 2. Close DP-9 leftovers: scheduled runs 2026-11-28 / 29 / 30 checked in CloudWatch (no warnings/errors), Athena `dp_nikola.city_daily` 48 rows; PR item ticked
- [x] 3. Spec + tick DP-9 (`DP-10: Add DP-10 spec`)
- [x] 4. `code-simplification` on `src/silver_transform/transforms.py`; ruff, pytest (342 passed), `cdk synth`, golden comparison 78 cases / 0 differences (`DP-10: Simplify transforms without behavior changes`)
- [x] 5. `/agent-skills:review` + report in `tasks/DP-10.md`, push, PR to `develop` with the control-question answer — review approve (2 docstring nits fixed); PR #10 merged

---

# DP-9 todo (archive)

- [x] 1. Spec, plan, todo + tick DP-8 (`DP-9: Add DP-9 spec and plan`)
- [x] 2. Tourist catch-up mode for events without `date` — red → green (`DP-9: Fetch missing tourist dates when invoked without a date`)
- [x] Checkpoint A: suite green (329 passed), scheduled-event test output shown to the user
- [x] 3. CDK: tourist source listing IAM, env vars, timeout — red → green (`DP-9: Let the tourist Lambda list source dates`)
- [x] 4. CDK: three EventBridge rules (06:00 / 06:30 / 07:00 UTC) — red → green (`DP-9: Add EventBridge schedules for bronze, silver and gold`)
- [x] Checkpoint B: `cdk synth`, `security-and-hardening` pass (no findings), review with the user — 342 tests passed
- [x] 5. `cdk diff` before destroy (stop on anything not ours) — only our new rules, permissions, invoke configs, tourist policy/env/timeout/code (2026-11-27)
- [x] 6. `cdk destroy NikolaDataLakeStack` (with confirmation) + check what is left — stack, bucket, `nikola_lviv`, `dp_nikola`, Lambdas, log groups gone; secret and the other 6 stacks / 8 Glue databases unchanged (2026-11-27)
- [x] 7. `cdk deploy NikolaDataLakeStack` (with confirmation) — `cdk diff` all `[+]`; deployed in 130 s; 3 rules ENABLED, bronze rule → ingest + tourist
- [x] 8. Manual run: bronze ingest → tourist backfill → silver → gold — ingest 5.5 min (2059 + 2060 files); backfill 48 written / 0 failed; catch-up with a scheduled event refilled a removed date (48 dates, 1 written, 47 skipped), rerun 48 skipped; silver 81 s (1031 / 1031 / 240 rows, only `duplicate`); gold 15 s (48 rows, 45 complete days)
- [x] 9. Athena: `SELECT * FROM dp_nikola.city_daily ORDER BY date` → 48 rows, 48 dates 2022-03-30 – 2022-05-16, 15 columns; same numbers as DP-8
- [x] 10. Scheduled run checked (logs + Athena) — checked in DP-10: runs on 2026-11-28 / 29 / 30 at 06:00 / 06:30 / 07:00 UTC, no warnings/errors, gold 48 rows
- [x] 11. `README.md` with Mermaid data flow (`DP-9: Add project README`)
- [x] 12. ADR: pandas in Lambda instead of Glue ETL (`DP-9: Add ADR for pandas in Lambda`)
- [x] 13. Docs in English (`CLAUDE.md`, `docs/data-profile.md`, `tasks/DP-9.md`) (`DP-9: Update docs after orchestration`)
- [x] 14. `/agent-skills:review` + report, push, PR to `develop` with the control-question answer — review approve (fixes in `30cffe3`); PR #9 merged

---

# DP-8 todo (archive)

- [x] 0. Check in the shared account that the Glue database `dp_nikola` is free — free (2026-11-26)
- [x] 1. `daily_pollution` / `daily_weather` — red → green (`DP-8: Add daily pollution and weather aggregates`)
- [x] 2. `daily_tourists` / `build_city_daily` — red → green (`DP-8: Build city_daily rows with tourist join and gold metrics`)
- [x] Checkpoint A: suite green, 48 rows from the real silver shown to the user (approved)
- [x] 3. Gold handler (moto S3 + Glue) — red → green (`DP-8: Add gold transform Lambda handler`)
- [x] 4. CDK: Glue DB `dp_nikola`, gold Lambda, IAM — red → green (`DP-8: Add gold transform Lambda and dp_nikola database to data lake stack`)
- [x] Checkpoint B: `cdk synth`, `security-and-hardening` pass, review with the user (approved)
- [x] 5. `cdk diff` → deploy → invoke → Athena checks (with confirmation) — 48 rows / 48 dates, schema = contract
- [x] 6. Docs in English (`CLAUDE.md`, `docs/data-profile.md`, `tasks/DP-8.md`) (`DP-8: Update docs after gold table`)
- [x] 7. `/agent-skills:review` + report, push, PR to `develop` with the control-question answer — PR #7 merged

---

# DP-7 todo (archive)

- [x] 1. `quality.py` — red → green (`DP-7: Add shared data quality checks`)
- [x] 2. Bad-row tests for pollution, weather and tourist — written first, shown red (committed with 3 and 4)
- [x] 3. Pollution/weather checks in `to_silver` — green (`DP-7: Drop and count bad pollution and weather rows`)
- [x] 4. `tourist.py` — green (`DP-7: Add tourist silver transformation with quality checks`)
- [x] Checkpoint A: suite green, sample reports shown to the user (approved)
- [x] 5. Handler: tourist reader, zero-rows guard, quality log line — red → green (`DP-7: Build silver tourist table and log quality counts`)
- [x] 6. CDK: tourist dataset + IAM — red → green (`DP-7: Grant silver Lambda the tourist paths`)
- [x] Checkpoint B: `cdk synth`, `security-and-hardening` pass, review with the user (approved)
- [x] 7. `cdk diff` → deploy → invoke → CloudWatch + Athena checks (with confirmation) — all as expected
- [x] 8. Docs in English (`DP-7: Update docs after silver tourist and quality checks`)
- [x] 9. `/agent-skills:review` + report, push, PR to `develop` with the control-question answer — review fixes committed, branch pushed; PR #6 merged

---

# DP-6 todo (archive)

- [x] 1. Dev dependencies pinned to the pandas layer `:32` (`DP-6: Add pandas dev dependencies matching the Lambda layer`)
- [x] 2. `ms_to_kmh` — red → green (`DP-6: Add wind speed conversion to km/h`)
- [x] 3. `parse_delivery_time` — red → green (`DP-6: Parse Firehose delivery time from file names`)
- [x] 4. `cast_pollution` / `cast_weather` — red → green (`DP-6: Cast bronze columns to typed silver schema`)
- [x] 5. `add_time_columns` — red → green (`DP-6: Add ISO 8601 time and Lviv local date columns`)
- [x] 6. `keep_latest_delivery` — red → green (`DP-6: Remove duplicate measurements keeping the latest delivery`)
- [x] 7. `to_silver` — red → green (`DP-6: Compose silver transformation`)
- [x] Checkpoint A: suite green, sample output shown to the user
- [x] 8. Handler I/O with moto S3 + Glue — red → green (`DP-6: Add silver transform Lambda handler`)
- [x] 9. CDK: Glue DB, layer, Lambda, IAM — red → green (`DP-6: Add silver transform Lambda to data lake stack`)
- [x] Checkpoint B: `cdk synth`, `security-and-hardening` pass, review with the user
- [x] 10. `cdk diff` → deploy → invoke → Athena checks (with confirmation)
- [x] 11. Docs in English (`DP-6: Update docs after silver transform`)
- [x] 12. `/agent-skills:review` + report, push, PR to `develop` with the control-question answer — PR #5 merged

---

# DP-5 todo (archive)

- [x] 1. Handler — uspešan put, validacija datuma, preskakanje (`DP-5: Add bronze tourist Lambda handler`)
- [x] 2. Retry sa backoff-om + token se ne loguje (`DP-5: Add retry with backoff to tourist API calls`)
- [x] Checkpoint A: `pytest` zelen
- [x] 3. Lambda u CDK stack-u + IAM testovi (`DP-5: Add bronze tourist Lambda to data lake stack`)
- [x] 4. Backfill skripta (`DP-5: Add tourist backfill script`)
- [x] Checkpoint B: ruff/pytest/`cdk synth` zeleni, `security-and-hardening` pregled, pregled sa korisnikom
- [x] 5. `cdk diff` → deploy → invoke za 2022-04-01 (uz potvrdu)
- [x] 6. Backfill 48 datuma (uz potvrdu)
- [x] 7. Dokumentacija (`DP-5: Update docs after bronze tourist ingest`)
- [x] 8. `/agent-skills:review`, push, PR ka `develop` (uz potvrdu) — review ✅, redeploy ✅, PR #4 spojen
