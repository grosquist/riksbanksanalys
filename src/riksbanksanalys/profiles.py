"""Profiler per direktionsledamot ur de penningpolitiska protokollen (2010-).

Bygger på statements.csv från riksbank-protokoll och mäter tre saker per ledamot,
möte och år:

1. **Röstning (reservationer).** Varje formell reservation 2010-2026 är genomläst och
   kodad för hand i ``DISSENTS``: riktning (+1 = ville ha stramare politik, -1 = mer
   expansiv) och instrument (ränta/räntebana eller balansräkning). Det är den
   hårdaste signalen men finns bara när någon faktiskt reserverat sig.

2. **Hök/duva-ton och avvägning inflation mot resursutnyttjande (text).**
   Meningarna i varje inlägg klassas med ett svenskt ordlexikon i samma anda som
   Apel & Blix Grimaldi (2012, Riksbank WP 260): ett ekonomiskt begrepp
   (inflation, löner, resursutnyttjande, tillväxt ...) i samma sats som ett
   riktningsord (högre/stigande respektive lägre/svagare) ger en hök- eller
   duvträff; arbetslöshet har omvänt tecken. Uttalade räntepreferenser ("höja
   räntan", "lägre räntebana", "mer expansiv") väger dubbelt. Tonen mäts både
   absolut och *relativt mötets genomsnitt*, så att konjunkturläget tas bort och
   bara skillnaden mellan ledamöterna blir kvar.
   Avvägningen mäts som hur stor andel av ledamotens meningar om målvariabler som
   handlar om real ekonomi (resursutnyttjande, arbetslöshet, BNP ...) jämfört med
   inflation, samt hur ofta finansiell stabilitet (skulder, bostadspriser) tas upp.

3. **Utbudschocker.** Meningar om energi, el, livsmedel, olja, råvaror,
   flaskhalsar och utbudsstörningar klassas som "se igenom" (tillfällig,
   övergående, bortse från ...) eller "agera" (andrahandseffekter, spridning,
   inflationsförväntningar, prissättningsbeteende, "kan inte bortse" ...).
   Negationer ("inte tillfällig", "kan inte se igenom") vänds till "agera".

Lexikonmetoden är grov på enskilda meningar men fungerar på aggregerad nivå; den
valideras mot reservationerna (se ``validate``). Utdragen i ``supply_sentences.csv``
är till för att läsa själv.

Utdata (i --out, standard data/profiler):
* sentences.csv          - alla klassade meningar (ledamot, möte, kategori, träffar)
* member_meeting.csv     - per ledamot och möte: ton, relativ ton, fokus, utbud, reservation
* member_year.csv        - samma aggregerat per ledamot och år
* member_period.csv      - per ledamot och period (2010-14, 2015-19, 2020-21, 2022-23, 2024-)
* board_meeting.csv      - per möte: direktionens snittton och spridning (för beslutsmodellen)
* supply_sentences.csv   - meningar om utbudschocker med stans, för genomläsning
* dissents.csv           - de handkodade reservationerna
* supply_views.csv       - handkodad syn på utbudschocker per ledamot, med citat

Kör:  uv run ledamotsprofiler --protokoll data/protokoll --out data/profiler
"""
from __future__ import annotations

import argparse
import csv
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

csv.field_size_limit(10**8)

# ---------------------------------------------------------------------------
# 1. Reservationer, genomlästa och kodade för hand ur §-besluten.
#    direction: +1 stramare än majoriteten, -1 mer expansiv. instrument: rate/bs/fx.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Dissent:
    meeting_id: str
    member: str
    direction: int
    instrument: str
    note: str


