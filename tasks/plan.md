# DP-7 plan: Silver tourist table and data quality checks

Source spec: `tasks/DP-7.md` (decisions 1–8 to be confirmed by the user). Task list: `tasks/todo.md`.
The DP-6 plan is in git history (`git show 3e52eb7:tasks/plan.md`).

## Overview

Extend the existing `SilverTransformFunction` so that one invoke rebuilds three silver tables:
`pollution` and `weather` (DP-6) and the new `tourist` (one row = city + day, from
`bronze/tourist/YYYY-MM-DD.json`). Every table goes through the same kind of quality checks — empty values,
values that make no sense, duplicates. Bad rows are dropped and counted instead of failing the run, and one
structured log line per dataset reports rows in / out / dropped by reason.

## Dependency graph

```
quality.py (pure, shared)                        ← unit tests, red → green
  QualityReport · drop_invalid(df, checks) · empty / non-numeric / out-of-range masks
        │
        ├── bad-row tests for pollution, weather, tourist  ← written first, shown red
        │
        ├── transforms.py (pollution, weather)   ← to_silver returns (table, report)
        │     contract check (raise) → empty → non-numeric → cast → range → dedup (counted) → time
        │
        ├── tourist.py (pure)                    ← parse_tourist_file + tourist_to_silver
        │
        └── handler.py (I/O)                     ← moto S3 + Glue, caplog
              tourist JSON reader, rejected files, zero-rows guard, JSON log line, summary
                    │
                    └── data_lake_stack.py       ← CDK assertions: DATASETS + IAM for tourist
                          │
                          └── cdk diff → deploy (confirm) → invoke → Athena → docs → review → PR
```

## Architecture decisions

- **`quality.py`** (pure, pandas only):
  - `QualityReport` (frozen dataclass): `rows_in`, `rows_out`, `dropped: dict[str, int]`, property
    `rows_dropped`, `as_dict()`; invariant `rows_in == rows_out + rows_dropped` checked in `__post_init__`.
  - Row masks (return a boolean Series, `True` = bad): `empty_values(raw, columns)` (missing after concat,
    blank text, or the `"None"` marker), `non_numeric(raw, columns, integer=...)` (text that does not parse,
    or is not a whole number for int columns; `"nan"`/`"inf"` count as non-numeric), `out_of_range(df, ranges)`.
  - `drop_invalid(df, checks: list[tuple[reason, mask_fn]]) -> (clean_df, dict[reason, count])`: checks run in
    order on the rows still left, so each dropped row is counted under exactly one (first) reason.
- **`transforms.py`:** the schema tuples get a nullable flag (only `pm1_0`) and range rules next to them.
  `_cast` keeps raising for contract problems (unknown/fully missing column) but no longer sees bad values
  (they are removed before it); a value it cannot convert is now a bug, so it still raises.
  `to_silver(raw, dataset) -> tuple[DataFrame, QualityReport]` — the duplicates removed by
  `keep_latest_delivery` are counted as `duplicate`. The `"None"` → null fix is limited to `pm1_0`.
- **`tourist.py`:**
  - `parse_tourist_file(key, body: bytes) -> DataFrame` — one row per `info[]` element with raw values
    (`city`, `estimated_no_people`, `for_date`, `file_date` from the key). Raises `ValueError` for a file that
    is not the expected JSON shape (the handler counts it as rejected).
  - `tourist_to_silver(raw) -> tuple[DataFrame, QualityReport]` — strip city names; drop `empty`, `invalid`
    (count not an int / bool / < 0, `for_date` not a date or ≠ `file_date`); duplicates: identical rows
    collapse to one (counted `duplicate`), conflicting counts for one `(city, date)` drop all of them
    (`conflicting_duplicate`). Output `city`, `estimated_no_people` (int64), `date`, sorted by date, city.
- **`handler.py`:** `DATASETS` dispatches to a reader per source (CSV for pollution/weather, JSON for
  tourist, both with the 64 KiB cap). After the transform: if `rows_out == 0` raise before writing. Logs one
  line `json.dumps({"event": "silver_quality", "dataset", "files", "files_rejected", "rows_in", "rows_out",
  "rows_dropped", "dropped"})` and returns the same dict (plus `partitions`). Rejected file keys are logged
  at WARNING (keys only, no contents).
- **CDK:** `SILVER_DATASETS = ("pollution", "weather", "tourist")` — the existing loops then grant read on
  `bronze/tourist/*` and put/delete on `silver/tourist/*`; Glue statement unchanged (already scoped to
  `nikola_lviv/*`). No new resources, so `cdk diff` should show only the Lambda env var and the IAM policy.
