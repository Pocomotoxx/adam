# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 384, lezárt: 144, függőben: 240
- Következő lezárás: 2026-12-18 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 15 | 0.2636 | 0.1149 | +56.4% |
| csapadék ≥ 1 mm | 5 nap | 13 | 0.2917 | 0.1214 | +58.4% |
| csapadék ≥ 1 mm | 10 nap | 8 | 0.309 | 0.3229 | -4.5% |
| napi maximum | 3 nap | 45 | 0.2257 | 0.1023 | +54.7% |
| napi maximum | 5 nap | 39 | 0.2157 | 0.1266 | +41.3% |
| napi maximum | 10 nap | 24 | 0.1899 | 0.3372 | -77.6% |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-23T15:50:45.918583+00:00