_D = Dissent
DISSENTS: list[Dissent] = [
    _D("2010-02-10", "Lars E.O. Svensson", -1, "rate", "ville sänka till 0 % och lägre bana"),
    _D("2010-04-19", "Lars E.O. Svensson", -1, "rate", "lägre räntebana"),
    _D("2010-06-30", "Lars E.O. Svensson", -1, "rate", "mot höjning, lägre bana"),
    _D("2010-06-30", "Karolina Ekholm", -1, "rate", "mot höjning (osäkerhet euroområdet, lågt inflationstryck)"),
    _D("2010-09-01", "Lars E.O. Svensson", -1, "rate", "mot höjning till 0,75 %"),
    _D("2010-09-01", "Karolina Ekholm", -1, "rate", "flackare räntebana"),
    _D("2010-10-25", "Lars E.O. Svensson", -1, "rate", "mot höjning, lägre bana"),
    _D("2010-10-25", "Karolina Ekholm", -1, "rate", "mot höjning, lägre bana"),
    _D("2010-12-14", "Lars E.O. Svensson", -1, "rate", "mot höjning, lägre bana"),
    _D("2010-12-14", "Karolina Ekholm", -1, "rate", "mot höjning, lägre bana"),
    _D("2011-02-14", "Lars E.O. Svensson", -1, "rate", "mot höjning, lägre bana"),
    _D("2011-02-14", "Karolina Ekholm", -1, "rate", "mot höjning, lägre bana"),
    _D("2011-04-19", "Lars E.O. Svensson", -1, "rate", "mot höjning, lägre bana"),
    _D("2011-04-19", "Karolina Ekholm", -1, "rate", "mot höjning, lägre bana"),
    _D("2011-07-04", "Lars E.O. Svensson", -1, "rate", "mot höjning, lägre bana"),
    _D("2011-07-04", "Karolina Ekholm", -1, "rate", "mot höjning, lägre bana"),
    _D("2011-09-06", "Lars E.O. Svensson", -1, "rate", "lägre räntebana"),
    _D("2011-09-06", "Karolina Ekholm", -1, "rate", "lägre räntebana"),
    _D("2011-10-26", "Lars E.O. Svensson", -1, "rate", "ville sänka"),
    _D("2011-10-26", "Karolina Ekholm", -1, "rate", "ville sänka"),
    _D("2011-12-19", "Lars E.O. Svensson", -1, "rate", "ville sänka mer (till 1,5 %)"),
    _D("2011-12-19", "Karolina Ekholm", -1, "rate", "ville sänka mer (till 1,5 %)"),
    _D("2012-02-15", "Lars E.O. Svensson", -1, "rate", "ville sänka mer"),
    _D("2012-02-15", "Karolina Ekholm", -1, "rate", "ville sänka mer"),
    _D("2012-04-17", "Lars E.O. Svensson", -1, "rate", "ville sänka"),
    _D("2012-04-17", "Karolina Ekholm", -1, "rate", "ville sänka"),
    _D("2012-07-03", "Lars E.O. Svensson", -1, "rate", "ville sänka"),
    _D("2012-07-03", "Karolina Ekholm", -1, "rate", "ville sänka"),
    _D("2012-09-05", "Lars E.O. Svensson", -1, "rate", "ville sänka"),
    _D("2012-09-05", "Karolina Ekholm", -1, "rate", "lägre bana"),
    _D("2012-10-24", "Lars E.O. Svensson", -1, "rate", "ville sänka"),
    _D("2012-10-24", "Karolina Ekholm", -1, "rate", "ville sänka"),
    _D("2012-12-17", "Lars E.O. Svensson", -1, "rate", "ville sänka mer"),
    _D("2012-12-17", "Karolina Ekholm", -1, "rate", "lägre bana"),
    _D("2013-02-12", "Lars E.O. Svensson", -1, "rate", "ville sänka"),
    _D("2013-02-12", "Karolina Ekholm", -1, "rate", "ville sänka"),
    _D("2013-04-16", "Lars E.O. Svensson", -1, "rate", "ville sänka"),
    _D("2013-04-16", "Karolina Ekholm", -1, "rate", "ville sänka"),
    _D("2013-07-02", "Karolina Ekholm", -1, "rate", "ville sänka"),
    _D("2013-07-02", "Martin Flodén", -1, "rate", "ville sänka"),
    _D("2013-09-04", "Karolina Ekholm", -1, "rate", "ville sänka"),
    _D("2013-09-04", "Martin Flodén", -1, "rate", "ville sänka"),
    _D("2013-10-23", "Karolina Ekholm", -1, "rate", "ville sänka"),
    _D("2013-10-23", "Martin Flodén", -1, "rate", "ville sänka"),
    _D("2014-04-08", "Karolina Ekholm", -1, "rate", "ville sänka"),
    _D("2014-04-08", "Martin Flodén", -1, "rate", "ville sänka"),
    _D("2014-07-02", "Stefan Ingves", 1, "rate", "ville bara sänka till 0,5 % (hushållens skulder)"),
    _D("2014-07-02", "Kerstin af Jochnick", 1, "rate", "ville bara sänka till 0,5 % (hushållens skulder)"),
    _D("2015-02-11", "Martin Flodén", 1, "bs", "mot att börja köpa statsobligationer"),
    _D("2015-07-01", "Henry Ohlsson", 1, "rate", "mot sänkning, räckte med obligationsköp"),
    _D("2016-01-04", "Martin Flodén", 0, "fx", "mot mandat för valutainterventioner"),
    _D("2016-02-10", "Henry Ohlsson", 1, "rate", "mot sänkning till -0,50 %"),
    _D("2016-02-10", "Martin Flodén", 1, "rate", "mot sänkning till -0,50 %"),
    _D("2016-04-20", "Cecilia Skingsley", 1, "bs", "mot utökade obligationsköp"),
    _D("2016-12-20", "Martin Flodén", 1, "bs", "mindre utökning av köpen"),
    _D("2016-12-20", "Henry Ohlsson", 1, "bs", "mot utökade köp"),
    _D("2016-12-20", "Cecilia Skingsley", 1, "bs", "mot utökade köp"),
    _D("2017-04-26", "Martin Flodén", 1, "bs", "mot utökade köp"),
    _D("2017-04-26", "Henry Ohlsson", 1, "bs", "mot utökade köp"),
    _D("2017-04-26", "Cecilia Skingsley", 1, "bs", "mot utökade köp"),
    _D("2017-12-19", "Martin Flodén", 1, "bs", "mot att redan nu besluta återinvesteringar 2019"),
    _D("2017-12-19", "Henry Ohlsson", 1, "bs", "mot att redan nu besluta återinvesteringar 2019"),
    _D("2018-02-13", "Henry Ohlsson", 1, "rate", "ville höja till -0,25 %"),
    _D("2018-04-25", "Henry Ohlsson", 1, "rate", "ville höja till -0,25 %"),
    _D("2018-07-02", "Henry Ohlsson", 1, "rate", "ville höja till -0,25 %"),
    _D("2018-07-02", "Martin Flodén", 1, "rate", "brantare bana, höjning sep/okt"),
    _D("2018-07-02", "Martin Flodén", 0, "fx", "mot förlängt valutamandat"),
    _D("2018-07-02", "Henry Ohlsson", 0, "fx", "mot förlängt valutamandat"),
    _D("2018-09-05", "Henry Ohlsson", 1, "rate", "ville höja till -0,25 %"),
    _D("2018-09-05", "Martin Flodén", 1, "rate", "bana med höjning i oktober"),
    _D("2018-10-23", "Henry Ohlsson", 1, "rate", "ville höja till -0,25 %"),
    _D("2018-10-23", "Martin Flodén", 1, "rate", "ville höja till -0,25 %"),
    _D("2018-12-19", "Per Jansson", -1, "rate", "mot höjning till -0,25 %"),
    _D("2019-04-24", "Martin Flodén", 1, "bs", "mot nya obligationsköp 2019-20"),
    _D("2019-04-24", "Henry Ohlsson", 1, "bs", "mot nya obligationsköp 2019-20"),
    _D("2019-12-18", "Anna Breman", -1, "rate", "mot höjning till 0 %"),
    _D("2019-12-18", "Per Jansson", -1, "rate", "mot höjning till 0 %"),
    _D("2020-11-25", "Anna Breman", 1, "bs", "mindre utökning av köpprogrammet"),
    _D("2020-11-25", "Martin Flodén", 1, "bs", "inget köpbelopp nu för H2 2021"),
    _D("2022-02-09", "Anna Breman", 1, "bs", "snabbare nedtrappning av köpen"),
    _D("2022-02-09", "Martin Flodén", 1, "bs", "snabbare nedtrappning av köpen"),
    _D("2022-02-09", "Henry Ohlsson", 1, "bs", "snabbare nedtrappning av köpen"),
    # Från 2023 står reservationerna i protokollsbilaga A (ej i PDF-texten); de här är
    # hämtade ur ledamöternas egna inlägg.
    _D("2023-04-25", "Anna Breman", -1, "rate", "ville höja 0,25 i stället för 0,5 pe"),
    _D("2023-04-25", "Martin Flodén", -1, "rate", "ville höja 0,25 i stället för 0,5 pe"),
    _D("2025-09-22", "Anna Seim", 1, "rate", "ville lämna räntan på 2 % (finanspolitik, utbudsrisker)"),
]