- **Existing DP-6 tests that change meaning** (behavior change, not weakening): `test_cast_rejects_non_numeric_value`,
  `test_cast_rejects_empty_or_nan_text_in_numeric_column`, `test_cast_rejects_empty_text_column`,
  `test_cast_rejects_column_missing_in_only_some_files` become "row is dropped and counted under `<reason>`"
  tests at the `to_silver` level. The unknown/missing-column tests stay as they are.

## Task list

### Phase 1: Pure logic

- [ ] **Task 1 — `quality.py`** (S): `QualityReport` + masks + `drop_invalid`, red → green.
  Accept: each mask tested with a good and a bad value; one reason per dropped row; invariant enforced; input not mutated.
  Verify: `pytest tests/test_quality.py`. Files: `src/silver_transform/quality.py`, `tests/test_quality.py`, `pyproject.toml` (isort).
- [ ] **Task 2 — bad-row tests for all three sources first** (S): tests with deliberately bad rows —
  pollution (negative `pm2_5`, empty `location_name`, `"None"` in `pm2_5`), weather (`humidity` 140,
  non-numeric temperature, `"None"` temperature, missing column in one file), tourist (negative count, empty
  name, `"12.5"`/bool count, `for_date` ≠ file date, conflicting duplicate city). Run and show them **red**.
  Files: `tests/test_silver_transforms.py`, `tests/test_tourist.py`.
- [ ] **Task 3 — pollution/weather checks** (M): wire `quality` into `to_silver`, count duplicates, restrict
  `"None"` to `pm1_0`, update the 4 DP-6 tests listed above → Task 2 pollution/weather tests **green**.
  Verify: `pytest tests/test_silver_transforms.py`. Files: `transforms.py`, `tests/test_silver_transforms.py`.
- [ ] **Task 4 — `tourist.py`** (M): `parse_tourist_file` + `tourist_to_silver` → Task 2 tourist tests **green**
  plus a happy-path test (5 cities → 5 rows, `Iași` intact, types). Files: `src/silver_transform/tourist.py`, `tests/test_tourist.py`.

### Checkpoint A
- [ ] `pytest`, `ruff check`, `ruff format --check` green; sample output (report dicts) shown to the user.

### Phase 2: Lambda and infrastructure

- [ ] **Task 5 — handler** (M): tourist reader, rejected-file handling, zero-rows guard, JSON log line,
  summary; moto integration test with one bad row per source asserting the summary and the log line
  (`caplog`), plus tourist Glue table with a `date` partition. Red → green.
  Files: `handler.py`, `tests/test_silver_handler.py`.
- [ ] **Task 6 — CDK** (S): `SILVER_DATASETS` + tests for `DATASETS` env and tourist read/write paths. Red → green.
  Files: `infra/infra/data_lake_stack.py`, `infra/tests/unit/test_data_lake_stack.py`.

### Checkpoint B
- [ ] `cdk synth` OK; `security-and-hardening` pass (JSON parsing of bronze, log content, IAM); review with the user.

### Phase 3: Deploy, verify, document

- [ ] **Task 7 — deploy** (with confirmation): `cdk diff` (only our Lambda env + policy) → `cdk deploy` →
  invoke → CloudWatch log lines → Athena: `tourist` 240 rows, 48 dates, `count(DISTINCT city, date) = 240`;
  pollution/weather still 1031 with `dropped = {"duplicate": 1028/1029}`.
- [ ] **Task 8 — docs** (in English): `docs/data-profile.md` §6 (tourist schema, quality rules, log format,
  real counts), `CLAUDE.md` structure section, `tasks/DP-7.md` result.
- [ ] **Task 9 — review + PR**: `/agent-skills:review` with security pass, report for the PR comment, push,
  PR to `develop` with the control-question answer (no merge without mentor approval).

## Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Dropping instead of failing hides a broken source (e.g. every row dropped) | High | Zero-rows guard fails the run; per-reason counts in the log make a spike visible; contract changes still fail |
| `"None"` restricted to `pm1_0` drops rows that used to pass | Low | Profiling shows `"None"` only in `pm10Atmo`; the Task 7 counts confirm nothing else is dropped |
| Range limits too tight drop real data | Med | Limits are physical (world records), not Lviv-typical; Task 7 expects only duplicates dropped |
| JSON from bronze is untrusted (huge/odd files) | Low | 64 KiB cap before reading, strict shape check, bool/float counts rejected |
| Counting duplicates changes the meaning of `rows_in` for pollution/weather (2059 in, 1031 out) | Low | Documented; `dropped.duplicate` makes it explicit |

## Open questions (for the user)

- Confirm decisions 1–8 in `tasks/DP-7.md`, especially: zero visitors allowed (only negatives dropped);
  conflicting tourist duplicates dropped entirely; tourist keeps all 5 cities; same Lambda for all three tables.
