# Riksbanksanalys – Riksbankens historiska prognoser

`riksbanksanalys.riksbank_forecasts` hämtar Riksbankens prognoser per penningpolitisk rapport (PPR/uppdatering):

| Serie | Innehåll | Frekvens |
|---|---|---|
| SEQRATENAYNA | Styrränta (räntebana), kvartalsmedel | kvartal |
| SEDMENAYNA | Marknadens förväntade styrränta (terminspriser) vid varje rapport | kvartal |
| SEMCPIFNAYNA | KPIF, årstakt | månad |
| SEMCPIFFEXYNA | KPIF exkl. energi, årstakt | månad |
| SEMCPINAYNA | KPI, årstakt | månad |

Källor: Riksbankens öppna API (`api.riksbank.se/monetary_policy_data/v1`, omgång 2015:1 och framåt) och Excelfilen *Prognoser och utfall 2007–2014* (omgång 2007:1–2014:6).

```bash
uv run riksbank-prognoser --out data/riksbank
```

Utdata i `data/riksbank/`:
- `riksbank_forecasts.csv` – bara prognosdelen, med `horizon` (1 = första perioden efter sista utfall). Det här är räntebanorna.
- `riksbank_vintages.csv` – alla observationer per omgång (utfall + prognos), för att jämföra prognos mot det utfall som var känt då.
- `riksbank_rounds.csv` – en rad per serie och omgång.

Att tänka på:
- Räntebanan är kvartalsmedel, inte nivån efter ett visst beslut. Första prognoskvartalet innehåller ofta redan kända beslut.
- 2020:2 saknas för Riksbankens egna serier (scenarier i stället för prognos), men finns för SEDMENAYNA.
- API:t begränsar antal anrop per IP; skriptet väntar mellan anropen och försöker igen vid 429.

## Inflationsdata från SCB

`scb-inflation` (eller `python -m riksbanksanalys.inflation`) hämtar via SCB:s PxWebApi 2.0
(inga beroenden utöver standardbiblioteket):

| Mått | Ordinarie release (index, mom, yoy) | Snabb-KPI (mom, yoy) |
|---|---|---|
| KPI | TAB6596, 1980M01– | TAB6445 (1 decimal), TAB6394 (2 decimaler), 2024M08– |
| KPIF | TAB6590, 1987M01– | samma tabeller, aggregat SKPI02 |
| KPIF-XE (KPIF exkl. energi) | TAB6593, 1987M01– | samma tabeller, aggregat SKPI03 |

Filer i `data/scb/`:

- `inflation_vintages.csv`: långt format, en rad per mått × release × nyckeltal × månad
  och SCB-version (`table_updated`). En ny SCB-publicering läggs till, en upprepad
  hämtning av samma version gör ingenting. Det ger realtidsdata framåt, så att vi kan
  se vad som var känt vid varje penningpolitisk rapport.
- `inflation_latest.csv`: en serie per mått och nyckeltal, ordinarie utfall där det finns
  och annars snabb-KPI (kolumnen `release` visar vilket).
- `flash_vs_final.csv`: snabb-KPI (2 decimaler) mot ordinarie utfall per månad.
- `raw/`: SCB:s råsvar per tabellversion.

Värden lagras som text med SCB:s publicerade antal decimaler. Saknade värden har tom
`value` och SCB:s statuskod (t.ex. `..`). Om SCB byter etiketter eller koder avbryts
hämtningen i stället för att mappa fel.

Kända begränsningar: SCB:s API ger bara dagens version av den ordinarie serien, så
vintage-historiken börjar vid första hämtningen. Snabb-KPI finns från 2024M08 (månads-
och årstakt, inga indexnivåer). SCB:s publiceringskalender hämtas inte än.


## Penningpolitiska protokoll

`riksbank-protokoll` (eller `python -m riksbanksanalys.protocols`) hämtar alla penningpolitiska protokoll från 2010 och framåt:

- 2010–2016 från Riksbankens webbarkiv (`archive.riksbank.se`), där äldre protokoll heter *Penningpolitiskt protokoll från direktionens sammanträde*.
- 2017– från listan på riksbank.se (*Dagordningar och protokoll → Penningpolitiska protokoll*), inklusive extrainsatta möten.

```bash
uv run riksbank-protokoll --out data/protokoll
```

Filer i `data/protokoll/`:

