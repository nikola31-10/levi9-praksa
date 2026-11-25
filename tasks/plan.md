# DP-5 plan: Bronze tourist Lambda (Tourist estimation API)

Source spec: `tasks/DP-5.md` (sve predložene odluke 1–10 potvrđene). Lista zadataka: `tasks/todo.md`.

## Kontekst

Grana `feature/DP-5-bronze-tourist` iz ažurnog `develop`; prvi commit
`DP-5: Add DP-5 task spec and close DP-4 PR checklist` je urađen.

**Cilj:** nova Lambda u `NikolaDataLakeStack` koja za event `{"date": "YYYY-MM-DD"}` poziva Tourist API sa
`Authorization: Bearer <token>` (token iz Secrets Manager-a u runtime-u) i snima sirov odgovor u
`bronze/tourist/YYYY-MM-DD.json`; backfill za 48 datuma iz `bronze/pollution/`.

**Polazno stanje:** obrazac iz DP-4 — paket po Lambdi u `src/<ime>/handler.py` (asset = ceo folder,
`handler="handler.handler"`), moto fixture sa lažnim kredencijalima u `tests/`, CDK testovi preko
`assertions.Template` u `infra/tests/unit/test_data_lake_stack.py`, sopstveni log group po Lambdi.
`src/download_sample.py` ima referentni poziv API-ja (`urlencode({'date': ...})`, retry na 5xx).

## Arhitektonske odluke

- **Paket `src/bronze_tourist/`** (`__init__.py`, `handler.py`) — zaseban asset, ne deli kod sa
  `download_sample.py` (skripta ostaje alat za lokalno profilisanje, bez boto3 runtime zavisnosti u Lambdi).
- **Funkcije u handleru** (čiste, sa ubrizganim klijentima radi testova):
  - `parse_date(value) -> str` — `strptime("%Y-%m-%d")`, vraća normalizovan string; inače `ValueError`
    (bez poziva tajne/API-ja).
  - `get_token(secrets, secret_id) -> str` — `GetSecretValue(...)["SecretString"].strip()`; vrednost se
    nigde ne loguje i ne ulazi u poruke izuzetaka.
  - `fetch_estimate(date, token, *, url, attempts=4, timeout=10, sleep=time.sleep) -> bytes` —
    `urllib.request.urlopen`; retry za `HTTPError` ≥ 500, `URLError`, `TimeoutError`; backoff 1/2/4 s;
    `4xx` odmah `TouristApiError(status, body)`; posle 4. neuspeha `TouristApiError`. Log po pokušaju:
    samo datum, broj pokušaja i status — nikad headeri ni `Request` objekat.
  - `validate(body, date)` — `json.loads`, `for_date == date`, `info` je lista; inače `TouristApiError`.
  - `ingest_date(s3, secrets, *, date, bucket, bronze_prefix, url, secret_id, overwrite=False) -> dict` —
    ako `bronze/tourist/<date>.json` postoji i nije `overwrite` → `{"status": "skipped"}` (tajna i API se
    ne pozivaju); inače token → fetch → validate → `put_object` sa **originalnim bajtovima**,
    `ContentType="application/json"` → `{"status": "written"}`.
  - `handler(event, context)` — čita env (`os.environ[...]`, fail-fast), kreira klijente, poziva `ingest_date`.
- **Bez keširanja tokena** između poziva (48 poziva je zanemarljivo; manje stanja = jednostavnije testove).
- **Timeout:** HTTP 10 s po pokušaju → najgori slučaj 4×10 + 7 s backoff ≈ 47 s; Lambda timeout 90 s,
  128 MB.
- **CDK:** `secretsmanager.Secret.from_secret_name_v2(..., "tourist_estimate_token")` + `grant_read`
  (GetSecretValue/DescribeSecret samo na `tourist_estimate_token-??????`); `bucket.grant_read` +
  `grant_put` na `bronze/tourist/*` (`grant_read` uključuje `s3:List*` pa `head_object` vraća 404, ne 403).
  Env: `TARGET_BUCKET`, `BRONZE_PREFIX`, `TOURIST_API_URL`, `TOURIST_SECRET_NAME`. Output
  `BronzeTouristFunctionName`. Stack je u `eu-north-1`, kao i tajna.
