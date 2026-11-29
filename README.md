# ADAM

Az ADAM hivatalos RSS- és Atom-forrásokból követi a technológiát, az AI-t, a gazdaságot és a társadalmi rendszerek változásait. Következtetéseit és a 3, 5, 10 és 20 napos előrejelzések eredményeit a [nyilvános naplóágon](https://github.com/Pocomotoxx/adam/tree/ledger) teszi közzé. A források között a GitHub, az OpenAI, az Európai Központi Bank, a Federal Reserve és három brit kormányzati szerv hírfolyama szerepel. A listát a [forráskonfiguráció](config/settings.json) tartalmazza.

## GitHub Actions

1. A `main` ágon legyen elérhető [az ADAM workflow](.github/workflows/adam.yml).
2. A **Settings → Secrets and variables → Actions** részen állítsd be a szolgáltatót és a hozzá tartozó repótitkot az alábbi táblázat szerint.
3. Az **Actions → ADAM → Run workflow** kézi indítással ellenőrizd a négy jobot. Az első sikeres publikáció létrehozza a `ledger` ágat. A naprakész kiértékelés és a három önellenőrzési válasz a napló generált README-jében olvasható.

Az Actions minden óra 23. percében ellenőrzi az esedékes munkát. A napi ciklus UTC szerint 06:23-kor esedékes. Az ADAM külön commitban menti a megfigyeléseket, majd a napló új állapotából elemzi őket. Egy kihagyott futást a következő indítás pótolhat, és az önellenőrzés naplózza a kihagyott napokat. A GitHub ütemezése késhet vagy kimaradhat. Modellhiba esetén az önellenőrzés a futási adatokból készül, és a következő indítás újrapróbálja a modellválaszt. [A GitHub ütemezési feltételei](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

A napi önellenőrzés a **Ki vagyok én?**, **Miért ezt az eredményt kaptam meg?** és **Miben kell változnom, hogy holnap jobb legyek?** kérdésekre válaszol. Az eredmény magyarázatához felhasználja a napi elemzéseket, a források állapotát és az előrejelzések igazolt kimeneteit. A továbblépést mérhető javaslatként rögzíti.

### Modell-API az ütemezett futáshoz

| `ADAM_PROVIDER` GitHub-változó | Actions-titok | Alapértelmezett `ADAM_MODEL` |
| --- | --- | --- |
| `openai` | `OPENAI_API_KEY` | A [beállításokban](config/settings.json) rögzített OpenAI-modell |
| `groq` | `GROQ_API_KEY` | `openai/gpt-oss-20b` |
| `openrouter` | `OPENROUTER_API_KEY` | `openai/gpt-oss-20b` |
| `nvidia-nim` | `NVIDIA_API_KEY` | Add meg a fiókodban elérhető NVIDIA API Catalog chatmodell azonosítóját |

Az `ADAM_MODEL` GitHub-változóval felülírható a modell. Az `ADAM_OUTPUT_FORMAT` opcionális. OpenAI, Groq és OpenRouter alapból `json_schema` módban működik. Az NVIDIA NIM alapból `prompt` módban kapja a JSON-sémát a promptban. A kompatibilis chatmodellekhez `json_object` vagy `json_schema` válaszformátum is választható. Az ADAM minden választ helyben ellenőriz a séma alapján. Az OpenRouter csak olyan útvonalat választhat, amely támogatja a kért paramétereket, és amelynél tiltott az adatgyűjtés. [Groq strukturált válaszok](https://console.groq.com/docs/structured-outputs) · [OpenRouter útválasztás](https://openrouter.ai/docs/guides/routing/provider-selection) · [NVIDIA NIM API](https://build.nvidia.com/)

Ha az `ADAM_PROVIDER` üres, a futás OpenAI-t választ. A kiválasztott szolgáltató adatai kerülnek az elemzési naplóba. Hitelesítési hiba vagy lekérdezési korlát esetén az adott futás szünetelteti a modellhívásokat, a következő ütemezett futás újrapróbálja őket.

## Kaggle-adatok

Az óránkénti workflow forrásgyűjtő szakasza beolvassa a [rögzített Kaggle-verziókat](config/datasets.json). Helyi futtatáshoz a `python -m adam collect-datasets` parancs használható. A két kezdő adatkészlet nyilvános, a letöltéshez nem kell külön Kaggle-kulcs.

- A World Development Indicators 46. verziójából magyar és brit internethasználati, népesség- és GDP-növekedési idősorok kerülnek be 2000–2017-re. [Kaggle](https://www.kaggle.com/datasets/theworldbank/world-development-indicators) · [World Bank Data Catalog](https://datacatalog.worldbank.org/search/dataset/0037712/world-development-indicators)
- Az Africa & SIDS Energy Transition első verziójából Kenya és Dél-Afrika áramhozzáférési és megújuló villamosenergia-termelési adatai kerülnek be 2000–2023-ra. [Kaggle](https://www.kaggle.com/datasets/marcocoimbra/africa-and-sids-energy-transition-owid-world-bank) · [Our World in Data](https://github.com/owid/energy-data)

A gyűjtő ellenőrzi a közzétevőt, a verziót, a licencet, a CSV SHA-256 ellenőrzőösszegét, a kiválasztott oszlopokat és az idősorok lefedettségét. Idősoronként összevet egy rögzített pontot az eredeti forrásból ellenőrzött értékkel. A nyilvános naplóban az összesítés, a verzió és a referenciahivatkozás jelenik meg. A sikertelen ellenőrzés hibarekordot ír, és a következő napi időablakban újra próbálkozik.

A statisztika történeti háttér az elemző agenteknek. Új, rövid távú előrejelzéshez dátumozott hírfolyam-bejegyzés is kell, a lezárást továbbra is a kijelölt hivatalos hírforrás bizonyítéka alapján kell elvégezni.

## Epoch AI modelladatok

A GitHub Actions az Epoch AI négy CSV-exportjából készült [történeti pillanatképet](config/epoch_ai_baseline.json) is közzéteszi. Az AI-témaszakértő és az előrejelző az éves közlési darabszámokat, a kategóriákat és az adatlefedettséget háttérként kapja meg. A FLOP- és paraméterszám-mediánokhoz csak az Epoch AI `Confident` jelölésű, számszerű rekordjait használjuk. [Epoch AI, Data on AI models](https://epoch.ai/data/ai-models) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

A modellrekordot a normalizált név, szervezet és közlési dátum azonosítja. A táblák átfedhetnek. Az összesítés megőrzi a kategóriánkénti darabszámot, a forrásfájlok SHA-256 ellenőrzőösszegét és az eltérések számát. A hiányzó dátumú rekordok a teljes darabszámban szerepelnek, éves bontásuk nincs. A legutolsó év részleges, és a számok az Epoch AI adatbázisának lefedettségét tükrözik.

A négy eredeti CSV az `ai_models` mappából dolgozható fel. A jelenlegi pillanatkép egyezését ez a parancs ellenőrzi.

```text
python -m adam validate --source-dir ai_models
```

Egy új, áttekintett exportból a pillanatkép frissíthető. A parancsban a dátumot az új pillanatkép napjára kell állítani.

```text
python -m adam build-epoch-baseline --source-dir ai_models --snapshot-date 2026-11-29 --baseline-output config/epoch_ai_baseline.json
```

## MIND-small automatikus hírrangsorolás

Kutatási futtatón a feltételek szerint beszerzett `MINDsmall_train.zip` és `MINDsmall_dev.zip` helyi elérési útját az `ADAM_MIND_TRAIN` és `ADAM_MIND_DEV` környezeti változó adja meg. Az ütemezett `python -m adam collect` a megadott archívumpárt feldolgozza, és az ellenőrzőösszeg alapján felismeri a már kiértékelt párt. Az eredmény önállóan a `python -m adam mind-eval` paranccsal is előállítható. [MIND dokumentáció](https://msnews.github.io/) · [Microsoft kutatási licenc](https://github.com/msnews/MIND/blob/master/MSR%20License_Data.pdf)

Az ADAM a tanító rész kattintási népszerűségét használja alapnak. A második rangsor az adott megjelenés előtti kattintási előzményekből kategóriaérdeklődést is számol. A két rangsort az elkülönített validációs részen MRR és nDCG@10 alapján méri. A helyi archívumokat a futtató kezeli. A naplóba csak összesített mutatók, darabszámok és az archívumok ellenőrzőösszege kerül. [Hivatalos MIND-metrikák](https://msnews.github.io/#leaderboard)

## Az előrejelzések értelmezése

Egy esemény egy adott hivatalos hírfolyamban megjelenő bejegyzés. A címnek tartalmaznia kell a jelölt eseménytárgyat és a kiválasztott közzétételi kifejezést. Az előrejelzés a Git-publikáláskor rögzített időponttól számítja a négy időtávot. Az Előrejelző és a Kritikus külön modellhívásban dolgozik. A pontozást és az időhatárok ellenőrzését a program végzi.

- A dátumozott, címegyező forrásbejegyzés igazolhatja az eseményt. Ha csak nap ismert, az egész lehetséges időtartamnak a vizsgált ablakba kell esnie az automatikus igazoláshoz.
- Ha a futáskor nincs elegendő bizonyíték, a kimenet `unknown`. Az ADAM az időtáv lejárta után további hét napig automatikusan kereshet bizonyítékot. A már megtalált egyezést elmenti a későbbi határidőkhöz.
- Egy hivatalos archívum teljes időbeli lefedettségét ember igazolhatja a [lezárási döntések fájljában](reviews/resolutions.json). Igen döntéshez `forecast_id`, `horizon_days`, `outcome` (`yes`), `event_at`, `evidence_urls` és `reason` szükséges. Nem döntésnél `outcome` értéke `no`, és `event_at` helyett `coverage_from` és `coverage_through` rögzíti az ellenőrzött időszakot. A korrekció új bejegyzés, a `supersedes` mező az előző döntés azonosítóját tartalmazza, amely az értékelés `evidence.decision` mezőjében olvasható.
- A Brier-pontszámnál a kisebb érték jobb. Az ismeretlen kimenet a lefedettségbe beleszámít, pontszámot az igazolt esetek kapnak.

## Nyelvi modell értékelése

Az [EleutherAI LM Evaluation Harness](https://github.com/EleutherAI/lm-evaluation-harness/releases/tag/v0.4.13) az `adam_evidence` feladatban 18 magyar esetet pontoz. A modell a forrásszöveg alapján igazolt, ellentmondásos vagy nem eldönthető kategóriába sorolja az állítást. A mérőszám a helyes besorolások aránya. A [rögzített feladatok](evals/adam_evidence.jsonl) határidőket, forráshiányt, helyesbítéseket és történeti adatok értelmezését is lefedik.

Az [ADAM LM Evaluation workflow](https://github.com/Pocomotoxx/adam/actions/workflows/lm-eval.yml) kézzel indítható. A `smoke` mód technikai próbafutás az EleutherAI beépített tesztmodelljével. A `configured` mód az óránkénti elemzéshez beállított szolgáltatót és modellt méri. Külön `openai`, `groq`, `openrouter` és `nvidia-nim` futás is indítható, opcionális modellazonosítóval. Ha az `ADAM_AUTO_LM_EVAL` GitHub-változó értéke `true`, a `configured` mérés minden hétfőn 03:41 UTC-kor esedékes. Egy teljes modellmérés 18 API-hívást kezdeményez. A nyilvános napló az összesített eredményt, a szolgáltatót, a modell- és harness-verziót, a mintaszámot és az ellenőrzőösszegeket tartalmazza.

Elkülönített Python-környezetben a következő parancsok futtatják a technikai próbát. Az OpenAI mód a `--backend openai` kapcsolóval indítható.

```text
python -m pip install -r requirements-harness.txt
python -m adam lm-eval --backend smoke
python -m adam report
```

## Visszacsatolás és változtatások

A hibaanalizáló a lezárt esetekhez javítási javaslatot ír a naplóba. Jóváhagyott, igazolt esetet a [példatárhoz](reviews/examples.json) lehet hozzáadni. Egy `prompt` eset mezői `topic`, `evaluation_id`, `purpose` (`prompt`) és `lesson`. Egy `holdout` eset a `lesson` helyett `evidence_at_issue` mezőben tartalmazza a jóslat idején rendelkezésre álló, saját megfogalmazású bizonyítékokat. Az ellenőrzés az időben későbbi holdout eseteket elkülöníti a promptpéldáktól.

Az összehasonlítás mindkét változattal visszajátssza ugyanazokat a holdout eseményeket és összeveti a lefedettséget, a Brier-pontszámot és a mintanagyságot. A siker feltétele témánként és időtávonként legalább 30 közösen pontozható eset, javuló Brier-érték és legalább azonos lefedettség. A jelölt konfiguráció a tulajdonos által jóváhagyott PR-rel léphet életbe. A repóban a `main` ághoz állíts be PR-alapú védelmet, a `ledger` ágon engedélyezd az Actions publikálását.

```text
python -m adam benchmark --state PATH_TO_LEDGER --candidate-prompts PATH_TO_CANDIDATE_JSON
```

### Előrejelzési kísérletek

1. **Lightning.** Az **ADAM LM Evaluation** workflow `lightning` módban a 18 magyar forrásértékelési feladaton próbálja ki a Nemotron 3.5 Lightning modellt. Az **ADAM Forecast Experiment** workflow `lightning` módja ezután ugyanazon a lezárt eseménysoron méri a beállított ADAM modellt és a Lightningot. A Lightning módhoz `NVIDIA_API_KEY` és a viszonyítási modell kulcsa kell. [NVIDIA API](https://build.nvidia.com/nvidia/nemotron-3.5-lightning-30b-a3b/apireference)
2. **Naplómemória.** A `memory` mód azonos modellel hasonlítja össze a három korábbi összefoglalót és a Git-naplóból visszakeresett, legfeljebb hat bejegyzést. A bejegyzések dátumozott forráshoz vagy igazolt kimenethez kapcsolódnak. A korrekció az előző értékelés azonosítóját őrzi. A visszajátszás csak az eredeti javaslat előtt ismert állapotot látja. [Hy-Memory tanulmány](https://arxiv.org/html/2610.22196v1)
3. **Két jelölt.** A `pair` mód két önálló becslést kér. A bíró mindkét sorrendben megkapja ugyanazt a két jelöltet. A kísérlet akkor fogad el becslést, ha a bíró mindkétszer ugyanazt a jelöltet választja. A próba csak olyan holdout eseményt használ, amelynek minden időtávja `"challenging": true` jelölést kapott, például ellentmondó források esetén. [Nemotron 3.5 tanulmány](https://arxiv.org/html/2610.38095v1)

A próbák a [példatár](reviews/examples.json) lezárt `holdout` eseteiből indulnak. Az `evidence_at_issue` összefoglaló a javaslat elkészítésekor már hozzáférhető tényeket tartalmazza. A határidők az eredeti naplóbejegyzésből származnak. A mérés a 3, 5, 10 és 20 napos közös Brier-pontszámot, az értékelhető becslések darabszámát és az API-hívásokat rögzíti. A kétjelöltes módban az első hívás közös, a `candidate` hívásszám a többlethívásokat mutatja. A jelentés a `ledger` ág `forecast-experiments` rekordjai közé kerül.

Az **ADAM Forecast Experiment** kézzel indítható. Az `ADAM_AUTO_FORECAST_EXPERIMENT` GitHub-változóba írt `lightning`, `memory`, `memory-tfidf` vagy `pair` mód hétfőnként 04:11 UTC-kor fut. Egy Actions-futás legfeljebb négy eseményt vizsgál, ami módtól függően legfeljebb 8 vagy 16 modellhívás. A kísérleti jelentésből a változtatások a fenti jóváhagyási folyamaton keresztül kerülhetnek a napi elemzésbe.

```text
python -m adam forecast-experiment --experiment memory --state PATH_TO_LEDGER --max-events 4
```

### Keresési és valószínűségi statisztikák

Az [ADAM Statistics workflow](.github/workflows/statistics.yml) hétfőnként 04:51 UTC-kor, illetve kézi indításkor scikit-learnnel készíti el a két jelentést. A futás a közzétett napló pillanatképét használja, modell-API-kulcs nélkül.

- A `memory-eval` a szóegyezést és a karakter-n-gram TF-IDF-rangsorolást azonos [címkézett kereséseken](evals/memory_relevance.json) hasonlítja össze. Mindkét módszer ugyanazt az időben szűrt korpuszt és ugyanazt a hat bejegyzéses, 6000 bájtos keretet kapja. A mérés a megjelölt találatok visszakeresési arányát (Recall@6) és az első találat reciprok rangjának átlagát (MRR@6) közli. A `memory-tfidf` előrejelzési kísérlet ugyanezt a két rangsorolást hasonlítja össze azonos modellel és lezárt holdout eseményekkel. [TF-IDF dokumentáció](https://scikit-learn.org/stable/modules/generated/sklearn.feature_extraction.text.TfidfVectorizer.html)
- A `forecast-diagnostics` időtávonként naplózza a Brier-pontszámot, a log losst, az esedékes és pontozható esetek számát, valamint a kalibrációs tartományok mintaszámait. A pontozásba a közzétett, aktuális igen és nem kimenetek kerülnek. A bizonytalan vagy még ellenőrizetlen esetek a lefedettség nevezőjébe számítanak. [Kalibrációs dokumentáció](https://scikit-learn.org/stable/modules/calibration.html)

```text
python -m pip install -r requirements-ml.txt
python -m adam memory-eval --state PATH_TO_LEDGER
python -m adam forecast-diagnostics --state PATH_TO_LEDGER
```

## Helyi futtatás

Python 3.13 környezetből, a repó gyökerében

```text
python -m pip install -r requirements-ml.txt
python -m unittest discover -s tests -v
python -m adam collect
python -m adam analyze
python -m adam report
```

A helyi alapértelmezett állapot a `.adam-local` mappa. Az `evaluate` és `self-check` parancs külön is futtatható. Az `--at` kapcsolóval ISO 8601 időpont adható meg időzónával. A nyilvános napló megfigyelési metaadatokat, forráslinkeket és saját megfogalmazású elemzéseket tartalmaz.