# ---------------------------------------------------------------------------
# 2. Lexikon
# ---------------------------------------------------------------------------
W = r"[a-zåäöé]*"

# Begrepp vars ökning är "hökaktig" (inflationsdrivande / pekar mot stramare politik)
UP_GOOD_NOUNS = (
    r"inflation|kpif|kpi|inflationstryck|inflationsförväntning|prisökning|priser|pristryck|"
    r"lön|kostnadstryck|efterfrågan|resursutnyttjande|tillväxt|bnp|konjunktur|"
    r"sysselsättning|bostadspris|skuld|kredit"
)
UNEMP_NOUNS = r"arbetslöshet"
UP_WORDS = (
    r"högre|hög|höga|stigande|stiger|steg|stigit|ökar|ökande|ökat|ökning|starkare|stark|starka|"
    r"snabbare|snabb|uppåt|uppgång|tilltagande|tilltar|överhettning|ansträngd|ansträngt"
)
DOWN_WORDS = (
    r"lägre|låg|låga|fallande|faller|fallit|sjunker|sjunkande|sjunkit|minskar|minskande|minskat|"
    r"svagare|svag|svaga|långsammare|långsam|nedåt|nedgång|dämpad|dämpat|dämpas|avtagande|avtar|"
    r"lediga resurser"
)
HAWK_POLICY = (
    r"\bhöj(a|er|s|t|de|ning(en|ar)? av) (reporäntan|räntan|styrräntan)|"
    r"(reporäntan|räntan|styrräntan) (bör |ska |behöver |kan )?(höjs|höjas)|räntehöjning|"
    r"stramare|åtstram|högre (räntebana|reporäntebana|ränta)|mindre expansiv|"
    r"minska (köpen|obligationsköpen|balansräkningen)|avveckl|normalisera"
)
DOVE_POLICY = (
    r"\bsänk(a|er|s|t|te|ning(en|ar)? av) (reporäntan|räntan|styrräntan)|"
    r"(reporäntan|räntan|styrräntan) (bör |ska |behöver |kan )?(sänks|sänkas)|räntesänkning|"
    r"lägre (räntebana|reporäntebana|ränta)|mer expansiv|expansivare|lättnad|"
    r"avvakta med (att höja|höjning)|utöka (köpen|obligationsköpen)|flackare"
)

