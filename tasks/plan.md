# DP-3 plan: CDK projekat i S3 data lake bucket

## Kontekst

Spec: `tasks/DP-3.md`. Grana `feature/DP-3-infra` je napravljena iz ažurnog `develop`.
Necommitovani su `CLAUDE.md` i `tasks/`. U repou trenutno postoje samo `src/download_sample.py` i `docs/`.
Ne postoje Python infra, testovi, pyproject ni requirements.
Alati su instalirani: Python 3.12.10, CDK CLI 2.1149.0, Node 26, AWS CLI 2.41.

**Cilj:** dobiti CDK aplikaciju u Pythonu (`infra/`) sa jednim S3 bucket-om za
`bronze/`, `silver/` i `gold/`. Uz nju idu ruff, pytest i provera `cdk deploy` → `cdk destroy` na AWS-u.

**Odluke o rasporedu:**
- Jedan `.venv/` u korenu repoa (već je u `.gitignore`).
- `pyproject.toml` u korenu sadrži ruff i pytest konfiguraciju (`testpaths = ["infra/tests"]`,
  `pythonpath = ["infra"]`). Tako `pytest` i `ruff` rade iz korena, kako piše u `CLAUDE.md`.
- `infra/` ima sopstvene `requirements.txt` (aws-cdk-lib, constructs) i `requirements-dev.txt`
  (pytest, ruff). `cdk` komande se pokreću iz `infra/`.
- Ime bucket-a ne zadajemo, nego ga generiše CDK. Time izbegavamo upisivanje account ID-a i kolizije imena.
  Ime se dobija preko `CfnOutput`.

## Koraci

Svaki korak se završava zelenim proverama i jednim commitom `DP-3: ...` (na engleskom).

### 0. Commit dokumentacije — ✅ urađeno
- Snimiti ovaj plan kao `tasks/plan.md`.
- `git add CLAUDE.md tasks/DP-3.md tasks/plan.md`
- Commit: `DP-3: Add CLAUDE.md, task spec and implementation plan`
- **Provera:** `git status` je čist, a `git log -1` prikazuje poruku sa prefiksom `DP-3:`.

### 1. CDK skeleton — ✅ urađeno
- `cdk init app --language python --generate-only` u novom `infra/`. Flag `--generate-only` ne pravi venv ni git.
- Obrisati generisane fajlove koji ne trebaju (`source.bat`, `README.md` iz šablona i `.gitignore` ako duplira koreni).
  Preimenovati stack u `DataLakeStack` (`infra/infra/data_lake_stack.py`).
- U `app.py` postaviti `env=cdk.Environment(account=os.getenv("CDK_DEFAULT_ACCOUNT"), region="eu-north-1")`.
- Napraviti root `.venv`, pa `pip install -r infra/requirements.txt -r infra/requirements-dev.txt`.
- Dopuniti `.gitignore`: `cdk.out/`, `.pytest_cache/`, `.ruff_cache/`.
- **Provera:** `cdk synth` (iz `infra/`) prolazi i daje prazan stack, a `git status` ne prikazuje `cdk.out/`.
- Commit: `DP-3: Initialize Python CDK app for eu-north-1`

### 2. Ruff i pytest — ✅ urađeno
- Root `pyproject.toml`: `[tool.ruff]` (line-length 100, target py312, pravila `E,F,I,UP,B`) i
  `[tool.pytest.ini_options]`.
- Provući `ruff format .` i `ruff check --fix .` kroz ceo repo, uključujući `src/download_sample.py`.
- Smoke test `infra/tests/unit/test_data_lake_stack.py`: stack se sintetiše (`Template.from_stack`).
- **Provera:** `ruff check .`, `ruff format --check .` i `pytest` prolaze iz korena.
- Commit: `DP-3: Configure ruff and pytest`

### 3. S3 bucket (TDD) — ✅ urađeno
- Prvo napisati testove koji padaju (`aws_cdk.assertions.Template`). Testovi proveravaju:
  - `BucketEncryption` → `SSEAlgorithm: AES256`;
  - `PublicAccessBlockConfiguration` sa sva 4 flaga `true`;
  - verzionisanje `Enabled`;
  - bucket policy sa `Deny` za `aws:SecureTransport = false`;
  - `Custom::CDKBucketDeployment` (prefiksi) i `Custom::S3AutoDeleteObjects`;
  - `CfnOutput` sa imenom bucket-a.