- **Backfill skripta `src/backfill_tourist.py`:** bucket i ime funkcije iz outputa stack-a
  (`describe-stacks`), datumi = jedinstveni `DD-MM-YYYY` folderi pod `bronze/pollution/<lok>/`
  (`list_objects_v2` sa `Delimiter="/"`) → `YYYY-MM-DD`, sortirani hronološki. Podrazumevano dry-run;
  `--run` sinhrono poziva Lambdu po datumu (`InvocationType="RequestResponse"`), `FunctionError` broji
  kao `failed` i nastavlja; na kraju sažetak `written/skipped/failed` i exit code ≠ 0 ako ima grešaka.
  Lokacija je CLI argument sa podrazumevanom vrednošću (Lviv).

## Koraci

Svaki korak: `ruff check .`, `ruff format --check .`, `pytest` zeleni → jedan commit `DP-5: ...`.
TDD: testovi pre implementacije u koracima 1–4.

### 1. Handler — uspešan put (M) — ✅ urađeno
- `infra/requirements-dev.txt`: `moto[s3,secretsmanager]==5.2.6`; `pyproject.toml`: isort
  `known-first-party += ["bronze_tourist", "backfill_tourist"]`.
- `tests/test_bronze_tourist.py`: fixture (moto S3 + Secrets Manager, lažni kredencijali, tajna sa
  test-tokenom), lažni `urlopen` koji beleži zahteve. Testovi: upis na `bronze/tourist/2022-04-01.json`
  sa identičnim bajtovima i `ContentType`; URL ima `?date=2022-04-01`; header `Bearer <test-token>`;
  postojeći fajl se preskače bez poziva API-ja; `overwrite=True` prepisuje; nevalidan datum
  (`01-04-2022`, `2022-13-01`, `""`, nedostaje) → `ValueError` bez poziva API-ja; odgovor sa pogrešnim
  `for_date` / ne-JSON → greška, ništa upisano; `handler` čita env, bez env → `KeyError`.
- Implementacija: sve funkcije iz odluka osim retry petlje (jedan pokušaj).
- Commit: `DP-5: Add bronze tourist Lambda handler`

### 2. Retry i zaštita tokena (S) — ✅ urađeno
- Testovi: `503, 503, 200` → upisano, 3 poziva, `sleep` pozvan sa `[1, 2]`; stalni `503` → `TouristApiError`,
  tačno 4 poziva, ništa upisano; `URLError`/timeout se ponavlja; `400` → 1 poziv, bez retry-ja;
  token se ne pojavljuje u `caplog.text` (nivo DEBUG, uklj. `botocore`/`urllib3` logere) ni u `str(exc)`/`repr`.
- Implementacija: retry petlja sa backoff-om, `TouristApiError`.
- Commit: `DP-5: Add retry with backoff to tourist API calls`
- **Nalaz iz testa:** `botocore.parsers` na DEBUG nivou loguje sirovo telo `GetSecretValue` odgovora
  (token) → handler fiksira `botocore` logger na INFO.

### Checkpoint A — handler
- [x] `pytest` zelen, svi slučajevi iz spec-a pokriveni testovima.

### 3. Lambda u CDK stack-u (S/M) — ✅ urađeno
- Testovi u `test_data_lake_stack.py`: druga funkcija `python3.12`, timeout 90, env tačno 4 ključa iz
  konstanti (nijedan ne sadrži `TOKEN` vrednost; šablon nema `{{resolve:secretsmanager`); IAM:
  `secretsmanager:GetSecretValue` samo na ARN tajne `tourist_estimate_token-??????`, `s3:PutObject` samo na
  `bronze/tourist/*`, bez `Delete*`; nema pristupa izvornom bucketu; sopstveni log group (1 nedelja,
  `Delete`); `CfnOutput BronzeTouristFunctionName`. Postojeće helper funkcije (`_ingest_function`)
  prilagoditi ako traže „jedinu“ funkciju.
- Implementacija: konstante `TOURIST_API_URL`, `TOURIST_SECRET_NAME`, `TOURIST_PREFIX = "bronze/tourist"`,
  metoda `_add_bronze_tourist(bucket)`.
- **Provera:** `cdk synth` (iz `infra/`) bez upozorenja; ARN tajne koristi `${AWS::AccountId}`, a ne
  konkretan account. (Ceo šablon ne može biti bez account ID-ja: kad stack ima `env`, CDK ga upisuje u
  ime svog asset bucketa `cdk-hnb659fds-assets-<account>-<region>` — tako je bilo i u DP-4; `cdk.out` nije u gitu.)
- Commit: `DP-5: Add bronze tourist Lambda to data lake stack`

