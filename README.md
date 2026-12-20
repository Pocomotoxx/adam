# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 336, lezárt: 108, függőben: 228
- Következő lezárás: 2026-12-15 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 12 | 0.3137 | 0.1148 | +63.4% |
| csapadék ≥ 1 mm | 5 nap | 10 | 0.3601 | 0.1383 | +61.6% |
| csapadék ≥ 1 mm | 10 nap | 5 | 0.4563 | 0.4712 | -3.3% |
| napi maximum | 3 nap | 36 | 0.2367 | 0.1078 | +54.5% |
| napi maximum | 5 nap | 30 | 0.2259 | 0.1372 | +39.3% |
| napi maximum | 10 nap | 15 | 0.1948 | 0.3585 | -84.0% |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-20T14:37:57.593004+00:00
