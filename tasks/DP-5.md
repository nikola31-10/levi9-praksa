# DP-5: Bronze sloj — broj posetilaca iz Tourist API-ja

**Grana:** `feature/DP-5-bronze-tourist` (iz `develop`)
**Zavisi od:** DP-4 (data lake bucket, `bronze/pollution/` popunjen — izvor liste datuma za backfill)

## Cilj

Dovlačiš broj posetilaca iz Tourist estimation API-ja i čuvaš ga u bronze sloju, po jedan fajl za
svaki dan.

## Šta treba da uradiš

- U CDK stack `NikolaDataLakeStack` dodaj novu Lambdu koja za zadati datum poziva API
  `https://c4frojrhvq24ycydp5s2xxiytq0qjzop.lambda-url.eu-north-1.on.aws/` i snima odgovor kao
  `bronze/tourist/<datum>.json`.
- Token za API čitaj iz Secrets Manager-a (`tourist_estimate_token`, region `eu-north-1`) i šalji ga u
  `Authorization` headeru kao `Bearer <token>`. Token se nikad ne upisuje u kod, env varijable ni logove.
- Retry: ako poziv ne uspe, pokušaj ponovo još 2–3 puta pre nego što prijaviš grešku.
- Backfill: pokreni Lambdu za svaki jedinstveni datum koji postoji u `pollution` podacima.
- Testovi: mockovan API i AWS (`moto`) — bar jedan slučaj kad uspe i jedan kad vrati grešku
  (uz proveru retry-ja i da se token ne loguje).

## Poznate činjenice (provereno pre plana)

- **API** (`src/download_sample.py`, `docs/data-profile.md` §1): `GET <url>?date=YYYY-MM-DD`
  (query parametar se gradi sa `urllib.parse.urlencode`), header `Authorization: Bearer <token>`.
  Odgovor je JSON objekat `{"for_date": "YYYY-MM-DD", "info": [{"name": ..., "estimated_no_people": int}, ...]}`
  sa 5 gradova (uklj. `Iași` — UTF-8). Greške: `400` za pogrešan/prazan datum, nasumični `503`
  (~15 % poziva). Odgovor je deterministički za isti datum.
- **Tajna** `tourist_estimate_token` (read-only provera, vrednost nije ispisana): plain string (ne JSON),
  bez razmaka na krajevima, šifrovana podrazumevanim `aws/secretsmanager` ključem (nema custom KMS-a),
  rotacija nije uključena.
- **Datumi za backfill**: `bronze/pollution/<lok>/` ima **48 jedinstvenih foldera** `DD-MM-YYYY`
  (`30-03-2022` – `16-05-2022`) → API traži konverziju u `YYYY-MM-DD`. Folder je datum po fiksnom UTC+2;
  skup lokalnih datuma Lavova (`Europe/Kyiv`) je isti (prvo merenje 30. 3. u 13:07, poslednje 16. 5.
  u 12:07), pa JOIN u silver sloju neće imati dan bez tourist fajla.

## Predlog odluka (potvrditi pre `/plan`)

1. **Format `<datum>` u ključu:** `bronze/tourist/YYYY-MM-DD.json` (isti format kao API i `for_date`,
   leksikografski = hronološki). Alternativa: `DD-MM-YYYY` radi sličnosti sa pollution/weather folderima.
2. **Sadržaj fajla:** sirov odgovor API-ja bez izmene (svih 5 gradova) — bronze = sirovi podaci;
   filtriranje na Lviv ide u silver. Pre upisa se proverava samo da je telo validan JSON i da je
   `for_date == date`.
3. **Ulaz Lambde:** event `{"date": "YYYY-MM-DD"}`; datum se validira (`strptime`) pre poziva API-ja
   → nevalidan datum je greška bez poziva API-ja.
4. **Postojeći fajl:** preskače se (kao u DP-4), osim ako event ima `"overwrite": true`. Backfill je
   time bezbedan za ponovno pokretanje.
5. **Retry:** ukupno 4 pokušaja (1 + 3 ponavljanja) za `5xx`, timeout i mrežne greške, eksponencijalni
   backoff (1 s, 2 s, 4 s); `4xx` se ne ponavlja. Posle poslednjeg neuspeha Lambda baca izuzetak
   (invocation = `FunctionError`), bez upisa u S3.