### 4. Backfill skripta (S) — ✅ urađeno
- `tests/test_backfill_tourist.py` (moto S3 + lažni Lambda klijent): datumi iz foldera su jedinstveni,
  konvertovani i hronološki sortirani (`30-03-2022` pre `01-04-2022`); druge lokacije se ignorišu;
  dry-run ne poziva Lambdu; `--run` poziva po datumu sa payload-om `{"date": ...}`; `FunctionError` se
  broji kao `failed`, ostali se nastavljaju, exit code ≠ 0.
- Implementacija `src/backfill_tourist.py` (UTF-8 stdout, kao `download_sample.py`).
- Commit: `DP-5: Add tourist backfill script`

### Checkpoint B — kod gotov — ✅ urađeno
- [x] `ruff check .`, `ruff format --check .`, `pytest`, `cdk synth` zeleni.
- [x] Pregled skillom `security-and-hardening` (uklj. tabelu *Common Rationalizations*); nalazi se
  ispravljaju u zasebnom commitu `DP-5: Harden ...` pre deploy-a.
- [x] **Pregled sa tobom pre bilo kakve AWS izmene.**

### Dodatni commitovi (van prvobitnog plana)
- `DP-5: Keep account ID out of tourist secret ARN` — ARN tajne preko `${AWS::AccountId}`/`${AWS::Region}`
  (`Secret.from_secret_partial_arn`), uz test sa lažnim account-om.
- `DP-5: Harden tourist API client` — nalazi `security-and-hardening` pregleda:
  N1 (srednji) `urllib` prati redirect i ponovo šalje `Authorization` na novi host → redirect se ne prati,
  URL mora biti `https://`; N2 (nizak) odgovor ograničen na 1 MiB, tekst greške na 200 znakova;
  N3 (nizak) token se redaktuje ako ga API vrati u telu greške. Svesno prihvaćeno: bez reserved
  concurrency (deljen nalog), `pip-audit` nije pokrenut (nema novih runtime zavisnosti).
- `DP-5: Exclude __pycache__ from Lambda assets` — `cdk diff` je pokazao lažnu izmenu koda bronze ingest
  Lambde jer je pytest regenerisao `.pyc`; `exclude=["__pycache__", "*.pyc"]` za obe Lambde + test.

### 5. Deploy i provera jednog datuma (uz izričitu potvrdu) — ✅ urađeno (2026-11-24)
- `cdk diff` — stati ako menja/briše (`[-]`/`[~]`) bilo šta što nije naše; očekivano samo `[+]` za novu
  Lambdu/log group/IAM i `[~]` nad `NikolaDataLakeStack` outputima.
- **Uz potvrdu:** `cdk deploy NikolaDataLakeStack`.
- `aws lambda invoke --payload '{"date":"2022-04-01"}'` → `written`; sadržaj fajla sadrži Lviv `19709`
  (vrednost iz `docs/data-profile.md`); CloudWatch log ne sadrži token (`filter-log-events` po
  prefiksu nije moguć bez tokena → proveriti da logovi sadrže samo datum/pokušaj/status). Drugi poziv → `skipped`.
- Bez commita, osim ako deploy otkrije ispravku (`DP-5: Fix ...`).
- **Rezultat:** `cdk diff` — samo `[+]` za novu Lambdu, rolu, politiku, log group i output, plus jednokratni
  `[~]` `S3Key` naše `BronzeIngestFunction` (paket bez `.pyc`). Deploy prošao (~53 s). Invoke za `2022-04-01`
  → `written` (API dva puta `503`, retry 1 s/2 s, ~8,6 s, 95/128 MB); fajl `application/json`, 284 B,
  Lviv `19709`; CloudWatch logovi bez tokena i bez `Bearer`. Drugi invoke → `skipped`, 1 verzija objekta.

### 6. Backfill (uz izričitu potvrdu) — ✅ urađeno (2026-11-24)
- `python src/backfill_tourist.py` (dry-run) → 48 datuma `2022-03-30` – `2022-05-16`.
- **Uz potvrdu:** `--run` → `written=47` (+1 iz koraka 5 `skipped`), `failed=0` (503 apsorbuje retry).
- Provera: `bronze/tourist/` ima 48 `.json` fajlova; drugi `--run` → `skipped=48`.
- **Rezultat:** dry run 48 datuma (`2022-03-30` – `2022-05-16`); `--run` → `written=47 skipped=1 failed=0`
  (~49 s; ukupno 5 `503` pokrivenih retry-jem, 0 `[ERROR]`). Svih 48 fajlova: `for_date` = ime fajla,
  5 gradova, Lviv min/max/prosek 18 412 / 43 348 / 27 109 (kao `docs/data-profile.md`); logovi bez tokena.
  Drugi `--run` → `written=0 skipped=48 failed=0`, i dalje 48 verzija objekata.

