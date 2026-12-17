# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 288, lezárt: 72, függőben: 216
- Következő lezárás: 2026-12-12 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 9 | 0.2846 | 0.1089 | +61.8% |
| csapadék ≥ 1 mm | 5 nap | 7 | 0.3426 | 0.1209 | +64.7% |
| csapadék ≥ 1 mm | 10 nap | 2 | 0.5394 | 0.5439 | -0.8% |
| napi maximum | 3 nap | 27 | 0.2533 | 0.0993 | +60.8% |
| napi maximum | 5 nap | 21 | 0.2426 | 0.1252 | +48.4% |
| napi maximum | 10 nap | 6 | 0.2067 | 0.409 | -97.9% |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-17T15:09:21.640461+00:00
