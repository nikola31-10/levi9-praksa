# Data profile — Lviv

Profil izvora podataka za lokaciju **Lviv** (`1979 - Zelena 27, Lviv, Ukraine`).

| Izvor | Lokacija |
|---|---|
| Pollution | `s3://levi9-praksa-2026-data/pollution/1979 - Zelena 27, Lviv, Ukraine/` |
| Weather | `s3://levi9-praksa-2026-data/weather/1979 - Zelena 27, Lviv, Ukraine/` |
| Tourist estimation API | `GET https://c4frojrhvq24ycydp5s2xxiytq0qjzop.lambda-url.eu-north-1.on.aws/?date=YYYY-MM-DD` |

**Obim provere:** analizirani su **svi** fajlovi za Lviv (2059 pollution + 2060 weather, preuzeti
sa `aws s3 sync` u `data/full/`, koji je u `.gitignore`), a ne samo uzorak iz `data/raw/`.
Tourist API je pozvan za svaki dan u opsegu S3 podataka (2022-03-30 – 2022-05-16, 48 dana) plus
nekoliko graničnih slučajeva.

> Lviv postoji samo u `pollution/` i `weather/`. Prefiksi `pollution-reduced/` i `sensor/` u
> istom bucketu **nemaju** Lviv.

---

## 1. Format

### Pollution i weather (S3)

- Putanja: `<dataset>/<lokacija>/<DD-MM-YYYY>/levi9-hack9-<dataset>-firehose-2-<YYYY-MM-DD-HH-MM-SS>-<uuid>`
  - folder dana je u formatu `DD-MM-YYYY` → leksikografsko sortiranje **nije** hronološko;
  - timestamp u imenu fajla je vreme isporuke iz Kinesis Firehose-a (UTC), ne vreme merenja.
- Fajl **nema ekstenziju**, ali je to **CSV** (UTF-8, separator `,`, stringovi sa zarezom su
  u navodnicima).
- Svaki fajl = **1 red header-a + tačno 1 red podataka** (provereno na svih 4119 fajlova).
- Header je identičan u svim fajlovima istog dataseta (1 varijanta šeme).
- Veličina: ~277 B (pollution), ~390 B (weather); ukupno ~570 KB / ~809 KB.

### Tourist estimation API

- HTTP `GET`, query parametar `date` (obavezno `YYYY-MM-DD`).
- Autentifikacija: `Authorization: Bearer <token>`; token je plain string u AWS Secrets Manager-u
  (`tourist_estimate_token`, region `eu-north-1`).
- Odgovor: **JSON objekat**:

```json
{
  "for_date": "2022-04-01",
  "info": [
    {"name": "Beograd",  "estimated_no_people": 38143},
    {"name": "Novi Sad", "estimated_no_people": 18989},
    {"name": "Iași",     "estimated_no_people": 12369},
    {"name": "Kyiv",     "estimated_no_people": 30714},
    {"name": "Lviv",     "estimated_no_people": 19709}
  ]
}
```

- Greške: `400 {"message": "Parameter 'date' is required, format YYYY-MM-DD"}` za pogrešan/prazan
  datum; `503 {"message": "Service temporarily unavailable, try again"}` nasumično (vidi §4).
- **U data lake-u (DP-5):** sirovi odgovor (svih 5 gradova, bajtovi bez izmene) za svaki od 48 dana
  je u `bronze/tourist/YYYY-MM-DD.json` (Lambda `BronzeTouristFunction`, backfill
  `src/backfill_tourist.py`). Lviv u bronze: 18 412 – 43 348, prosek 27 109 (isto kao gore).

---

## 2. Kolone / polja i tipovi

Sve vrednosti u CSV-u su tekst; tipovi ispod su stvarni tipovi utvrđeni iz svih vrednosti.

### Zajedničke kolone (pollution i weather)

| Kolona | Tip | Primer | Napomena |
|---|---|---|---|
| `name` | string | `1979 - Zelena 27, Lviv, Ukraine` | `<sensor_id> - <adresa>`; konstantno |
| `time_nano` | int64 | `1648771620000000000` | Unix epoch u **nanosekundama, UTC** |
| `time_date` | string → datetime | `2022-04-01 02:07:00` | `YYYY-MM-DD HH:MM:SS`, **bez zone, UTC+2** (vidi §3) |
| `location_latitude` | float | `49.833325` | konstantno |
| `location_longitude` | float | `24.039184` | konstantno |
| `location_name` | string | `Zelena 27, Lviv, Ukraine` | konstantno; grad = pretposlednji deo posle zareza |

### Pollution — dodatne kolone

| Kolona | Tip | Vrednosti (svih 2059 redova) | Napomena |
|---|---|---|---|
| `measurement_pm10Atmo` | float (nullable) | uvek string `"None"` | 100 % prazno |
| `measurement_pm25Atmo` | float | uvek `28.43` | konstanta |
| `measurement_pm100Atmo` | float | uvek `40.4` | konstanta |

