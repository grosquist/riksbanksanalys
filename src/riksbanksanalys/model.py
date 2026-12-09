"""Beslutsmodell: ordnad logit för sänkning / oförändrat / höjning.

Kör:  python -m riksbanksanalys.model --data data --out data/model

* Out-of-sample: expanderande fönster. Varje beslut från ``TEST_START`` prognostiseras
  med en modell skattad enbart på tidigare beslut.
* Riktmärken: alltid oförändrat, upprepa förra beslutet, följ räntebanan, följ marknaden
  (terminspriser i förra rapporten) och marknaden strax före beskedet (återskapad ur
  OIS-reaktionen i Riksbankens event-databas; finns t.o.m. nov 2025).
* Storlek: förväntad förändring = Σ p(klass) × genomsnittlig förändring i klassen
  under skattningsperioden.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit

from riksbanksanalys import decisions as D
from riksbanksanalys.features import build_features, core_features, load_inputs
from riksbanksanalys.profile_features import profile_features

CLASSES = np.array([-1, 0, 1])
TEST_START = "2012-01-01"
STEP = 0.125            # tröskel för regelbaserade riktmärken (en halv normal ränteändring)
OIS_PASS_THROUGH = 0.8  # andel av en ändring som syns i 1m OIS (gäller ca 24 av 30 dagar)

MODELS = {
    "Räntebanan (logit)": ["path_signal"],
    "Inflation (överraskning + revidering)": ["surprise", "revision"],
    "Bas: räntebana + inflation": ["path_signal", "surprise", "revision"],
    "Räntebana + marknad": ["path_signal", "mkt_signal"],
    "Bas + marknad": ["path_signal", "surprise", "revision", "mkt_signal"],
    "Full: bas + förra beslutet + marknad": ["path_signal", "surprise", "revision", "prev_dir",
                                            "mkt_signal", "path_rev"],
    # Ledamotsprofiler ur protokollen (kräver data/profiler, se profile_features.py)
    "Räntebana + ton": ["path_signal", "tone_prev"],
    "Bas + ton": ["path_signal", "surprise", "revision", "tone_prev"],
    "Räntebana + marknad + ton": ["path_signal", "mkt_signal", "tone_prev"],
    # Bara tydliga KPIF-överraskningar (över ±0,3 pe) räknas, se features.surprise_big
    "Räntebana + stor överraskning": ["path_signal", "surprise_big"],
    "Räntebana + marknad + ton + stor överraskning": ["path_signal", "mkt_signal", "tone_prev",
                                                      "surprise_big"],
}
MAIN_MODEL = "Bas: räntebana + inflation"


@dataclass
class OrderedLogit:
    """P(y <= k) = σ(θ_k − xβ) med ridge-straff på β (standardiserade x)."""

    l2: float = 1.0
    beta: np.ndarray = field(default=None, repr=False)
    theta: np.ndarray = field(default=None, repr=False)
    mu: np.ndarray = field(default=None, repr=False)
    sd: np.ndarray = field(default=None, repr=False)

    def _probs(self, Z: np.ndarray, beta, theta) -> np.ndarray:
        eta = Z @ beta
        c1, c2 = expit(theta[0] - eta), expit(theta[1] - eta)
        return np.clip(np.c_[c1, c2 - c1, 1 - c2], 1e-9, 1)

    def fit(self, X: np.ndarray, y: np.ndarray) -> "OrderedLogit":
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-9
        Z = (X - self.mu) / self.sd
        k = Z.shape[1]
        Y = (y[:, None] == CLASSES[None, :]).astype(float)

        def nll(p):
            beta, t1, d = p[:k], p[k], p[k + 1]
            P = self._probs(Z, beta, np.array([t1, t1 + np.exp(d)]))
            return -(Y * np.log(P)).sum() + 0.5 * self.l2 * beta @ beta

        p0 = np.r_[np.zeros(k), -1.0, np.log(2.0)]
        r = minimize(nll, p0, method="L-BFGS-B")
        self.beta = r.x[:k]
        self.theta = np.array([r.x[k], r.x[k] + np.exp(r.x[k + 1])])
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        return self._probs((X - self.mu) / self.sd, self.beta, self.theta)


def _rule(signal: pd.Series, step: float = STEP) -> pd.Series:
    return np.sign(signal.where(signal.abs() >= step, 0.0)).fillna(0).astype(int)


def benchmarks(F: pd.DataFrame) -> pd.DataFrame:
    exp_market = F.change - F.ois_1m / OIS_PASS_THROUGH
    return pd.DataFrame({
        "Alltid oförändrat": 0,
        "Upprepa förra beslutet": F.prev_dir.astype(int),
        "Följ räntebanan": _rule(F.path_signal),
        "Följ marknaden (förra rapporten)": _rule(F.mkt_signal),
        "Marknaden strax före beskedet": _rule(exp_market).where(F.ois_1m.notna()),
    }, index=F.index)


def _available(F: pd.DataFrame) -> dict[str, list[str]]:
    return {n: c for n, c in MODELS.items() if all(x in F.columns for x in c)}


def _design(F: pd.DataFrame, cols: list[str]) -> np.ndarray:
    return F[cols].fillna(0.0).to_numpy(float)


def backtest(F: pd.DataFrame, test_start: str = TEST_START, l2: float = 1.0) -> pd.DataFrame:
    """Expanderande fönster; en rad per testbeslut med sannolikheter per modell."""
    F = F.dropna(subset=["path_signal"])
    rows = []
    for day in F.index[F.index >= test_start]:
        train = F[F.index < day]
        row = {"date": day, "actual": int(F.at[day, "direction"]), "change": F.at[day, "change"]}
        for name, cols in _available(F).items():
            m = OrderedLogit(l2).fit(_design(train, cols), train.direction.to_numpy())
            p = m.predict_proba(_design(F.loc[[day]], cols))[0]
            means = train.groupby("direction").change.mean().reindex(CLASSES).fillna(0).to_numpy()
            row.update({f"{name}|p{c}": p[i] for i, c in enumerate(CLASSES)})
            row[f"{name}|exp_change"] = float(p @ means)
        rows.append(row)
    out = pd.DataFrame(rows).set_index("date")
    return out.join(benchmarks(F))


def score(bt: pd.DataFrame, mask: pd.Series | None = None) -> pd.DataFrame:
    if mask is not None:
        bt = bt[mask]
    y = bt.actual.to_numpy()
    moves = y != 0
    res = []
    for name in [n for n in MODELS if f"{n}|p0" in bt.columns]:
        P = bt[[f"{name}|p{c}" for c in CLASSES]].to_numpy()
        pred = CLASSES[P.argmax(1)]
        Y = (y[:, None] == CLASSES[None, :]).astype(float)
        res.append(dict(modell=name, n=len(y), träffsäkerhet=(pred == y).mean(),
                        träff_vid_ändring=(pred[moves] == y[moves]).mean() if moves.any() else np.nan,
                        falsklarm=((pred != 0) & ~moves).sum(),
                        log_score=-np.log(np.clip((P * Y).sum(1), 1e-9, 1)).mean(),
                        brier=((P - Y) ** 2).sum(1).mean(),
                        mae_bp=100 * (bt[f"{name}|exp_change"] - bt.change).abs().mean()))
    for name in benchmarks(pd.DataFrame(columns=["change", "ois_1m", "prev_dir", "path_signal",
                                                 "mkt_signal"])).columns:
        s = bt[name]
        ok = s.notna().to_numpy()
        pred = s.to_numpy()[ok].astype(int)
        yy = y[ok]
        mv = yy != 0
        res.append(dict(modell=name, n=int(ok.sum()), träffsäkerhet=(pred == yy).mean(),
                        träff_vid_ändring=(pred[mv] == yy[mv]).mean() if mv.any() else np.nan,
                        falsklarm=int(((pred != 0) & ~mv).sum()),
                        log_score=np.nan, brier=np.nan, mae_bp=np.nan))
    return pd.DataFrame(res).set_index("modell")


def fit_full(F: pd.DataFrame, cols: list[str], l2: float = 1.0) -> OrderedLogit:
    F = F.dropna(subset=["path_signal"])
    return OrderedLogit(l2).fit(_design(F, cols), F.direction.to_numpy())


def forecast_next(inp, F: pd.DataFrame, day: str, l2: float = 1.0, profiles: tuple[Path, Path] | None = None) -> dict:
    """Prognos för ett kommande beslut med det som är känt i dag."""
    dec = inp.decisions.sort_values("date")
    last = dec.iloc[-1]
    outcomes_last = max(inp.outcomes["KPIF"].index.max(), inp.outcomes["XE"].index.max())
    X = core_features(inp, pd.Series([pd.Timestamp(day)]), rate_now=[last.rate_after],
                      prev_dir=[last.direction], last_known=outcomes_last)
    if profiles is not None:
        X = X.join(profile_features(X.index, X, *profiles))
    out = {"date": day, "rate_now": float(last.rate_after), "features": X.iloc[0].to_dict(),
           "models": {}}
    Fd = F.dropna(subset=["path_signal"])
    means = Fd.groupby("direction").change.mean().reindex(CLASSES).fillna(0).to_numpy()
    for name, cols in _available(F).items():
        m = fit_full(F, cols, l2)
        p = m.predict_proba(_design(X, cols))[0]
        out["models"][name] = {
            "p_cut": float(p[0]), "p_hold": float(p[1]), "p_hike": float(p[2]),
            "exp_change": float(p @ means),
            "coef_per_sd": dict(zip(cols, map(float, m.beta))),
        }
    out["benchmarks"] = {
        "Följ räntebanan": int(_rule(X.path_signal).iloc[0]),
        "Följ marknaden (förra rapporten)": int(_rule(X.mkt_signal).iloc[0]),
        "Upprepa förra beslutet": int(last.direction),
    }
    return out


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Skatta och utvärdera beslutsmodellen")
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--out", type=Path, default=Path("data/model"))
    p.add_argument("--next", default=D.UPCOMING_MEETINGS[0], help="datum för nästa beslut")
    p.add_argument("--l2", type=float, default=1.0)
    p.add_argument("--profiler", type=Path, default=Path("data/profiler"),
                   help="utdata från ledamotsprofiler (hoppas över om den saknas)")
    p.add_argument("--protokoll", type=Path, default=Path("data/protokoll"))
    a = p.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    inp = load_inputs(a.data)
    F = build_features(inp)
    profiles = None
    if (a.profiler / "board_meeting.csv").exists() and (a.protokoll / "meetings.csv").exists():
        profiles = (a.profiler, a.protokoll)
        F = F.join(profile_features(F.index, F, *profiles))
    else:
        print(f"Hittade inga ledamotsprofiler i {a.profiler}; kör utan dem.")
    F.to_csv(a.out / "features.csv")
    bt = backtest(F, l2=a.l2)
    bt.to_csv(a.out / "backtest.csv")
    pd.set_option("display.width", 200)
    shock = (bt.index >= "2021-01-01") & (bt.index < "2024-01-01")
    for label, mask in [("Hela testperioden", None),
                        ("2012–2019", bt.index < "2020-01-01"),
                        ("2020–", bt.index >= "2020-01-01"),
                        ("2021–2023 inflationschocken", shock),
                        ("Utom 2021–2023", ~shock)]:
        s = score(bt, mask)
        s.to_csv(a.out / f"score_{label.split()[0].replace('–', '_')}.csv")
        print(f"\n== {label} ==\n{s.round(3).to_string()}")
    fc = forecast_next(inp, F, a.next, a.l2, profiles)
    (a.out / "forecast.json").write_text(json.dumps(fc, indent=2, ensure_ascii=False, default=str))
    m = fc["models"][MAIN_MODEL]
    print(f"\nPrognos {a.next} ({MAIN_MODEL}): sänkning {m['p_cut']:.0%}, oförändrat {m['p_hold']:.0%}, "
          f"höjning {m['p_hike']:.0%}; förväntad förändring {100 * m['exp_change']:+.0f} bp")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
