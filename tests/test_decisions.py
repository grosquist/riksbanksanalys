import pandas as pd
import pytest

from riksbanksanalys.decisions import Announcement, build_decisions, parse_swea
from riksbanksanalys.features import known_until, level_at


def ann(d, typ="R"):
    return Announcement(d, "09:30", typ, 0.0, 0.0)


def test_parse_swea_keeps_only_changes():
    obs = [{"date": "2024-01-02", "value": 4}, {"date": "2024-01-03", "value": 4},
           {"date": "2024-05-15", "value": 3.75}]
    assert parse_swea(obs) == [("2024-01-02", 4.0), ("2024-05-15", 3.75)]


def test_change_maps_to_latest_decision_before_effective_date():
    changes = [("2024-01-02", 4.0), ("2024-05-15", 3.75), ("2025-01-08", 2.5)]
    anns = [ann("2024-03-27"), ann("2024-05-08"), ann("2024-12-19"),
            ann("2024-12-20", "E")]  # extrainsatt utan ränteändring ska ignoreras
    d = {x.date: x for x in build_decisions(changes, anns)}
    assert set(d) == {"2024-03-27", "2024-05-08", "2024-12-19"}
    assert d["2024-03-27"].direction == 0
    assert d["2024-05-08"].change == -0.25 and d["2024-05-08"].effective_date == "2024-05-15"
    assert d["2024-12-19"].rate_before == 3.75 and d["2024-12-19"].rate_after == 2.5


def test_extraordinary_rate_decision_is_kept():
    changes = [("2008-07-09", 4.5), ("2008-09-10", 4.75), ("2008-10-15", 4.25)]
    anns = [ann("2008-09-04"), ann("2008-10-08", "E"), ann("2008-10-13", "E")]
    d = build_decisions(changes, anns)
    assert [(x.date, x.change) for x in d] == [("2008-09-04", 0.25), ("2008-10-08", -0.5)]


def test_unmatched_change_raises():
    with pytest.raises(ValueError, match="EXTRA_MEETINGS"):
        build_decisions([("2024-01-02", 4.0), ("2024-09-01", 3.5)], [ann("2024-03-27")])


def test_known_until_uses_release_day():
    assert known_until(pd.Timestamp("2026-11-04")) == pd.Timestamp("2026-09-30")
    assert known_until(pd.Timestamp("2026-11-14")) == pd.Timestamp("2026-10-31")


def test_level_at_interpolates_between_mid_quarters():
    q = pd.Series([1.0, 2.0], index=pd.to_datetime(["2026-09-30", "2026-12-31"]))
    assert level_at(q, pd.Timestamp("2026-08-15")) == pytest.approx(1.0)
    assert level_at(q, pd.Timestamp("2026-11-15")) == pytest.approx(2.0)
    assert 1.0 < level_at(q, pd.Timestamp("2026-10-01")) < 2.0


def test_surprise_big_has_dead_zone():
    import numpy as np
    from riksbanksanalys.features import SURPRISE_THRESHOLD
    s = pd.Series([0.1, -0.2, 0.5, -0.8])
    big = np.sign(s) * (s.abs() - SURPRISE_THRESHOLD).clip(lower=0.0)
    assert list(big.round(2)) == [0.0, 0.0, 0.2, -0.5]
