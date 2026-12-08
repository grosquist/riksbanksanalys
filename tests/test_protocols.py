from riksbanksanalys.protocols import (
    canonical_name, clean_text, date_from_filename, date_from_title,
    parse_archive_meeting, parse_archive_year, parse_new_site_list, split_statements,
)

PROTOKOLL = """SVERIGES RIKSBANK
Närvarande:
Riksbankschef Stefan Ingves
Vice riksbankschef Per Jansson (§ 1-2)
§ 1. Den ekonomiska utvecklingen
Jesper Hansson presenterade den senaste utvecklingen.
3
§ 2. Penningpolitisk diskussion
Vice riksbankschef Per Jansson inledde med att säga att han ställde sig bakom den penning-
politiska bedömningen.
Han ansåg att inflationen var för låg.
Förste vice riksbankschef Kerstin af Jochnick började med att instämma med vice
riksbankschef Per Jansson. Hon påpekade riskerna.
Vice riksbankschef Lars E.O. Svensson, som reserverade sig, menade att räntan borde sänkas.
Vice riksbankschef Barbro Wickman-
Parak sa att hon delade bilden.
§ 3. Penningpolitiskt beslut
Direktionen beslutade att lämna reporäntan oförändrad.
"""


def test_split_statements():
    st = split_statements(clean_text(PROTOKOLL), "2010-02-10", "2010-02-10")
    speakers = [s.speaker for s in st]
    assert speakers == ["", "Per Jansson", "Kerstin af Jochnick", "Lars E.O. Svensson", "Barbro Wickman-Parak"]
    assert st[1].section == "2"
    assert "penningpolitiska bedömningen" in st[1].text
    assert "Han ansåg" in st[1].text
    # omnämnande med liten bokstav startar inget nytt inlägg
    assert "riksbankschef Per Jansson. Hon påpekade" in st[2].text
    assert st[2].speaker_title == "Förste vice riksbankschef"
    assert "Direktionen beslutade" in st[4].text  # beslutsparagrafen hamnar i sista inlägget


def test_dates():
    assert date_from_title("Penningpolitiskt protokoll från direktionens sammanträde den 14 december 2010") == "2010-12-14"
    assert date_from_title("Protokoll från det penningpolitiska mötet 4 januari 2016") == "2016-01-04"
    assert date_from_title("Penningpolitiskt protokoll september 2020") == ""
    assert date_from_filename("https://x/Documents/Protokoll/Penningpolitiskt/2016/pro_penningpolitiskt_160906_sve.pdf") == "2016-09-06"
    assert date_from_filename("https://x/protokoll-fran-det-penningpolitiska-motet-den-25-november-2020.pdf") == "2020-11-25"


def test_canonical_name():
    assert canonical_name("Barbro Wickman- Parak") == "Barbro Wickman-Parak"
    assert canonical_name("Lars E. O. Svensson") == "Lars E.O. Svensson"
    assert canonical_name("Okänd Person") == "Okänd Person"


def test_parse_new_site_list():
    page = """<a href="/globalassets/media/dagordningar--protokoll/protokoll/penningpolitiskt/svenska/2020/protokoll-fran-det-penningpolitiska-motet-den-25-november-2020.pdf">
    <span>2020-12-07</span> <span>Protokoll från det penningpolitiska mötet den 25 november 2020</span> <span>(484,9 kB)</span></a>
    <a href="/globalassets/media/dagordningar--protokoll/protokoll/penningpolitiskt/engelska/2020/minutes.pdf">Minutes</a>
    <a href="/sv/annat/">Annat</a>"""
    ps = parse_new_site_list(page)
    assert len(ps) == 1
    assert ps[0].published == "2020-12-07"
    assert ps[0].title == "Protokoll från det penningpolitiska mötet den 25 november 2020"
    assert ps[0].pdf_url.startswith("https://www.riksbank.se/globalassets/")


def test_parse_archive():
    base = "https://archive.riksbank.se/sv/Webbarkiv/Publicerat/Penningpolitiska-protokoll/2016/index.html"
    page = """<a href="/sv/Webbarkiv/Publicerat/Penningpolitiska-protokoll/2016/index.html">2016</a>
    <a href="/sv/Webbarkiv/Publicerat/Penningpolitiska-protokoll/2016/Protokoll-fran-det-penningpolitiska-motet-den-6-september-2016/index.html">Protokoll från det penningpolitiska mötet den 6 september 2016</a>"""
    pages, pdfs = parse_archive_year(page, base, "2016")
    assert len(pages) == 1 and not pdfs
    mpage = """<p>Publicerad: 2016-09-21</p><a href="/Documents/Protokoll/Penningpolitiskt/2016/pro_penningpolitiskt_160906_sve.pdf">Protokoll</a>"""
    pdf, pub = parse_archive_meeting(mpage, pages[0][0])
    assert pdf == "https://archive.riksbank.se/Documents/Protokoll/Penningpolitiskt/2016/pro_penningpolitiskt_160906_sve.pdf"
    assert pub == "2016-09-21"
