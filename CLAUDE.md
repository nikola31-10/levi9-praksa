# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Projekat

Data engineering pipeline na AWS-u (Levi9 praksa 2026) za grad **Lviv**: pollution i weather
merenja iz S3 se spajaju sa Tourist estimation API-jem kroz medallion slojeve
`bronze/` → `silver/` → `gold/`.

| Stavka | Vrednost |
|---|---|
| Grad / lokacija u S3 | Lviv / `1979 - Zelena 27, Lviv, Ukraine` |
| Radni region | `eu-north-1` |
| Izvorni bucket | `levi9-praksa-2026-data` (`pollution/`, `weather/`) — **samo čitanje** |
| Tourist API token | Secrets Manager `tourist_estimate_token` (`eu-north-1`) |
| Stack | Python 3.12, boto3, AWS CDK (Python), pytest, ruff |

Pre rada sa podacima pročitati `docs/data-profile.md` (šeme, vremenske zone, duplikati, rupe,
predlog JOIN-a). Specifikacija tekućeg zadatka je u `tasks/DP-<broj>.md`.

## Struktura

- `src/` — Python kod pipeline-a (`download_sample.py`: uzorak iz S3 + Tourist API sa retry-jem).
- `infra/` — CDK aplikacija (uvodi se u DP-3; još ne postoji).
- `docs/` — dokumentacija o podacima; `tasks/` — specifikacije zadataka.
- `data/` — lokalni keš preuzetih podataka, van gita.

## Komande

```bash
.venv\Scripts\activate                  # Windows (PowerShell); Linux/macOS: source .venv/bin/activate
pytest                                  # svi testovi
pytest tests/test_x.py::test_name       # jedan test
ruff check .                            # lint (--fix za automatske ispravke)
ruff format .                           # formatiranje (--check u proveri)
cdk synth                               # iz infra/
cdk deploy                              # iz infra/
cdk destroy                             # iz infra/
python src/download_sample.py [-n 10] [--date 2022-04-01]
```

Pre commita moraju proći `ruff check .`, `ruff format --check .` i `pytest`.

## Stroga pravila

**Tajne**
- Nikada ne hardkodovati tajne, ključeve, tokene ni AWS account ID u kod, konfiguraciju, testove
  ili dokumentaciju. Ne commitovati `.env` ni fajlove sa kredencijalima.
- AWS pristup isključivo preko profila/SSO (`AWS_PROFILE`); u CDK-u account iz `CDK_DEFAULT_ACCOUNT`.
- Tourist API token se čita iz Secrets Manager-a u runtime-u i ne ispisuje se u logove.

**AWS**
- U izvorni bucket `levi9-praksa-2026-data` se nikad ne piše niti se iz njega briše.
- `cdk deploy` i `cdk destroy` pokretati tek uz potvrdu korisnika.

**Git**
- Grane: `feature/DP-<broj>-<opis>`, uvek iz ažurnog `develop`; PR se otvara ka `develop`.
- `main` se ne dira do DP-14 (finalni merge) — bez grana, PR-ova ni push-a ka `main` pre toga.
- Commit poruke na engleskom, uvek počinju sa `DP-<broj>:` (npr. `DP-3: Add CDK data lake stack`).

## Zamke u podacima (detalji u `docs/data-profile.md`)

- S3 fajlovi nemaju ekstenziju, ali su CSV (header + tačno 1 red).
- Folder dana je `DD-MM-YYYY` (leksikografski ≠ hronološki); API traži `YYYY-MM-DD`.
- Izvor istine za vreme je `time_nano` (UTC); `time_date` je fiksni UTC+2, a ne lokalno vreme
  Lavova (`Europe/Kyiv`, UTC+3).
- Svaki sat stiže u dva fajla: pollution duplikati su identični, weather se razlikuju — zadržati
  poslednju isporuku (timestamp iz imena fajla).
- `measurement_pm10Atmo` je string `"None"`; pollution vrednosti su konstantne.
- Tourist API nasumično vraća `503` → retry sa backoff-om je obavezan.
- Windows konzola: forsirati UTF-8 ispis (naziv grada `Iași`).