INFL_TOPIC = r"\b(inflation|kpif|kpi|inflationsmål|inflationsförväntning|prisökningstakt|trovärdighet)" + W
REAL_TOPIC = (
    r"\b(resursutnyttjande|arbetslöshet|sysselsättning|arbetsmarknad|bnp|produktionsgap|"
    r"konjunktur|realekonomi|tillväxt)" + W
)
FIN_TOPIC = r"\b(skuldsättning|hushållens skulder|skuldkvot|bostadspris|finansiell(a)? stabilitet|finansiella obalanser|kreditgivning)" + W

SUPPLY = (
    r"\b(utbudschock|utbudsstörning|utbudssida|utbudsdriv|energipris|energi|elpris|el-? och|"
    r"oljepris|livsmedelspris|livsmedel|råvarupris|råvaru|flaskhals|leveransproblem|leveranskedj|"
    r"insatsvarupris|fraktkostnad|drivmedel|bränslepris)" + W
)
LOOK_THROUGH = (
    r"\b(tillfällig|övergående|bortse|se igenom|ser igenom|titta igenom|engångs|kortvarig|"
    r"inte (bör|ska|behöver) reagera|inte reagera|reagera på (den|de) direkta|direkta effekt|"
    r"kommer att avta|klinga av|klingar av|vända ner|mekanisk)" + W
)
ACT = (
    r"\b(andrahandseffekt|spridningseffekt|sprida sig|sprids|spridning|bred(d)?are|bredare|"
    r"inflationsförväntning|prissättningsbeteende|prissättning|lönebildning|trovärdighet|"
    r"bita sig fast|fastna|fäster|förankr|agera|kraftfull|beslutsam|"
    r"inte (kan|går att) (bortse|se igenom)|svår(t|are) att (bortse|se igenom))" + W
)
NEG = r"\b(inte|ej|knappast|varken|inget|ingen|inga|utan att)\b"

SKIP_SECTIONS = re.compile(r"eslut|öppnas|avslutas|dagordning|mandat", re.I)


def _rx(p: str) -> re.Pattern:
    return re.compile(p, re.I)


RX = {k: _rx(v) for k, v in {
    "hawk_policy": HAWK_POLICY, "dove_policy": DOVE_POLICY,
    "infl": INFL_TOPIC, "real": REAL_TOPIC, "fin": FIN_TOPIC,
    "supply": SUPPLY, "look": LOOK_THROUGH, "act": ACT,
}.items()}
RX_UPN = _rx(r"\b(" + UP_GOOD_NOUNS + r")" + W)
RX_UNEMP = _rx(r"\b(" + UNEMP_NOUNS + r")" + W)
RX_UP = _rx(r"\b(" + UP_WORDS + r")\b")
RX_DOWN = _rx(r"\b(" + DOWN_WORDS + r")\b")
RX_NEG = _rx(NEG)

