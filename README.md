# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 480, lezárt: 232, függőben: 248
- Következő lezárás: 2026-12-24 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 21 | 0.2756 | 0.1032 | +62.6% |
| csapadék ≥ 1 mm | 5 nap | 19 | 0.296 | 0.1232 | +58.4% |
| csapadék ≥ 1 mm | 10 nap | 14 | 0.3075 | 0.289 | +6.0% |
| csapadék ≥ 1 mm | 20 nap | 4 | 0.3085 | – | – |
| napi maximum | 3 nap | 63 | 0.2434 | 0.0741 | +69.6% |
| napi maximum | 5 nap | 57 | 0.2384 | 0.0878 | +63.1% |
| napi maximum | 10 nap | 42 | 0.2317 | 0.3125 | -34.9% |
| napi maximum | 20 nap | 12 | 0.2863 | – | – |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-29T01:17:55.918625+00:00
