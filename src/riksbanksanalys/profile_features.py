"""Förklaringsvariabler från ledamotsprofilerna, för beslutsmodellen.

Bygger på utdata från ``ledamotsprofiler`` (data/profiler) och protokollens
mötestabell (data/protokoll/meetings.csv). Allt är i realtid: ett protokoll används
bara om det publicerades före beslutsdagen (publiceringsdatum finns från 2017;
tidigare antas det komma ``PUBLISH_LAG`` dagar efter mötet).

Kolumner
--------
tone_prev        Direktionens snittton (hök − duva) i senast publicerade protokoll.
tone_chg         Förändring i snitttonen mot protokollet innan.
tone_sd_prev     Spridning i ton mellan ledamöterna (oenighet) i samma protokoll.
dissent_prev     Reservationer om räntan i samma protokoll: antal hökaktiga − duvaktiga.
mix_hawk         Sammansättning: snittet av de beslutande ledamöternas historiska
                 relativa ton (bara protokoll publicerade före beslutet; ny ledamot = 0).
supply_x_energy  Ledamöternas syn på utbudschocker (−2 se igenom … +2 agera, snitt över
                 de beslutande) × energiöverraskningen (surp_kpif − surp_xe). Synen är
                 handkodad på hela materialet och har därför en viss efterhandskunskap.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

PUBLISH_LAG = 14
PROFILE_COLS = ["tone_prev", "tone_chg", "tone_sd_prev", "dissent_prev", "mix_hawk", "supply_x_energy"]


def _published(meetings: pd.DataFrame) -> pd.Series:
    md = pd.to_datetime(meetings["meeting_date"])
    pub = pd.to_datetime(meetings["published"], errors="coerce")
    return pub.fillna(md + pd.Timedelta(days=PUBLISH_LAG)).set_axis(meetings["id"])


def profile_features(dates: pd.DatetimeIndex, F: pd.DataFrame | None,
                     profiler_dir: Path, protokoll_dir: Path) -> pd.DataFrame:
    from .profiles import SUPPLY_VIEWS

    board = pd.read_csv(profiler_dir / "board_meeting.csv")
    mm = pd.read_csv(profiler_dir / "member_meeting.csv")
    meetings = pd.read_csv(protokoll_dir / "meetings.csv")
    pub = _published(meetings)
    board["pub"] = board.meeting_id.map(pub)
    board["date"] = pd.to_datetime(board.meeting_id)
    board = board.dropna(subset=["pub"]).sort_values("date").reset_index(drop=True)
    board["tone_chg"] = board.board_tone.diff()
    mm["pub"] = mm.meeting_id.map(pub)
    mm["date"] = pd.to_datetime(mm.meeting_id)
    mm["net_dissent"] = mm.dissent_rate.fillna(0)
    diss = mm.groupby("meeting_id").net_dissent.sum()
    view = {v.member: v.score for v in SUPPLY_VIEWS if v.score is not None}

    rows = []
    for d in dates:
        known = board[board.pub < d]
        r = dict.fromkeys(PROFILE_COLS, np.nan)
        if len(known):
            last = known.iloc[-1]
            r.update(tone_prev=last.board_tone, tone_chg=last.tone_chg, tone_sd_prev=last.tone_sd,
                     dissent_prev=diss.get(last.meeting_id, 0.0))
        # Beslutande ledamöter: de som deltog i mötet (dagen före eller samma dag),
        # annars de i senaste kända mötet.
        near = mm[(mm.date <= d) & (mm.date >= d - pd.Timedelta(days=3))]
        if near.empty:
            last_mid = mm[mm.date < d].meeting_id.max() if (mm.date < d).any() else None
            near = mm[mm.meeting_id == last_mid] if last_mid else near
        members = sorted(near.member.unique())
        hist = mm[(mm.pub < d) & mm.member.isin(members)].groupby("member").rel_tone.mean()
        if members:
            r["mix_hawk"] = float(np.mean([hist.get(m, 0.0) for m in members]))
            sv = [view[m] for m in members if m in view]
            if F is not None and sv and d in F.index:
                e = F.at[d, "surp_kpif"] - F.at[d, "surp_xe"]
                r["supply_x_energy"] = float(np.mean(sv) * e) if pd.notna(e) else 0.0
        rows.append(r)
    return pd.DataFrame(rows, index=dates)