6. **HTTP klijent:** `urllib` iz standardne biblioteke (nema dodatnih zavisnosti ni bundlinga).
7. **Konfiguracija kroz env:** `TARGET_BUCKET`, `TOURIST_API_URL`, `TOURIST_SECRET_NAME` (ime tajne nije
   tajna), `BRONZE_PREFIX`. Token se čita u runtime-u preko `GetSecretValue`.
8. **IAM najmanjih privilegija:** `secretsmanager:GetSecretValue` samo na `tourist_estimate_token`;
   `s3:PutObject` (i čitanje za proveru postojanja) samo na `bronze/tourist/*`.
9. **Backfill:** lokalna skripta `src/backfill_tourist.py` (`--dry-run` podrazumevano ispisuje datume)
   koja izlista `bronze/pollution/<lok>/` u data lake bucket-u, konvertuje datume i sinhrono poziva
   Lambdu za svaki (`aws lambda invoke` ekvivalent kroz boto3), pa ispiše sažetak `written/skipped/failed`.
   Pokreće se tek uz izričitu potvrdu.
10. **Testovi:** `moto` za S3 i Secrets Manager (`moto[s3,secretsmanager]`), API mockovan
    `monkeypatch`-om na `urllib.request.urlopen`, `time.sleep` mockovan. Slučajevi: uspeh (ključ, sadržaj,
    `Authorization` header), `503` pa uspeh (broj pokušaja), stalni `503` (izuzetak, ukupno 4 pokušaja,
    ništa upisano), `400` bez retry-ja, nevalidan datum, preskakanje postojećeg fajla, token nije u
    `caplog` ni u tekstu izuzetka; CDK testovi za Lambdu, env (bez tokena) i IAM.

## Git i skills

- Grana: `feature/DP-5-bronze-tourist`; commit poruke na engleskom počinju sa `DP-5:`.
- PR ka `develop` — ne spaja se dok mentor ne odobri.
- Ciklus: `tasks/DP-5.md` → `/plan` → pregled plana → `/build` korak po korak (zaseban commit po koraku)
  → provera skillom `security-and-hardening` (uklj. tabelu *Common Rationalizations*) →
  `/agent-skills:review` → PR.
- `cdk deploy` i backfill tek uz izričitu potvrdu; pre deploy-a `cdk diff` (stati na `[-]`/`[~]` tuđih resursa).

## Kriterijumi prihvatanja

- [x] CDK stack sadrži novu Lambdu sa pristupom samo tajni `tourist_estimate_token` i upisom u `bronze/tourist/*`.
- [x] Lambda za zadati datum poziva API sa `Authorization: Bearer <token>` i snima odgovor kao `bronze/tourist/<datum>.json`.
- [x] Token se čita iz Secrets Manager-a u runtime-u; nije u kodu, env varijablama, šablonu ni logovima.
- [x] Neuspeli poziv se ponavlja još 2–3 puta pre prijave greške.
- [x] Backfill je pokrenut za svih 48 jedinstvenih datuma iz `pollution` podataka i u `bronze/tourist/` postoji 48 fajlova.
- [x] Testovi (`moto` + mockovan API) pokrivaju uspeh i grešku, broj pokušaja i odsustvo tokena u logovima; `ruff check`, `ruff format --check` i `pytest` prolaze.
- [x] Commit poruke u formatu `DP-5: ...`, PR otvoren ka `develop`. *(PR #4, spojen u `develop`.)*

## Rezultat

- Lambda `BronzeTouristFunction` deploy-ovana u `NikolaDataLakeStack` (`eu-north-1`), poslednji redeploy posle
  code review ispravki; `bronze/tourist/` ima 48 fajlova (`2022-03-30` – `2022-05-16`), Lviv 18 412 – 43 348.
- Detalji (security nalazi, review, mutation probe, rezultati deploy-a i backfill-a): `tasks/plan.md`.
- Mentor review follow-up (after DP-8): removed defensive code for cases that cannot happen here, with its
  tests — `_NoRedirect` (the API URL is our own fixed Lambda URL, so plain `urllib.request.urlopen` is used),
  the `https://` check of `TOURIST_API_URL` (set by our stack), the 1 MiB response limit and the token
  redaction in API error text. Kept: retry with backoff, 4xx not retried, truncated error text, response
  validation, token never logged by us (botocore pinned to INFO).
