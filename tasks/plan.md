# DP-12 plan: Forecasting tomorrow's pollution

Source spec: `tasks/DP-12.md`. Task list: `tasks/todo.md`.
The DP-11 plan is in git history (`git show 2b6bae8:tasks/plan.md`).

## Overview

A Jupyter notebook `analysis/forecast.ipynb` loads `dp_nikola.city_daily` (48 rows, one per Lviv local day,
2022-03-30 – 2022-05-16, no gaps) from Athena, turns it into "today → tomorrow" pairs, splits them by time,
and compares the MAE of the naive baseline (*tomorrow = today*) with a linear regression on time features and
visitors, for PM2.5 and PM10. The logic lives in a small pure module `analysis/forecast.py` with unit tests,
so the numbers in the notebook come from tested code. Read-only: no change to `infra/`, `src/` or the data,
no deploy.

## What we already know (DP-11, `docs/data-profile.md` §4.1)

`pm25_avg` = 28.43 and `pm10_avg` = 40.4 on **all 48 days**; the only differences are floating-point noise in
the last digits (`28.43` vs `28.429999999999993`, ≈ 1e-14, from averaging 22 identical hourly values). So:

- the baseline's error will be ≈ 1e-14, i.e. **zero up to float noise** — it cannot be beaten in any real sense;
- a regression on a constant target learns intercept ≈ 28.43 and slopes ≈ 0 (or fits the float noise);
- any "model beats baseline by X %" would be a ratio of two numbers that are both noise. The comparison is
  therefore made with a **tolerance** (1e-9, as in DP-11 `--verify` and `docs/data-profile.md` §8): an MAE
  difference below it is reported as a **tie**, not as a win, and the notebook says this up front.

This is the honest headline we expect; the notebook must show it with numbers, not assume it.

## Decisions (fixed before looking at the results)

- **Data loading:** reuse `data_lake_bucket()` and `run_query()` from `analysis/run_queries.py` (Athena result
  location `s3://<bucket>/athena-results/` resolved at runtime, `ctas_approach=False`, `primary` untouched).
  The notebook never prints the bucket or the query location, and its saved outputs are grepped before commit.
- **Supervised pairs:** for each day *t* with a day *t+1* in the table → 47 pairs. Target = PM on *t+1*.
  The check that dates are consecutive is part of the code (a gap must not silently create a 2-day "tomorrow").
- **Features — only what is known on day *t* when the forecast is made** (no leakage):
  today's PM value, today's tourists, today's temperature, a time index (days since the first date), and
  "tomorrow is a weekend" (the calendar is known in advance). Tomorrow's tourists/weather are **not** used.
  Features with zero variance in the training set (today's PM itself) are dropped before fitting and the
  notebook lists them, instead of letting least squares hide the collinearity with the intercept.
- **Model:** ordinary least squares with an intercept via `numpy.linalg.lstsq` (no scikit-learn dependency;
  the fit is 5 coefficients on ~33 rows). Fit on train only; features are not scaled (OLS predictions do not
  depend on scaling).
- **Split:** chronological, **last 14 pairs = test** (two full weeks, so both weekdays and weekends are in it),
  the 33 earlier pairs = train. No shuffling, no cross-validation across time.
- **Metric:** MAE per target (PM2.5, PM10) for baseline and model, on the test set (train MAE shown as well),
  plus the difference and a verdict `better / worse / tie (|Δ| < 1e-9)`.
- **Sanity check of the method (clearly labelled, not the answer):** the same code on a target that does
  change — tomorrow's **tourists** — to show the pipeline can tell a model and the baseline apart when there is
  signal. Without it, "tie" could also mean "the code is broken".
- One chart: test-period actual vs baseline vs model (pollution, with the y-axis showing that all three lines
  are flat), plus the tourists sanity check.

## Files

```
analysis/
  forecast.py        pure functions: make_pairs, time_split, baseline_predict, fit_linear / predict_linear,
                     mae, compare (verdict with tolerance) — no AWS
  forecast.ipynb     the notebook (load → pairs → split → baseline → model → MAE table → sanity check →
                     doubt findings → conclusion); committed with outputs
  requirements.txt   + nbconvert, ipykernel (pinned) to execute the notebook headless
tests/
  test_forecast.py   unit tests for analysis/forecast.py (synthetic frames, no AWS)
pyproject.toml       "analysis" added to the pytest pythonpath and to ruff's known-first-party
```

Run: `python -m nbconvert --to notebook --execute --inplace analysis/forecast.ipynb` (with `AWS_PROFILE`).

## Tasks

1. **`forecast.py` + tests (TDD red → green).** Acceptance: pairs are built only for consecutive dates
   (a gap raises), the split is chronological with no overlap, the baseline returns today's value, OLS recovers
   known coefficients on synthetic data and drops zero-variance features, MAE and the tie verdict work.
   Verify: `pytest tests/test_forecast.py`, ruff. Files: `analysis/forecast.py`, `tests/test_forecast.py`,
   `pyproject.toml`. Size S.
2. **Notebook, first run.** Load from Athena, data check (48 rows, consecutive dates, distinct PM values and
   their spread printed), pairs, split, baseline, model, MAE table, tourists sanity check, chart. Verify: the
   notebook executes headless; outputs grepped for bucket name / `arn:aws` / 12-digit IDs. Files:
   `analysis/forecast.ipynb`, `analysis/requirements.txt`. Size S.
   **Checkpoint A:** MAE table shown to the user.
3. **`doubt-driven-development`** on the claim "model vs baseline" — leakage, autocorrelation, constant sensor,
   small sample, whether the model learns anything beyond the constant/trend. Findings written into the
   notebook (own section) and `tasks/DP-12.md`; code fixed if a finding requires it.
4. **Conclusion + limitations** in the notebook, written after step 3; README/CLAUDE.md mention of the notebook.
5. **Checks + review:** `ruff check .`, `ruff format --check .`, `pytest`; `/agent-skills:review` with the
   security-and-hardening pass; report in `tasks/DP-12.md`; push `feature/DP-12-prognoza`; **no PR**.

## Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Float noise makes one MAE "smaller" and it gets read as a win | High (wrong answer to the control question) | Tolerance-based verdict, raw MAE shown in scientific notation, explicit text |
| Leakage through same-day/next-day features | High | Only day-*t* features + calendar; a test asserts the feature columns |
| Bucket name in notebook outputs | Medium | Never printed; grep on the `.ipynb` before every commit |
| 14 test days is a tiny sample | Medium | Stated as a limitation; no claims about significance |
| Notebook deps drift | Low | Pinned in `analysis/requirements.txt` |
