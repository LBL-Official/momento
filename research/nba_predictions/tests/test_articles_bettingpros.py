"""BettingPros article finder (fixtures only, no network)."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.articles import bettingpros  # noqa: E402
from nba_predictions.core import Game  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "articles"
D = dt.date(2026, 10, 12)


def G(eid, away, home, an, hn):
    return Game(eid, D.isoformat(), "2026-10-12T23:00:00Z", away, home, an, hn, "preseason", "STATUS_SCHEDULED")


GAMES = [G("1", "BKN", "WSH", "Brooklyn Nets", "Washington Wizards"),
         G("2", "OKC", "ATL", "Oklahoma City Thunder", "Atlanta Hawks"),
         G("3", "MIN", "NY", "Minnesota Timberwolves", "New York Knicks")]
ROUNDUP = "https://www.bettingpros.com/articles/nba-preseason-picks-predictions-monday-10-12/"


class FakeFetcher:
    def __init__(self):
        self.urls = []

    def get(self, url, headers=None):
        self.urls.append(url)
        if url == bettingpros.SITEMAP:
            return (FX / "bettingpros_sitemap.xml").read_text()
        if url == ROUNDUP:
            return (FX / "bettingpros_roundup.html").read_text()
        raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)


def test_candidates():
    items = bettingpros._listing((FX / "bettingpros_sitemap.xml").read_text())
    assert [u for u, _ in bettingpros.candidates(items, D, GAMES)] == [ROUNDUP]
    chi = [Game("9", "2026-10-09", "2026-10-10T00:00:00Z", "MEM", "CHI", "Memphis Grizzlies", "Chicago Bulls",
                "preseason", "STATUS_SCHEDULED")]
    got = bettingpros.candidates(items, dt.date(2026, 10, 9), chi)
    assert [(u.rsplit("/", 2)[-2], g.event_id) for u, g in got] == [("nba-picks-predictions-grizzlies-vs-bulls-friday", "9")]


def test_find_roundup():
    f = FakeFetcher()
    arts = bettingpros.find(f, D, GAMES)
    assert f.urls == [bettingpros.SITEMAP, ROUNDUP]
    by = {a["event_id"]: a for a in arts}
    assert set(by) == {"1", "2", "3"}               # the Lakers-Warriors section is not on this slate
    a = by["1"]
    assert a["author"] == "Colton Pool" and a["published"] == "2026-10-12T13:20:39+00:00"
    assert a["title"] == "NBA Preseason Picks & Predictions: Monday (10/12)"
    assert [(p["market"], p["side"], p["line"]) for p in a["picks"]] == [("moneyline", "away", None),
                                                                           ("total", "under", 222.5)]
    assert [(p["market"], p["side"]) for p in by["2"]["picks"]] == [("moneyline", "home")]   # player prop skipped
    (p,) = by["3"]["picks"]                         # the "Related articles" teaser is not read
    assert (p["source"], p["author"], p["market"], p["side"], p["line"]) == ("bettingpros.art", "Colton Pool",
                                                                             "spread", "home", -2.5)
