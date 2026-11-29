# ADAM — cél, felépítés és működés

Az ADAM egy GitHubon futó, több szerepkörre bontott hírelemző és előrejelző rendszer. A technológia, a mesterséges intelligencia, a gazdaság és a társadalmi rendszerek változásait követi. A célja, hogy minden következtetésnél visszakereshető legyen a forrás, az előrejelzéseknél pedig később is ellenőrizhető legyen, milyen valószínűséget adott az adott eseményre, és mi történt valójában. A megfigyelések, elemzések, előrejelzések és értékelések a [nyilvános Git-naplóba](https://github.com/Pocomotoxx/adam/tree/ledger) kerülnek.

## Hogyan működik egy nap?

```mermaid
flowchart LR
    A["Hivatalos hírfolyamok és történeti adatok"] --> B["Forrásgyűjtés és ellenőrzés"]
    B --> C["Megfigyelések publikálása"]
    C --> D["Elemzés és előrejelzés"]
    D --> E["Git-napló"]
    E --> F["Határidős kiértékelés és hibaanalízis"]
    F --> E
    E --> D
```

A [GitHub Actions](.github/workflows/adam.yml) minden óra 23. percében ellenőrzi az esedékes munkát. A napi ablak 06:23 UTC-kor kezdődik. A gyűjtő és az elemző külön munkafázisban fut. Az elemző az első publikálás után friss pillanatképet vesz a naplóról, így a forrásmegfigyelésekhez már rögzített azonosítók tartoznak.

| Szerepkör | Feladat |
| --- | --- |
| Forrásfigyelő | Beolvassa a beállított RSS- és Atom-hírfolyamokat, ellenőrzi az engedélyezett HTTPS-forrásokat, rögzíti az elérhetőséget és az új megfigyeléseket. |
| Témaszakértő | Összeveti az új bizonyítékot a korábbi kontextussal, és forrásazonosítókkal adja meg, mi változott és mi bizonytalan. |
| Előrejelző | Témánként legfeljebb egy ellenőrizhető közzétételt javasol, indokolja a becslést, ellenérvet ad, és elégtelen alap esetén tartózkodhat. |
| Kritikus | Külön modellhívásban ellenőrzi, hogy a jelölt jövőbeli, egyértelmű és forrással ellenőrizhető esemény-e. |
| Értékelő | Programszabályokkal ellenőrzi a határidőket és az elfogadható bizonyítékot, majd kiszámítja a pontszámot. |
| Hibaanalizáló | A már ellenőrzött kimenetek alapján naplózza a megfigyelt hibát, a lehetséges okot és a kipróbálható javítást. |
| Önellenőrző | Naponta összefoglalja a küldetését, megmagyarázza az eredményt, és a futási adatok alapján mérhető javítást javasol. Modellhiba esetén a program a naplózott adatokból tölti ki mindhárom választ, és később újrapróbálja a modellválaszt. |

A napi elemzés és kiértékelés után az ADAM külön naplózza a három választ.

1. **Ki vagyok én?**
2. **Miért ezt az eredményt kaptam meg?**
3. **Miben kell változnom, hogy holnap jobb legyek?**

## Mit használ?

| Adat vagy eszköz | Szerepe |
| --- | --- |
| Hivatalos RSS és Atom | A GitHub szolgáltatja a technológiai, az OpenAI az AI-, az EKB és a Federal Reserve a gazdasági, három brit kormányzati szerv pedig a társadalmi témájú híreket. A források és az elfogadható közzétételi kifejezések konfigurálhatók. [Forráslista](config/settings.json) |
| Kaggle | Rögzített verziójú történeti adatok. A World Development Indicators és az Africa & SIDS Energy Transition kiválasztott idősorainál a gyűjtő ellenőrzi többek között a verziót, a licencet, az ellenőrzőösszeget és a referenciaértékeket. [Adatkészlet-konfiguráció](config/datasets.json) |
| Epoch AI | Négy modell-CSV ellenőrzött összesítése az AI-témához. Éves közlési adatokkal, modellkategóriákkal és becsült paraméter- vagy számításigény-mutatókkal ad történeti hátteret. [Pillanatkép](config/epoch_ai_baseline.json) |
| Microsoft MIND-small | Helyi kutatási benchmark a hírek kattintásalapú rangsorolásához. A népszerűség és az előzményekből számolt kategóriaérdeklődés összehasonlítása elkülönített validációs adaton fut. A naplóba összesített MRR, nDCG@10 és az archívumok ellenőrzőösszege kerül. [MIND-modul](adam/mind.py) |
| Modell-API | OpenAI, Groq, OpenRouter és NVIDIA NIM választható. Egy elemzési futás egy konfigurált modellt használ a modellalapú szerepekhez. Az API-kulcs Actions-titok, a modell válaszát helyi JSON-séma, hivatkozási és publikálási szabályok ellenőrzik. [Modelladapter](adam/model.py) |
| EleutherAI lm-evaluation-harness | A forrásalapú állításértékelést méri 18 magyar példán. Az elvárt besorolás igazolt, ellentmondásos vagy elégtelen bizonyíték. [Feladatok](evals/adam_evidence.jsonl) |
| scikit-learn | A kísérleti naplómemória TF-IDF-rangsorolását és a valószínűségi diagnosztikát futtatja modell-API-hívás nélkül. [Statisztikai workflow](.github/workflows/statistics.yml) |

## Hogyan ellenőrzi, hol tévedett?

Az előrejelzés egy megnevezett esemény és közzétételi kifejezés megjelenésére vonatkozik egy kijelölt hivatalos forrásban. Például az ADAM megbecsülheti, hogy a GitHub közzéteszi-e egy megnevezett funkció nyilvános előzetesét. A napló az előrejelzés Git-publikálásától számított **3, 5, 10 és 20 napra** tárolja a bekövetkezés esélyét, az indoklást és a forrásazonosítókat.

Az értékelő igazolt találatnál `yes` kimenetet rögzít. A `no` kimenethez felülvizsgált bizonyíték kell arról, hogy a hivatalos archívum a teljes vizsgált időszakot lefedi. Bizonyítékhiány esetén a kimenet `unknown`. A helyesbítés új rekordban hivatkozik az előző értékelésre. Az értékelő a modell Brier-pontszámát a korábbi igazolt kimenetek gyakoriságából számolt alapbecslés pontszámához viszonyítja. A lefedettség jelzi, hogy az esedékes esetekből hány volt pontozható. [Értékelési szabályok](adam/evaluation.py) · [Felülvizsgált lezárások](reviews/resolutions.json)

A visszacsatolás jóváhagyott példákat adhat a következő futásokhoz. A későbbi ellenőrzésre félretett eseteken azonos eseményeket és az eredeti időpontban ismert bizonyítékot használunk. Egy jelölt konfiguráció elfogadásához az összehasonlítás témánként és időtávonként legalább 30 közösen pontozott esetet, javuló Brier-pontszámot és legalább azonos lefedettséget vár el. A változtatások jóváhagyott pull requesten keresztül kerülhetnek a napi futásba. [Példatár](reviews/examples.json) · [Visszatesztelés](adam/learning.py)

## Milyen fejlesztési irányokat céloz?

- **Bővíthető forráskészlet.** Új hírfolyamok és verziózott adatkészletek kapcsolhatók be ellenőrizhető eredettel és rögzített felhasználási szabályokkal.
- **Forráshoz kötött hosszú távú memória.** A Hy-Memory által inspirált próba a három korábbi összefoglalót dátumozott Git-naplóbejegyzésekkel veti össze. A szóegyezés és a TF-IDF azonos időhatárral, forráskészlettel és hat találatos kerettel mérhető. A `memory-tfidf` visszajátszás a rangsorok előrejelzésre gyakorolt hatását is vizsgálja. [Memóriamodul](adam/memory.py) · [Címkézett keresések](evals/memory_relevance.json)
- **Modell- és ellenőrzési kísérletek.** A Nemotron Lightning a beállított modellel mérhető össze. Nehéz esetekben a kétjelöltes módszer két önálló becslést kér, majd mindkét sorrendben elbírálja őket. A bíró egyező választása esetén kerül jelölt a pontozásba. [Előrejelzési kísérletek](adam/experiments.py)
- **Megbízhatóbb valószínűségek.** Az időtávonkénti Brier-pontszám, log loss, lefedettség és kalibrációs tartományok segítenek megmérni a becslések pontosságát. A tanult kalibrációhoz elegendő igazolt igen és nem kimenet, valamint időrendi visszateszt szükséges. [Statisztikai modul](adam/statistics.py)

A Lightning, a naplómemória, a kétjelöltes kísérlet és a scikit-learn jelentések felülvizsgálata az [1-es pull requestben](https://github.com/Pocomotoxx/adam/pull/1) követhető.

## Hol található a kódban?

| Hely | Tartalom |
| --- | --- |
| [`adam/`](adam/) | A Python 3.13-as alkalmazás. A [folyamatvezérlő](adam/pipeline.py) kapcsolja össze a forrásokat, a modelladaptert, az értékelőt és az önellenőrzést. A [parancssori belépési pont](adam/__main__.py) helyben is elindíthatja a lépéseket. |
| [`config/`](config/) | Források, modellbeállítások, szerepköri utasítások és adatforrások. |
| [`reviews/`](reviews/) és [`evals/`](evals/) | Felülvizsgált lezárások, jóváhagyott példák, forrásértékelési és keresési feladatok. |
| [`.github/workflows/`](.github/workflows/) és [`tests/`](tests/) | Ütemezés, elkülönített publikálási feladatok és tesztek. |
| [`ledger` ág](https://github.com/Pocomotoxx/adam/tree/ledger) | Forrásazonosítókkal és időbélyegekkel visszakereshető JSON-rekordok, valamint a belőlük előállított jelentés. |

A telepítéshez és a kézi futtatáshoz szükséges parancsok és Actions-beállítások a [README-ben](README.md) találhatók.