> Imenovanje prati Plantower/PurpleAir konvenciju: `pm10` = **PM1.0**, `pm25` = **PM2.5**,
> `pm100` = **PM10**. Lako je pomešati `pm10Atmo` (PM1.0) sa PM10.
> Jedinica je verovatno µg/m³ (nije navedena u podacima).

### Weather — dodatne kolone

| Kolona | Tip | Min | Max | Prosek | Pretpostavljena jedinica |
|---|---|---|---|---|---|
| `weather_temperature` | float | -4.31 | 25.32 | 8.78 | °C |
| `weather_feelsLike` | float | -10.18 | 25.34 | 6.89 | °C |
| `weather_pressure` | int | 993 | 1027 | 1014.67 | hPa |
| `weather_humidity` | int | 37 | 99 | 74.27 | % |
| `weather_dewPoint` | float | -7.72 | 15.94 | 4.15 | °C |
| `weather_clouds` | int | 0 | 100 | 71.91 | % |
| `weather_windSpeed` | float | 0.03 | 10.71 | 3.62 | m/s |
| `weather_windDeg` | int | 0 | 360 | 194.99 | ° |
| `weather_windGust` | float | 0.4 | 18.12 | 5.86 | m/s |

Nijedna weather kolona nema prazne niti nenumeričke vrednosti; svi opsezi su fizički smisleni
za april–maj u Lavovu.

### Tourist estimation API

| Polje | Tip | Napomena |
|---|---|---|
| `for_date` | string (`YYYY-MM-DD`) | uvek jednak traženom `date` |
| `info` | array objekata | uvek 5 elemenata, bez duplikata imena |
| `info[].name` | string | `Beograd`, `Novi Sad`, `Iași`, `Kyiv`, `Lviv` (UTF-8, `ș`) |
| `info[].estimated_no_people` | int | uvek > 0; Lviv: 18 412 – 43 348, prosek ≈ 27 109 |

---

## 3. Vremenska kolona i učestalost

### Pollution i weather

- Izvor istine za vreme je **`time_nano` (UTC)**.
- `time_date` = `time_nano` **+ 2 h** u svih 4119 redova. To nije lokalno vreme Lavova
  (Ukrajina je od 27. 3. 2022. na EEST = **UTC+3**), već fiksni UTC+2 (verovatno CEST).
  Datum u imenu S3 foldera se poklapa sa datumom iz `time_date` (0 odstupanja).
- **Merenja su na sat**, uvek u minutu **:07** (UTC i lokalno).
- **Fajlovi stižu na ~30 min** (Firehose isporuke u ~HH:20 i ~HH:50 UTC), pa svaki sat
  merenja dolazi u **dva fajla** (~14 min i ~44 min posle merenja) → ~2 fajla/sat.
- Opseg: `2022-03-30 13:07` – `2022-05-16 12:07` (`time_date`), 48 foldera/dana,
  **1031 jedinstvenih sati** u oba dataseta.
- Pun dan ima **22**, a ne 24 merenja (vidi §4 — svake noći fale 2 sata).

### Tourist estimation API

- Granularnost: **jedan broj po danu po gradu** (`for_date`).
- Odgovor je deterministički (isti datum → isti odgovor pri ponovljenom pozivu).
- Nije navedeno u kojoj vremenskoj zoni se računa „dan“; pretpostavka je lokalni kalendarski dan.

---

## 4. Uočeni problemi

### Pollution

1. **Senzor je „zaleđen“ — sve vrednosti su konstantne.** U svih 2059 redova:
   `pm10Atmo = None`, `pm25Atmo = 28.43`, `pm100Atmo = 40.4`. Ovi podaci ne nose nikakvu
   informaciju o promeni zagađenja kroz vreme; korelacija sa vremenom/turistima je
   besmislena dok se ne razjasni sa mentorima (pokvaren senzor? zamena drugom lokacijom?).
2. **`measurement_pm10Atmo` je 100 % prazan** — kao string `"None"` (Python repr), ne kao
   prazno polje. Pri učitavanju treba ga mapirati u `NaN`/`null`
   (npr. `pd.read_csv(..., na_values=["None"])`).
3. **Duplikati:** 1028 sati se pojavljuje u dva fajla; parovi su **potpuno identični**
   → bezbedno deduplikovati po `time_nano`.

### Weather

4. **„Duplikati“ sa različitim vrednostima:** 1029 sati ima dva reda sa **istim**
   `time_nano`/`time_date`, ali se u 1028 parova vrednosti **razlikuju** (npr. temperatura
   5.68 vs 6.02 za `2022-04-01 02:07`). Samo 1 par je identičan. Izgleda da druga
   isporuka (~:50) nosi svežije vremenske podatke, ali sa starim timestamp-om.
   Predlog: zadržati poslednju isporuku po `time_nano` (sortirano po timestamp-u iz imena
   fajla) ili uprosečiti par — bitno je da odluka bude dokumentovana.

### Oba dataseta

5. **Svake noći nedostaju 2 sata:** `time_date` sati `00` i `01` (UTC 22:07 i 23:07,
   Lavov 01:07 i 02:07) ne postoje ni u jednom danu → 49 rupa od 3 h.
