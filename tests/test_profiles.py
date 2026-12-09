from riksbanksanalys import profiles as P
from riksbanksanalys.protocols import BOARD_MEMBERS


def test_tone_direction():
    h, d = P.tone("Inflationen blir högre än väntat och resursutnyttjandet stiger.")
    assert h > 0 and d == 0
    h, d = P.tone("Arbetslösheten väntas bli högre och tillväxten svagare.")
    assert d >= 2 and h == 0
    h, d = P.tone("Jag förordar att vi sänker reporäntan och en lägre räntebana.")
    assert d >= 2 and h == 0
    h, d = P.tone("Jag ser inget skäl att höja räntan nu.")
    assert d == 2 and h == 0  # negerad höjning räknas som duvaktig


def test_supply_stance_negation():
    look, act = P.supply_stance("Energiprisuppgången är tillfällig och vi bör se igenom den.")
    assert look >= 2 and act == 0
    look, act = P.supply_stance("Energipriserna är inte tillfälliga och riskerar att ge andrahandseffekter.")
    assert act >= 2 and look == 0


def test_sentences_keeps_initials():
    s = P.sentences("Vice riksbankschef Lars E.O. Svensson inledde med att säga något viktigt. Han fortsatte sedan med mer text.")
    assert len(s) == 2


def test_hand_coded_data_consistent():
    for d in P.DISSENTS:
        assert d.member in BOARD_MEMBERS
        assert d.direction in (-1, 0, 1)
        assert d.instrument in ("rate", "bs", "fx")
    assert {v.member for v in P.SUPPLY_VIEWS} <= set(BOARD_MEMBERS)


def test_build_relative_tone():
    rows = [
        dict(meeting_id="2020-01-01", speaker="Anna Breman", section_title="Diskussion", n_words="20",
             text="Jag förordar att vi sänker reporäntan. Arbetslösheten stiger."),
        dict(meeting_id="2020-01-01", speaker="Per Jansson", section_title="Diskussion", n_words="20",
             text="Inflationen stiger snabbt. Jag vill höja räntan."),
        dict(meeting_id="2020-01-01", speaker="", section_title="Penningpolitiskt beslut", n_words="5",
             text="Direktionen beslutade att lämna räntan oförändrad."),
    ]
    res = P.build(rows)
    mm = {r["member"]: r for r in res["member_meeting"]}
    assert mm["Anna Breman"]["rel_tone"] < 0 < mm["Per Jansson"]["rel_tone"]
    assert res["board_meeting"][0]["n_members"] == 2
