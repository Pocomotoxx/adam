# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 544, lezárt: 296, függőben: 248
- Következő lezárás: 2026-12-28 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 25 | 0.262 | 0.1084 | +58.6% |
| csapadék ≥ 1 mm | 5 nap | 23 | 0.2777 | 0.1157 | +58.3% |
| csapadék ≥ 1 mm | 10 nap | 18 | 0.2815 | 0.3105 | -10.3% |
| csapadék ≥ 1 mm | 20 nap | 8 | 0.2495 | – | – |
| napi maximum | 3 nap | 75 | 0.2375 | 0.0682 | +71.3% |
| napi maximum | 5 nap | 69 | 0.2328 | 0.0894 | +61.6% |
| napi maximum | 10 nap | 54 | 0.2261 | 0.2829 | -25.1% |
| napi maximum | 20 nap | 24 | 0.2464 | – | – |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2027-01-02T15:25:28.774840+00:00