6. **Dodatne rupe:** `2022-04-20 14:07` fali u oba dataseta; `2022-04-20 15:07` i
   `2022-04-20 23:07` imaju samo jednu isporuku. Pollution za `2022-05-16 12:07` ima samo
   jednu isporuku (zato 2059 vs 2060 fajlova).
7. **Prvi i poslednji dan su nepotpuni** (po 11 sati: 30. 3. od 13:07, 16. 5. do 12:07).
8. **Vremenska zona:** `time_date` nema oznaku zone i nije lokalno vreme Lavova (UTC+2 umesto
   UTC+3) → ne koristiti `time_date` direktno za lokalne analize (dan u nedelji, doba dana).
9. Prazna polja: nema praznih stringova ni u jednoj koloni; jedina „prazna“ vrednost je `"None"`
   iz tačke 2.

### Tourist estimation API

10. **Nasumični `503`** (~15 % poziva: 8 od 48 tokom profilisanja) → obavezan retry sa
    backoff-om (implementirano u `src/download_sample.py` i u `src/bronze_tourist/handler.py`:
    4 pokušaja, 1/2/4 s; tokom DP-5 backfill-a 5 puta `503`, svi pokriveni retry-jem).
11. **Nema validacije opsega datuma:** API vraća procene i za `2021-01-01` i za `2030-01-01`
    → podaci su sintetički/modelovani; ne može se osloniti na API da prijavi „nema podataka“.
12. **Pogrešan format datuma** (`01-04-2022`, prazan string) → `400`. Pažnja: S3 folderi su
    `DD-MM-YYYY`, API traži `YYYY-MM-DD`.
13. **Nazivi gradova se razlikuju od S3:** API koristi `Lviv`, S3 `1979 - Zelena 27, Lviv, Ukraine`;
    `Iași` sadrži dijakritik (na Windows konzoli ruši ispis bez UTF-8). Amsterdam postoji u S3
    `weather/` ali **ne** u API-ju (za Lviv nebitno).
14. Vrednosti su očekivane: nema nula, negativnih ni duplikata. Za Lviv su vrhovi vikendom i
    praznicima — max 43 348 na `2022-04-24` (pravoslavni Uskrs), 43 136 na `2022-05-01`.

---

## 5. Predlog spajanja izvora (Lviv)

```
pollution (sat) ──┐
                  ├─ JOIN po (lokacija, time_nano) ──► hourly (sat) ──┐
weather   (sat) ──┘                                                    ├─ JOIN po (grad, lokalni datum) ──► final
                                                   tourist API (dan) ──┘
```

1. **Učitavanje i čišćenje**
   - `time_utc = to_datetime(time_nano, unit="ns", utc=True)` — jedini pouzdan timestamp.
   - `"None"` → `null` u `measurement_pm10Atmo`.
   - Deduplikacija po `(name, time_nano)`: pollution — bilo koji red (identični su);
     weather — poslednja isporuka (najveći timestamp iz imena fajla).
2. **Pollution ⨝ weather** (sat, 1:1)
   - Ključ: `name` (ili `location_name`) + `time_nano`. Oba dataseta imaju iste
     1031 timestamp-e, pa posle deduplikacije spoj je 1:1 bez gubitka redova.
   - Rupe (noćni sati, 2022-04-20 14:07) ostaju rupe — ne interpolirati bez dogovora.
3. **Ključ za grad**
   - Iz `location_name` izdvojiti grad: `"Zelena 27, Lviv, Ukraine".split(", ")[-2]` → `Lviv`,
     ili voditi malu mapping tabelu `name → city` (preporučeno, zbog ostalih gradova i
     dijakritika, npr. `Iași`).
4. **Hourly ⨝ Tourist API** (dan, N:1)
   - Iz `time_utc` izračunati **lokalni datum Lavova**:
     `time_utc.tz_convert("Europe/Kyiv").date()` → format `YYYY-MM-DD` (isti kao `for_date`).
   - Ključ: `city == info[].name` i `local_date == for_date`.
   - Jedan dnevni broj turista se pridružuje svim (≤ 22) satnim redovima tog dana; alternativno
     prvo agregirati satne podatke na dan (npr. prosek/min/max), pa spojiti 1:1.
5. **Razlike u granularnosti i formatu datuma — na šta paziti**
   - S3 folder `DD-MM-YYYY` ≠ API `YYYY-MM-DD` ≠ `time_date` `YYYY-MM-DD HH:MM:SS`.
   - Datum iz `time_date`/foldera (UTC+2) i lokalni datum Lavova (UTC+3) se razlikuju samo za
     merenje u **UTC 21:07** (`time_date` 23:07, a u Lavovu je već 00:07 sledećeg dana).
     Zbog toga je bitno izabrati jednu konvenciju — preporuka je lokalni datum Lavova.
   - API vraća svih 5 gradova u jednom pozivu → za ceo opseg treba 48 poziva (jedan po danu),
     ne po gradu; rezultat keširati lokalno (`data/`), jer je odgovor deterministički.
