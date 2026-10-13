"""USA TODAY Sportsbook Wire article finder (fixtures only, no network).

Fixtures: two real 2025-26 regular-season previews (CLE at LAL 2026-03-31 by Daniel Dobish, PHI at MIA 2026-03-30 by
Ryan Dodson), trimmed with the page's own unquoted Gannett attributes kept; the news sitemap keeps two real
2026-10-12 entries and adds those previews (plus a prop article) with their own URL / title / publication time."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.articles import sportsbookwire as sbw  # noqa: E402
from nba_predictions.core import Game  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "articles"
B = "https://sportsbookwire.usatoday.com/story/sports/nba/"
CLE_LAL = B + "2026/03/31/cavaliers-at-lakers-odds-picks-and-predictions/89406666007/"
PHI_MIA = B + "2026/03/30/76ers-at-heat-odds-picks-and-predictions/89386666007/"
PAGES = {sbw.SITEMAP: "sportsbookwire_news_sitemap.xml", CLE_LAL: "sportsbookwire_preview.html",
         PHI_MIA: "sportsbookwire_pass.html"}


def G(eid, date, tip, away, home, an, hn):
    return Game(eid, date, tip, away, home, an, hn, "regular", "STATUS_SCHEDULED")


MAR31 = [G("1", "2026-03-31", "2026-04-01T02:30:00Z", "CLE", "LAL", "Cleveland Cavaliers", "Los Angeles Lakers")]
MAR30 = [G("2", "2026-03-30", "2026-03-30T23:30:00Z", "PHI", "MIA", "Philadelphia 76ers", "Miami Heat")]


class FakeFetcher:
    def __init__(self):
        self.urls = []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        if url in PAGES:
            return (FX / PAGES[url]).read_text()
        raise urllib.error.HTTPError(url, 404, "not found", {}, None)


def test_candidates():
    xml = (FX / "sportsbookwire_news_sitemap.xml").read_text()
    assert sbw.candidates(xml, dt.date(2026, 3, 31), MAR31) == [(CLE_LAL, MAR31[0])]   # prop article skipped
    assert sbw.candidates(xml, dt.date(2026, 3, 30), MAR30) == [(PHI_MIA, MAR30[0])]
    late = [G("1", "2026-04-03", "2026-04-04T02:30:00Z", "CLE", "LAL", "Cleveland Cavaliers", "Los Angeles Lakers")]
    assert sbw.candidates(xml, dt.date(2026, 4, 3), late) == []                         # published > 36 h before tip


def test_find_all_three_markets():
    f = FakeFetcher()
    (a,) = sbw.find(f, dt.date(2026, 3, 31), MAR31)
    assert f.urls == [sbw.SITEMAP, CLE_LAL]
    assert (a["author"], a["published"]) == ("Daniel Dobish", "2026-03-31T19:59:26+00:00")
    assert a["title"] == "Cleveland Cavaliers at LA Lakers odds, picks and predictions"
    assert a["excerpt"].startswith("The Cleveland Cavaliers and Los Angeles Lakers meet Tuesday")
    got = [(p["source"], p["author"], p["market"], p["side"], p["line"], p["proj_away"], p["proj_home"])
           for p in a["picks"]]
    assert got == [("sportsbookwire.art", "Daniel Dobish", "moneyline", "away", None, 122, 117),   # "Back the CAVALIERS"
                   ("sportsbookwire.art", "Daniel Dobish", "spread", "away", 2.5, None, None),
                   ("sportsbookwire.art", "Daniel Dobish", "total", "over", 234.5, None, None)]


def test_moneyline_pass_keeps_projected_winner():
    (a,) = sbw.find(FakeFetcher(), dt.date(2026, 3, 30), MAR30)
    assert a["author"] == "Ryan Dodson"
    got = [(p["market"], p["side"], p["line"], p["proj_away"], p["proj_home"]) for p in a["picks"]]
    assert got == [("moneyline", "away", None, 130, 124),          # "Prediction: 76ers 130, Heat 124"; ML says PASS
                   ("spread", "away", -2.5, None, None),           # "Take the 76ERS -2.5 (-110)"
                   ("total", "over", 245.5, None, None)]           # "Go OVER 245.5 (-115)"


def test_quote_unquoted_attributes():
    assert sbw._quote('<meta property=og:url content=https://x.com/a/ />') == \
        '<meta property="og:url" content="https://x.com/a/" >'
    assert sbw._quote('<meta name=description content="a b=c d"/>') == '<meta name="description" content="a b=c d">'


def test_no_byline_no_picks():
    page = (FX / "sportsbookwire_preview.html").read_text().replace("Daniel Dobish", "")
    a = sbw.parse(page, CLE_LAL, MAR31[0])
    assert a["author"] == "" and a["picks"] == []