- `pdf/<id>.pdf` och `text/<id>.txt`: originalet och utvunnen text, där `id` är mötesdatum (t.ex. `2020-03-12`). Nedladdningarna ligger kvar under sina ursprungliga namn i `pdf/_original/`.
- `meetings.csv`: en rad per möte med mötesdatum, publiceringsdatum, titel, om mötet var extrainsatt, antal sidor och antal inlägg.
- `statements.csv`: en rad per inlägg med möte, ordning, paragraf (`section`, t.ex. `3b`), paragrafrubrik (`section_title`), talare och text. Ett inlägg börjar där en mening inleds med titel och namn och slutar vid nästa inlägg eller nästa paragrafrubrik. Protokollen har tre format: "Vice riksbankschef Per Jansson inledde ..." (2010–2017), "Vice riksbankschef Martin Flodén:" (2018–2023) och en rubrikrad med bara titel och namn (2024–). Text utan talare (närvarolista, föredragningar, beslutsparagrafen) har tom talare. Paragrafnumreringen skiftar mellan åren, så filtrera på `section_title` (t.ex. "Det ekonomiska läget och penningpolitiken", "Diskussion", "Penningpolitiskt beslut") snarare än på numret. Extrainsatta möten 2016 och 2020 har inga enskilda inlägg.
- `speakers.csv`: inlägg och ord per talare och år, för att kontrollera uppdelningen. `known_member = False` visar namn som inte finns i listan över direktionsledamöter i koden.

PDF:er som redan finns hämtas inte igen. riksbank.se nås inte från alla nätverk (t.ex. molnmiljöer), så kör hämtningen lokalt.

## Ledamotsprofiler

`ledamotsprofiler` (eller `python -m riksbanksanalys.profiles`) läser `data/protokoll/statements.csv` och bygger profiler per direktionsledamot:

```bash
uv run ledamotsprofiler --protokoll data/protokoll --out data/profiler
```

Tre mått:

- **Röstning**: alla formella reservationer 2010–2026 är genomlästa och kodade för hand (`DISSENTS` i koden): +1 ville ha stramare politik, −1 mer expansiv, separat för ränta och balansräkning. Från 2023 står reservationerna i protokollsbilagan, så de är hämtade ur ledamöternas egna inlägg.
- **Hök/duva-ton och avvägning (text)**: varje mening klassas med ett svenskt lexikon i Apel & Blix Grimaldis (2012) anda: ekonomiskt begrepp + riktningsord (t.ex. "inflationen stiger" = hök, "arbetslösheten stiger" = duva) och uttalade räntepreferenser ("höja räntan", "lägre räntebana") med dubbel vikt. `rel_tone` är tonen minus mötets snitt, så konjunkturläget tas bort. `real_share`/`rel_real_share` mäter hur stor del av meningarna om målvariabler som gäller real ekonomi i stället för inflation; `fin_share` hur ofta finansiell stabilitet tas upp (uppmärksamhet, inte riktning).
- **Utbudschocker**: meningar om energi, livsmedel, olja, råvaror och flaskhalsar (`supply_sentences.csv`) klassas som "se igenom" eller "agera". Lexikonet är grovt, så den primära bedömningen är handkodad efter genomläsning (`SUPPLY_VIEWS`, skala −2 se igenom … +2 agera, med citat).

Filer i `data/profiler/`: `member_meeting.csv`, `member_year.csv`, `member_period.csv`, `board_meeting.csv` (direktionens snittton per möte, för beslutsmodellen), `sentences.csv`, `supply_sentences.csv`, `dissents.csv`, `supply_views.csv`.

Kontroll: textens relativa ton har samma tecken som reservationen i 72 % av 65 fall. Måttet missar ledamöter som röstar hökaktigt utan att låta hökaktiga (Henry Ohlsson 2015–19), så läs röstning och text tillsammans.

## Beslutsmodell med ledamotsprofiler

`beslutsmodell` (ordnad logit för sänkning/oförändrat/höjning, utvärderad med expanderande fönster från 2012) läser in profilerna från `data/profiler` om de finns (`--profiler`, `--protokoll`) och lägger till variablerna i `profile_features.py`, bland annat `tone_prev`: direktionens snittton i senast *publicerade* protokoll före beslutet.

```bash
uv run riksbank-protokoll --out data/protokoll
uv run ledamotsprofiler
uv run beslutsmodell
```

Resultat på 91 beslut 2012–2026 (log score, lägre är bättre): räntebanan 0,525 → räntebana + ton 0,500; räntebana + marknad 0,471 → räntebana + marknad + ton 0,460. Tonen höjer andelen rätt förutsagda ränteändringar från 59 % till 72 %, men ger några fler falsklarm, och förbättringen är inte statistiskt säker (t ≈ 0,6–1,2). Sammansättning, reservationer och syn på utbudschocker tillför inget.

Stora KPIF-överraskningar (`surprise_big` i `features.py`): bara den del av överraskningen mot Riksbankens månadsbana som ligger utanför ±0,3 procentenheter räknas. Räntebana + marknad + ton + stor överraskning ger log score 0,433 (mot 0,460) och träffar alla 15 beslut 2021–2023, bland annat höjningen i april 2022. Utanför 2021–2023 är skillnaden försumbar (0,480 mot 0,484). Med dödzon 0,2 blir resultatet nästan detsamma, med 0,5 sämre. Utvärderingen sparas även separat för 2021–2023 och övriga år (`score_2021_2023.csv`, `score_Utom.csv`).
