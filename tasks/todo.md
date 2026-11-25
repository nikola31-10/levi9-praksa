# DP-5 todo (detalji u `tasks/plan.md`)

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
