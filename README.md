# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 512, lezárt: 264, függőben: 248
- Következő lezárás: 2026-12-26 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 23 | 0.2785 | 0.1131 | +59.4% |
| csapadék ≥ 1 mm | 5 nap | 21 | 0.2973 | 0.1216 | +59.1% |
| csapadék ≥ 1 mm | 10 nap | 16 | 0.3077 | 0.3267 | -6.2% |
| csapadék ≥ 1 mm | 20 nap | 6 | 0.3088 | – | – |
| napi maximum | 3 nap | 69 | 0.2473 | 0.0698 | +71.8% |
| napi maximum | 5 nap | 63 | 0.2431 | 0.0873 | +64.1% |
| napi maximum | 10 nap | 48 | 0.2388 | 0.2879 | -20.6% |
| napi maximum | 20 nap | 18 | 0.2869 | – | – |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-31T16:29:06.633434+00:00
