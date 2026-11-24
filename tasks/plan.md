# DP-4 plan: Bronze ingest Lambda (pollution + weather)

## Kontekst

Spec: `tasks/DP-4.md`. Grana `feature/DP-4-bronze-pollution-weather` je napravljena iz ažurnog `develop`
i već ima commit `DP-4: Add DP-4 task spec and close DP-3 PR checklist`.

**Cilj:** prvi deo pipeline-a — Lambda u `NikolaDataLakeStack` koja kopira sirove Lviv fajlove iz
`s3://levi9-praksa-2026-data/{pollution,weather}/<lokacija>/` u naš data lake bucket pod `bronze/`,
bez izmene sadržaja, i preskače fajlove koji već postoje u bronze.

**Polazno stanje:** `infra/infra/data_lake_stack.py` (bucket + `BucketDeployment` za prefikse + log group),
testovi u `infra/tests/unit/test_data_lake_stack.py`, root `pyproject.toml` (ruff + pytest,
`testpaths = ["infra/tests"]`, `pythonpath = ["infra"]`). `src/download_sample.py` već ima obrazac za
listanje sa paginatorom i prefiks `<dataset>/<lokacija>/` sa obaveznim završnim `/`.

**Odluke (potvrđene):**
- Env var za grad je **pun naziv lokacije**: `CITY_LOCATION="1979 - Zelena 27, Lviv, Ukraine"`.
- Bronze ključ je **ogledalo izvora**: `pollution/<lok>/<DD-MM-YYYY>/<fajl>` → `bronze/pollution/<lok>/<DD-MM-YYYY>/<fajl>`.

**Ostale odluke:**
- Lambda je u istom stack-u kao bucket (direktna referenca, bez cross-stack exporta).
- Kod Lambde: `src/bronze_ingest/handler.py` (zaseban paket → mali asset, bez `download_sample.py`).
  Runtime Python 3.12; `boto3` dolazi iz runtime-a, nema bundlinga.
- Provera postojanja: **jedno listanje** `bronze/<folder>/<lok>/` po folderu u `set`, pa `if dest in existing`.
  To je ista provera kao `head_object` po fajlu, ali 2 poziva umesto ~4 100.
- Kopiranje: server-side `copy_object` (bajtovi se ne menjaju, nema download-a u Lambdu).
- Env varijable: `SOURCE_BUCKET`, `TARGET_BUCKET`, `CITY_LOCATION`, `SOURCE_FOLDERS="pollution,weather"`,
  `BRONZE_PREFIX="bronze"`. Vrednosti su konstante u CDK stack-u, ne u kodu Lambde.
- Greške se ne gutaju: izuzetak ruši invocation; ponovno pokretanje je bezbedno jer se postojeći fajlovi preskaču.
- IAM najmanjih privilegija: izvor — samo `grant_read` na `pollution/<lok>/*` i `weather/<lok>/*`;
  naš bucket — `grant_read` + `grant_put` na `bronze/*` (bez `DeleteObject`).
- Bez okidača (schedule/event) — tiket ga ne traži; Lambda se pokreće ručno (`aws lambda invoke`).
- `tasks/plan.md` se zamenjuje ovim planom (DP-3 plan ostaje u git istoriji).

## Koraci

Svaki korak: `ruff check .`, `ruff format --check .`, `pytest` zeleni → jedan commit `DP-4: ...`.

### 0. Plan — ✅ urađeno
- Snimiti ovaj plan kao `tasks/plan.md`.
- Commit: `DP-4: Add implementation plan`

### 1. Test infrastruktura za `src/` — ✅ urađeno
- `infra/requirements-dev.txt`: dodati `moto[s3]==<aktuelna 5.x>` (tačna verzija pri instalaciji).
- `pyproject.toml`: `testpaths = ["infra/tests", "tests"]`, `pythonpath = ["infra", "src"]`,
  isort `known-first-party = ["infra", "bronze_ingest"]`.
