# ADAM Threat-map labor (Radware)

Valódi előrejelzési próba zajos, de nem véletlen adaton: a Radware threat map napi rangsorai részben tartósak, részben változnak. A referencia minden kérdésre a közelmúlt gyakoriságát (Laplace) adja; a kérdés az, hogy a modell ezt veri-e. Kisebb Brier a jobb. Nincs fogadás, nincs ajánlás.

## Kérdések

- `attacked_jp_top5`: Japán a Top-5 támadott ország között (napi ablak)
- `attacked_il_top5`: Izrael a Top-5 támadott ország között (napi ablak)
- `attacked_ca_top3`: Kanada a Top-3 támadott ország között (napi ablak)
- `botnets_ge_22`: A botnets a napi támadások legalább 22%-a
- `scanners_ge_58`: A scanners a napi támadások legalább 58%-a
- `web_ge_19`: A webAttackers a napi támadások legalább 19%-a

## Működés

- Tárolt megfigyelés: 21, esedékes cél: 4, lezárt élő értékelés: 4
- Késői vagy nem igazolt közzététel (nem élő): 0
- Hibás modellválasz: 0, hiányzó: 1
- Kérdéskészlet: 2. verzió; a korábbi verzió becslései nem kerülnek értékelésre (visszavont: 4)

## Eredmények (csak élő, időben közzétett becslések)

| Változat | Sorozat | Lezárt nap | Átlagos Brier | Megválaszolt kérdés |
| --- | --- | --- | --- | --- |
| model | `bc36dac8ea588d0e` | 2 | 0.230775 | 12 |
| reference | `reference` | 2 | 0.230176 | 12 |

## Modell kontra referencia (párosított, élő napok)

- Közös napok száma: 2
- Modell mínusz referencia átlagos Brier: +0.000599 (negatív érték a modell javára szól)
- 30 közös nap alatt az eredmény csak működési próba, nem következtetés.

## Forrás

- Forrás: https://livethreatmap.radware.com/api (napi ablak), tárolt saját megfigyelésekből lezárva.
- Lejárt, még lezáratlan cél (nincs megfigyelés a célnapra): nincs

Készült: 2027-01-02T00:50:27.113485+00:00
