# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 416, lezárt: 172, függőben: 244
- Következő lezárás: 2026-12-20 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 17 | 0.2406 | 0.1077 | +55.2% |
| csapadék ≥ 1 mm | 5 nap | 15 | 0.2618 | 0.1123 | +57.1% |
| csapadék ≥ 1 mm | 10 nap | 10 | 0.2607 | 0.3394 | -30.2% |
| csapadék ≥ 1 mm | 20 nap | 1 | 0.0676 | – | – |
| napi maximum | 3 nap | 51 | 0.2337 | 0.0906 | +61.3% |
| napi maximum | 5 nap | 45 | 0.2261 | 0.1098 | +51.4% |
| napi maximum | 10 nap | 30 | 0.2107 | 0.4126 | -95.8% |
| napi maximum | 20 nap | 3 | 0.2972 | – | – |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-25T15:47:06.830222+00:00
