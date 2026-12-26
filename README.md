# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 432, lezárt: 188, függőben: 244
- Következő lezárás: 2026-12-21 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 18 | 0.2578 | 0.1149 | +55.4% |
| csapadék ≥ 1 mm | 5 nap | 16 | 0.2799 | 0.1422 | +49.2% |
| csapadék ≥ 1 mm | 10 nap | 11 | 0.2871 | 0.3622 | -26.2% |
| csapadék ≥ 1 mm | 20 nap | 2 | 0.3092 | – | – |
| napi maximum | 3 nap | 54 | 0.2367 | 0.0855 | +63.9% |
| napi maximum | 5 nap | 48 | 0.2299 | 0.1029 | +55.2% |
| napi maximum | 10 nap | 33 | 0.2176 | 0.3767 | -73.1% |
| napi maximum | 20 nap | 6 | 0.2923 | – | – |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-26T14:56:18.464688+00:00
