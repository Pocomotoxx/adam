# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 464, lezárt: 216, függőben: 248
- Következő lezárás: 2026-12-23 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 20 | 0.2858 | 0.1057 | +63.0% |
| csapadék ≥ 1 mm | 5 nap | 18 | 0.3085 | 0.1271 | +58.8% |
| csapadék ≥ 1 mm | 10 nap | 13 | 0.3257 | 0.3071 | +5.7% |
| csapadék ≥ 1 mm | 20 nap | 3 | 0.3876 | – | – |
| napi maximum | 3 nap | 60 | 0.2414 | 0.077 | +68.1% |
| napi maximum | 5 nap | 54 | 0.2359 | 0.092 | +61.0% |
| napi maximum | 10 nap | 39 | 0.2278 | 0.3278 | -43.9% |
| napi maximum | 20 nap | 9 | 0.2876 | – | – |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-28T19:10:03.491990+00:00
