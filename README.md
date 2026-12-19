# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 320, lezárt: 96, függőben: 224
- Következő lezárás: 2026-12-14 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 11 | 0.2903 | 0.1243 | +57.2% |
| csapadék ≥ 1 mm | 5 nap | 9 | 0.3367 | 0.1498 | +55.5% |
| csapadék ≥ 1 mm | 10 nap | 4 | 0.4277 | 0.4413 | -3.2% |
| napi maximum | 3 nap | 33 | 0.231 | 0.103 | +55.4% |
| napi maximum | 5 nap | 27 | 0.2177 | 0.1185 | +45.6% |
| napi maximum | 10 nap | 12 | 0.1687 | 0.3036 | -80.0% |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-19T14:16:07.664033+00:00
