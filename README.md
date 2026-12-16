# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 272, lezárt: 64, függőben: 208
- Következő lezárás: 2026-12-11 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 8 | 0.2505 | 0.1196 | +52.2% |
| csapadék ≥ 1 mm | 5 nap | 6 | 0.3068 | 0.1382 | +55.0% |
| csapadék ≥ 1 mm | 10 nap | 2 | 0.5394 | 0.5439 | -0.8% |
| napi maximum | 3 nap | 24 | 0.2471 | 0.0943 | +61.8% |
| napi maximum | 5 nap | 18 | 0.2325 | 0.1026 | +55.9% |
| napi maximum | 10 nap | 6 | 0.2067 | 0.409 | -97.9% |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-16T03:46:07.630959+00:00
