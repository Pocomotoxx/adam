# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 400, lezárt: 156, függőben: 244
- Következő lezárás: 2026-12-19 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 16 | 0.2514 | 0.111 | +55.8% |
| csapadék ≥ 1 mm | 5 nap | 14 | 0.2757 | 0.1165 | +57.7% |
| csapadék ≥ 1 mm | 10 nap | 9 | 0.2822 | 0.293 | -3.8% |
| napi maximum | 3 nap | 48 | 0.2297 | 0.0962 | +58.1% |
| napi maximum | 5 nap | 42 | 0.221 | 0.1176 | +46.8% |
| napi maximum | 10 nap | 27 | 0.201 | 0.3963 | -97.1% |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-24T15:45:03.611562+00:00
