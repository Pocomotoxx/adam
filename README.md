# ADAM Threat-map labor (Radware)

Valódi előrejelzési próba zajos, de nem véletlen adaton: a Radware threat map napi rangsorai részben tartósak, részben változnak. A referencia minden kérdésre a közelmúlt gyakoriságát (Laplace) adja; a kérdés az, hogy a modell ezt veri-e. Kisebb Brier a jobb. Nincs fogadás, nincs ajánlás.

## Kérdések

- `attacked_in`: India a Top-3 támadott ország között (napi ablak)
- `attacked_ca`: Kanada a Top-3 támadott ország között (napi ablak)
- `attacked_au`: Ausztrália a Top-3 támadott ország között (napi ablak)
- `attacked_il`: Izrael a Top-3 támadott ország között (napi ablak)
- `botnets_over_scanners`: A botnets kategória meghaladja a scanners-t a napi támadásszámban

## Működés

- Tárolt megfigyelés: 4, esedékes cél: 0, lezárt élő értékelés: 0
- Késői vagy nem igazolt közzététel (nem élő): 0
- Hibás modellválasz: 0, hiányzó: 1

## Eredmények (csak élő, időben közzétett becslések)

| Változat | Sorozat | Lezárt nap | Átlagos Brier | Megválaszolt kérdés |
| --- | --- | --- | --- | --- |
| – | – | 0 | – | – |

## Modell kontra referencia (párosított, élő napok)

Még nincs közös, élő nap.

## Forrás

- Forrás: https://livethreatmap.radware.com/api (napi ablak), tárolt saját megfigyelésekből lezárva.
- Lejárt, még lezáratlan cél (nincs megfigyelés a célnapra): nincs

Készült: 2026-12-16T03:00:01.964226+00:00