_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-ZÅÄÖ0-9])")
_CLAUSE_SPLIT = re.compile(r",|;|:|\bmen\b|\bmedan\b|\bsamtidigt som\b|\bvilket\b", re.I)


def sentences(text: str) -> list[str]:
    # Skydda förkortningar som "E.O." och "t.ex." innan uppdelning.
    t = re.sub(r"\b([A-ZÅÄÖ])\.(?=[A-ZÅÄÖ]?\.?\s)", r"\1", text)
    t = re.sub(r"\b(t\.ex|bl\.a|dvs|m\.m|s\.k|d\.v\.s|jfr|ca|resp|kap|s)\.", lambda m: m.group(0).replace(".", ""), t)
    return [s.strip() for s in _SENT_SPLIT.split(t) if len(s.split()) >= 4]


def _neg_near(text: str, start: int, window: int = 25) -> bool:
    return bool(RX_NEG.search(text[max(0, start - window):start]))


def tone(sent: str) -> tuple[int, int]:
    """Antal hök- och duvträffar i en mening.

    Varje ekonomiskt begrepp paras ihop med närmaste riktningsord i samma sats
    (högst ~60 tecken bort). Arbetslöshet har omvänt tecken.
    """
    hawk = dove = 0
    for clause in _CLAUSE_SPLIT.split(sent):
        dirs = [(m.span(), +1) for m in RX_UP.finditer(clause)] + [(m.span(), -1) for m in RX_DOWN.finditer(clause)]
        if not dirs:
            continue
        nouns = [(m.span(), +1) for m in RX_UPN.finditer(clause)] + [(m.span(), -1) for m in RX_UNEMP.finditer(clause)]
        for (ns, ne), sign in nouns:
            gap = lambda x: x[0][0] - ne if x[0][0] >= ne else ns - x[0][1]  # noqa: E731
            best = min(dirs, key=gap)
            d = best[1]
            if gap(best) > 60:
                continue
            if sign * d > 0:
                hawk += 1
            else:
                dove += 1
    for m in RX["hawk_policy"].finditer(sent):
        if _neg_near(sent, m.start()):
            dove += 2
        else:
            hawk += 2
    for m in RX["dove_policy"].finditer(sent):
        if _neg_near(sent, m.start()):
            hawk += 2
        else:
            dove += 2
    return hawk, dove


def supply_stance(sent: str) -> tuple[int, int]:
    """(se igenom, agera) för en mening om utbudschocker."""
    look = act = 0
    for m in RX["look"].finditer(sent):
        if _neg_near(sent, m.start()):
            act += 1
        else:
            look += 1
    for m in RX["act"].finditer(sent):
        act += 1
    return look, act


def classify_statement(text: str) -> dict:
    out = dict(n_sent=0, hawk=0, dove=0, infl=0, real=0, fin=0,
               supply=0, look=0, act=0)
    rows = []
    for s in sentences(text):
        out["n_sent"] += 1
        h, d = tone(s)
        i, r, f = (bool(RX[k].search(s)) for k in ("infl", "real", "fin"))
        sup = bool(RX["supply"].search(s))
        lk = ac = 0
        if sup:
            lk, ac = supply_stance(s)
        out["hawk"] += h
        out["dove"] += d
        out["infl"] += i
        out["real"] += r
        out["fin"] += f
        out["supply"] += sup
        out["look"] += lk
        out["act"] += ac
        if h or d or i or r or f or sup:
            rows.append(dict(sentence=s, hawk=h, dove=d, infl=int(i), real=int(r), fin=int(f),
                             supply=int(sup), look=lk, act=ac))
    return out, rows


# ---------------------------------------------------------------------------
# 3b. Syn på utbudschocker, kodad för hand efter genomläsning av de ~370 meningar
#     i supply_sentences.csv som både handlar om utbudschocker och om penningpolitik.
#     score: -2 tydligt "se igenom", -1 lutar åt se igenom, 0 villkorat,
#            +1 lutar åt att agera, +2 agera. None = för lite underlag.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SupplyView:
    member: str
    score: int | None
    label: str
    summary: str
    evidence: str  # möte och kort citat


