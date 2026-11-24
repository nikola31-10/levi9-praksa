# DP-4: Bronze sloj — kopiranje pollution i weather fajlova

**Grana:** `feature/DP-4-bronze-pollution-weather` (iz `develop`)
**Zavisi od:** DP-3 (CDK projekat i S3 data lake bucket)

## Cilj

Prvi deo pipeline-a. Lambda kopira sirove fajlove za tvoj grad iz izvornog bucketa u tvoj bucket,
u bronze sloj. Sadržaj fajlova se ne menja.

## Šta treba da uradiš

- U CDK-u dodaj Lambda funkciju i daj joj dozvolu da čita izvorni bucket `levi9-praksa-2026-data`
  i piše u tvoj.
- Lambda prolazi kroz fajlove tvog grada u folderima `pollution` i `weather` i kopira ih u
  `bronze/pollution/` i `bronze/weather/`.
- Pre kopiranja proveri da li fajl već postoji u bronze. Ako postoji, preskoči ga.
- Ime grada i foldere prosledi Lambdi kao environment varijable, ne upisuj ih direktno u kod.
- Napiši testove uz pomoć biblioteke `moto`. Ovde je u redu da testove pišeš posle koda.

## Git

- Grana: `feature/DP-4-bronze-pollution-weather`
- Commit poruke na engleskom počinju sa `DP-4:`
- Pull request ka `develop`.

> **Napomena:** Pre PR-a obavezno pročitaj tabelu *Common Rationalizations* u
> `skills/incremental-implementation/SKILL.md`.

## Kriterijumi prihvatanja
- [ ] CDK stack sadrži Lambda funkciju sa read pristupom izvornom bucketu i write pristupom data lake bucketu.
- [ ] Lambda kopira fajlove grada iz `pollution/` i `weather/` u `bronze/pollution/` i `bronze/weather/` bez izmene sadržaja.
- [ ] Fajlovi koji već postoje u bronze se preskaču.
- [ ] Ime grada i folderi se prosleđuju kroz environment varijable.
- [ ] Testovi sa `moto` pokrivaju kopiranje i preskakanje; `ruff check`, `ruff format --check` i `pytest` prolaze.
- [ ] Commit poruke u formatu `DP-4: ...`, PR otvoren ka `develop`.
