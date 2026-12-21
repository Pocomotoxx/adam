# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 352, lezárt: 120, függőben: 232
- Következő lezárás: 2026-12-16 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 13 | 0.2942 | 0.1243 | +57.8% |
| csapadék ≥ 1 mm | 5 nap | 11 | 0.3329 | 0.1306 | +60.8% |
| csapadék ≥ 1 mm | 10 nap | 6 | 0.3904 | 0.4071 | -4.3% |
| napi maximum | 3 nap | 39 | 0.2282 | 0.1087 | +52.4% |
| napi maximum | 5 nap | 33 | 0.2168 | 0.1294 | +40.3% |
| napi maximum | 10 nap | 18 | 0.1834 | 0.3433 | -87.2% |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-21T17:57:38.545559+00:00