### 7. Dokumentacija — ✅ urađeno
- `CLAUDE.md`: struktura (`src/bronze_tourist/`, `src/backfill_tourist.py`), komande za invoke/backfill.
- `docs/data-profile.md`: lokacija sirovih odgovora u `bronze/tourist/` i retry u Lambdi.
- Štiklirati kriterijume u `tasks/DP-5.md`, `tasks/todo.md` i statuse ovde.
- **Provera:** `git grep` ne nalazi account ID, ključeve ni tokene.
- Commit: `DP-5: Update docs after bronze tourist ingest`

### 8. Review, push i PR (uz potvrdu) — ✅ review i redeploy urađeni, PR u toku
- `/agent-skills:review`; nalazi → zasebni commitovi.
- `git push -u origin feature/DP-5-bronze-tourist`, PR ka `develop` (preko `gh` iz PowerShell-a ako
  postoji, inače ručno); ne spaja se dok mentor ne odobri.
- **Rezultat review-a** (nezavisni `code-reviewer` agent + mutation probe): APPROVE, bez Critical/Required.
  - Opt: prekinuta veza pri čitanju odgovora (`RemoteDisconnected`, `IncompleteRead`) nije išla u retry
    (`urllib` umotava u `URLError` samo greške slanja) → `DP-5: Retry dropped connections in tourist API calls`
    (test i sa pravim socket-om).
  - Opt: izuzetak iz `invoke` (throttling, timeout) ili neočekivan payload prekidao je backfill pre sažetka
    → `DP-5: Keep backfill going when an invoke raises`.
  - Mutation probe: 15/17 uhvaćeno; preživele M9 (`"overwrite": "false"` kao string) i M10 (403 pri proveri
    postojanja = „ne postoji“) + Nit (event koji nije objekat) → `DP-5: Validate tourist Lambda event strictly`;
    ponovljene ciljane mutacije 7/7 uhvaćene. Ukupno 101 test.
  - Prihvaćeno bez izmene: HEAD-pa-PUT nije atomično (paralelni pozivi za isti datum mogu oba upisati) —
    odgovor je deterministički, bucket verzionisan, backfill sekvencijalan; `IfNoneMatch="*"` je opcija za kasnije.
- **Redeploy** (uz potvrdu): `cdk diff` → samo `[~] Code.S3Key` na `BronzeTouristFunction`; deploy prošao
  (~39 s, `LastUpdateStatus: Successful`); invoke `2022-04-01` → `skipped`, i dalje 48 verzija u `bronze/tourist/`.

## Fajlovi
- Novi: `src/bronze_tourist/{__init__,handler}.py`, `src/backfill_tourist.py`,
  `tests/test_bronze_tourist.py`, `tests/test_backfill_tourist.py`, `tasks/todo.md`
- Izmenjeni: `infra/infra/data_lake_stack.py`, `infra/tests/unit/test_data_lake_stack.py`,
  `infra/requirements-dev.txt`, `pyproject.toml`, `CLAUDE.md`, `tasks/plan.md`, `tasks/DP-5.md`

## Rizici

| Rizik | Uticaj | Ublažavanje |
|---|---|---|
| Token procuri u log (botocore DEBUG, poruka izuzetka, `Request` repr) | Visok | Token se nikad ne prosleđuje logeru ni izuzetku; test sa `caplog` na DEBUG + `str/repr(exc)` |
| 4 uzastopna `503` za neki datum tokom backfill-a (~0,05 % po datumu) | Nizak | Skripta nastavlja i prijavljuje `failed`; ponovno pokretanje preskače već upisane |
| `head_object` bez `s3:ListBucket` vraća 403 umesto 404 | Srednji | `grant_read` daje `s3:List*`; pokriveno deploy proverom u koraku 5 |
| `cdk diff` dira tuđe resurse u deljenom nalogu | Visok | Stati na `[-]`/`[~]` van `Nikola*` |
| Lambda timeout pri sporom API-ju | Nizak | HTTP timeout 10 s × 4 + backoff < 90 s |

## Otvorena pitanja
- Nema — odluke 1–10 iz spec-a su potvrđene.
