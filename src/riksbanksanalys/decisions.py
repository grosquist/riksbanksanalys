"""Historik över Riksbankens penningpolitiska beslut (2004-).

Källor
------
* Styrräntan per dag: Riksbankens SWEA-API, serie SECBREPOEFF
  https://api.riksbank.se/swea/v1/Observations/SECBREPOEFF/<från-datum>
  Vi sparar bara de dagar då räntan ändras (``policy_rate_changes.csv``).
  Datumet är dagen då ändringen börjar gälla, normalt en vecka efter beskedet.
* Datum för penningpolitiska besked: Riksbankens "Database for event studies of
  Swedish monetary policy" (xlsx, uppdateras vid årsskiftet). Den ger även
  marknadsreaktionen (förändring i 1- och 3-månaders OIS, 20 min efter minus 10 min
  före beskedet), som vi använder för att återskapa vad marknaden väntade sig.
* Möten efter databasens senaste uppdatering läggs in för hand i ``EXTRA_MEETINGS``
  (från Riksbankens pressmeddelanden). Uppdatera listan efter varje möte tills
  databasen har uppdaterats.

Ett *beslut* är ett ordinarie penningpolitiskt besked, eller ett extrainsatt besked
som ändrade styrräntan (``EXTRAORDINARY_RATE_DECISIONS``). Övriga extrainsatta besked
(t.ex. likviditetsåtgärder våren 2020) räknas inte som räntebeslut.

Kör:  python -m riksbanksanalys.decisions --out data/riksbank
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence

from riksbanksanalys.riksbank_forecasts import _get

SWEA_URL = "https://api.riksbank.se/swea/v1/Observations/SECBREPOEFF/{start}"
EVENT_DB_URL = (
    "https://www.riksbank.se/globalassets/media/forskning/"
    "databas---event-studies-of-swedish-monetary-policy/"
    "database-for-event-studies-of-swedish-monetary-policy.xlsx"
)

# Extrainsatta besked som ändrade styrräntan.
EXTRAORDINARY_RATE_DECISIONS = {"2008-10-08", "2015-03-18"}

# Ordinarie besked som saknas i event-databasen (senast uppdaterad 2025-12-22).
# Källa: riksbank.se, Nyheter om penningpolitik (pressmeddelanden om styrräntan).
EXTRA_MEETINGS = [
    "2025-12-18", "2026-01-29", "2026-03-19", "2026-05-07",
    "2026-06-17", "2026-08-20", "2026-09-24", "2026-11-04",
]

# Kommande ordinarie besked (Riksbankens kalender). Används för prognosen.
UPCOMING_MEETINGS = ["2026-12-16"]

# Ränteändringar ska börja gälla högst så här många dagar efter beskedet
# (längsta i historiken: 2024-12-19 -> 2025-01-08 över jul och nyår).
MAX_EFFECT_LAG_DAYS = 25


@dataclass(frozen=True)
class Announcement:
    date: str           # ISO-datum för beskedet
    time: str           # klockslag (CET)
    type: str           # "R" ordinarie, "E" extrainsatt
    ois_1m: float | None  # förändring i 1m OIS kring beskedet, procentenheter
    ois_3m: float | None


@dataclass(frozen=True)
class Decision:
    date: str
    type: str
    rate_before: float
    rate_after: float
    change: float
    direction: int          # -1 sänkning, 0 oförändrat, 1 höjning
    effective_date: str     # dagen ändringen gällde från ("" om oförändrat)
    ois_1m: float | None
    ois_3m: float | None


# ------------------------------------------------------------------ styrränta
def parse_swea(payload: list[dict]) -> list[tuple[str, float]]:
    """Dagliga observationer -> lista med (datum, ny nivå) när nivån ändras."""
    out: list[tuple[str, float]] = []
    for o in sorted(payload, key=lambda o: o["date"]):
        v = float(o["value"])
        if not out or out[-1][1] != v:
            out.append((o["date"][:10], v))
    return out


def fetch_policy_rate(start: str = "2004-01-01") -> list[tuple[str, float]]:
    return parse_swea(json.loads(_get(SWEA_URL.format(start=start))))


# --------------------------------------------------------- event-databasen
def _num(x) -> float | None:
    if x in (None, ""):
        return None
    return round(float(x), 4)


def _xl_date(x) -> str:
    if isinstance(x, (dt.datetime, dt.date)):
        return x.strftime("%Y-%m-%d")
    return (dt.date(1899, 12, 30) + dt.timedelta(days=int(float(x)))).isoformat()


def parse_event_db(data: bytes) -> list[Announcement]:
    """Läser bladet "Database": Date, Time, Type of announcement, 1m, 3m, ..."""
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    rows = list(wb["Database"].iter_rows(values_only=True))
    head = [str(c).strip() if c is not None else "" for c in rows[0]]
    for col in ("Date", "Time", "Type of announcement", "1m", "3m"):
        if col not in head:
            raise ValueError(f"Event-databasen saknar kolumnen {col!r}: {head}")
    ix = {c: head.index(c) for c in head if c}
    out: list[Announcement] = []
    for r in rows[1:]:
        if not r or r[ix["Date"]] in (None, ""):
            continue
        kind = str(r[ix["Type of announcement"]])
        if kind.startswith("Minutes"):
            continue
        typ = "R" if kind.startswith("Regular") else "E" if kind.startswith("Extraordinary") else None
        if typ is None:
            raise ValueError(f"Okänd typ av besked: {kind!r}")
        out.append(Announcement(_xl_date(r[ix["Date"]]), str(r[ix["Time"]] or "")[:5], typ,
                                _num(r[ix["1m"]]), _num(r[ix["3m"]])))
    return out


def fetch_announcements() -> list[Announcement]:
    anns = parse_event_db(_get(EVENT_DB_URL))
    known = {a.date for a in anns}
    anns += [Announcement(d, "09:30", "R", None, None) for d in EXTRA_MEETINGS if d not in known]
    return sorted(anns, key=lambda a: a.date)


# ------------------------------------------------------------------ beslut
def build_decisions(changes: Sequence[tuple[str, float]],
                    announcements: Iterable[Announcement]) -> list[Decision]:
    """Knyt varje ränteändring till det senaste beslutet före ikraftträdandet."""
    anns = sorted((a for a in announcements
                   if a.type == "R" or a.date in EXTRAORDINARY_RATE_DECISIONS),
                  key=lambda a: a.date)
    if not anns:
        return []
    changes = sorted(changes)
    eff_by_ann: dict[str, tuple[str, float]] = {}
    for i, (eff, level) in enumerate(changes):
        if i == 0 or eff < anns[0].date:
            continue  # startnivå eller ändring före första beskedet i datat
        prior = [a for a in anns if a.date < eff]
        a = prior[-1]
        lag = (dt.date.fromisoformat(eff) - dt.date.fromisoformat(a.date)).days
        if lag > MAX_EFFECT_LAG_DAYS:
            raise ValueError(f"Ränteändringen {eff} saknar beslut inom {MAX_EFFECT_LAG_DAYS} dagar "
                             f"(senaste beslut {a.date}). Lägg till mötet i EXTRA_MEETINGS.")
        if a.date in eff_by_ann:
            raise ValueError(f"Två ränteändringar knyts till beslutet {a.date}")
        eff_by_ann[a.date] = (eff, level)

    def level_on(day: str) -> float:
        lvl = None
        for d, v in changes:
            if d <= day:
                lvl = v
        if lvl is None:
            raise ValueError(f"Ingen styrränta känd {day}")
        return lvl

    out: list[Decision] = []
    for a in anns:
        if a.date < changes[0][0]:
            continue
        before = level_on(a.date)
        eff, after = eff_by_ann.get(a.date, ("", before))
        ch = round(after - before, 4)
        out.append(Decision(a.date, a.type, before, after, ch, (ch > 0) - (ch < 0), eff,
                            a.ois_1m, a.ois_3m))
    return out


# --------------------------------------------------------------------- I/O
def write_csv(path: Path, rows: list) -> None:
    rows = [asdict(r) if not isinstance(r, dict) else r for r in rows]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def read_changes(path: Path) -> list[tuple[str, float]]:
    with path.open(encoding="utf-8") as fh:
        return [(r["date"], float(r["value"])) for r in csv.DictReader(fh)]


def read_announcements(path: Path) -> list[Announcement]:
    with path.open(encoding="utf-8") as fh:
        return [Announcement(r["date"], r["time"], r["type"], _num(r["ois_1m"]), _num(r["ois_3m"]))
                for r in csv.DictReader(fh)]


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Hämta Riksbankens beslutshistorik (styrränta och besked)")
    p.add_argument("--out", type=Path, default=Path("data/riksbank"))
    p.add_argument("--offline", action="store_true",
                   help="bygg decisions.csv från redan sparade policy_rate_changes.csv och announcements.csv")
    a = p.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    if a.offline:
        changes = read_changes(a.out / "policy_rate_changes.csv")
        anns = read_announcements(a.out / "announcements.csv")
    else:
        print("Hämtar styrräntan (SWEA) ...", file=sys.stderr)
        changes = fetch_policy_rate()
        print("Hämtar event-databasen ...", file=sys.stderr)
        anns = fetch_announcements()
        write_csv(a.out / "policy_rate_changes.csv", [{"date": d, "value": v} for d, v in changes])
        write_csv(a.out / "announcements.csv", anns)
    decisions = build_decisions(changes, anns)
    write_csv(a.out / "decisions.csv", decisions)
    n = {k: sum(d.direction == k for d in decisions) for k in (-1, 0, 1)}
    print(f"{len(decisions)} beslut {decisions[0].date}–{decisions[-1].date}: "
          f"{n[1]} höjningar, {n[0]} oförändrat, {n[-1]} sänkningar", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
