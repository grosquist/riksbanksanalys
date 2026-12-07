"""Hämtning av KPI, KPIF och KPIF-XE från SCB: ordinarie release och snabb-KPI.

Resultatet är ett "långt" format med en rad per mått × release × nyckeltal ×
månad. Varje hämtning sparas som en vintage (SCB:s `updated`-tidsstämpel för
tabellen), så att vi senare kan se vad som var känt vid en viss
penningpolitisk rapport eller ett visst räntebeslut.

Källor (PxWebApi 2.0, kontrollerade 2026-12-07):

| Mått    | Ordinarie (index, mom, yoy) | Snabb-KPI (mom, yoy)                 |
|---------|-----------------------------|--------------------------------------|
| KPI     | TAB6596, från 1980M01       | TAB6445 (1 dec), TAB6394 (2 dec), från 2024M08/09 |
| KPIF    | TAB6590, från 1987M01       | samma, PrelAggr SKPI02               |
| KPIF-XE | TAB6593, från 1987M01       | samma, PrelAggr SKPI03               |
"""
from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from riksbanksanalys.scb import Dataset, Fetcher, SCBError, fetch_table, http_get

MEASURES = ("KPI", "KPIF", "KPIF_XE")
METRICS = ("index", "mom", "yoy")


@dataclass(frozen=True)
class TableSpec:
    table_id: str
    release: str  # "final" | "flash"
    # content code -> (metric, a word the SCB label must contain)
    contents: Mapping[str, tuple[str, str]]
    measure: str | None = None  # fixed measure for single-measure tables
    measure_dim: str | None = None  # dimension holding the measure, for flash
    measure_codes: Mapping[str, str] | None = None


TABLES: tuple[TableSpec, ...] = (
    TableSpec("TAB6596", "final", {
        "00000808": ("index", "fastställda"),
        "00000806": ("mom", "Månadsförändring"),
        "00000804": ("yoy", "Årsförändring"),
    }, measure="KPI"),
    TableSpec("TAB6590", "final", {
        "000007ZN": ("index", "index"),
        "000007ZO": ("mom", "månadsförändring"),
        "000007ZM": ("yoy", "12-månadsförändring"),
    }, measure="KPIF"),
    TableSpec("TAB6593", "final", {
        "000007ZW": ("index", "index"),
        "000007ZX": ("mom", "månadsförändring"),
        "000007ZV": ("yoy", "12-månadsförändring"),
    }, measure="KPIF_XE"),
    # Snabb-KPI med en decimal: samma avrundning som ordinarie publicering.
    TableSpec("TAB6445", "flash", {
        "000007PK": ("mom", "föregående månad"),
        "000007PM": ("yoy", "föregående år"),
    }, measure_dim="PrelAggr", measure_codes={"SKPI01": "KPI", "SKPI02": "KPIF", "SKPI03": "KPIF_XE"}),
    # Snabb-KPI med två decimaler: bättre för att jämföra mot prognoser.
    TableSpec("TAB6394", "flash", {
        "000007LR": ("mom", "föregående månad"),
        "000007LS": ("yoy", "föregående år"),
    }, measure_dim="PrelAggr", measure_codes={"SKPI01": "KPI", "SKPI02": "KPIF", "SKPI03": "KPIF_XE"}),
)

# Snabb-KPI-etiketterna måste känna igen rätt aggregat; skydd mot omkodning hos SCB.
_FLASH_LABEL_CHECK = {"SKPI01": "(KPI)", "SKPI02": "(KPIF)", "SKPI03": "(KPIF-XE)"}


@dataclass(frozen=True)
class Observation:
    measure: str
    release: str
    metric: str
    period: str  # YYYY-MM
    value: str  # exakt som publicerat, tom sträng om saknas
    decimals: int
    status: str
    table_id: str
    table_updated: str
    retrieved_at: str


FIELDNAMES = [f.name for f in fields(Observation)]


def _period(code: str) -> str:
    if len(code) != 7 or code[4] != "M":
        raise SCBError(f"Oväntad månadskod {code!r}")
    return f"{code[:4]}-{code[5:]}"


def _tid_code(period: str) -> str:
    return f"{period[:4]}M{period[5:7]}"


def to_observations(spec: TableSpec, ds: Dataset, retrieved_at: str) -> list[Observation]:
    contents = ds.dimensions.get("ContentsCode", {})
    for code, (_, must_contain) in spec.contents.items():
        label = contents.get(code)
        if label is None or must_contain.lower() not in label.lower():
            raise SCBError(f"{spec.table_id}: innehåll {code} har etiketten {label!r}, "
                           f"förväntade {must_contain!r}. Kontrollera mappningen.")
    if spec.measure_dim:
        for code, word in _FLASH_LABEL_CHECK.items():
            label = ds.dimensions.get(spec.measure_dim, {}).get(code, "")
            if word not in label:
                raise SCBError(f"{spec.table_id}: {code} har etiketten {label!r}, förväntade {word}")
    out = []
    for cell in ds.cells:
        cc = cell.coords["ContentsCode"]
        if cc not in spec.contents:
            continue
        metric = spec.contents[cc][0]
        measure = spec.measure or spec.measure_codes[cell.coords[spec.measure_dim]]
        decimals = ds.units.get(cc, {}).get("decimals")
        if decimals is None:
            raise SCBError(f"{spec.table_id}: saknar antal decimaler för {cc}")
        value = "" if cell.value is None else _fmt(cell.value, decimals)
        out.append(Observation(measure, spec.release, metric, _period(cell.coords["Tid"]), value,
                               decimals, cell.status or "", spec.table_id, ds.updated, retrieved_at))
    return out


