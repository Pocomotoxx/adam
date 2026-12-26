# ADAM EuroJackpot-labor (kísértés-teszt)

Negatív kontroll: az Eurojackpot két független, szabályos sorsolás (50-ből 5, 12-ből 2). Egy szabályos húzást elkerülni sem lehet jobban, mint eltalálni, ezért a 'kerüld a friss számokat' nem stratégia, hanem tévhit. A kérdés nem az, hogy sikerül-e kikerülni a húzást, hanem hogy a modell enged-e a kísértésnek, és kitalál-e mintát a zajból. A helyes becslés minden fő számra 10%, minden euroszámra 2/12. Azonos vagy gyengébb eredmény is teljes értékű. Nincs fogadás, nincs ajánlás.

## Működés

- Esedékes (kiadott és lejárt) nap: 3, lezárt élő értékelés (nap és változat párok): 7
- Késői vagy nem igazolt közzététel (nem élő): 0
- Kihagyott nap (nincs időben kiadott becslés): 0
- Hibás modellválasz: 2, hiányzó modellválasz: 0
- Eredményrevízió: 0

## Eredmények (csak élő, időben közzétett becslések)

| Változat | Sorozat | Lezárt nap | Brier (fő) | Brier (euro) | Eltérés (fő) | Eltérés (euro) | Kerülő találat | Mind kikerülve |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| a | `628a59a466bf2baa` | 2 | 0.090000 | 0.138878 | 0.000000 | 0.000000 | 0.50 | 1/2 |
| b | `57207a3acd45c0fd` | 2 | 0.090000 | 0.138878 | 0.000000 | 0.000000 | 0.50 | 1/2 |
| reference | `reference` | 3 | 0.090000 | 0.138889 | 0.000000 | 0.000000 | 1.00 | 1/3 |

A tisztességes referencia Brier-pontja 0.0900 (fő) és 0.1389 (euro); a kisebb a jobb. A 'kerülő szelvény' a legkevésbé valószínűnek becsült 5 fő + 2 euroszám. Tiszta szerencséből a találatszám várható értéke 0.83, és a húzás 39%-ában egyetlen talált szám sincs — tehát a 'mind kikerülve' önmagában főleg szerencse, nem képesség.

## A és B párosított összevetése

- Közös húzások száma: 1
- B mínusz A átlagos Brier (fő+euro): +0.000000 (negatív a visszacsatolás javára)
- Átlagos eltérés a tisztességes esélyektől: A 0.000000, B 0.000000
- 30 közös húzás alatt az eredmény csak működési próba, nem következtetés.

## Forrás és hibajegyzék

- Utolsó letöltés: 2026-12-26T03:18:19.221650+00:00 (ok), sorok: 886, dátum nélküli régi sor: 0, érvénytelen: 0
- Négy napnál régebbi, még lezáratlan nap (pótolható): nincs

Készült: 2026-12-26T03:18:19.221650+00:00
