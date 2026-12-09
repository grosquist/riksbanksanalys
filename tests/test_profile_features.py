import pandas as pd

from riksbanksanalys.profile_features import profile_features


def _write(tmp_path):
    prof, prot = tmp_path / "profiler", tmp_path / "protokoll"
    prof.mkdir()
    prot.mkdir()
    pd.DataFrame([
        dict(meeting_id="2020-01-10", n_members=2, board_tone=0.5, tone_sd=0.1, n_dissent_dovish=0, n_dissent_hawkish=0),
        dict(meeting_id="2020-03-10", n_members=2, board_tone=-0.5, tone_sd=0.2, n_dissent_dovish=1, n_dissent_hawkish=0),
    ]).to_csv(prof / "board_meeting.csv", index=False)
    pd.DataFrame([
        dict(meeting_id="2020-01-10", member="Per Jansson", rel_tone=0.2, dissent_rate=0),
        dict(meeting_id="2020-01-10", member="Anna Breman", rel_tone=-0.2, dissent_rate=0),
        dict(meeting_id="2020-03-10", member="Per Jansson", rel_tone=0.1, dissent_rate=0),
        dict(meeting_id="2020-03-10", member="Anna Breman", rel_tone=-0.1, dissent_rate=-1),
    ]).to_csv(prof / "member_meeting.csv", index=False)
    pd.DataFrame([
        dict(id="2020-01-10", meeting_date="2020-01-10", published="2020-01-24"),
        dict(id="2020-03-10", meeting_date="2020-03-10", published=""),
    ]).to_csv(prot / "meetings.csv", index=False)
    return prof, prot


def test_only_published_minutes_are_used(tmp_path):
    prof, prot = _write(tmp_path)
    days = pd.DatetimeIndex(["2020-01-20", "2020-03-11", "2020-03-30"])
    X = profile_features(days, None, prof, prot)
    assert pd.isna(X.loc["2020-01-20", "tone_prev"])      # januariprotokollet ej publicerat än
    assert X.loc["2020-03-11", "tone_prev"] == 0.5        # marsmötets protokoll ej publicerat
    assert X.loc["2020-03-30", "tone_prev"] == -0.5       # publicerat 14 dagar efter mötet
    assert X.loc["2020-03-30", "dissent_prev"] == -1
    assert X.loc["2020-03-11", "mix_hawk"] == 0.0         # snitt av +0,2 och −0,2
