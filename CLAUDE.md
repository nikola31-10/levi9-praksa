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

- `src/` — Python kod pipeline-a:
  - `download_sample.py` — uzorak iz S3 + Tourist API sa retry-jem;
  - `bronze_ingest/handler.py` — Lambda koja kopira Lviv `pollution/` i `weather/` fajlove u
    `bronze/<folder>/<lokacija>/<DD-MM-YYYY>/<fajl>` i preskače postojeće (konfiguracija kroz env varijable);
  - `bronze_tourist/handler.py` — Lambda koja za event `{"date": "YYYY-MM-DD"}` poziva Tourist API
    (token iz Secrets Manager-a, retry 4×, bez praćenja redirect-a) i snima sirov odgovor u
    `bronze/tourist/YYYY-MM-DD.json`; postojeći fajl preskače osim uz `"overwrite": true`;
  - `backfill_tourist.py` — poziva tourist Lambdu za svaki datum iz `bronze/pollution/`
    (podrazumevano dry run, `--run` za izvršavanje).
- `tests/` — moto testovi za kod iz `src/`.
- `infra/` — CDK aplikacija: stack `NikolaDataLakeStack` (`infra/infra/data_lake_stack.py`) sa S3
  data lake bucket-om (`bronze/`, `silver/`, `gold/`), bronze ingest i bronze tourist Lambdom;
  testovi u `infra/tests/unit/`.
- `pyproject.toml` (koren) — ruff i pytest konfiguracija; jedan `.venv/` u korenu repoa.
- `docs/` — dokumentacija o podacima; `tasks/` — specifikacije zadataka.
- `data/` — lokalni keš preuzetih podataka, van gita.

## Komande

```bash
python -m venv .venv                    # jednom, u korenu repoa
.venv\Scripts\activate                  # Windows (PowerShell); Linux/macOS: source .venv/bin/activate
pip install -r infra/requirements.txt -r infra/requirements-dev.txt
pytest                                  # svi testovi (iz korena)
pytest infra/tests/unit/test_data_lake_stack.py::test_name   # jedan test
ruff check .                            # lint (--fix za automatske ispravke)
ruff format .                           # formatiranje (--check u proveri)
$env:AWS_PROFILE = "nikola"             # PowerShell; bash: export AWS_PROFILE=nikola
cdk synth                               # iz infra/ (PowerShell; u Git Bash-u activate pokvari PATH)
cdk diff                                # iz infra/ — obavezno pre deploy/destroy
cdk deploy NikolaDataLakeStack          # iz infra/
cdk destroy NikolaDataLakeStack         # iz infra/
python src/download_sample.py [-n 10] [--date 2022-04-01]
# Ručno pokretanje bronze ingest Lambde (ime funkcije = output BronzeIngestFunctionName stack-a);
# prvo pokretanje traje ~6 min, zato --cli-read-timeout 0
aws cloudformation describe-stacks --stack-name NikolaDataLakeStack --query "Stacks[0].Outputs"
aws lambda invoke --function-name <BronzeIngestFunctionName> --cli-read-timeout 0 out.json
# Tourist Lambda za jedan datum (output BronzeTouristFunctionName), pa backfill svih pollution datuma
aws lambda invoke --function-name <BronzeTouristFunctionName> --cli-binary-format raw-in-base64-out --payload '{"date":"2022-04-01"}' out.json
python src/backfill_tourist.py          # dry run: lista datuma
python src/backfill_tourist.py --run    # poziva Lambdu po datumu; postojeći fajlovi se preskaču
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
- AWS nalog je **deljen sa drugim praktikantima** (npr. tuđi `DataLakeStack`, `StorageStack`,
  `TouristApiStack`). Naši stack-ovi imaju prefiks `Nikola`; pre deploy-a/destroy-a pokrenuti
  `cdk diff` i stati ako diff menja ili briše (`[-]`/`[~]`) resurse koji nisu naši.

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
