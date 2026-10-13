"""Picks and Parlays article finder (fixtures only, no network).

Fixtures: two real 2025-26 regular-season previews for 2026-04-03 (BOS at MIL by Kim Smith, labelled picks; ATL at
BKN by Eddie Kline, prose pick), trimmed; the news sitemap keeps two real 2026-10-12 entries and adds those previews
(plus a 4/2 one) with their own URL / title / publication time."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.articles import picksandparlays as pp  # noqa: E402
from nba_predictions.core import Game  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "articles"
B = "https://picksandparlays.net/free-picks/nba/"
ATL_BKN = B + "atlanta-hawks-vs-brooklyn-nets-picks-and-prediction-for-friday-april-3-2026"
BOS_MIL = B + "boston-celtics-vs-milwaukee-bucks-picks-and-predictions-for-friday-april-3-2026"
PAGES = {pp.SITEMAP: "picksandparlays_news_sitemap.xml", ATL_BKN: "picksandparlays_prose.html",
         BOS_MIL: "picksandparlays_labelled.html"}
D = dt.date(2026, 4, 3)


def G(eid, tip, away, home, an, hn, date="2026-04-03"):
    return Game(eid, date, tip, away, home, an, hn, "regular", "STATUS_SCHEDULED")


GAMES = [G("1", "2026-04-03T23:30:00Z", "ATL", "BKN", "Atlanta Hawks", "Brooklyn Nets"),
         G("2", "2026-04-04T00:00:00Z", "BOS", "MIL", "Boston Celtics", "Milwaukee Bucks"),
         G("3", "2026-04-03T23:00:00Z", "MIN", "DET", "Minnesota Timberwolves", "Detroit Pistons")]


class FakeFetcher:
    def __init__(self):
        self.urls = []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        if url in PAGES:
            return (FX / PAGES[url]).read_text()
        raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)


def test_candidates():
    xml = (FX / "picksandparlays_news_sitemap.xml").read_text()
    got = pp.candidates(xml, D, GAMES)
    assert [(u, g.event_id) for u, g in got] == [(ATL_BKN, "1"), (BOS_MIL, "2")]   # MIN-DET slug says April 2


def test_find():
    f = FakeFetcher()
    by = {a["event_id"]: a for a in pp.find(f, D, GAMES)}
    assert f.urls == [pp.SITEMAP, ATL_BKN, BOS_MIL]
    a = by["2"]
    assert (a["author"], a["published"]) == ("Kim Smith", "2026-04-03T05:25:52+00:00")
    assert [(p["source"], p["author"], p["market"], p["side"], p["line"], p["proj_away"], p["proj_home"])
            for p in a["picks"]] == [
        ("picksandparlays.art", "Kim Smith", "spread", "away", -16.5, None, None),
        ("picksandparlays.art", "Kim Smith", "total", "under", 217.5, None, None),
        ("picksandparlays.art", "Kim Smith", "moneyline", "away", None, 112, 98)]   # "Boston Celtics 112 – ... 98"
    b = by["1"]                                         # prose: "Final Score Prediction, Atlanta Hawks win 125-103."
    assert b["author"] == "Eddie Kline"
    assert [(p["market"], p["side"], p["proj_away"], p["proj_home"]) for p in b["picks"]] == [
        ("moneyline", "away", 125, 103)]


def test_prose_cover_and_city():
    g = G("9", "2026-04-02T00:00:00Z", "MIL", "HOU", "Milwaukee Bucks", "Houston Rockets", "2026-04-01")
    body = ("Rockets vs Bucks Pick\nExpect the Rockets to cover the -13.5 spread at home in this game. "
            "Final score prediction, Rockets win 124-108.")
    page = f'<html><head><meta name="author" content="Jeremy O\'Quinn"></head><body><p>{body}</p></body></html>'
    a = pp.parse(page, "u", g)
    assert [(p["market"], p["side"], p["line"]) for p in a["picks"]] == [("spread", "home", -13.5),
                                                                        ("moneyline", "home", None)]
    a = pp.parse(page.replace("the Rockets to", "Houston to").replace(", Rockets win", ", Houston win"), "u", g)
    assert [(p["market"], p["side"]) for p in a["picks"]] == [("spread", "home"), ("moneyline", "home")]
