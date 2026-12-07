import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from riksbanksanalys import inflation as inf
from riksbanksanalys.scb import SCBError, parse_jsonstat2

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 7, 20, 0, tzinfo=timezone.utc)


def fixture_fetcher(calls=None):
    def fetch(url):
        table = urlparse(url).path.rsplit("/", 2)[-2]
        if calls is not None:
            calls.append((table, parse_qs(urlparse(url).query)))
        return (FIX / f"{table}.json").read_bytes()
    return fetch


def rows():
    return inf.fetch_inflation(fetcher=fixture_fetcher(), now=NOW)


def find(rs, **kw):
    out = [r for r in rs if all(getattr(r, k) == v for k, v in kw.items())]
    assert len(out) == 1, (kw, out)
    return out[0]


def test_parse_keeps_exact_decimals_and_status():
    ds = parse_jsonstat2((FIX / "TAB6596.json").read_bytes())
    assert ds.updated == "2026-11-12T07:00:00Z"
    missing = [c for c in ds.cells if c.value is None]
    assert len(missing) == 2 and all(c.status == ".." for c in missing)
    assert any(c.value == Decimal("125.97") for c in ds.cells)


def test_final_and_flash_values_match_scb():
    rs = rows()
    assert find(rs, measure="KPIF", release="final", metric="yoy", period="2026-10").value == "1.1"
    assert find(rs, measure="KPIF", release="final", metric="index", period="2026-10").value == "124.53"
    assert find(rs, measure="KPI", release="final", metric="mom", period="2026-10").value == "0.0"
    assert find(rs, measure="KPIF_XE", release="final", metric="yoy", period="2026-10").value == "0.1"
    # Snabb-KPI november 2026, en och två decimaler
    assert find(rs, measure="KPIF", release="flash", metric="yoy", period="2026-11", decimals=1).value == "1.9"
    assert find(rs, measure="KPIF", release="flash", metric="yoy", period="2026-11", decimals=2).value == "1.94"
    assert find(rs, measure="KPIF_XE", release="flash", metric="mom", period="2026-11", decimals=2).value == "-0.48"
    kpi_1980 = find(rs, measure="KPI", release="final", metric="yoy", period="1980-01")
    assert kpi_1980.value == "" and kpi_1980.status == ".."


def test_request_selection():
    calls = []
    inf.fetch_inflation(fetcher=fixture_fetcher(calls), since="2026-08", now=NOW)
    assert [c[0] for c in calls] == ["TAB6596", "TAB6590", "TAB6593", "TAB6445", "TAB6394"]
    q = dict(calls[3][1])
    assert q["valueCodes[Tid]"] == ["from(2026M08)"]
    assert q["valueCodes[PrelAggr]"] == ["SKPI01,SKPI02,SKPI03"]
    assert q["outputFormat"] == ["json-stat2"]


def test_combined_prefers_final_and_fills_latest_month_with_flash():
    comb = inf.combined(rows())
    kpif = [c for c in comb if c["measure"] == "KPIF" and c["metric"] == "yoy"]
    assert [(c["period"], c["value"], c["release"]) for c in kpif[-2:]] == [
        ("2026-10", "1.1", "final"), ("2026-11", "1.9", "flash")]
    assert "KPIF     2026-11    1.9 %  (snabb-KPI)" in inf.headline(rows())


def test_flash_vs_final():
    diffs = {(d["measure"], d["metric"], d["period"]): d for d in inf.flash_vs_final(rows())}
    d = diffs[("KPIF", "yoy", "2026-10")]
    assert (d["flash"], d["final"], d["diff"]) == ("1.13", "1.1", "-0.03")


def test_vintages_are_appended_once_per_scb_update(tmp_path):
    path = tmp_path / "v.csv"
    first = rows()
    assert inf.append_vintages(path, first) == len(first)
    assert inf.append_vintages(path, rows()) == 0  # samma SCB-version igen
    newer = [r.__class__(**{**r.__dict__, "table_updated": "2026-12-11T07:00:00Z", "value": "1.0"})
             for r in first if r.table_id == "TAB6590" and r.period == "2026-10"]
    assert inf.append_vintages(path, newer) == len(newer)
    stored = inf.read_csv(path)
    assert len(stored) == len(first) + len(newer)
    latest = {(r.metric, r.period): r.value for r in inf.latest_vintage(stored) if r.table_id == "TAB6590"}
    assert latest[("yoy", "2026-10")] == "1.0"
    assert latest[("index", "2026-08")] == "123.43"  # äldre månader finns kvar


def test_label_change_is_rejected():
    doc = json.loads((FIX / "TAB6590.json").read_text())
    doc["dimension"]["ContentsCode"]["category"]["label"]["000007ZM"] = "Något annat"
    with pytest.raises(SCBError, match="mappningen"):
        inf.fetch_inflation(fetcher=lambda url: json.dumps(doc).encode() if "TAB6590" in url
                            else fixture_fetcher()(url), now=NOW)
