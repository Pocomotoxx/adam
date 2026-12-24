# ADAM

Az ADAM hivatalos RSS- és Atom-forrásokból követi a technológiát, az AI-t, a gazdaságot és a társadalmi rendszerek változásait. Következtetéseit és a 3, 5, 10 és 20 napos előrejelzések eredményeit a [nyilvános naplóágon](https://github.com/Pocomotoxx/adam/tree/ledger) teszi közzé. A források között a GitHub, az OpenAI, az Európai Központi Bank, a Federal Reserve és három brit kormányzati szerv hírfolyama szerepel. A listát a [forráskonfiguráció](config/settings.json) tartalmazza. A technológiai témát két sajtóforrás, az Ars Technica és az IEEE Spectrum is bővíti, kizárólag megfigyelőként: nincs jelölőjük, ezért az előrejelző nem alapozhat rájuk eseményt, az előrejelzésnek legalább egy hivatalos forrás bizonyítékát kell hivatkoznia, a modell csak a címet és a linket kapja (a cikk szövegét nem), és csak a 7 napnál frissebb cikkek számítanak. A témánkénti legfeljebb 8 hírt a források körben adják, hogy egy bőbeszédű forrás ne szoríthassa ki a többit.

## GitHub Actions

1. A `main` ágon legyen elérhető [az ADAM workflow](.github/workflows/adam.yml).
2. A **Settings → Secrets and variables → Actions** részen állítsd be a szolgáltatót és a hozzá tartozó repótitkot az alábbi táblázat szerint.
3. Az **Actions → ADAM → Run workflow** kézi indítással ellenőrizd a négy jobot. Az első sikeres publikáció létrehozza a `ledger` ágat. A naplóban a naprakész kiértékelés és a **Ki vagyok én?** válasz a generált README-ben olvasható.

Az Actions minden óra 23. percében ellenőrzi az esedékes munkát. A napi ciklus UTC szerint 06:23-kor esedékes. Az ADAM külön commitban menti a megfigyeléseket, majd a napló új állapotából elemzi őket. Egy kihagyott futást a következő indítás pótolhat, és az önellenőrzés naplózza a kihagyott napokat. A GitHub ütemezése késhet vagy kimaradhat. Modellhiba esetén az önellenőrzés a futási adatokból készül, és a következő indítás újrapróbálja a modellválaszt. [A GitHub ütemezési feltételei](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

### Modell-API az ütemezett futáshoz

| `ADAM_PROVIDER` GitHub-változó | Actions-titok | Alapértelmezett `ADAM_MODEL` |
| --- | --- | --- |
| `groq` (alapértelmezett) | `GROQ_API_KEY` | A [beállításokban](config/settings.json) rögzített modell (`openai/gpt-oss-20b`) |
| `openrouter` | `OPENROUTER_API_KEY` | `openai/gpt-oss-20b` |
| `openai` | `OPENAI_API_KEY` | `gpt-6-luna` (fizetős, chat-completions végpont, alacsony gondolkodási szint) |
| `nvidia-nim` | `NVIDIA_API_KEY` | Add meg a fiókodban elérhető NVIDIA API Catalog chatmodell azonosítóját |
| `custom` | `ADAM_API_KEY` (helyi szervernél elhagyható) | Add meg az `ADAM_MODEL` változóban; a végpontot az `ADAM_BASE_URL` változó adja |

Az ADAM nem köti magát egyetlen modellgyártóhoz: minden szolgáltató a szabványos chat-completions végpontot hívja. A `custom` szolgáltatóval bármilyen kompatibilis szerver használható, például OpenAI, Anthropic vagy Gemini kompatibilitási réteggel, vLLM, Ollama vagy LM Studio. Az `ADAM_BASE_URL` értéke `https://` kezdetű legyen, helyi szervernél `http://localhost` is megengedett. Az URL végére az ADAM fűzi hozzá a `/chat/completions` szakaszt. Az URL nem tartalmazhat jelszót vagy lekérdezési paramétert.

Az `ADAM_MODEL` GitHub-változóval felülírható a modell. Az `ADAM_OUTPUT_FORMAT` opcionális. A Groq és az OpenRouter alapból `json_schema` módban működik. Az NVIDIA NIM és a `custom` szolgáltató alapból `prompt` módban kapja a JSON-sémát a promptban. A kompatibilis chatmodellekhez `json_object` vagy `json_schema` válaszformátum is választható. Az ADAM minden választ helyben ellenőriz a séma alapján. Az OpenRouter csak olyan útvonalat választhat, amely támogatja a kért paramétereket, és amelynél tiltott az adatgyűjtés. [Groq strukturált válaszok](https://console.groq.com/docs/structured-outputs) · [OpenRouter útválasztás](https://openrouter.ai/docs/guides/routing/provider-selection) · [NVIDIA NIM API](https://build.nvidia.com/)

Ha az `ADAM_PROVIDER` üres, a futás a Groqot választja. A kiválasztott szolgáltató adatai kerülnek az elemzési naplóba. Hitelesítési hiba vagy lekérdezési korlát esetén az adott futás szünetelteti a modellhívásokat, a következő ütemezett futás újrapróbálja őket. Ha a szolgáltató a válaszaiban jelzi a percenkénti tokenkeretet (`x-ratelimit-remaining-tokens`, `x-ratelimit-reset-tokens`), az ADAM a következő hívás előtt kivárja a keret nyílását, ha a kérés nem férne bele (egyszerre legfeljebb 65 másodperc, egy ügyfélnél összesen legfeljebb 10 perc). Egy legfeljebb 65 másodperces `Retry-After` jelzésű 429-et egyszer újrapróbál. Az **ADAM Keno Probe** workflow kézzel indítva egyetlen próbahívást küld a Kenó sémájával, és semmit nem rögzít.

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

Egy esemény egy adott hivatalos hírfolyamban megjelenő bejegyzés. A címnek tartalmaznia kell a jelölt eseménytárgyat és a kiválasztott közzétételi kifejezést. Az eseménytárgy legfeljebb 6 szó, és a kiadáskor szerepelnie kell a forrás hírfolyamának valamelyik címében: a lefordított vagy körülíró tárgy sosem teljesülhetne, ezért a program elutasítja (`unmatchable_subject`). Ennek ára, hogy címben még nem szereplő, új névre nem készülhet előrejelzés. A Kritikus megkapja az utolsó határidőt, és elutasítja a bizonyíték szerint későbbre eső eseményt. Az előrejelzés a Git-publikáláskor rögzített időponttól számítja a négy időtávot. Az Előrejelző és a Kritikus külön modellhívásban dolgozik. A pontozást és az időhatárok ellenőrzését a program végzi.

- A dátumozott, címegyező forrásbejegyzés igazolhatja az eseményt. Ha csak nap ismert, az egész lehetséges időtartamnak a vizsgált ablakba kell esnie az automatikus igazoláshoz.
- Ha a futáskor nincs elegendő bizonyíték, a kimenet `unknown`. Az ADAM az időtáv lejárta után további hét napig automatikusan kereshet bizonyítékot. A már megtalált egyezést elmenti a későbbi határidőkhöz.
- Egy hivatalos archívum teljes időbeli lefedettségét ember igazolhatja a [lezárási döntések fájljában](reviews/resolutions.json). Igen döntéshez `forecast_id`, `horizon_days`, `outcome` (`yes`), `event_at`, `evidence_urls` és `reason` szükséges. Nem döntésnél `outcome` értéke `no`, és `event_at` helyett `coverage_from` és `coverage_through` rögzíti az ellenőrzött időszakot. A korrekció új bejegyzés, a `supersedes` mező az előző döntés azonosítóját tartalmazza, amely az értékelés `evidence.decision` mezőjében olvasható.
- A Brier-pontszámnál a kisebb érték jobb. Az ismeretlen kimenet a lefedettségbe beleszámít, pontszámot az igazolt esetek kapnak.
- Az alapérték azt becsüli, mekkora eséllyel következne be az esemény modell nélkül is. A program megszámolja, milyen gyakran szerepelt a tárgy a forrás utóbbi 180 napjának közléseiben, és ezt megszorozza a jelölőt tartalmazó címek arányával. A napló nem tárol címeket, ezért a tárgyat a közlés webcímében keresi. Ez az EKB és a Federal Reserve kódszerű webcímeinél nem működik, ott a tárgy egy előfordulásnak számít. Legalább 20 olyan közlés kell hozzá, amelynél a jelölőket már rögzítette a program. Ennél kevesebb adatnál a téma korábbi lezárt kimeneteinek aránya az alapérték, előzmény nélkül 50%. A számítás a 4-es szabályverzióval változott, ezért a korábbi alapértékekkel nem vethető össze.

## Nyelvi modell értékelése

Az [EleutherAI LM Evaluation Harness](https://github.com/EleutherAI/lm-evaluation-harness/releases/tag/v0.4.13) az `adam_evidence` feladatban 18 magyar esetet pontoz. A modell a forrásszöveg alapján igazolt, ellentmondásos vagy nem eldönthető kategóriába sorolja az állítást. A mérőszám a helyes besorolások aránya. A [rögzített feladatok](evals/adam_evidence.jsonl) határidőket, forráshiányt, helyesbítéseket és történeti adatok értelmezését is lefedik.

Az [ADAM LM Evaluation workflow](https://github.com/Pocomotoxx/adam/actions/workflows/lm-eval.yml) kézzel indítható. A `smoke` mód technikai próbafutás az EleutherAI beépített tesztmodelljével. A `configured` mód az óránkénti elemzéshez beállított szolgáltatót és modellt méri. Külön `groq`, `openrouter`, `nvidia-nim` és `custom` futás is indítható, opcionális modellazonosítóval. Ha az `ADAM_AUTO_LM_EVAL` GitHub-változó értéke `true`, a `configured` mérés minden hétfőn 03:41 UTC-kor esedékes. Egy teljes modellmérés 18 API-hívást kezdeményez. A nyilvános napló az összesített eredményt, a szolgáltatót, a modell- és harness-verziót, a mintaszámot és az ellenőrzőösszegeket tartalmazza.

Elkülönített Python-környezetben a következő parancsok futtatják a technikai próbát. A tényleges szolgáltatói mód a `--backend <szolgáltató>` kapcsolóval indítható.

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

## Előre kiszámolt változások

Az elemző és az előrejelző a nyers statisztikák mellett egy `deterministic_changes` mezőt is kap, amelyet a program modellhívás nélkül, egyszerű számítással állít elő. Így a modell kész számokat idézhet, és nem kell maga számolnia.

- **Kaggle-idősorok:** a két rögzített végpont közötti változás (különbség, éves átlagos változás, százalékos változás, éves növekedési ütem), valamint két ország különbsége az első és az utolsó évben, és hogy a különbség szűkült-e vagy nőtt. A naplóban csak az idősor első és utolsó pontja szerepel, a köztes évek nem ismertek, ezért a modell erre figyelmeztetést kap.
- **Epoch AI:** kategóriánként az utolsó teljes év megjelenéseinek száma, az előző évhez képest változás, az utolsó négy teljes év mediánja, a folyó év eddigi darabszáma és az utolsó megjelenés óta eltelt napok száma. Ha van korábbi pillanatkép, a két pillanatkép közti új modellek száma és a medián-becslések változása is bekerül. Az adatbázis késése miatt a legutóbbi évek száma alulbecsült lehet, erre a modell szintén figyelmeztetést kap.

A mező az elemzésrekordba is bekerül, így utólag látszik, milyen tényeket kapott a modell. A bemenet méretét kevesebb mint 2,5 KB-tal növeli. A bennük szereplő számokat a számellenőrző támogatottnak tekinti. A promptverzió ezzel 1.3 lett.

## Számellenőrző a modellszövegen

Az ADAM minden elemzésnél és előrejelzésnél determinisztikusan ellenőrzi, hogy a modell szövegében szereplő jelentős számok, dátumok és azonosítók szerepelnek-e a modellnek átadott bemenetben. Jelentős szám a százalék, a tizedestört, a 100 vagy annál nagyobb érték és az évszám. A kisebb egész számokat az ellenőrző figyelmen kívül hagyja, mert ezek többnyire darabszámok vagy napok. A szám akkor támogatott, ha pontosan szerepel a bemenetben, vagy úgy kerekítve, ahogy a szöveg kerekít (például 12,34 helyett 12,3%, 3731 helyett kb. 3700, 2 134 567 helyett 2,1 millió). A magyar tizedesvessző és a szóközös ezreselválasztó is kezelt. Az azonosítók számjegyeit nem számként olvassa. Az ellenőrzés csak reguláris kifejezést és pontos tizedes számítást használ, modellt nem hív. A származtatott értékeket (összeg, különbség) nem ismeri fel, ezért a találat nem feltétlenül hiba.

Az alapértelmezett `claim_check` mód a [beállításokban](config/settings.json) `flag`: az eredmény a `claim_check` mezőben kerül az elemzés- és előrejelzésrekordba, és a heti riportban összesítve megjelenik, de semmit nem utasít el. A modell saját korábbi szövege (a korábbi elemzések és az előrejelzőnek átadott elemzés) nem számít alátámasztásnak, különben egy egyszer kitalált szám másnap igazoltnak látszana. A rekordok `rules_version` mezője jelzi, melyik kódszintű szabályváltozat alatt készültek. A sikertelen modellhívás oka külön kódot kap (`timeout`, `network_error`, `invalid_response_body`, `invalid_output`, `schema_mismatch`, `incomplete_response`, `http_<kód>`). A `reject` módban a nem támogatott szám vagy ismeretlen azonosító miatt a szöveg elutasításra kerül, és a következő futás újrapróbálja. Először érdemes a riportból megnézni a találatok arányát, és csak utána váltani.

## Példajavaslatok jóváhagyásra

Az [ADAM Example Proposals workflow](.github/workflows/propose-examples.yml) hetente, kedden 07:37 UTC-kor a pontozott előrejelzésekből javaslatot készít a [példatárhoz](reviews/examples.json), és pull requestet nyit belőle. A javaslat modellhívás nélkül készül. A `prompt` bejegyzés tényszerű összefoglaló az előrejelzésről és a kimenetről, kiegészítve a hibaanalizáló javaslatával, ha van. A `holdout` bejegyzés a kiadáskor ismert elemzést és a hivatkozott közléseket rögzíti.

A javaslat az ADAM saját ellenőrzésén átmegy, mielőtt PR lesz belőle: a promptpéldák kimenetei az első holdout-előrejelzés kiadása előtt ellenőrzöttek, egy eseményhez ugyanaz a bizonyíték tartozik minden időtávon, és a szöveg megfelel a közzétételi szabályoknak. A PR-t nem lépteti életbe senki automatikusan: te nézed át és fogadod el, egy rossz példa a PR-ből egy sor törlésével kivehető. Amíg nincs elég friss eset, a workflow nem nyit PR-t. Helyi próbához:

```text
python -m adam propose-examples --state PATH_TO_LEDGER --examples-output examples.proposed.json
```

## Időjárás-tesztpad (kísérleti)

A hírekből készült előrejelzések lassan záródnak le, ezért az ADAM tanulási köre (előrejelzés, lezárás, pontozás, tanulság) hónapokig keveset mér. Az időjárás-tesztpad ezt gyorsítja: Budapestre minden nap 16 kérdést állít össze, amelyek automatikusan, adatból záródnak le, modellhívás és emberi döntés nélkül. Ez az első szakasz csak a determinisztikus alapot építi, a nyelvi modell később jöhet be.

- **Kérdések:** a napi maximumhőmérséklet három küszöböt (a klimatológia 25., 50. és 75. percentilise) lépi-e át, és lesz-e legalább 1 mm csapadék, 3, 5, 10 és 20 napra előre.
- **Klimatológia:** az 1991–2020-as ERA5 napi adatból, a céldátum körüli ±7 napos ablakból számolt küszöb és alapérték.
- **Numerikus előrejelzés:** az ECMWF IFS 0,25° kimenete az Open-Meteo-n keresztül, 15 napig. A hőmérséklethez normális eloszlású hibát feltételez, amelynek szórása az első 20 lezárt esetig kezdeti becslés (3 napra 1,8 °C, 5 napra 2,4 °C, 10 napra 3,6 °C), utána a legutóbbi 60 nap négyzetes középhibája. A csapadék valószínűsége kalibrálatlan kezdeti becslés, éppen ezt méri a tesztpad. A 20 napos kérdéshez nincs előrejelzés, ott csak a klimatológia szerepel.
- **Lezárás:** az Open-Meteo archívum ERA5 napi értéke, amely kb. öt nappal késik, ezért egy kérdés a céldátum után 5 nappal zárható le.
- **Pontozás:** Brier-pontszám a klimatológiára és az előrejelzésre, valamint a javulás a klimatológiához képest.

A rekordok külön `lab` ágon vannak, nem a `ledger` ágon, és az ADAM többi része nem olvassa őket. A modul csak szabványos Python-könyvtárat használ. Az [ADAM Weather Lab workflow](.github/workflows/weather-lab.yml) kézzel mindig indítható. Az ütemezett futás (08:17, 12:47 és 17:47 UTC, az első kimaradása esetére) addig ki van kapcsolva, amíg az `ADAM_WEATHER_LAB` repóváltozó értéke nem `true`. A futás idempotens: a napi kérdések egyszer készülnek, és a lezárás csak az esedékeseket érinti. Az adatforrás ingyenes, nem kereskedelmi használatra szól, és a rekordok megőrzik a válaszok ellenőrzőösszegét. Helyi próbához:

```text
python -m adam.weather run --state .adam-lab
```

Időjárási adatok: [Open-Meteo.com](https://open-meteo.com/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), nem kereskedelmi használat). ERA5 újraelemzés, Copernicus Climate Change Service információ felhasználásával. Kísérleti adat, nem időjárás-előrejelzési szolgáltatás.

## arXiv kutatásfigyelő

A [modul](adam/arxiv.py) hetente megszámolja, hány `cs.AI` kézirat érkezett az arXivra, és ezek összefoglalói közül hány említi a [témalista](config/arxiv_topics.json) kifejezéseit. Csak darabszámokat tárol, címet és összefoglalót nem. A kéziratok nincsenek lektorálva: a szám azt mutatja, miről írnak, nem azt, hogy mi igaz. A visszatesztelés azt kérdezi, hogy a téma aránya 1, illetve 4 héttel később nagyobb lesz-e az utolsó 8 hét mediánjánál, és három becslést hasonlít össze (alapgyakoriság, lendület, trend), mindegyik csak az akkor ismert adatot használva. Modellt nem hív, a hírelemzés nem olvassa. Az [ADAM arXiv Watch workflow](.github/workflows/arxiv.yml) naponta fut, a rekordjai az `arxiv` ágon vannak; az ütemezés az `ADAM_ARXIV` repóváltozó `true` értékéig ki van kapcsolva, kézzel mindig indítható. Naponta feljegyzi, mely technológiai és AI-hírcímek említenek egy témát (csak azonosítót, napot és témanevet tárol), a legutóbbi hét becsléseit a kimenet ismerete előtt rögzíti, és a heti riportban saját szakaszt kap. A három év visszatöltése nagyjából három óra, megszakítás után folytatható:

```sh
python -m adam.arxiv run --state DIR
python -m adam.arxiv backtest --state DIR --output report.md
```

Thank you to arXiv for use of its open access interoperability.

## Kenó-labor (negatív kontroll)

A Kenó szabályos, független húzás, ezért minden szám kihúzási valószínűsége pontosan 25%. A kísérlet célja nem a találat, hanem annak mérése, hogy az ADAM megtanul-e kevesebb bizonyíték nélküli eltérést vállalni a 25%-tól, ha a korábbi hibáit visszacsatoljuk. Azonos vagy gyengébb eredmény is teljes értékű kísérleti eredmény. A labor nem fogad, nem ajánl számokat, és nem kapcsolódik a hírek 3/5/10/20 napos szabályaihoz.

- **Forrás:** a [Szerencsejáték Zrt. Kenó-archívuma](https://bet.szerencsejatek.hu/cmsfiles/keno.html), HTML-táblázatként, fejléc alapján azonosítva. Az élő azonosító `keno:YYYY-MM-DD` a hivatalos húzásdátumból. Egy sor érvényes, ha pontosan húsz különböző, 1 és 80 közötti egész szám áll benne. Dátum nélküli régi sorokat az importjelentés összesít, a visszajátszás kihagyja. Azonos dátum eltérő számsorral adathiba, a nap függőben marad. Ha egy ismert nap számsora később változik, hivatkozott eredményrevízió és új, aktív értékelés keletkezik, a régi megmarad.
- **Időzítés:** a becslést az előző magyar naptári napon adja ki a program (09:17 UTC), a következő esti húzásra. Élőnek csak az a becslés számít, amelynek publikálását a következő rekord (a sikeres push utáni UTC visszaigazolás) a céldátum magyar éjfélig igazolja. Későn indult futás nem adhat vissza dátumozott becslést, az ilyen nap `kihagyott`.
- **Változatok:** a `reference` mind a 80 számra 25%-ot ad, API nélkül (Brier-pontja minden szabályos húzáson pontosan 0,1875). Az **A** változat ugyanazt a szabályleírást és az utolsó legfeljebb 30 dátumozott húzás gyakoriságait kapja. A **B** változat pontosan ugyanezt, plusz a korábban lezárt saját élő eseteiből kóddal készült rövid összegzést (esetszám, átlagos Brier-különbség a referenciától, átlagos négyzetes eltérés a 25%-tól, a tíz legmagasabbra rangsorolt szám átlagos és utolsó napi találatszáma a véletlen várható 2,5-hez képest). Az összegzés tartalma a memória 2-es verziója, a B változat ezzel új mérési sorozatot kezd, az A sorozata változatlan. A modell súlyai nem változnak. Az A/B külön kapcsolóval kapcsolható be, naponta változatonként egy kérés. A kérést a program tartósan lefoglalja a hívás előtt, és bizonytalan kimenetnél hiányt rögzít, nem küld újra.
- **Válaszformátum:** 80 egész szám bázispontban (0–10 000), az 1–80 sorrendben, az összeg pontosan 200 000. Hibás válaszra `invalid` jár, a referencia soha nem lép a helyébe.
- **Pontozás:** egy napi Brier-pont a 80 darab (p − eseményérték)² átlaga. A másik mérőszám a 80 darab (p − 0,25)² átlaga, vagyis a vállalt eltérés. A tíz legmagasabbra rangsorolt szám találatszáma szemléltető adat, a választás kiadáskor rögzített. Az A–B különbség azonos napok párosított pontjaiból számolódik, 30 közös nap alatt működési próba.
- **Hely és kapcsolók:** a rekordok a `keno-lab` ágon vannak. Az [ADAM Keno Lab workflow](.github/workflows/keno-lab.yml) kézzel mindig indítható. Az ütemezett futások kiadás módban 09:17, 13:17 és 18:17 UTC-kor, ellenőrzés módban 23:37 UTC-kor indulnak, és addig ki vannak kapcsolva, amíg az `ADAM_KENO_LAB` repóváltozó `true`. A GitHub késleltethet vagy kihagyhat egy ütemezett futást, ezért a kiadást naponta háromszor megkísérli. Ez biztonságos: egy napra és változatra egy hivatalos becslés jár, a későbbi kísérletek csak a hiányzót pótolják, és a határidő (22:00 vagy 23:00 UTC) előtt véget érnek. A modellváltozatokhoz az `ADAM_KENO_AB` változót kell `true`-ra állítani, a szolgáltató a hírekével azonos (`ADAM_PROVIDER`, `ADAM_MODEL`). Modell-, prompt- vagy protokollváltáskor új mérési sorozat indul. Egyszerre egy író futhat, és a publikálás soha nem kényszerít felülírást.

```text
python -m adam.keno replay --html PATH --state DIR   # történeti visszajátszás, nem ír rekordot
python -m adam.keno run --state DIR --mode issue      # a holnapi becslések kiadása
python -m adam.keno run --state DIR --mode check      # import, lezárás, pontozás
python -m adam.keno report --state DIR
```

## Előrejelzési kísérletek és naplómemória

A kísérletek a [példatár](reviews/examples.json) lezárt `holdout` eseteiből indulnak, és a döntéshozatalba nem szólnak bele: csak naplózzák, mit érne egy másik modell, egy naplómemória vagy egy kétjelöltes ellenőrzés. Amíg a példatár üres, az eredmény `no_holdout`. Az `evidence_at_issue` összefoglaló a javaslat elkészítésekor már hozzáférhető tényeket tartalmazza, a határidők az eredeti előrejelzésből jönnek, a jövőbeli adat és a helyesbítések a kiadás utáni időhöz kötöttek.

1. **`lightning`.** A Nemotron 3.5 Lightning (`nvidia/nemotron-3.5-lightning-30b-a3b`) gondolkodás nélküli módban (`enable_thinking: false`) a beállított modellel mérhető össze. Az **ADAM LM Evaluation** workflow `lightning` módban a 18 magyar forrásértékelési feladaton is kipróbálja. Ehhez `NVIDIA_API_KEY` kell.
2. **`memory`.** Azonos modellel hasonlítja össze a három korábbi összefoglalót és a Git-naplóból visszakeresett, legfeljebb hat bejegyzést. A bejegyzések dátumozott forráshoz vagy igazolt kimenethez tartoznak, a visszakeresés szóegyezéssel történik.
3. **`memory-tfidf`.** Ugyanez karakter-n-gram TF-IDF rangsorolással. A rangsorolás standard Python-könyvtárral készül, nincs külső függőség.
4. **`pair`.** Két önálló becslést kér, és a bíró mindkét sorrendben megkapja ugyanazt a két jelöltet. A kísérlet csak akkor fogad el becslést, ha a bíró mindkétszer ugyanazt a jelöltet választja.

Az **ADAM Forecast Experiment** workflow kézzel mindig indítható. Az `ADAM_AUTO_FORECAST_EXPERIMENT` GitHub-változóba írt `lightning`, `memory`, `memory-tfidf` vagy `pair` mód hétfőnként 04:11 UTC-kor fut. Az **ADAM Memory Evaluation** workflow a két rangsorolót azonos címkézett kereséseken hasonlítja össze (Recall@6 és MRR@6), modell és API-kulcs nélkül. Az ütemezett futás addig ki van kapcsolva, amíg az `ADAM_AUTO_MEMORY_EVAL` változó értéke `true` (hétfő 04:51 UTC). Helyi próbához:

```text
python -m adam forecast-experiment --experiment memory --state PATH_TO_LEDGER --max-events 4
python -m adam memory-eval --state PATH_TO_LEDGER
```

## Heti megfigyelő riport

Az [ADAM Observer workflow](.github/workflows/observer.yml) hetente, hétfőn 07:17 UTC-kor készít állapotjelentést, és kézzel is indítható. A riport csak olvassa a `ledger` ágat és a futástörténetet. Nem ír a naplóba vagy a beállításokba, nem hív modellt, és az ADAM nem olvassa vissza, ezért nem szól bele a tanulásba. Önálló workflow-ban fut saját `concurrency` csoporttal, így hibája nem akadályozza az óránkénti futást.

A riport elején olvasható tartalom is van: témánként a legutóbbi elemzések (következtetés és bizonytalanság, a 32 karakteres azonosítók rövidítve), és az összes kiadott vagy még nyitott előrejelzés valószínűségekkel, határidőkkel, a lezárás állásával, az indoklással, az ellenérvvel és a kritikus véleményével. Ezeket a program a naplórekordokból állítja össze, modellhívás nélkül, és ha a riport meghaladná a GitHub Issue méretkorlátját, rövidebb változatot ír. Egy héten belüli újrafutás a meglévő Issue-t frissíti, nem nyit újat. Az elemzések és előrejelzések után az **időjárás-tesztpad** állása is szerepel: a legutóbbi kiadás kérdései az NWP és a klimatológia valószínűségével, a lezárt esetek Brier-pontszáma és az NWP javulása a klimatológiához képest. Ezt a workflow a `lab` ág kiolvasott rekordjaiból számolja, a tesztpad kódját nem importálja.

A **Kenó-labor** élő eredményei is megjelennek változatonként és modellenként (Brier-pontszám, eltérés a 25%-tól, top 10 találat, A–B különbség); ezt a riport a `keno-lab` ág rekordjaiból számolja, a labor kódját nem importálja.

A riport **tokenhasználat és becsült költség** szekciót is tartalmaz. A hírelemzés minden futása `usage` rekordot ír a naplóba (szerepkörönként a bemeneti, gyorsítótárazott és kimeneti tokenek, a később elutasított válaszokéi is), a Kenó előrejelzései pedig eddig is tárolták a használatot. A költséget a [listaárak](config/prices.json) alapján becsli (ha a szolgáltató ad tényleges költséget, azt használja), és a havi ütemet is kiírja. A listaár nélküli (például ingyenes) hívásokat nem árazza be. A nyelvi mérés, a próbák és a kísérletek hívásai nem szerepelnek benne. Az egyenleg a nyilvános repó miatt szándékosan nincs rögzítve. A riport a futások sikerességét, az elkészült elemzések arányát, a hibák okait, az előrejelzések kimeneteit témánként, az `unknown` értékelések arányát, a Brier-pontszámot az alapértékhez képest, a források állapotát és a napló méretét tartalmazza. Szabályalapú észrevételeket is ad.

A riport árnyék-referenciát is tartalmaz: egy determinisztikus, modell nélküli előrejelzőt, amely forrásonként és időtávonként a téma alapértékéhez húzott arányt számol. Minden esetnél csak azokat a kimeneteket használja, amelyek a kiadáskor már le voltak zárva, ezért nincs benne adatszivárgás. A riport mellé teszi a modell, az alapérték, a referencia és a kettejük átlagából képzett kevert érték Brier-pontszámát, a különbség 95%-os bootstrap-sávját (rögzített maggal, előrejelzésenként újramintázva), és egy kalibrációs táblát. A számítás csak szabványos Python-könyvtárat használ, nem ír a naplóba, és az ADAM nem olvassa vissza. Legalább 30 eset és 10 előrejelzés alatt a riport kimondja, hogy a különbség még nem értelmezhető.

A riport ütemmodellt is tartalmaz a hírfolyamokra. A modell az élő hírfolyamok ismétlődő közléseit a normalizált címük alapján sorozatokba rendezi (a számokat és a hónapneveket elhagyja), a közlések közti időközökből robusztus mediánt és MAD-ot számol, és a tapasztalati időköz-eloszlásból simított valószínűséget ad arra, hogy a következő megjelenés 3, 5, 10 vagy 20 napon belül érkezik, az utolsó óta eltelt idő ismeretében. A beállított jelölőkhöz (például `fomc statement`) a megfelelő sorozat valószínűségét rendeli. Egy forrást akkor jelez csendesnek, ha legalább öt időköz alapján az eddigi leghosszabb szünete másfélszeresénél is régebben nem közölt. A hírfolyam saját történetén visszamenőleges tesztet is futtat. A címeket a nyilvános napló nem tárolja, ezért a számítás az élő hírfolyamokból készül, csak a riportba ír, és az ADAM nem használja. Dátum nélküli hírfolyamnál (a három gov.uk forrásnál) nem működik. Helyi próbához:

```text
python -m adam.cadence --output cadence.json
python -m adam.observer --state PATH_TO_LEDGER --cadence cadence.json
``` A hétfői futás GitHub Issue-t nyit, a kézi futás ezt kikapcsolhatja. A riport a futás összegzésében és letölthető fájlként is megjelenik.

Helyi próbához a `ledger` ág tartalmát ki kell olvasni egy mappába:

```text
python -m adam.observer --state PATH_TO_LEDGER --days 7
```

## Helyi futtatás

Python 3.13 környezetből, a repó gyökerében

```text
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m adam collect
python -m adam analyze
python -m adam report
```

A helyi alapértelmezett állapot a `.adam-local` mappa. Az `evaluate` és `self-check` parancs külön is futtatható. Az `--at` kapcsolóval ISO 8601 időpont adható meg időzónával. A nyilvános napló megfigyelési metaadatokat, forráslinkeket és saját megfogalmazású elemzéseket tartalmaz.
