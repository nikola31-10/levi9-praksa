# DP-3: Infrastruktura — CDK projekat i S3 data lake bucket

**Grana:** `feature/DP-3-infra` (iz `develop`)
**Zavisi od:** DP-2 (data profil za Lviv)

## Cilj

Postaviti osnovu za infrastrukturu kao kod: AWS CDK projekat u Pythonu sa testovima i linterom,
dokumentovati pravila projekta u `CLAUDE.md` i kreirati S3 bucket za medallion slojeve
(`bronze/`, `silver/`, `gold/`).

## Kontekst projekta

| Stavka | Vrednost |
|---|---|
| Grad | Lviv |
| AWS region | `eu-north-1` |
| Izvorni bucket (samo čitanje) | `levi9-praksa-2026-data` |
| Integraciona grana | `develop` |
| Format commit poruke | `DP-<broj>: <opis>` (npr. `DP-3: Add CDK data lake stack`) |

## Zadaci

### 1. CDK projekat u Pythonu
- Inicijalizovati CDK aplikaciju (`cdk init app --language python`) u direktorijumu `infra/`.
- Zavisnosti držati u `requirements.txt` / `requirements-dev.txt`; koristiti `.venv/`.
- Region podesiti na `eu-north-1` (kroz `env` u `app.py`, bez hardkodovanog account ID-a — čitati iz `CDK_DEFAULT_ACCOUNT`).
- Dopuniti `.gitignore` (`cdk.out/`, `.pytest_cache/`, `.ruff_cache/`).

### 2. Testovi i linter
- **pytest** — unit testovi stack-a preko `aws_cdk.assertions.Template`.
- **ruff** — konfiguracija u `pyproject.toml` (lint + format).
- Komande moraju proći bez grešaka:
  ```bash
  ruff check .
  ruff format --check .
  pytest
  ```

### 3. `/init` i `CLAUDE.md`
Pokrenuti `/init` u Claude Code-u i dopuniti generisani `CLAUDE.md` sa:
- **Kontekst:** grad Lviv, region `eu-north-1`, izvorni bucket `levi9-praksa-2026-data`.
- **Komande:** setup venv-a, `ruff check`, `ruff format`, `pytest`, `cdk synth`, `cdk diff`, `cdk deploy`, `cdk destroy`.
- **Pravila za tajne:**
  - nikada ne commitovati AWS kredencijale, `.env` fajlove, access key-eve ni account ID-eve;
  - kredencijali isključivo preko AWS profila / SSO (`AWS_PROFILE`);
  - tajne u kodu se ne hardkoduju — ako zatrebaju, koristiti SSM Parameter Store / Secrets Manager.
- **Git pravila:** feature grane se prave iz `develop` (`feature/DP-<broj>-<opis>`), PR ide u `develop`,
  commit poruke u formatu `DP-<broj>: <opis>`.

### 4. S3 bucket za data lake
CDK stack sa jednim S3 bucket-om koji:
- ima uključenu enkripciju (`BucketEncryption.S3_MANAGED`, SSE-S3);
- ima `BlockPublicAccess.BLOCK_ALL`;
- zahteva SSL (`enforce_ssl=True`);
- ima verzionisanje uključeno;
- sadrži prefikse `bronze/`, `silver/`, `gold/` (npr. preko `BucketDeployment` sa praznim `.keep` fajlovima);
- za praksu: `removal_policy=DESTROY` i `auto_delete_objects=True` kako bi `cdk destroy` mogao da ga obriše.

Testovi treba da provere: enkripciju, blokiran javni pristup, SSL politiku i postojanje prefiksa.

### 5. Testiranje na AWS-u
```bash
cdk synth
cdk deploy
aws s3 ls s3://<ime-bucketa>/          # treba da prikaže bronze/, silver/, gold/
aws s3api get-bucket-encryption --bucket <ime-bucketa>
aws s3api get-public-access-block --bucket <ime-bucketa>
cdk destroy
```
Nakon `cdk destroy` proveriti da bucket i stack više ne postoje.

## Kriterijumi prihvatanja
- [x] CDK projekat u Pythonu postoji u `infra/` i `cdk synth` prolazi.
- [x] `ruff check`, `ruff format --check` i `pytest` prolaze.
- [x] `CLAUDE.md` postoji i sadrži grad, region, izvorni bucket, komande, pravila za tajne i git pravila.
- [x] S3 bucket je enkriptovan, javni pristup blokiran, SSL obavezan, prefiksi `bronze/`, `silver/`, `gold/` postoje.
- [x] `cdk deploy` i `cdk destroy` uspešno izvršeni.
- [x] Nijedna tajna ni account ID nisu commitovani.
- [ ] Commit poruke u formatu `DP-3: ...`, PR otvoren ka `develop`.
