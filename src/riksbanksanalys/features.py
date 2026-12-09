"""Förklaringsvariabler i realtid för varje penningpolitiskt beslut.

Alla variabler byggs bara av information som fanns *före* beslutsdagen:

* Föregående prognosomgång P = den senaste penningpolitiska rapporten/uppdateringen
  som publicerades strikt före beslutsdagen. Rapporten som publiceras samma dag som
  beslutet innehåller beslutet och används aldrig.
* KPIF-utfall för månad m antas kända från den 14:e månaden efter (``RELEASE_DAY``),
  ungefär när SCB publicerar KPI. Snabb-KPI (från 2024) används bara för prognosen.

Variabler (kolumnnamn)
----------------------
path_signal     Räntebanans signal: P:s räntebana tolkad som nivå 45 dagar efter
                beslutet minus nuvarande styrränta. Räntebanan är kvartalsmedel; vi lägger
                varje kvartalsmedel mitt i kvartalet och interpolerar linjärt.
mkt_signal      Samma sak för marknadens förväntade styrränta i P (terminspriser när P
                publicerades, alltså ofta 1–3 månader gammal).
surp_kpif       KPIF-överraskning: medel av (utfall − P:s prognos) för de månader som
                blivit kända sedan P.
surp_xe         Samma för KPIF exkl. energi (saknas före 2009:1; ersätts då av surp_kpif).
surprise        Viktad överraskning, 2/3 KPIF-XE + 1/3 KPIF (godkänt: extra vikt på XE).
surprise_big    Stor överraskning: surprise med en dödzon på ±SURPRISE_THRESHOLD
                (sign(s)·max(|s|−0,3; 0)), så att bara tydliga avvikelser från banan räknas.
n_new           Antal nya utfallsmånader sedan P.
rev_kpif/rev_xe Föregående omgångs revidering: P:s prognos minus P−1:s prognos för samma
                målmånader, 6–18 månader efter P:s första prognosmånad.
revision        Viktad revidering, samma vikter som surprise.
path_rev        Revidering av räntebanan mellan P−1 och P, kvartal 2–5.
prev_dir        Riktning på föregående beslut (−1, 0, 1).
rate            Nuvarande styrränta.

Nya variabler (t.ex. direktionsprofiler från protokollen) läggs till som funktioner som
tar beslutstabellen och returnerar kolumner indexerade på beslutsdatum; se
``FEATURE_BUILDERS``.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

RATE, MARKET, KPIF, XE = "SEQRATENAYNA", "SEDMENAYNA", "SEMCPIFNAYNA", "SEMCPIFFEXYNA"
RELEASE_DAY = 14
XE_WEIGHT = 2 / 3
SIGNAL_DAYS = 45
SURPRISE_THRESHOLD = 0.3


@dataclass
class Inputs:
    decisions: pd.DataFrame       # decisions.csv
    forecasts: pd.DataFrame       # riksbank_forecasts.csv
    vintages: pd.DataFrame        # riksbank_vintages.csv
    outcomes: dict[str, pd.Series]  # "KPIF"/"XE" -> månadsserie (index = månadsslut)


def load_inputs(data_dir: Path = Path("data")) -> Inputs:
    rb = data_dir / "riksbank"
    dec = pd.read_csv(rb / "decisions.csv", parse_dates=["date"])
    fc = pd.read_csv(rb / "riksbank_forecasts.csv",
                     parse_dates=["publication_date", "forecast_cutoff_date", "date"])
    vin = pd.read_csv(rb / "riksbank_vintages.csv", parse_dates=["publication_date", "date"])
    return Inputs(dec, fc, vin, load_outcomes(vin, data_dir / "scb" / "inflation_latest.csv"))


def _round_key(r: str) -> tuple[int, int]:
    y, n = r.split(":")
    return int(y), int(n)


def load_outcomes(vintages: pd.DataFrame, scb_latest: Path | None = None) -> dict[str, pd.Series]:
    """Utfall (årstakt) per månad: senaste Riksbanksomgångens utfall, kompletterat och
    överskrivet med SCB (ordinarie, annars snabb-KPI) om ``inflation_latest.csv`` finns.

    KPI/KPIF revideras normalt inte, så den senaste versionen är i praktiken realtidsdata.
    """
    last = max(vintages.policy_round.unique(), key=_round_key)
    out = {}
    for name, sid in (("KPIF", KPIF), ("XE", XE)):
        v = vintages[(vintages.series_id == sid) & (vintages.policy_round == last)
                     & (vintages.is_forecast == 0)]
        out[name] = v.set_index("date").value.sort_index()
    if scb_latest is not None and scb_latest.exists():
        s = pd.read_csv(scb_latest)
        s = s[s.metric == "yoy"]
        for name, measure in (("KPIF", "KPIF"), ("XE", "KPIF_XE")):
            x = s[s.measure == measure]
            idx = pd.PeriodIndex(x.period, freq="M").to_timestamp(how="end").normalize()
            ser = pd.Series(x.value.astype(float).values, index=idx)
            out[name] = ser.combine_first(out[name]).sort_index()
    return out


def known_until(day: pd.Timestamp) -> pd.Timestamp:
    """Sista månad (månadsslut) vars KPI-utfall antas publicerat före ``day``."""
    m = (day - pd.DateOffset(days=RELEASE_DAY - 1)).to_period("M") - 1
    return m.to_timestamp(how="end").normalize()


class Rounds:
    """Prognosomgångar per serie, med uppslag av föregående omgång."""

    def __init__(self, fc: pd.DataFrame, vin: pd.DataFrame):
        self.fc, self.vin = fc, vin
        r = fc.groupby("policy_round").publication_date.min()
        self.order = sorted(r.index, key=_round_key)
        self.pub = r

    def prior(self, day: pd.Timestamp, k: int = 0) -> str | None:
        """Omgången publicerad strikt före ``day`` (k=1 ger omgången innan dess)."""
        rs = [x for x in self.order if self.pub[x] < day]
        return rs[-1 - k] if len(rs) > k else None

    def path(self, rnd: str, sid: str) -> pd.Series:
        """Hela banan i omgången (utfall + prognos)."""
        v = self.vin[(self.vin.policy_round == rnd) & (self.vin.series_id == sid)]
        return v.set_index("date").value.sort_index()

    def forecast(self, rnd: str, sid: str) -> pd.Series:
        f = self.fc[(self.fc.policy_round == rnd) & (self.fc.series_id == sid)]
        return f.set_index("date").value.sort_index()


def level_at(quarterly: pd.Series, day: pd.Timestamp) -> float:
    """Kvartalsmedel placerade mitt i kvartalet, linjärt interpolerat till ``day``."""
    if quarterly.empty:
        return np.nan
    mids = quarterly.index - pd.offsets.QuarterBegin(startingMonth=1) + pd.Timedelta(days=45)
    x = (mids - pd.Timestamp("2000-01-01")).days.values.astype(float)
    t = float((day - pd.Timestamp("2000-01-01")).days)
    if t < x[0] or t > x[-1]:
        return np.nan
    return float(np.interp(t, x, quarterly.values))


def _surprise(R: Rounds, rnd: str, sid: str, outcome: pd.Series, day: pd.Timestamp,
              last_known: pd.Timestamp | None = None) -> tuple[float, int]:
    f = R.forecast(rnd, sid)
    if f.empty:
        return np.nan, 0
    last_known = known_until(day) if last_known is None else last_known
    months = f.index[(f.index <= last_known)]
    e = (outcome.reindex(months) - f.reindex(months)).dropna()
    return (float(e.mean()) if len(e) else 0.0), int(len(e))


def _revision(R: Rounds, rnd: str, prev: str | None, sid: str) -> float:
    if prev is None:
        return np.nan
    a, b = R.forecast(rnd, sid), R.forecast(prev, sid)
    if a.empty or b.empty:
        return np.nan
    start = a.index.min()
    sel = a.index[(a.index >= start + pd.DateOffset(months=5)) & (a.index <= start + pd.DateOffset(months=18))]
    d = (a.reindex(sel) - b.reindex(sel)).dropna()
    return float(d.mean()) if len(d) else np.nan


def core_features(inp: Inputs, days: pd.Series | None = None, *,
                  rate_now: pd.Series | None = None, prev_dir: pd.Series | None = None,
                  last_known: pd.Timestamp | None = None) -> pd.DataFrame:
    """Variabler för varje beslutsdag (eller angivna ``days`` för prognos)."""
    R = Rounds(inp.forecasts, inp.vintages)
    dec = inp.decisions.sort_values("date").reset_index(drop=True)
    if days is None:
        days = dec.date
        rate_now = dec.rate_before.values
        prev_dir = dec.direction.shift(1).fillna(0).values
    rows = []
    for i, day in enumerate(pd.to_datetime(days)):
        P = R.prior(day)
        if P is None:
            continue
        P1 = R.prior(day, 1)
        rate = float(np.asarray(rate_now)[i])
        target = day + pd.Timedelta(days=SIGNAL_DAYS)
        sk, nk = _surprise(R, P, KPIF, inp.outcomes["KPIF"], day, last_known)
        sx, _ = _surprise(R, P, XE, inp.outcomes["XE"], day, last_known)
        rk, rx = _revision(R, P, P1, KPIF), _revision(R, P, P1, XE)
        rp = np.nan
        if P1 is not None:
            a, b = R.forecast(P, RATE), R.forecast(P1, RATE)
            q = a.index[1:5]
            rp = float((a.reindex(q) - b.reindex(q)).mean())
        rows.append(dict(
            date=day, round=P, days_since_round=(day - R.pub[P]).days, rate=rate,
            path_signal=level_at(R.path(P, RATE), target) - rate,
            mkt_signal=level_at(R.path(P, MARKET), target) - rate,
            surp_kpif=sk, surp_xe=sx, n_new=nk, rev_kpif=rk, rev_xe=rx, path_rev=rp,
            prev_dir=float(np.asarray(prev_dir)[i]),
        ))
    X = pd.DataFrame(rows)
    X["surp_xe"] = X.surp_xe.fillna(X.surp_kpif)
    X["rev_xe"] = X.rev_xe.fillna(X.rev_kpif)
    X["surprise"] = XE_WEIGHT * X.surp_xe + (1 - XE_WEIGHT) * X.surp_kpif
    s = X.surprise.fillna(0.0)
    X["surprise_big"] = np.sign(s) * (s.abs() - SURPRISE_THRESHOLD).clip(lower=0.0)
    X["revision"] = XE_WEIGHT * X.rev_xe + (1 - XE_WEIGHT) * X.rev_kpif
    return X.set_index("date")


# Utbyggnadspunkt: funktioner (Inputs, DataFrame med core-variabler) -> DataFrame med nya
# kolumner på samma index. Här kan t.ex. direktionsprofiler från protokollen läggas in.
FEATURE_BUILDERS: list[Callable[[Inputs, pd.DataFrame], pd.DataFrame]] = []


def build_features(inp: Inputs) -> pd.DataFrame:
    X = core_features(inp)
    for f in FEATURE_BUILDERS:
        X = X.join(f(inp, X))
    dec = inp.decisions.set_index("date")
    return X.join(dec[["type", "change", "direction", "ois_1m", "ois_3m"]])
