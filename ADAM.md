# ADAM — cél, felépítés és működés

Az ADAM egy GitHubon futó, több szerepkörre bontott hírelemző és előrejelző rendszer. A technológia, a mesterséges intelligencia, a gazdaság és a társadalmi rendszerek változásait követi. A célja, hogy minden következtetésnél visszakereshető legyen a forrás, az előrejelzéseknél pedig később is ellenőrizhető legyen, milyen valószínűséget adott az adott eseményre, és mi történt valójában. A megfigyelések, elemzések, előrejelzések és értékelések a [nyilvános Git-naplóba](https://github.com/Pocomotoxx/adam/tree/ledger) kerülnek. Az ADAM nem köti magát egyetlen modellgyártóhoz, és a modell mellett determinisztikus, modell nélküli ellenőrző réteg is fut.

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

A [GitHub Actions](.github/workflows/adam.yml) minden óra 23. percében ellenőrzi az esedékes munkát. A napi ablak 06:23 UTC-kor kezdődik. A gyűjtő és az elemző külön munkafázisban fut. Az elemző az első publikálás után friss pillanatképet vesz a naplóról, így a forrásmegfigyelésekhez már rögzített azonosítók tartoznak. Az ütemezett futásokat a GitHub késleltetheti vagy kihagyhatja, ezért a futások idempotensek, és a kimaradt munkát a következő futás pótolja.

| Szerepkör | Feladat |
| --- | --- |
| Forrásfigyelő | Beolvassa a beállított RSS- és Atom-hírfolyamokat, ellenőrzi az engedélyezett HTTPS-forrásokat, rögzíti az elérhetőséget és az új megfigyeléseket. |
| Témaszakértő | Összeveti az új bizonyítékot a korábbi kontextussal, és forrásazonosítókkal adja meg, mi változott és mi bizonytalan. |
| Előrejelző | Témánként legfeljebb egy ellenőrizhető közzétételt javasol, indokolja a becslést, ellenérvet ad, és elégtelen alap esetén tartózkodhat. |
| Kritikus | Külön modellhívásban ellenőrzi, hogy a jelölt jövőbeli, egyértelmű és forrással ellenőrizhető esemény-e. |
| Értékelő | Programszabályokkal ellenőrzi a határidőket és az elfogadható bizonyítékot, majd kiszámítja a pontszámot. |
| Hibaanalizáló | A már ellenőrzött kimenetek alapján naplózza a megfigyelt hibát, a lehetséges okot és a kipróbálható javítást. |
| Önellenőrző | Naponta összefoglalja a küldetését a **Ki vagyok én?** kérdésre. Modellhiba esetén a program a naplózott adatokból tölti ki a választ, és később újrapróbálja a modellválaszt. |

## Mit használ?

| Adat vagy eszköz | Szerepe |
| --- | --- |
| Sajtófeedek (Ars Technica, IEEE Spectrum) | Csak megfigyelő források a technológiai témához: címet és linket adnak az elemzőnek, előrejelzési eseményt nem alapozhatnak. |
| Hivatalos RSS és Atom | A GitHub a technológiai, az OpenAI az AI-, az EKB és a Federal Reserve a gazdasági, három brit kormányzati szerv pedig a társadalmi témájú híreket szolgáltatja. A források és az elfogadható közzétételi kifejezések konfigurálhatók. [Forráslista](config/settings.json) |
| Kaggle | Rögzített verziójú történeti adatok, ellenőrzött verzióval, licenccel, ellenőrzőösszeggel és referenciaértékekkel. [Adatkészlet-konfiguráció](config/datasets.json) |
| Epoch AI | Négy modell-CSV ellenőrzött összesítése az AI-témához. [Pillanatkép](config/epoch_ai_baseline.json) |
| Modell-API | Groq, OpenRouter és NVIDIA NIM választható, a `custom` szolgáltatóval pedig bármilyen OpenAI-kompatibilis (chat-completions) végpont, felhős vagy helyi. Az API-kulcs Actions-titok, a modell válaszát helyi JSON-séma, hivatkozási és publikálási szabályok ellenőrzik. [Modelladapter](adam/model.py) |
| EleutherAI lm-evaluation-harness | A forrásalapú állításértékelést méri 18 magyar példán. [Feladatok](evals/adam_evidence.jsonl) |
| Microsoft MIND-small | Helyi kutatási benchmark a hírek kattintásalapú rangsorolásához. [MIND-modul](adam/mind.py) |

## Hogyan ellenőrzi, hol tévedett?

Az előrejelzés egy megnevezett esemény és közzétételi kifejezés megjelenésére vonatkozik egy kijelölt hivatalos forrásban. A napló az előrejelzés Git-publikálásától számított **3, 5, 10 és 20 napra** tárolja a bekövetkezés esélyét, az indoklást és a forrásazonosítókat.

Az értékelő igazolt találatnál `yes` kimenetet rögzít. A `no` kimenethez felülvizsgált bizonyíték kell arról, hogy a hivatalos archívum a teljes vizsgált időszakot lefedi. Bizonyítékhiány esetén a kimenet `unknown`. A helyesbítés új rekordban hivatkozik az előző értékelésre. A modell Brier-pontszámát egy modell nélküli alapbecslés pontszámához viszonyítja, amely a tárgy és a jelölő korábbi gyakoriságából számol, kevés adatnál pedig a korábbi igazolt kimenetek arányából. [Értékelési szabályok](adam/evaluation.py) · [Felülvizsgált lezárások](reviews/resolutions.json)

A visszacsatolás jóváhagyott példákat adhat a következő futásokhoz. A példákat az ADAM maga javasolja pull requestben a lezárt, pontozott előrejelzésekből, modellhívás nélkül, a jóváhagyás azonban a tulajdonosé. A későbbi ellenőrzésre félretett (`holdout`) eseteken azonos eseményeket és az eredeti időpontban ismert bizonyítékot használunk, jövőbeli adat nélkül. Egy jelölt konfiguráció elfogadásához az összehasonlítás témánként és időtávonként legalább 30 közösen pontozott esetet, javuló Brier-pontszámot és legalább azonos lefedettséget vár el. [Példatár](reviews/examples.json) · [Visszatesztelés](adam/learning.py) · [Példajavaslatok](adam/proposals.py)

## A modell melletti, modell nélküli réteg

- **Számellenőrző:** a modell szövegében szereplő számokat, dátumokat és azonosítókat veti össze a bemenettel. [Modul](adam/claims.py)
- **Előre kiszámolt változások:** a Kaggle- és Epoch AI-adatokból számolt különbségek és növekedési ütemek, amelyeket a modell idézhet. [Modul](adam/digest.py)
- **Azonosító-aliasok:** a modell rövid `ev<n>` azonosítókat kap a 32 karakteres helyett, a válasz visszaalakul. [Modell](adam/model.py)
- **Heti megfigyelő riport:** csak olvas, nem hív modellt, GitHub Issue-ban jelenik meg. Része az árnyék-referencia (determinisztikus előrejelző a modell mellett), a hírfolyam-ütemmodell és a kalibrációs tábla. [Megfigyelő](adam/observer.py) · [Árnyék-referencia](adam/signals.py) · [Ütemmodell](adam/cadence.py)

## Kísérleti laborok

Három önálló kísérlet fut a hírelőrejelzéstől elkülönítve, saját adatágon, a fő pipeline-tól függetlenül:

- **Időjárás-tesztpad** (`lab` ág): Budapestre napi kérdések klimatológiával és numerikus előrejelzéssel, automatikus lezárással. [Modul](adam/weather.py)
- **Kenó-labor** (`keno-lab` ág): negatív kontroll, ahol minden szám helyes becslése 25%. A referencia, az A és a B változat mérik, megtanul-e az ADAM kevesebb bizonyíték nélküli eltérést vállalni. [Modul](adam/keno.py)
- **Előrejelzési kísérletek és naplómemória:** a lezárt `holdout` eseteken összehasonlít egy második modellt, egy naplómemóriát és egy kétjelöltes ellenőrzést. Jelenleg a példatár üres, ezért az eredmény `no_holdout`. [Kísérletek](adam/experiments.py) · [Memória](adam/memory.py)

## Milyen fejlesztési irányokat céloz?

- **Forráshoz kötött hosszú távú memória.** A három korábbi összefoglalót dátumozott Git-naplóbejegyzésekkel veti össze. A szóegyezés és a karakter-n-gram TF-IDF azonos időhatárral, forráskészlettel és hat találatos kerettel mérhető. Mindkettő standard Python-könyvtárral működik. [Memóriamérés](adam/memory_eval.py) · [Címkézett keresések](evals/memory_relevance.json)
- **Modell- és ellenőrzési kísérletek.** A Nemotron Lightning gondolkodás nélküli módban a beállított modellel mérhető össze. Nehéz esetekben a kétjelöltes módszer két önálló becslést kér, majd mindkét sorrendben elbírálja őket. A bíró egyező választása esetén kerül jelölt a pontozásba.
- **Több adat a tanuláshoz.** A tanulási kapu csoportonként 30 pontozott esetet kér, ami a hírekből lassan gyűlik. Az időjárás-tesztpad és a Kenó-labor gyors visszajelzést ad az ADAM tanulási körének mérésére.

## Hol található a kódban?

| Hely | Tartalom |
| --- | --- |
| [`adam/`](adam/) | A Python 3.13-as alkalmazás. A [folyamatvezérlő](adam/pipeline.py) kapcsolja össze a forrásokat, a modelladaptert, az értékelőt és az önellenőrzést. A [parancssori belépési pont](adam/__main__.py) helyben is elindíthatja a lépéseket. |
| [`config/`](config/) | Források, modellbeállítások, szerepköri utasítások és adatforrások. |
| [`reviews/`](reviews/) és [`evals/`](evals/) | Felülvizsgált lezárások, jóváhagyott példák, forrásértékelési és keresési feladatok. |
| [`.github/workflows/`](.github/workflows/) és [`tests/`](tests/) | Ütemezés, elkülönített publikálási feladatok és tesztek. |
| [`ledger` ág](https://github.com/Pocomotoxx/adam/tree/ledger) | Forrásazonosítókkal és időbélyegekkel visszakereshető JSON-rekordok, valamint a belőlük előállított jelentés. |

A telepítéshez és a kézi futtatáshoz szükséges parancsok és Actions-beállítások a [README-ben](README.md) találhatók. Az előrejelzési kísérletek, a naplómemória és a Lightning-előbeállítás az [1-es pull request](https://github.com/Pocomotoxx/adam/pull/1) alapján kerültek át.