SUPPLY_VIEWS: list[SupplyView] = [
    SupplyView("Anna Breman", -2, "se igenom",
               "Konsekvent: tillfälliga utbudschocker ska inte mötas med räntan, åt båda hållen; "
               "bevakar hushållens förväntningar på mat och el och företagens asymmetriska prissättning.",
               "2020-02: 'ha is i magen ... se igenom denna typ av tillfällig utbudschock'; "
               "2022-02: 'se igenom tillfälliga svängningar i energipriser'"),
    SupplyView("Aino Bunge", -2, "se igenom",
               "Tydligast 'se igenom' bland nuvarande ledamöter: penningpolitiken ska inte 'jaga' energipriser "
               "eller agera i förebyggande syfte; blev mer vaksam på spridning hösten 2026.",
               "2024-12: 'vi kan inte \"jaga\" dem'; 2026-05: 'ganska lite att vinna på att agera i förebyggande syfte'"),
    SupplyView("Per Jansson", -1, "se igenom (villkorat på förtroendet)",
               "Principfast: meningslöst att jaga energipriser 'så länge de inte påverkar förtroendet för "
               "inflationsmålet'. 2015-16 det omvända: när förtroendet var skakigt kunde oljeprisfall motivera lättnader.",
               "2024-09: 'Att jaga kraftiga tillfälliga svängningar i energipriser med räntan är ... inte ett vettigt sätt'; "
               "2016-02: 'när ... förtroendet för inflationsmålet är skakigt kan nedgångar i oljepriset få ovanligt stora ... effekter'"),
    SupplyView("Göran Hjelm", 0, "villkorat (explicit ramverk)",
               "Mest utvecklade resonemanget: se igenom utbudsdriven inflation om förväntningarna är förankrade, "
               "lönebildning och finanspolitik inte försvårar; reagera mindre än vid efterfrågeinflation, men "
               "stora/samverkande störningar (som 2022) kräver kraftfull åtstramning.",
               "2026-05: 'styråran ... begränsa realekonomiska kostnader under restriktionen om bibehållen trovärdighet'; "
               "2026-11: 'lämpligt att inom rimliga gränser se igenom utbudsdriven inflation givet att inflationsförväntningarna är förankrade'"),
    SupplyView("Martin Flodén", 0, "villkorat (asymmetriskt efter läge)",
               "Normalt se igenom, men inte när förväntningarna redan är i fara: 2020 svårt att bortse från låga "
               "energipriser vid för låg inflation; 2018 såg energidriven inflation som skäl att strama åt; 2022 "
               "'kan vi inte bortse' när de höga priserna blev långvariga.",
               "2020-02: 'inte helt lätt att bortse från låga energipriser när inflationstrycket redan är svagt'; "
               "2022-11: 'kan vi inte bortse från deras utveckling'"),
    SupplyView("Cecilia Skingsley", 0, "villkorat (ankaret avgör)",
               "Se igenom i normallägen (Suez, flaskhalsar 2021) men bytte våren 2022 när uppgången blev bred "
               "och ankaret riskerade att släppa.",
               "2021-09: flaskhalsar 'inte något som penningpolitiken bör reagera på i nuläget'; "
               "2022-04: 'kraften i inflationsuppgången nu så pass stark att inflationsmålets roll som ankare ... kan komma i gungning'"),
    SupplyView("Erik Thedéen", 1, "agera vid varaktiga störningar",
               "Se igenom kortvariga energisvängningar, men lärdomen från 2022 är att det är 'riskfyllt' att utgå "
               "från att man kan se igenom; bedömde 2026 års krig som en varaktig störning som kan kräva höjningar.",
               "2026-03: 'riskfyllt för en centralbank att utgå från att det går att se igenom utbudsstörningar'; "
               "2026-05: 'Ju längre tid ... desto mer sannolikt ... att styrräntan behöver höjas'"),
    SupplyView("Anna Seim", 1, "lutar åt att agera (uppåtrisker)",
               "Erkänner standardreceptet men lyfter 70-talet, sårbar utbudssida och expansiv finanspolitik; "
               "reserverade sig 2025-09 mot en sänkning delvis med hänvisning till utbudsrisker.",
               "2025-11: 'expansiva finanspolitiken ... i kombination med risker på utbudssidan kan skapa ett inflationstryck'; "
               "2026-05: 'tunga skäl för att se igenom en störning som bara bedöms få tillfälliga effekter'"),
    SupplyView("Stefan Ingves", 1, "agera om förväntningarna rubbas",
               "Fokus på andrahandseffekter och förväntningar; 2015 användes oljeprisfallet som skäl för mer "
               "expansiv politik för att skydda förväntningarna.",
               "2011-07: risk för 'påtagliga andrahandseffekter'; 2015-02: 'oljeprisfallet [kan] påverka inflationsförväntningarna mer än normalt'"),
    SupplyView("Kerstin af Jochnick", 1, "agera om förväntningarna rubbas",
               "2015-16 ville motverka att låga oljepriser pressade ned förväntningarna; 2018 däremot se igenom "
               "tillfälliga energieffekter när förväntningarna var förankrade.",
               "2015-02: 'motverka att det lägre oljepriset pressar ned inflationsförväntningarna'; "
               "2018-07: 'se igenom tillfälliga effekter från energipriser'"),
    SupplyView("Karolina Ekholm", -1, "se igenom",
               "Energi- och livsmedelsdriven inflation 2010 var tillfällig och inget skäl att höja.",
               "2012-12: 'låga energipriser ... inget som penningpolitiken hade kunnat påverka'"),
    SupplyView("Lars E.O. Svensson", -1, "se igenom (prognosstyrning)",
               "Flaskhalsar och utbudsfaktorer spelar roll bara via inflationsprognosen.",
               "2011-04: flaskhalsar 'bör ... bara påverka penningpolitiken i den utsträckning de påverkar ... inflationsprognosen'"),
    SupplyView("Barbro Wickman-Parak", 1, "vaksam på flaskhalsar",
               "Såg kapacitetsbrister/flaskhalsar 2011 som skäl till vaksamhet (hökaktigt), men bortsåg från tillfälligt låga energipriser.",
               "2011-02: 'vaksam på flaskhalsar som driver upp kostnadstrycket'"),
    SupplyView("Lars Nyberg", None, "för lite underlag", "", ""),
    SupplyView("Svante Öberg", None, "för lite underlag", "", ""),
    SupplyView("Henry Ohlsson", None, "för lite underlag",
               "Tog i princip aldrig upp energi eller utbudschocker i sina inlägg.", ""),
]

