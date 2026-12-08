"""Hämtar Riksbankens penningpolitiska protokoll (2010 och framåt) och delar upp texten per talare.

Källor
------
* 2017 och framåt: riksbank.se, listsidan
  https://www.riksbank.se/sv/press-och-publicerat/dagordningar-och-protokoll/penningpolitiska-protokoll/?year=<år>&page=<n>
  med PDF:er under /globalassets/media/dagordningar--protokoll/protokoll/penningpolitiskt/svenska/<år>/.
* 2010-2016: Riksbankens webbarkiv
  https://archive.riksbank.se/sv/Webbarkiv/Publicerat/Penningpolitiska-protokoll/<år>/index.html
  (en undersida per möte som länkar till PDF:en under /Documents/Protokoll/Penningpolitiskt/<år>/).
  Före 2015 heter de "Penningpolitiskt protokoll från direktionens sammanträde den ...".

Utdata (i --out, standard data/protokoll)
-----------------------------------------
* pdf/<id>.pdf           - originalen (hämtas bara en gång)
* text/<id>.txt          - hela texten
* meetings.csv           - en rad per möte: id, mötesdatum, publiceringsdatum, titel, extrainsatt, källa, url
* statements.csv         - en rad per inlägg: möte, ordning, paragraf (§), talare, titel, text
* speakers.csv           - antal inlägg och ord per talare och år (för kontroll)

Kör:  python -m riksbanksanalys.protocols --out data/protokoll
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import html
import io
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

NEW_SITE = "https://www.riksbank.se"
NEW_LIST = NEW_SITE + "/sv/press-och-publicerat/dagordningar-och-protokoll/penningpolitiska-protokoll/"
ARCHIVE = "https://archive.riksbank.se"
ARCHIVE_INDEX = ARCHIVE + "/sv/Webbarkiv/Publicerat/Penningpolitiska-protokoll/index.html"
# Katalognamnen i arkivet är inte alltid bara årtalet (t.ex. 20131, 20151).
ARCHIVE_YEAR_DIRS = {
    2010: "2010", 2011: "2011", 2012: "2012", 2013: "20131",
    2014: "2014", 2015: "20151", 2016: "2016",
}
FIRST_NEW_SITE_YEAR = 2017

USER_AGENT = "Mozilla/5.0 (riksbanksanalys/0.1; python urllib)"

MONTHS = {
    "januari": 1, "februari": 2, "mars": 3, "april": 4, "maj": 5, "juni": 6,
    "juli": 7, "augusti": 8, "september": 9, "oktober": 10, "november": 11, "december": 12,
}

# Direktionsledamöter 2010- med stavningsvarianter -> kanoniskt namn.
# Okända namn som matchar titelmönstret behålls som de står och listas i speakers.csv.
BOARD_MEMBERS = {
    "Stefan Ingves": ["Stefan Ingves"],
    "Svante Öberg": ["Svante Öberg"],
    "Lars E.O. Svensson": ["Lars E.O. Svensson", "Lars E. O. Svensson", "Lars Svensson"],
    "Barbro Wickman-Parak": ["Barbro Wickman-Parak", "Barbro Wickman- Parak", "Barbro Wickman Parak"],
    "Karolina Ekholm": ["Karolina Ekholm"],
    "Lars Nyberg": ["Lars Nyberg"],
    "Kerstin af Jochnick": ["Kerstin af Jochnick"],
    "Per Jansson": ["Per Jansson"],
    "Cecilia Skingsley": ["Cecilia Skingsley"],
    "Martin Flodén": ["Martin Flodén", "Martin Floden"],
    "Henry Ohlsson": ["Henry Ohlsson", "Henry Ohls"],  # "Ohls son" i en PDF från 2017
    "Anna Breman": ["Anna Breman"],
    "Erik Thedéen": ["Erik Thedéen", "Erik Thedeen"],
    "Aino Bunge": ["Aino Bunge"],
    "Anna Seim": ["Anna Seim"],
    "Göran Hjelm": ["Göran Hjelm"],
}
_ALIAS = {re.sub(r"\s+", " ", a).lower(): canon for canon, al in BOARD_MEMBERS.items() for a in al}

# 2010-2011 skrivs ibland "Vice Riksbankschef" med stort R.
TITLE_RE = r"([Ff]örste vice [Rr]iksbankschef(?:en)?|[Vv]ice [Rr]iksbankschef(?:en)?|[Rr]iksbankschef(?:en)?|[Ll]edamot(?:en)?)"
_NAME_TOKEN = r"[A-ZÅÄÖÉÜ][a-zåäöéüA-ZÅÄÖ]+(?:-\s?[A-ZÅÄÖ][a-zåäöéü]+)?"
NAME_RE = (
    rf"{_NAME_TOKEN}"
    r"(?:\s+(?:[A-ZÅÄÖ]\.\s?(?:[A-ZÅÄÖ]\.)?|af|von|de))?"
    rf"\s+{_NAME_TOKEN}"
)
# Ett nytt inlägg börjar med titel (stor bokstav, eller efter "Även") + namn, följt av
#   * ett gement ord (verb):  "Vice riksbankschef Per Jansson inledde ..."   (2010-2017)
#   * kolon:                  "Vice riksbankschef Martin Flodén:"            (2018-2023)
#   * radslut (rubrikrad):    "Vice riksbankschef Aino Bunge" + ny rad       (2024-), se _mark_headings
# Mitt i en mening skrivs titeln med liten bokstav, och i närvarolistor följs namnet inte av
# ett verb eller kolon, så båda faller bort.
TURN_RE = re.compile(
    rf"(?:\bÄven\s+|\b(?=[A-ZÅÄÖ])){TITLE_RE}\s+({NAME_RE})(?=\s*:|\s*,?\s+[a-zåäö])"
)
HEADING_RE = re.compile(rf"^(?=[A-ZÅÄÖ]){TITLE_RE}\s+({NAME_RE})\s*$", re.M)
# Paragrafrubrik på egen rad, t.ex. "§ 3. Penningpolitisk diskussion", "§3b Det ekonomiska läget".
# Hänvisningar mitt i text ("(§1–3a)") räknas inte.
SECTION_LINE_RE = re.compile(r"^§\s?(\d{1,2}[a-z]?)(?![\w])\.?\s*(.*)$", re.M)
_SEC = "\x01"


# --------------------------------------------------------------------------- HTTP

def _get(url: str, *, retries: int = 4, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    last: Exception | None = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise
            last = e
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
        time.sleep(2 ** attempt * 2)
    raise RuntimeError(f"Kunde inte hämta {url}: {last}")


def _get_text(url: str) -> str:
    return _get(url).decode("utf-8", errors="replace")


# --------------------------------------------------------------------------- Upptäckt

@dataclass
class Protocol:
    title: str
    pdf_url: str
    source: str                      # "riksbank.se" eller "arkiv"
    page_url: str = ""
    published: str = ""              # ISO-datum om känt
    meeting_date: str = ""           # ISO-datum
    extra: bool = False              # extrainsatt möte
    id: str = ""
    n_pages: int = 0
    n_chars: int = 0
    n_statements: int = 0
    notes: str = field(default="")


_A_RE = re.compile(r"<a\b[^>]*href=\"([^\"]+)\"[^>]*>(.*?)</a>", re.S | re.I)


def _links(page: str, base: str) -> list[tuple[str, str]]:
    out = []
    for href, inner in _A_RE.findall(page):
        text = html.unescape(re.sub(r"<[^>]+>", " ", inner))
        text = re.sub(r"\s+", " ", text).strip()
        out.append((urllib.parse.urljoin(base, html.unescape(href)), text))
    return out


def parse_new_site_list(page: str, base: str = NEW_LIST) -> list[Protocol]:
    """Plockar ut svenska protokoll-PDF:er från en listsida på riksbank.se."""
    found = []
    for url, text in _links(page, base):
        low = url.lower()
        # De flesta slutar på .pdf, men några (t.ex. februari 2018) är en katalog-URL som ger en PDF.
        if "/protokoll/penningpolitiskt/" not in low or not (low.endswith(".pdf") or "/svenska/" in low):
            continue
        if "/engelska/" in low or "/english/" in low:
            continue
        # Länktexten innehåller ofta datum + titel + filstorlek; titeln börjar med "Protokoll"/"Penningpolitiskt".
        m = re.search(r"((?:Protokoll|Penningpolitiskt protokoll)\b.*?)(?:\s+\(?\d+[,.]\d+\s*[kM]B\)?|$)", text)
        title = m.group(1).strip() if m else text
        title = re.sub(r"\s+pdf\b.*$", "", title, flags=re.I).strip()
        pub = re.search(r"(\d{4}-\d{2}-\d{2})", text)
        found.append(Protocol(title=title, pdf_url=url, source="riksbank.se",
                              page_url=base, published=pub.group(1) if pub else ""))
    return found


def discover_new_site(years: list[int], sleep: float = 1.0) -> list[Protocol]:
    out: dict[str, Protocol] = {}
    for year in years:
        for page_no in range(1, 20):
            url = f"{NEW_LIST}?year={year}&page={page_no}"
            items = parse_new_site_list(_get_text(url), url)
            new = [p for p in items if p.pdf_url not in out]
            for p in new:
                out[p.pdf_url] = p
            print(f"  riksbank.se {year} sida {page_no}: {len(items)} länkar, {len(new)} nya", file=sys.stderr)
            if not new:
                break
            time.sleep(sleep)
    return list(out.values())


def parse_archive_year(page: str, base: str, year_dir: str) -> tuple[list[tuple[str, str]], list[Protocol]]:
    """Returnerar (mötessidor, direkta PDF-länkar) från en årssida i arkivet."""
    pages, pdfs = [], []
    marker = f"/Penningpolitiska-protokoll/{year_dir}/".lower()
    for url, text in _links(page, base):
        low = url.lower()
        if low.endswith(".pdf") and "/protokoll/penningpolitiskt/" in low and "_sve" in low:
            pdfs.append(Protocol(title=text, pdf_url=url, source="arkiv", page_url=base))
        elif marker in low and low.endswith("/index.html") and not low.endswith(marker + "index.html"):
            if re.search(r"protokoll", text, re.I):
                pages.append((url, text))
    # Unika i ordning
    seen, uniq = set(), []
    for u, t in pages:
        if u not in seen:
            seen.add(u)
            uniq.append((u, t))
    return uniq, pdfs


def parse_archive_meeting(page: str, base: str) -> tuple[str | None, str]:
    """Returnerar (PDF-url för svenska protokollet, publiceringsdatum) från en mötessida i arkivet."""
    cands = [u for u, _ in _links(page, base) if u.lower().endswith(".pdf")]
    pick = None
    for u in cands:
        low = u.lower()
        if "/protokoll/" in low and "_eng" not in low and "/english/" not in low:
            pick = u
            break
    if pick is None and cands:
        pick = cands[0]
    pub = re.search(r"Publicerad[^0-9]{0,40}(\d{4}-\d{2}-\d{2})", re.sub(r"<[^>]+>", " ", page))
    return pick, pub.group(1) if pub else ""


def discover_archive(years: list[int], sleep: float = 1.0) -> list[Protocol]:
    out: dict[str, Protocol] = {}
    for year in years:
        ydir = ARCHIVE_YEAR_DIRS.get(year, str(year))
        url = f"{ARCHIVE}/sv/Webbarkiv/Publicerat/Penningpolitiska-protokoll/{ydir}/index.html"
        pages, pdfs = parse_archive_year(_get_text(url), url, ydir)
        print(f"  arkiv {year}: {len(pages)} mötessidor, {len(pdfs)} direkta PDF:er", file=sys.stderr)
        for p in pdfs:
            out.setdefault(p.pdf_url, p)
        for murl, title in pages:
            time.sleep(sleep)
            try:
                pdf, pub = parse_archive_meeting(_get_text(murl), murl)
            except Exception as e:  # noqa: BLE001
                print(f"    VARNING: {murl}: {e}", file=sys.stderr)
                continue
            if not pdf:
                print(f"    VARNING: ingen PDF på {murl}", file=sys.stderr)
                continue
            out.setdefault(pdf, Protocol(title=title, pdf_url=pdf, source="arkiv",
                                         page_url=murl, published=pub))
    return list(out.values())


# --------------------------------------------------------------------------- Datum och id

def _filename(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[-1]


def date_from_title_no_year(title: str, url: str) -> str:
    """"Protokoll från det penningpolitiska mötet 16 april" (2013): året tas ur URL:en."""
    m = re.search(r"(\d{1,2})\s+(" + "|".join(MONTHS) + r")\b(?!\s+\d{4})", title, re.I)
    y = re.search(r"/(20\d\d)\d?/", url)
    if m and y:
        try:
            return dt.date(int(y.group(1)), MONTHS[m.group(2).lower()], int(m.group(1))).isoformat()
        except ValueError:
            return ""
    return ""


def date_from_title(title: str) -> str:
    m = re.search(r"(\d{1,2})\s+(" + "|".join(MONTHS) + r")\s+(\d{4})", title, re.I)
    if m:
        return dt.date(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1))).isoformat()
    return ""


def date_from_filename(url: str) -> str:
    name = _filename(url)
    m = re.search(r"_(\d{2})(\d{2})(\d{2})_", name)
    if m:
        try:
            return dt.date(2000 + int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return ""
    d = date_from_title(name.replace("-", " "))
    return d


def date_from_text(text: str) -> str:
    head = text[:3000]
    m = re.search(r"(?:DATUM|Datum|Sammanträdesdag|Mötesdatum)[:\s]+(\d{4}-\d{2}-\d{2})", head)
    if m:
        return m.group(1)
    return date_from_title(head)


def assign_ids(protos: list[Protocol]) -> None:
    protos.sort(key=lambda p: (p.meeting_date or "9999", p.pdf_url))
    counts: Counter[str] = Counter()
    for p in protos:
        base = p.meeting_date or "okant-" + re.sub(r"\W+", "-", _filename(p.pdf_url))[:40]
        counts[base] += 1
        p.id = base if counts[base] == 1 else f"{base}_{counts[base]}"


# --------------------------------------------------------------------------- Text

def pdf_to_text(data: bytes) -> tuple[str, int]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = [(pg.extract_text() or "") for pg in reader.pages]
    return "\n\f\n".join(pages), len(pages)


def clean_text(raw: str) -> str:
    """Tar bort sidhuvud/sidfot och sätter ihop avstavade ord. Behåller radbrytningar."""
    lines = []
    for line in raw.splitlines():
        s = line.strip()
        if not s or s == "\f":
            lines.append("")
            continue
        if re.fullmatch(r"(Sida\s*)?\d{1,3}(\s*\(\d{1,3}\))?|(\d{1,3}\s*)?\[\d{1,3}\]", s):
            continue
        if re.fullmatch(r"(PENNINGPOLITISKT PROTOKOLL|SVERIGES RIKSBANK)[\s\dA-ZÅÄÖ\-:]*", s):
            continue
        lines.append(s)
    text = "\n".join(lines)
    # avstavning vid radslut: "penning-\npolitiska" -> "penningpolitiska", men "Wickman-\nParak" behålls med bindestreck
    text = re.sub(r"([a-zåäö])-\n([a-zåäö])", r"\1\2", text)
    text = re.sub(r"([A-ZÅÄÖa-zåäö])-\n([A-ZÅÄÖ])", r"\1-\2", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def canonical_name(name: str) -> str:
    key = re.sub(r"\s+", " ", name).strip().lower()
    key = re.sub(r"-\s+", "-", key)
    return _ALIAS.get(key, re.sub(r"-\s+", "-", re.sub(r"\s+", " ", name).strip()))


@dataclass
class Statement:
    meeting_id: str
    meeting_date: str
    order: int
    section: str
    section_title: str
    speaker: str
    speaker_title: str
    n_words: int
    text: str


def split_statements(text: str, meeting_id: str = "", meeting_date: str = "") -> list[Statement]:
    """Delar upp protokollet i inlägg.

    Ett inlägg börjar när en mening inleds med titel + namn ("Vice riksbankschef Per Jansson
    inledde ...", "Vice riksbankschef Martin Flodén:" eller en rubrikrad med bara titel + namn)
    och pågår till nästa inlägg eller nästa paragrafrubrik (§). Text utan talare (inledning,
    föredragningar, beslut) får talare "". section/section_title är paragrafen inlägget står i.
    """
    marked = SECTION_LINE_RE.sub(lambda m: _SEC + m.group(0), _mark_headings(text))
    flat = _flat(marked)
    titles = [(m.group(1), m.group(2).strip()) for m in SECTION_LINE_RE.finditer(text)]
    sec_pos = [i for i, ch in enumerate(flat) if ch == _SEC]
    sections = list(zip(sec_pos, titles))

    def section_at(pos: int) -> tuple[str, str]:
        cur = ("", "")
        for start, sec in sections:
            if start > pos:
                break
            cur = sec
        return cur

    bounds = [(0, "", "")] + [(start, "", "") for start in sec_pos]
    bounds += [(m.start(), canonical_name(m.group(2)), m.group(1)) for m in TURN_RE.finditer(flat)]
    bounds.sort(key=lambda b: b[0])

    out: list[Statement] = []
    for i, (pos, name, title) in enumerate(bounds):
        end = bounds[i + 1][0] if i + 1 < len(bounds) else len(flat)
        chunk = flat[pos:end].replace(_SEC, "").strip()
        if not chunk:
            continue
        num, sec_title = section_at(pos)
        if not name and SECTION_LINE_RE.fullmatch(chunk) and chunk.endswith(sec_title):
            continue  # bara rubriken, inlägget börjar direkt efter
        out.append(Statement(meeting_id, meeting_date, len(out), num, sec_title, name,
                             _title_norm(title), len(chunk.split()), chunk))
    return out


def _mark_headings(text: str) -> str:
    """Lägger till kolon efter talarrubriker på egen rad (formatet från 2024).

    Gäller bara efter första §, så att närvarolistan inte räknas, och bara när nästa
    icke-tomma rad är löptext (stor bokstav, inte en ny titel eller §).
    """
    first = SECTION_LINE_RE.search(text)
    if not first:
        return text
    lines = text[first.start():].split("\n")
    for i, line in enumerate(lines):
        if not HEADING_RE.fullmatch(line.strip()):
            continue
        nxt = next((ln.strip() for ln in lines[i + 1:] if ln.strip()), "")
        if nxt[:1].isupper() and not nxt.startswith("§") and not re.match(TITLE_RE, nxt):
            lines[i] = line.rstrip() + ":"
    return text[:first.start()] + "\n".join(lines)


def _title_norm(t: str) -> str:
    t = t.lower()
    if t.startswith("förste vice"):
        return "Förste vice riksbankschef"
    if t.startswith("vice"):
        return "Vice riksbankschef"
    if t.startswith("riksbankschef"):
        return "Riksbankschef"
    if t.startswith("ledamot"):
        return "Ledamot"
    return ""


# --------------------------------------------------------------------------- Huvudflöde

def _cache_path(pdf_dir: Path, url: str) -> Path:
    """Nedladdningen sparas under sitt ursprungliga filnamn så att en ny körning inte hämtar om den."""
    name = re.sub(r"[^\w.\-]", "_", _filename(url))
    return pdf_dir / "_original" / (name if name.lower().endswith(".pdf") else name + ".pdf")


def _write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def run(outdir: Path, start_year: int, end_year: int, sleep: float) -> int:
    pdf_dir, txt_dir = outdir / "pdf", outdir / "text"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    txt_dir.mkdir(parents=True, exist_ok=True)

    arch_years = [y for y in range(start_year, end_year + 1) if y < FIRST_NEW_SITE_YEAR]
    new_years = [y for y in range(max(start_year, FIRST_NEW_SITE_YEAR), end_year + 1)]
    print("Letar efter protokoll ...", file=sys.stderr)
    protos = discover_archive(arch_years, sleep) + discover_new_site(new_years, sleep)
    # Samma PDF kan dyka upp i båda källorna.
    uniq: dict[str, Protocol] = {}
    for p in protos:
        uniq.setdefault(_filename(p.pdf_url).lower().removesuffix(".pdf"), p)
    protos = list(uniq.values())
    print(f"Hittade {len(protos)} protokoll", file=sys.stderr)

    texts: dict[str, str] = {}
    for p in protos:
        p.extra = bool(re.search(r"extra", p.title + p.pdf_url, re.I))
        # Filnamnens datum är ibland publiceringsdagen (t.ex. 2013), så titeln går först.
        p.meeting_date = (date_from_title(p.title) or date_from_title_no_year(p.title, p.pdf_url)
                          or date_from_filename(p.pdf_url))
        cache = _cache_path(pdf_dir, p.pdf_url)
        if not cache.exists():
            cache.parent.mkdir(exist_ok=True)
            try:
                cache.write_bytes(_get(p.pdf_url))
            except Exception as e:  # noqa: BLE001
                p.notes = f"nedladdning misslyckades: {e}"
                print(f"  VARNING: {p.pdf_url}: {e}", file=sys.stderr)
                continue
            time.sleep(sleep)
        try:
            raw, p.n_pages = pdf_to_text(cache.read_bytes())
        except Exception as e:  # noqa: BLE001
            p.notes = f"textutvinning misslyckades: {e}"
            continue
        text = clean_text(raw)
        if not p.meeting_date:
            p.meeting_date = date_from_text(text)
            if p.meeting_date:
                p.notes = "datum från PDF-texten"
        texts[p.pdf_url] = text

    assign_ids(protos)
    statements: list[Statement] = []
    for p in protos:
        if p.pdf_url not in texts:
            continue
        # pdf/<id>.pdf är en hårdlänk till originalet (ingen extra diskåtgång).
        cache = _cache_path(pdf_dir, p.pdf_url)
        target = pdf_dir / f"{p.id}.pdf"
        target.unlink(missing_ok=True)
        try:
            os.link(cache, target)
        except OSError:
            shutil.copyfile(cache, target)
        text = texts[p.pdf_url]
        p.n_chars = len(text)
        (txt_dir / f"{p.id}.txt").write_text(text, encoding="utf-8")
        st = split_statements(text, p.id, p.meeting_date)
        p.n_statements = sum(1 for s in st if s.speaker)
        statements.extend(st)

    _write_csv(outdir / "meetings.csv", [asdict(p) for p in protos],
               ["id", "meeting_date", "published", "title", "extra", "source", "n_pages", "n_chars",
                "n_statements", "pdf_url", "page_url", "notes"])
    _write_csv(outdir / "statements.csv", [asdict(s) for s in statements],
               ["meeting_id", "meeting_date", "order", "section", "section_title", "speaker", "speaker_title", "n_words", "text"])

    agg: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0, 0])
    met: dict[tuple[str, str], set] = defaultdict(set)
    for s in statements:
        if not s.speaker:
            continue
        k = (s.speaker, s.meeting_date[:4])
        agg[k][0] += 1
        agg[k][1] += s.n_words
        met[k].add(s.meeting_id)
    rows = [{"speaker": k[0], "year": k[1], "known_member": k[0] in BOARD_MEMBERS,
             "meetings": len(met[k]), "statements": v[0], "words": v[1]} for k, v in sorted(agg.items())]
    _write_csv(outdir / "speakers.csv", rows, ["speaker", "year", "known_member", "meetings", "statements", "words"])

    ok = sum(1 for p in protos if p.pdf_url in texts)
    print(f"Klart: {ok}/{len(protos)} protokoll med text, {len(statements)} inlägg -> {outdir}", file=sys.stderr)
    per_year = Counter(p.meeting_date[:4] for p in protos if p.pdf_url in texts)
    print("Per år: " + ", ".join(f"{y}: {n}" for y, n in sorted(per_year.items())), file=sys.stderr)
    return 0 if ok == len(protos) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path, default=Path("data/protokoll"))
    ap.add_argument("--start-year", type=int, default=2010)
    ap.add_argument("--end-year", type=int, default=dt.date.today().year)
    ap.add_argument("--sleep", type=float, default=1.0, help="sekunder mellan anrop")
    a = ap.parse_args(argv)
    return run(a.out, a.start_year, a.end_year, a.sleep)


if __name__ == "__main__":
    sys.exit(main())
