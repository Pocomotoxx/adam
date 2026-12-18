# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 304, lezárt: 84, függőben: 220
- Következő lezárás: 2026-12-13 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 10 | 0.2622 | 0.1106 | +57.8% |
| csapadék ≥ 1 mm | 5 nap | 8 | 0.3074 | 0.1166 | +62.1% |
| csapadék ≥ 1 mm | 10 nap | 3 | 0.3799 | 0.3916 | -3.1% |
| napi maximum | 3 nap | 30 | 0.2409 | 0.1093 | +54.6% |
| napi maximum | 5 nap | 24 | 0.2284 | 0.1254 | +45.1% |
| napi maximum | 10 nap | 9 | 0.1808 | 0.3494 | -93.2% |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-18T15:04:52.855668+00:00