# ---------------------------------------------------------------------------
# Aggregering
# ---------------------------------------------------------------------------
PERIODS = [(2010, 2014, "2010-14"), (2015, 2019, "2015-19"), (2020, 2021, "2020-21"),
           (2022, 2023, "2022-23"), (2024, 2100, "2024-")]


def period_of(year: int) -> str:
    return next(p for a, b, p in PERIODS if a <= year <= b)


def _ratio(a: float, b: float) -> float | str:
    return round((a - b) / (a + b), 4) if a + b else ""


def _share(a: float, b: float) -> float | str:
    return round(a / (a + b), 4) if a + b else ""


def load_statements(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def build(statements: list[dict]) -> dict[str, list[dict]]:
    from .protocols import BOARD_MEMBERS  # kanoniska namn

    members = set(BOARD_MEMBERS)
    mm: dict[tuple[str, str], dict] = {}
    sent_rows: list[dict] = []
    for st in statements:
        sp = st["speaker"]
        if sp not in members or SKIP_SECTIONS.search(st["section_title"] or ""):
            continue
        key = (st["meeting_id"], sp)
        agg, rows = classify_statement(st["text"])
        cur = mm.setdefault(key, dict(meeting_id=st["meeting_id"], member=sp, n_words=0, **{k: 0 for k in agg}))
        cur["n_words"] += int(st["n_words"] or 0)
        for k, v in agg.items():
            cur[k] += v
        for r in rows:
            sent_rows.append(dict(meeting_id=st["meeting_id"], member=sp, **r))

    diss = defaultdict(int)
    diss_bs = defaultdict(int)
    for d in DISSENTS:
        if d.instrument == "rate":
            diss[(d.meeting_id, d.member)] += d.direction
        elif d.instrument == "bs":
            diss_bs[(d.meeting_id, d.member)] += d.direction

    # ton per ledamot-möte, sedan relativt mötets snitt
    by_meeting = defaultdict(list)
    for (mid, sp), r in mm.items():
        r["tone"] = _ratio(r["hawk"], r["dove"])
        r["real_share"] = _share(r["real"], r["infl"])
        r["fin_share"] = round(r["fin"] / r["n_sent"], 4) if r["n_sent"] else ""
        r["supply_act"] = _ratio(r["act"], r["look"])
        r["dissent_rate"] = max(-1, min(1, diss.get((mid, sp), 0)))
        r["dissent_bs"] = max(-1, min(1, diss_bs.get((mid, sp), 0)))
        if r["tone"] != "":
            by_meeting[mid].append(r["tone"])
    board = []
    for mid, tones in sorted(by_meeting.items()):
        mean = statistics.fmean(tones)
        board.append(dict(meeting_id=mid, n_members=len(tones), board_tone=round(mean, 4),
                          tone_sd=round(statistics.pstdev(tones), 4) if len(tones) > 1 else 0.0,
                          n_dissent_dovish=sum(1 for (m, _), v in diss.items() if m == mid and v < 0),
                          n_dissent_hawkish=sum(1 for (m, _), v in diss.items() if m == mid and v > 0)))
    bmean = {b["meeting_id"]: b["board_tone"] for b in board}
    real_by_meeting = defaultdict(list)
    for (mid, sp), r in mm.items():
        if r["real_share"] != "":
            real_by_meeting[mid].append(r["real_share"])
    for (mid, sp), r in mm.items():
        r["rel_tone"] = round(r["tone"] - bmean[mid], 4) if r["tone"] != "" else ""
        rs = real_by_meeting.get(mid)
        r["rel_real_share"] = round(r["real_share"] - statistics.fmean(rs), 4) if rs and r["real_share"] != "" else ""

    member_meeting = sorted(mm.values(), key=lambda r: (r["meeting_id"], r["member"]))
    cols = ["meeting_id", "member", "n_words", "n_sent", "hawk", "dove", "tone", "rel_tone",
            "infl", "real", "real_share", "rel_real_share", "fin", "fin_share", "supply", "look", "act", "supply_act",
            "dissent_rate", "dissent_bs"]
    member_meeting = [{c: r[c] for c in cols} for r in member_meeting]

    def aggregate(key_fn, label: str) -> list[dict]:
        groups = defaultdict(list)
        for r in member_meeting:
            groups[(r["member"], key_fn(r))].append(r)
        out = []
        for (sp, k), rs in sorted(groups.items()):
            s = lambda c: sum(r[c] for r in rs)  # noqa: E731
            rel = [r["rel_tone"] for r in rs if r["rel_tone"] != ""]
            relr = [r["rel_real_share"] for r in rs if r["rel_real_share"] != ""]
            out.append({
                "member": sp, label: k, "meetings": len(rs), "n_sent": s("n_sent"),
                "tone": _ratio(s("hawk"), s("dove")),
                "rel_tone": round(statistics.fmean(rel), 4) if rel else "",
                "real_share": _share(s("real"), s("infl")),
                "rel_real_share": round(statistics.fmean(relr), 4) if relr else "",
                "fin_share": round(s("fin") / s("n_sent"), 4) if s("n_sent") else "",
                "supply_sent": s("supply"), "look": s("look"), "act": s("act"),
                "supply_act": _ratio(s("act"), s("look")),
                "dissent_dovish": sum(1 for r in rs if r["dissent_rate"] < 0),
                "dissent_hawkish": sum(1 for r in rs if r["dissent_rate"] > 0),
                "dissent_bs_hawkish": sum(1 for r in rs if r["dissent_bs"] > 0),
            })
        return out

    member_year = aggregate(lambda r: r["meeting_id"][:4], "year")
    member_period = aggregate(lambda r: period_of(int(r["meeting_id"][:4])), "period")
    member_total = aggregate(lambda r: "alla", "period")

    supply_rows = [dict(r) for r in sent_rows if r["supply"]]
    for r in supply_rows:
        r["stance"] = "agera" if r["act"] > r["look"] else "se igenom" if r["look"] > r["act"] else "neutral"

    return dict(sentences=sent_rows, member_meeting=member_meeting, member_year=member_year,
                member_period=member_period + member_total, board_meeting=board,
                supply_sentences=[{k: r[k] for k in ("meeting_id", "member", "stance", "look", "act", "sentence")}
                                  for r in supply_rows],
                dissents=[d.__dict__ for d in DISSENTS],
                supply_views=[v.__dict__ for v in SUPPLY_VIEWS])


def validate(member_meeting: list[dict]) -> dict:
    """Stämmer textens relativa ton med reservationerna? Andel rätt tecken."""
    hits = n = 0
    for r in member_meeting:
        if r["dissent_rate"] and r["rel_tone"] != "":
            n += 1
            hits += (r["rel_tone"] > 0) == (r["dissent_rate"] > 0)
    return dict(n=n, sign_agreement=round(hits / n, 3) if n else None)


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--protokoll", type=Path, default=Path("data/protokoll"))
    ap.add_argument("--out", type=Path, default=Path("data/profiler"))
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    res = build(load_statements(a.protokoll / "statements.csv"))
    for name, rows in res.items():
        write_csv(a.out / f"{name}.csv", rows)
    v = validate(res["member_meeting"])
    print(f"Skrev {len(res['member_meeting'])} ledamot-möten och {len(res['supply_sentences'])} "
          f"utbudsmeningar till {a.out}. Tonens tecken stämmer med reservationen i "
          f"{v['sign_agreement']:.0%} av {v['n']} fall.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
