# ADAM Kenó-labor

Negatív kontroll: szabályos, független húzásnál minden szám helyes becslése 25%. A cél nem a találat, hanem az, hogy a rendszer kevesebb bizonyíték nélküli eltérést vállaljon. Azonos vagy gyengébb eredmény is teljes értékű kísérleti eredmény. Nincs fogadás, nincs ajánlás.

## Működés

- Esedékes (kiadott és lejárt) nap: 2, lezárt élő értékelés (nap és változat párok): 3
- Késői vagy nem igazolt közzététel (nem élő): 0
- Kihagyott nap (nincs időben kiadott becslés): 0
- Hibás modellválasz: 0, hiányzó modellválasz: 0
- Eredményrevízió: 0
- Forráskésés (első észlelés a húzás napja utáni éjfélhez képest): medián 13.1 óra, legnagyobb 13.1 óra

## Eredmények (csak élő, időben közzétett becslések)

| Változat | Sorozat | Lezárt nap | Brier | Különbség a referenciától | Eltérés 25%-tól | Top 10 találat |
| --- | --- | --- | --- | --- | --- | --- |
| a | `da5004b6518f1e10` | 1 | 0.187500 | +0.000000 | 0.000000 | 4.00 |
| b | `dc17285a6c826ac7` | 1 | 0.187500 | +0.000000 | 0.000000 | 4.00 |
| reference | `reference` | 1 | 0.187500 | +0.000000 | 0.000000 | 4.00 |

A referencia Brier-pontja minden szabályos húzáson pontosan 0.1875. A Brier-pontszámnál a kisebb a jobb. A "Különbség a referenciától" a vállalt többlet-Brier.

## A és B párosított összevetése

- Közös húzások száma: 1
- B mínusz A átlagos Brier: +0.000000 (negatív érték a visszacsatolás javára szól)
- Átlagos eltérés 25%-tól: A 0.000000, B 0.000000
- 30 közös nap alatt az eredmény csak működési próba, nem következtetés.

## Forrás és hibajegyzék

- Utolsó letöltés: 2026-12-01T12:06:14.626491+00:00 (ok), sorok: 10572, dátum nélküli régi sor: 653, érvénytelen: 0
- Két napnál régebbi, még lezáratlan nap (pótolható): nincs

Készült: 2026-12-01T12:06:14.626491+00:00