- Kreirati `tests/` u korenu (prazan za sada → pytest i dalje nalazi postojeće testove).
- **Provera:** `pip install -r infra/requirements-dev.txt`, `pytest` prolazi kao i pre.
- Commit: `DP-4: Add moto and pytest config for pipeline code`

### 2. Lambda handler — ✅ urađeno
- `src/bronze_ingest/__init__.py` (prazan) i `src/bronze_ingest/handler.py`:
  - `list_keys(s3, bucket, prefix) -> list[str]` — paginator `list_objects_v2` (Lviv ima >1000 fajlova).
  - `copy_to_bronze(s3, *, source_bucket, target_bucket, location, folders, bronze_prefix) -> dict`
    — za svaki folder: `existing = set(list_keys(target, f"{bronze}/{folder}/{location}/"))`,
    za svaki izvorni ključ `dest = f"{bronze}/{key}"`; ako postoji → `skipped += 1`, inače `copy_object`.
    Vraća `{"pollution": {"copied": n, "skipped": m}, "weather": {...}}`.
  - `handler(event, context)` — čita env (`os.environ[...]`, fail-fast na nedostajuću), kreira
    `boto3.client("s3")`, loguje sažetak po folderu (`logging`), vraća sažetak.
- **Provera:** ruff čist, `python -c "import bronze_ingest.handler"` (sa `src` na putanji) prolazi.
- Commit: `DP-4: Add bronze ingest Lambda handler`

### 3. Moto testovi za handler (`tests/test_bronze_ingest.py`) — ✅ urađeno
Fixture: `mock_aws`, lažni kredencijali preko `monkeypatch`, oba bucketa u `eu-north-1`. Testovi:
- kopira fajlove obe grupe u `bronze/<folder>/<lok>/<datum>/<fajl>` sa **identičnim bajtovima**;
- ignoriše druge lokacije (uklj. lokaciju koja počinje istim tekstom) i druge prefikse (`pollution-reduced/`);
- preskače fajl koji već postoji u bronze i **ne prepisuje** ga (unapred upisan drugačiji sadržaj);
- drugo pokretanje: `copied == 0`, `skipped == ukupno` (idempotentnost);
- paginacija: >1000 izvornih fajlova u jednom folderu se svi kopiraju;
- `handler` čita konfiguraciju iz env varijabli i vraća sažetak; bez env varijable → `KeyError`.
- **Provera:** `pytest` zelen; po potrebi ispravke handlera idu u ovaj commit samo ako ih test otkrije.
- Commit: `DP-4: Add moto tests for bronze ingest`

### 4. Lambda u CDK stack-u (TDD: prvo testovi u `test_data_lake_stack.py`) — ✅ urađeno
- Testovi:
  - `AWS::Lambda::Function` sa `Runtime: python3.12`, handlerom i env varijablama iz konstanti;
  - IAM policy: `s3:GetObject*` samo na `arn:aws:s3:::levi9-praksa-2026-data/<folder>/<lok>/*`,
    `s3:PutObject` na `<naš bucket>/bronze/*`, **nijedna** `s3:DeleteObject*` akcija ka izvoru ni ka nama;
  - sopstveni log group (retencija 1 nedelja, `Delete`);
  - `CfnOutput` sa imenom funkcije.
  - Prilagoditi postojeći `test_deployment_log_group_is_deleted_with_stack` (sada postoje 2 log grupe
    i 2 funkcije — tražiti po vezi umesto `len == 1`).
- Implementacija u `infra/infra/data_lake_stack.py`:
  - konstante `SOURCE_BUCKET_NAME`, `CITY_LOCATION`, `SOURCE_FOLDERS`, `BRONZE_PREFIX`;
  - `s3.Bucket.from_bucket_name(...)` za izvor;
  - `lambda_.Function(runtime=PYTHON_3_12, handler="handler.handler",
    code=Code.from_asset(<repo>/src/bronze_ingest), timeout=10 min, memory_size=256, environment=..., log_group=...)`;
  - grantovi kao u „Ostale odluke“; `CfnOutput("BronzeIngestFunctionName")`.