- Zatim implementacija u `DataLakeStack`:
  - `s3.Bucket` sa `encryption=S3_MANAGED`, `block_public_access=BLOCK_ALL`, `enforce_ssl=True`,
    `versioned=True`, `removal_policy=DESTROY` i `auto_delete_objects=True`;
  - `BucketDeployment` sa `Source.data("bronze/.keep", "")` i istim za `silver/` i `gold/`;
  - `CfnOutput("DataLakeBucketName")`.
- **Provera:** svi testovi prolaze, ruff je čist, a `cdk synth` prolazi bez upozorenja.
- Commit: `DP-3: Add encrypted data lake bucket with medallion prefixes`

### 4. Deploy i destroy na AWS-u (uz potvrdu korisnika) — ✅ urađeno (2026-11-24)
- Proveriti identitet (`aws sts get-caller-identity`) i to da je `eu-north-1` bootstrap-ovan
  (`aws cloudformation describe-stacks --stack-name CDKToolkit --region eu-north-1`).
  Ako nije, `cdk bootstrap` se radi tek uz tvoju potvrdu.
- Uz tvoju potvrdu pokrenuti `cdk deploy`.
- **Provera:**
  - `aws s3 ls s3://<bucket>/` prikazuje `bronze/`, `silver/` i `gold/`;
  - `get-bucket-encryption` vraća `AES256`;
  - `get-public-access-block` prikazuje sva 4 flaga sa vrednošću `true`.
- Uz tvoju potvrdu pokrenuti `cdk destroy`.
- **Provera:** `describe-stacks` za stack vraća grešku „does not exist“, a `aws s3 ls s3://<bucket>` vraća `NoSuchBucket`.
- Bez commita, osim ako deploy otkrije potrebnu ispravku (tada `DP-3: Fix ...`).
- **Rezultat:** `cdk diff` je pokazao da u deljenom nalogu već postoji tuđi `DataLakeStack`, pa bi deploy
  zamenio njegove resurse. Zato je stack preimenovan u `NikolaDataLakeStack`
  (`DP-3: Fix stack name clash in shared AWS account`). Deploy je prošao, a sve AWS CLI provere su zelene
  (prefiksi, `AES256`, 4× `true`, verzionisanje `Enabled`, HTTP → `403`). Destroy je takođe prošao:
  stack „does not exist“, bucket `NoSuchBucket`.

### 5. Usklađivanje dokumentacije — ✅ urađeno
- U `CLAUDE.md` ukloniti „još ne postoji“ kod `infra/` i dodati stvarni setup venv-a (`pip install ...`).
  Proveriti da putanja za jedan test odgovara stvarnoj.
- Štiklirati kriterijume prihvatanja u `tasks/DP-3.md` i statuse u `tasks/plan.md`.
- **Provera:** sve komande iz `CLAUDE.md` rade onako kako su napisane, a `git grep` ne nalazi account ID, ključeve ni tokene.
- Commit: `DP-3: Update docs after infra setup`

### 6. Push i PR (uz potvrdu korisnika) — ✅ urađeno (PR #2, merge-ovan u `develop`)
- `git push -u origin feature/DP-3-infra`, pa `gh pr create --base develop` sa opisom i rezultatima provera.
- **Provera:** PR je otvoren ka `develop`, a ne ka `main`.

## Fajlovi
- Novi: `tasks/plan.md`, `pyproject.toml`, `infra/app.py`, `infra/cdk.json`,
  `infra/infra/data_lake_stack.py`, `infra/requirements*.txt`, `infra/tests/unit/test_data_lake_stack.py`
- Izmenjeni: `.gitignore`, `CLAUDE.md`, `tasks/DP-3.md`, `src/download_sample.py` (samo ruff format)

## Završna provera (end-to-end)
`ruff check . && ruff format --check . && pytest`, zatim `cd infra && cdk synth`.
Posle toga ide ciklus `deploy` → AWS CLI provere → `destroy` iz koraka 4.
Na kraju PR ka `develop` sa svim commitima u formatu `DP-3: ...`.
