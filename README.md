# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 528, lezárt: 280, függőben: 248
- Következő lezárás: 2026-12-27 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 24 | 0.2699 | 0.1107 | +59.0% |
| csapadék ≥ 1 mm | 5 nap | 22 | 0.287 | 0.1185 | +58.7% |
| csapadék ≥ 1 mm | 10 nap | 17 | 0.2938 | 0.3107 | -5.7% |
| csapadék ≥ 1 mm | 20 nap | 7 | 0.2748 | – | – |
| napi maximum | 3 nap | 72 | 0.2421 | 0.0689 | +71.6% |
| napi maximum | 5 nap | 66 | 0.2376 | 0.0875 | +63.2% |
| napi maximum | 10 nap | 51 | 0.2319 | 0.2757 | -18.9% |
| napi maximum | 20 nap | 21 | 0.2634 | – | – |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2027-01-01T16:46:08.805359+00:00
