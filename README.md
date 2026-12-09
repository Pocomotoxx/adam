# ADAM időjárás-tesztpad (Budapest)

Gyors visszajelzésű tesztpad az ADAM előrejelzési és pontozási körének mérésére. Ez a szakasz modellhívás nélkül fut: a kérdéseket a klimatológia és egy numerikus előrejelzés (ECMWF IFS) alapján állítja össze, a lezárás az ERA5 napi adatából automatikus. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

- Kiadott kérdés: 176, lezárt: 8, függőben: 168
- Következő lezárás: 2026-12-04 utáni 5. nap (az ERA5 ennyit késik)

| Változó | Időtáv | Lezárt | Klimatológia Brier | NWP Brier | NWP javulás a klimatológiához képest |
| --- | --- | --- | --- | --- | --- |
| csapadék ≥ 1 mm | 3 nap | 2 | 0.0809 | 0.0536 | +33.8% |
| napi maximum | 3 nap | 6 | 0.2893 | 0.0321 | +88.9% |

A Brier-pontszámnál a kisebb a jobb. A javulás pozitív, ha az NWP a klimatológiánál pontosabb. A 20 napos időtávhoz nincs előrejelzés (16 napnál messzebb), ott csak a klimatológia szerepel.

Időjárási adatok: Open-Meteo.com (CC BY 4.0, nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával.
Készült: 2026-12-09T23:30:12.911731+00:00
