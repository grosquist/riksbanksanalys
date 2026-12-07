import csv
import io

from openpyxl import Workbook

from riksbanksanalys.riksbank_forecasts import parse_api_payload, parse_excel, write_outputs


def _payload():
    return {"data": [{"external_id": "SEQRATENAYNA", "vintages": [
        {"metadata": {"forecast_cutoff_date": "2026-06-30", "policy_round": "2026:3",
                      "policy_round_end_dtm": "2026-09-24"},
         "observations": [{"dt": "2026-03-31", "value": 1.75}, {"dt": "2026-06-30", "value": 1.75},
                          {"dt": "2026-06-30", "value": 1.75},  # dubblett
                          {"dt": "2026-09-30", "value": 1.75}, {"dt": "2026-12-31", "value": 1.85}]}]}]}


def _excel_bytes():
    wb = Workbook()
    ws = wb.active
    ws.title = "SEQRATENAYNA"
    ws.append(["ID", "SEQRATENAYNA"])
    for _ in range(5):
        ws.append(["x", "y"])
    ws.append([])
    ws.append(["PPR", "2014:6", "2014:5"])
    ws.append(["Publiceringsdatum", 41989, 41940])
    ws.append(["Sista utfallsdatum", 41912, 41912])
    ws.append(["Datum"])
    ws.append(["2014-09-30", 0.25, 0.25])
    ws.append(["2014-12-31", 0.0, 0.1])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_api_parse_dedupes_and_flags_forecast():
    obs = parse_api_payload("SEQRATENAYNA", _payload())
    assert len(obs) == 4
    assert [o.is_forecast for o in obs] == [False, False, True, True]
    assert obs[0].publication_date == "2026-09-24"


def test_excel_parse_dates():
    obs = parse_excel(_excel_bytes(), ["SEQRATENAYNA"], "excel_2007_2014")
    r6 = [o for o in obs if o.policy_round == "2014:6"]
    assert r6[0].publication_date == "2014-12-16"
    assert r6[0].forecast_cutoff_date == "2014-09-30"
    assert [o.value for o in r6 if o.is_forecast] == [0.0]


def test_write_outputs(tmp_path):
    obs = parse_api_payload("SEQRATENAYNA", _payload()) + parse_excel(_excel_bytes(), ["SEQRATENAYNA"], "x")
    counts = write_outputs(obs, tmp_path)
    assert counts == {"SEQRATENAYNA": 3}
    rows = list(csv.DictReader(open(tmp_path / "riksbank_forecasts.csv")))
    assert [r["policy_round"] for r in rows] == ["2014:5", "2014:6", "2026:3", "2026:3"]
    assert rows[-1]["horizon"] == "2"
