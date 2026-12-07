"""Hämtar Riksbankens historiska prognoser (räntebanor, KPIF m.m.) per penningpolitisk rapport.

Källor
------
* 2015:1 och framåt: Riksbankens öppna API "Monetary Policy Data"
  https://api.riksbank.se/monetary_policy_data/v1/forecasts?series=<ID>
  (en "vintage" per prognosomgång med hela serien: utfall fram till
  forecast_cutoff_date och prognos därefter).
* 2007:1-2014:6: Excelfilen "Prognoser och utfall 2007-2014"
  https://www.riksbank.se/globalassets/media/statistik/makro/sve/prognoser-och-utfall-2007-2014.xlsx
  (ett blad per serie, en kolumn per prognosomgång; rad 8 = PPR,
  rad 9 = publiceringsdatum, rad 10 = sista utfallsdatum, data från rad 12).

Utdata (CSV, långt format)
--------------------------
* riksbank_vintages.csv  - alla observationer i varje prognosomgång
* riksbank_forecasts.csv - bara prognosdelen (datum > sista utfallsdatum),
  med horisont i perioder; det är "räntebanan" respektive KPIF-banan.
* riksbank_rounds.csv    - en rad per prognosomgång och serie

Kör:  python -m riksbanksanalys.riksbank_forecasts --out data/riksbank
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

API_BASE = "https://api.riksbank.se/monetary_policy_data/v1"
EXCEL_2007_2014 = (
    "https://www.riksbank.se/globalassets/media/statistik/makro/sve/"
    "prognoser-och-utfall-2007-2014.xlsx"
)

# Serier vi bryr oss om för penningpolitisk analys.
DEFAULT_SERIES = {
    "SEQRATENAYNA": "Styrränta (reporänta), kvartalsmedel, procent",
    "SEDMENAYNA": "Marknadens förväntade styrränta enligt terminspriser, procent",
    "SEMCPIFNAYNA": "KPIF, årlig procentuell förändring",
    "SEMCPIFFEXYNA": "KPIF exkl. energi, årlig procentuell förändring",
    "SEMCPINAYNA": "KPI, årlig procentuell förändring",
}

USER_AGENT = "riksbanksanalys/0.1 (+python urllib)"


@dataclass(frozen=True)
class Obs:
    series_id: str
    policy_round: str          # t.ex. "2026:3"
    publication_date: str      # ISO-datum
    forecast_cutoff_date: str  # sista utfallsdatum i omgången
    date: str                  # observationsperiodens slutdatum
    value: float
    source: str                # "api" | "excel_2007_2014"

    @property
    def is_forecast(self) -> bool:
        return self.date > self.forecast_cutoff_date


def _get(url: str, *, retries: int = 4, timeout: int = 60) -> bytes:
    last: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                   "Accept": "application/json, */*"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:  # 429 = rate limit på API:t
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                raise
        except urllib.error.URLError as e:
            last = e
        time.sleep(2 ** attempt * 5)
    raise RuntimeError(f"Kunde inte hämta {url}: {last}")


# ---------------------------------------------------------------- API (2015-)
def parse_api_payload(series_id: str, payload: dict) -> list[Obs]:
    out: list[Obs] = []
    for item in payload.get("data", []):
        for v in item.get("vintages", []):
            m = v["metadata"]
            seen: set[str] = set()
            for o in v.get("observations", []):
                # API:t har enstaka exakta dubbletter (t.ex. SEDMENAYNA 2015:3).
                if o["dt"] in seen or o.get("value") is None:
                    continue
                seen.add(o["dt"])
                out.append(Obs(series_id, m["policy_round"], m["policy_round_end_dtm"][:10],
                               m["forecast_cutoff_date"][:10], o["dt"][:10],
                               float(o["value"]), "api"))
    return out


def fetch_api(series_id: str) -> list[Obs]:
    raw = _get(f"{API_BASE}/forecasts?series={series_id}")
    return parse_api_payload(series_id, json.loads(raw))


# ------------------------------------------------------- Excel (2007-2014)
def _excel_date(x) -> str:
    if isinstance(x, (dt.datetime, dt.date)):
        return x.strftime("%Y-%m-%d")
    if isinstance(x, (int, float)):
        return (dt.date(1899, 12, 30) + dt.timedelta(days=int(x))).isoformat()
    return str(x).strip()[:10]


def parse_excel(data: bytes, series_ids: Iterable[str], source: str) -> list[Obs]:
    from openpyxl import load_workbook  # importeras här så API-delen klarar sig utan

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out: list[Obs] = []
    for sid in series_ids:
        if sid not in wb.sheetnames:
            print(f"  varning: {sid} saknas i Excelfilen", file=sys.stderr)
            continue
        rows = list(wb[sid].iter_rows(values_only=True))
        label_row = {str(r[0]).strip(): i for i, r in enumerate(rows) if r and r[0] is not None}
        i_ppr, i_pub, i_cut = label_row["PPR"], label_row["Publiceringsdatum"], label_row["Sista utfallsdatum"]
        i_data = label_row["Datum"] + 1
        ppr, pub, cut = rows[i_ppr], rows[i_pub], rows[i_cut]
        for col in range(1, len(ppr)):
            if ppr[col] is None:
                continue
            rnd, p, c = str(ppr[col]).strip(), _excel_date(pub[col]), _excel_date(cut[col])
            for r in rows[i_data:]:
                if not r or r[0] is None or col >= len(r) or r[col] in (None, ""):
                    continue
                try:
                    val = float(r[col])
                except (TypeError, ValueError):
                    continue
                out.append(Obs(sid, rnd, p, c, _excel_date(r[0]), round(val, 6), source))
    return out


# --------------------------------------------------------------- utdata
def _round_key(r: str) -> tuple[int, int]:
    y, n = r.split(":")
    return int(y), int(n)


def write_outputs(obs: list[Obs], outdir: Path) -> dict[str, int]:
    outdir.mkdir(parents=True, exist_ok=True)
    obs = sorted(obs, key=lambda o: (o.series_id, _round_key(o.policy_round), o.date))

    with open(outdir / "riksbank_vintages.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["series_id", "policy_round", "publication_date", "forecast_cutoff_date",
                    "date", "value", "is_forecast", "source"])
        for o in obs:
            w.writerow([o.series_id, o.policy_round, o.publication_date, o.forecast_cutoff_date,
                        o.date, o.value, int(o.is_forecast), o.source])

    rounds: dict[tuple[str, str], list[Obs]] = {}
    for o in obs:
        rounds.setdefault((o.series_id, o.policy_round), []).append(o)

    with open(outdir / "riksbank_forecasts.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["series_id", "policy_round", "publication_date", "forecast_cutoff_date",
                    "date", "horizon", "value", "source"])
        for (sid, rnd), lst in rounds.items():
            fc = [o for o in lst if o.is_forecast]
            for h, o in enumerate(fc, start=1):
                w.writerow([sid, rnd, o.publication_date, o.forecast_cutoff_date, o.date, h,
                            o.value, o.source])

    with open(outdir / "riksbank_rounds.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["series_id", "policy_round", "publication_date", "forecast_cutoff_date",
                    "n_obs", "n_forecast", "first_forecast_date", "last_forecast_date", "source"])
        for (sid, rnd), lst in rounds.items():
            fc = [o for o in lst if o.is_forecast]
            w.writerow([sid, rnd, lst[0].publication_date, lst[0].forecast_cutoff_date, len(lst),
                        len(fc), fc[0].date if fc else "", fc[-1].date if fc else "",
                        lst[0].source])
    return {sid: len({r for s, r in rounds if s == sid}) for sid in {s for s, _ in rounds}}


def run(series: list[str], outdir: Path, *, include_excel: bool = True,
        excel_path: Path | None = None) -> dict[str, int]:
    obs: list[Obs] = []
    api_rounds: set[tuple[str, str]] = set()
    for i, sid in enumerate(series):
        if i:
            time.sleep(1.0)  # snällt mot API:ts IP-gräns
        print(f"API: {sid}", file=sys.stderr)
        got = fetch_api(sid)
        obs += got
        api_rounds |= {(o.series_id, o.policy_round) for o in got}

    if include_excel:
        print("Excel: prognoser och utfall 2007-2014", file=sys.stderr)
        data = excel_path.read_bytes() if excel_path else _get(EXCEL_2007_2014)
        raw_dir = outdir / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        (raw_dir / "prognoser-och-utfall-2007-2014.xlsx").write_bytes(data)
        old = parse_excel(data, series, "excel_2007_2014")
        obs += [o for o in old if (o.series_id, o.policy_round) not in api_rounds]

    counts = write_outputs(obs, outdir)
    meta = {"fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "series": {s: DEFAULT_SERIES.get(s, "") for s in series},
            "rounds_per_series": counts}
    (outdir / "metadata.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path, default=Path("data/riksbank"))
    ap.add_argument("--series", nargs="*", default=list(DEFAULT_SERIES))
    ap.add_argument("--no-excel", action="store_true", help="hoppa över 2007-2014")
    ap.add_argument("--excel-path", type=Path, help="lokal kopia av 2007-2014-filen")
    a = ap.parse_args(argv)
    counts = run(a.series, a.out, include_excel=not a.no_excel, excel_path=a.excel_path)
    for sid, n in sorted(counts.items()):
        print(f"{sid}: {n} prognosomgångar")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
