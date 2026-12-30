# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 496, lezárt: 248, függőben: 248
- Következő lezárás: 2026-12-25 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 22 | 0.288 | 0.1043 | +63.8% |
| csapadék ≥ 1 mm | 5 nap | 20 | 0.3086 | 0.1181 | +61.7% |
| csapadék ≥ 1 mm | 10 nap | 15 | 0.3235 | 0.3091 | +4.5% |
| csapadék ≥ 1 mm | 20 nap | 5 | 0.3563 | – | – |
| napi maximum | 3 nap | 66 | 0.2453 | 0.0728 | +70.3% |
| napi maximum | 5 nap | 60 | 0.2407 | 0.0914 | +62.0% |
| napi maximum | 10 nap | 45 | 0.2353 | 0.3037 | -29.1% |
| napi maximum | 20 nap | 15 | 0.2861 | – | – |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-30T16:14:15.400422+00:00
