# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 368, lezárt: 132, függőben: 236
- Következő lezárás: 2026-12-17 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 14 | 0.2778 | 0.1193 | +57.1% |
| csapadék ≥ 1 mm | 5 nap | 12 | 0.3105 | 0.1242 | +60.0% |
| csapadék ≥ 1 mm | 10 nap | 7 | 0.3438 | 0.3614 | -5.1% |
| napi maximum | 3 nap | 42 | 0.2327 | 0.1075 | +53.8% |
| napi maximum | 5 nap | 36 | 0.223 | 0.1281 | +42.6% |
| napi maximum | 10 nap | 21 | 0.1987 | 0.3051 | -53.5% |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-22T15:55:58.674866+00:00
