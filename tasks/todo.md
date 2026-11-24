# DP-5 todo (detalji u `tasks/plan.md`)

- [x] 1. Handler — uspešan put, validacija datuma, preskakanje (`DP-5: Add bronze tourist Lambda handler`)
- [x] 2. Retry sa backoff-om + token se ne loguje (`DP-5: Add retry with backoff to tourist API calls`)
- [x] Checkpoint A: `pytest` zelen
- [ ] 3. Lambda u CDK stack-u + IAM testovi (`DP-5: Add bronze tourist Lambda to data lake stack`)
- [ ] 4. Backfill skripta (`DP-5: Add tourist backfill script`)
- [ ] Checkpoint B: ruff/pytest/`cdk synth` zeleni, `security-and-hardening` pregled, pregled sa korisnikom
- [ ] 5. `cdk diff` → deploy → invoke za 2022-04-01 (uz potvrdu)
- [ ] 6. Backfill 48 datuma (uz potvrdu)
- [ ] 7. Dokumentacija (`DP-5: Update docs after bronze tourist ingest`)
- [ ] 8. `/agent-skills:review`, push, PR ka `develop` (uz potvrdu)
