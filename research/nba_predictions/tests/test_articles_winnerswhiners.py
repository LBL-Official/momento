"""Winners and Whiners article finder (fixtures only, no network).

All fixtures are trimmed copies of real pages: four entries of the /free-picks/nba index (pages 10 and 40, April and
January 2026) and five 2025-26 regular-season articles, one per house style of stating the pick."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.articles import winnerswhiners as ww  # noqa: E402
from nba_predictions.core import Game  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "articles"
P = ww.BASE + "/free-picks/nba/"
ATLCLE = P + "atlanta-hawks-vs-cleveland-cavaliers-picks-prediction-odds-and-line-movement-for-wednesday-april-8-2026"
MINORL = P + "minnesota-timberwolves-vs-orlando-magic-picks-prediction-odds-and-line-movement-for-wednesday-april-8-2026"


def G(eid, date, tip, away, home, an, hn):
    return Game(eid, date, tip, away, home, an, hn, "regular", "STATUS_SCHEDULED")


ATL_CLE = G("1", "2026-04-08", "2026-04-08T23:30:00Z", "ATL", "CLE", "Atlanta Hawks", "Cleveland Cavaliers")
MIN_ORL = G("2", "2026-04-08", "2026-04-08T23:00:00Z", "MIN", "ORL", "Minnesota Timberwolves", "Orlando Magic")
LAL_CHI = G("3", "2026-01-26", "2026-01-27T01:00:00Z", "LAL", "CHI", "Los Angeles Lakers", "Chicago Bulls")
TOR_OKC = G("4", "2026-01-25", "2026-01-26T00:00:00Z", "TOR", "OKC", "Toronto Raptors", "Oklahoma City Thunder")
GS_NY = G("5", "2026-03-15", "2026-03-15T17:00:00Z", "GS", "NY", "Golden State Warriors", "New York Knicks")
DET_TOR = G("6", "2026-03-15", "2026-03-15T22:00:00Z", "DET", "TOR", "Detroit Pistons", "Toronto Raptors")


class FakeFetcher:
    def __init__(self):
        self.urls = []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        if url == ww.LISTING:
            return (FX / "winnerswhiners_listing.html").read_text()
        if url == ATLCLE:
            return (FX / "winnerswhiners_hawks_cavaliers.html").read_text()
        raise urllib.error.HTTPError(url, 404, "not found", {}, None)


def picks(name, g):
    a = ww.parse((FX / name).read_text(), "u", g)
    return a, [(p["market"], p["side"], p["line"]) for p in a["picks"]]


def test_listing_and_candidates():
    page = (FX / "winnerswhiners_listing.html").read_text()
    items = ww.listing(page)
    assert len(items) == 4
    assert items[1] == {"url": ATLCLE, "author": "Kyle Kargel", "published": "2026-04-08T09:04:00-04:00",
                        "title": "Atlanta Hawks vs Cleveland Cavaliers Picks, Prediction, Odds, and Line Movement for "
                                 "Wednesday April 8 2026"}
    d = dt.date(2026, 4, 8)
    assert ww.candidates(page, d, [ATL_CLE, MIN_ORL]) == [(MINORL, MIN_ORL), (ATLCLE, ATL_CLE)]
    assert ww.candidates(page, dt.date(2027, 4, 8), [ATL_CLE]) == []
    assert [u for u, _ in ww.candidates(page, dt.date(2026, 1, 26), [LAL_CHI])] == \
        [P + "los-angeles-lakers-vs-chicago-bulls-picks-and-predictions-for-monday-january-26-2026"]


def test_find_quick_picks_box():
    f = FakeFetcher()
    (a,) = ww.find(f, dt.date(2026, 4, 8), [ATL_CLE, MIN_ORL])    # the MIN-ORL page 404s and is skipped
    assert f.urls == [ww.LISTING, MINORL, ATLCLE]
    assert a["author"] == "Kyle Kargel" and a["published"] == "2026-04-08T13:46:43+00:00"
    assert [(p["source"], p["market"], p["side"], p["line"], p["proj_away"], p["proj_home"]) for p in a["picks"]] == [
        ("winnerswhiners.art", "spread", "home", -1.5, None, None),
        ("winnerswhiners.art", "total", "under", 236.5, None, None),
        ("winnerswhiners.art", "moneyline", "home", None, 108, 119)]
    assert a["pick_lines"][0] == "Spread: Cavaliers -1.5"


def test_pick_label_lines_and_score():
    a, got = picks("winnerswhiners_lakers_bulls.html", LAL_CHI)
    assert a["author"] == "Kim Smith"
    assert got == [("spread", "away", -1.5), ("total", "over", 234.0), ("moneyline", "away", None)]
    assert (a["picks"][2]["proj_away"], a["picks"][2]["proj_home"]) == (121, 117)


def test_bet_line_under_heading_without_number():
    a, got = picks("winnerswhiners_raptors_thunder.html", TOR_OKC)
    assert a["author"] == "Bosun Akinpelu"
    assert got == [("spread", "home", None), ("total", "under", None)]     # graded on the closing line


def test_take_sentence_when_only_prose():
    a, got = picks("winnerswhiners_warriors_knicks.html", GS_NY)
    assert a["author"] == "Cameron Ross"
    assert got == [("spread", "home", None), ("total", "under", None)]
    assert a["pick_lines"][0].startswith("Take the New York Knicks on Sunday afternoon to cover")


def test_bare_city_and_win_score():
    a, got = picks("winnerswhiners_pistons_raptors.html", DET_TOR)
    assert a["author"] == "Eddie Kline"
    assert got == [("spread", "home", None), ("total", "under", None), ("moneyline", "home", None)]
    assert (a["picks"][2]["proj_home"], a["picks"][2]["proj_away"]) == (110, 105)


def test_bet_line():
    assert ww.bet_line("Denver -2.5 (4 units)", G("7", "2026-03-14", "2026-03-15T00:30:00Z", "DEN", "LAL",
                                                   "Denver Nuggets", "Los Angeles Lakers")) == \
        {"market": "spread", "side": "away", "line": -2.5}
    assert ww.bet_line("Jalen Brunson Over 25.5 points", GS_NY) is None
    assert ww.bet_line("Knicks Over 115.5", GS_NY) is None                     # team total


def test_no_byline_no_picks():
    page = (FX / "winnerswhiners_lakers_bulls.html").read_text().replace("Kim Smith", "")
    a = ww.parse(page, "u", LAL_CHI)
    assert a["author"] == "" and a["picks"] == []
