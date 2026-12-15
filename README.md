# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 256, lezárt: 52, függőben: 204
- Következő lezárás: 2026-12-10 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 7 | 0.2085 | 0.1214 | +41.8% |
| csapadék ≥ 1 mm | 5 nap | 5 | 0.2593 | 0.1626 | +37.3% |
| csapadék ≥ 1 mm | 10 nap | 1 | 0.5345 | 0.4972 | +7.0% |
| napi maximum | 3 nap | 21 | 0.2413 | 0.0849 | +64.8% |
| napi maximum | 5 nap | 15 | 0.2215 | 0.1049 | +52.6% |
| napi maximum | 10 nap | 3 | 0.1257 | 0.1156 | +8.0% |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-15T05:16:56.859099+00:00