- **Provera:** pytest + ruff zeleni, `cdk synth` (iz `infra/`) prolazi bez upozorenja; u šablonu ne postoji account ID.
- Commit: `DP-4: Add bronze ingest Lambda to data lake stack`

### 5. Deploy i provera na AWS-u (svaka AWS izmena tek uz tvoju izričitu potvrdu) — ✅ urađeno (2026-11-24)
- Read-only: `aws sts get-caller-identity`, `aws s3api get-bucket-location --bucket levi9-praksa-2026-data`.
- `cdk diff` — stati ako menja/briše (`[-]`/`[~]`) bilo šta što nije `Nikola*`.
- **Uz potvrdu:** `cdk deploy NikolaDataLakeStack`.
- `aws lambda invoke` → sažetak: pollution `copied=2059`, weather `copied=2060` (prema `docs/data-profile.md`).
- Provera: broj objekata pod `bronze/pollution/` i `bronze/weather/` odgovara izvoru; za uzorak fajlova
  ETag/sadržaj je identičan izvoru; trajanje invocation-a je ispod timeout-a (inače korigovati).
- Drugo `aws lambda invoke` → `copied=0`, `skipped=4119`.
- Pitati te da li stack ostaje deploy-ovan za sledeće tikete ili ide `cdk destroy` (uz potvrdu).
- Bez commita, osim ako deploy otkrije ispravku (`DP-4: Fix ...`).
- **Rezultat:** izvorni bucket je u `eu-north-1`; `cdk diff` je imao samo `[+]` resurse našeg stack-a.
  Deploy je prošao (`CREATE_COMPLETE`). Prvo pokretanje: pollution `copied=2059`, weather `copied=2060`
  (~333 s, ~55 % timeout-a); svi ključevi, ETag-ovi i veličine u `bronze/` se poklapaju sa izvorom, a uzorak
  fajlova je bajt-identičan. Drugo pokretanje: `copied=0`, `skipped=4119` (~9 s). Ispravke nisu bile potrebne.
  Stack ostaje deploy-ovan za sledeće tikete (bez `cdk destroy`).

### 6. Dokumentacija — ✅ urađeno
- `CLAUDE.md`: struktura (`src/bronze_ingest/`, `tests/`), komanda za ručno pokretanje Lambde.
- Štiklirati kriterijume u `tasks/DP-4.md` i statuse u `tasks/plan.md`.
- **Provera:** `git grep` ne nalazi account ID, ključeve ni tokene.
- Commit: `DP-4: Update docs after bronze ingest`

### 7. Push i PR (uz tvoju potvrdu) — ✅ urađeno (PR #3 spojen u `develop`)
- Pre PR-a ponovo pročitati tabelu *Common Rationalizations* iz incremental-implementation skill-a i
  proći kroz commite u odnosu na nju.
- `git push -u origin feature/DP-4-bronze-pollution-weather`, `gh pr create --base develop`
  (opis + rezultati provera). **Provera:** PR ide ka `develop`, ne ka `main`.

## Fajlovi
- Novi: `src/bronze_ingest/{__init__,handler}.py`, `tests/test_bronze_ingest.py`
- Izmenjeni: `infra/infra/data_lake_stack.py`, `infra/tests/unit/test_data_lake_stack.py`,
  `infra/requirements-dev.txt`, `pyproject.toml`, `CLAUDE.md`, `tasks/plan.md`, `tasks/DP-4.md`

## Završna provera (end-to-end)
`ruff check . && ruff format --check . && pytest`, zatim `cd infra && cdk synth`.
Posle toga (uz potvrdu) `cdk diff` → `cdk deploy` → dva `aws lambda invoke` (kopiranje pa sve preskočeno)
→ provera broja i sadržaja fajlova u `bronze/`. Na kraju PR ka `develop` sa commitima `DP-4: ...`.