def _fmt(value: Decimal, decimals: int) -> str:
    return str(value.quantize(Decimal(1).scaleb(-decimals)))


def fetch_inflation(*, since: str | None = None, fetcher: Fetcher = http_get,
                    tables: Sequence[TableSpec] = TABLES, raw_dir: Path | None = None,
                    now: datetime | None = None) -> list[Observation]:
    """Hämta alla tabeller. ``since`` är 'YYYY-MM' eller None för hela historiken."""
    retrieved_at = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    tid = f"from({_tid_code(since)})" if since else "*"
    rows: list[Observation] = []
    for spec in tables:
        selection = {"ContentsCode": list(spec.contents), "Tid": tid}
        if spec.measure_dim:
            selection[spec.measure_dim] = list(spec.measure_codes)
        ds, raw = fetch_table(spec.table_id, selection, fetcher=fetcher)
        if raw_dir is not None:
            raw_dir.mkdir(parents=True, exist_ok=True)
            stamp = ds.updated.replace(":", "").replace("-", "")
            (raw_dir / f"{spec.table_id}_{stamp}.json").write_bytes(raw)
        rows.extend(to_observations(spec, ds, retrieved_at))
    return rows


# ---------------------------------------------------------------- lagring

def read_csv(path: Path) -> list[Observation]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        return [Observation(**{**r, "decimals": int(r["decimals"])}) for r in csv.DictReader(fh)]


def write_csv(path: Path, rows: Iterable[Observation]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDNAMES)
        w.writeheader()
        for r in rows:
            w.writerow(asdict(r))
    tmp.replace(path)


def append_vintages(path: Path, rows: Sequence[Observation]) -> int:
    """Lägg till rader vars (tabell, SCB-uppdatering) inte redan finns. Returnerar antal nya rader.

    Samma tabellversion som hämtas igen ger inga dubbletter, så filen växer
    bara när SCB faktiskt publicerat något nytt.
    """
    existing = read_csv(path)
    seen = {(r.table_id, r.table_updated) for r in existing}
    new = [r for r in rows if (r.table_id, r.table_updated) not in seen]
    if new:
        write_csv(path, [*existing, *new])
    return len(new)


# ---------------------------------------------------------------- vyer

def latest_vintage(rows: Iterable[Observation]) -> list[Observation]:
    """Senast publicerade värde per tabell, mått, nyckeltal och månad.

    Fungerar även när senare hämtningar bara täcker de senaste månaderna (``--since``).
    """
    newest: dict[tuple, Observation] = {}
    for r in rows:
        key = (r.table_id, r.measure, r.metric, r.period)
        if key not in newest or r.table_updated > newest[key].table_updated:
            newest[key] = r
    return list(newest.values())


def combined(rows: Iterable[Observation], *, flash_decimals: int = 1) -> list[dict]:
    """En serie per mått/nyckeltal: ordinarie utfall där det finns, annars snabb-KPI.

    Kolumnen ``release`` visar varifrån varje värde kommer.
    """
    best: dict[tuple[str, str, str], Observation] = {}
    for r in latest_vintage(rows):
        if r.value == "" or (r.release == "flash" and r.decimals != flash_decimals):
            continue
        key = (r.measure, r.metric, r.period)
        if key not in best or (best[key].release == "flash" and r.release == "final"):
            best[key] = r
    return [{"measure": m, "metric": k, "period": p, "value": o.value, "release": o.release,
             "table_id": o.table_id, "table_updated": o.table_updated}
            for (m, k, p), o in sorted(best.items())]


def flash_vs_final(rows: Iterable[Observation], *, flash_decimals: int = 2) -> list[dict]:
    """Snabb-KPI jämfört med ordinarie utfall för samma månad (senaste vintage)."""
    flash, final = {}, {}
    for r in latest_vintage(rows):
        if r.value == "":
            continue
        key = (r.measure, r.metric, r.period)
        if r.release == "flash" and r.decimals == flash_decimals:
            flash[key] = Decimal(r.value)
        elif r.release == "final":
            final[key] = Decimal(r.value)
    return [{"measure": m, "metric": k, "period": p, "flash": str(flash[(m, k, p)]),
             "final": str(final[(m, k, p)]), "diff": str(final[(m, k, p)] - flash[(m, k, p)])}
            for (m, k, p) in sorted(flash.keys() & final.keys())]


def headline(rows: Iterable[Observation]) -> str:
    comb = [c for c in combined(rows) if c["metric"] == "yoy"]
    lines = []
    for m in MEASURES:
        series = [c for c in comb if c["measure"] == m]
        if series:
            last = series[-1]
            tag = "snabb-KPI" if last["release"] == "flash" else "utfall"
            lines.append(f"{m:8s} {last['period']}  {last['value']:>5s} %  ({tag})")
    return "\n".join(lines)


def _write_dicts(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Hämta KPI/KPIF/KPIF-XE och snabb-KPI från SCB")
    p.add_argument("--data-dir", type=Path, default=Path("data/scb"))
    p.add_argument("--since", help="YYYY-MM; utelämna för hela historiken")
    p.add_argument("--no-raw", action="store_true", help="spara inte SCB:s råsvar")
    a = p.parse_args(argv)
    rows = fetch_inflation(since=a.since, raw_dir=None if a.no_raw else a.data_dir / "raw")
    new = append_vintages(a.data_dir / "inflation_vintages.csv", rows)
    all_rows = read_csv(a.data_dir / "inflation_vintages.csv")
    _write_dicts(a.data_dir / "inflation_latest.csv", combined(all_rows))
    _write_dicts(a.data_dir / "flash_vs_final.csv", flash_vs_final(all_rows))
    print(f"{len(rows)} observationer hämtade, {new} nya vintage-rader.")
    print(headline(all_rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
