"""WagerTalk free-picks finder (fixtures only, no network).

The fixture is a trimmed copy of the real /free-sports-picks/nba page captured 2026-10-12: Jimmy Adams' free pick on
the Oct. 21 regular-season opener (Warriors at Lakers) and Hakeem Profit's season-wins future."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.articles import wagertalk as wt  # noqa: E402
from nba_predictions.core import Game  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "articles"
D = dt.date(2026, 10, 21)
GS_LAL = Game("1", "2026-10-21", "2026-10-22T02:10:00Z", "GS", "LAL", "Golden State Warriors", "Los Angeles Lakers",
              "regular", "STATUS_SCHEDULED")
MIL_WSH = Game("2", "2026-10-21", "2026-10-21T23:00:00Z", "MIL", "WSH", "Milwaukee Bucks", "Washington Wizards",
               "regular", "STATUS_SCHEDULED")


class FakeFetcher:
    def __init__(self):
        self.urls = []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        if url == wt.LISTING:
            return (FX / "wagertalk_nba_free_picks.html").read_text()
        raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)


def test_cards():
    cs = wt.cards((FX / "wagertalk_nba_free_picks.html").read_text())
    assert [(c["capper"], c["event"], c["play"]) for c in cs] == [
        ("Jimmy Adams", "(523) Golden State Warriors at (524) Los Angeles Lakers: Spread",
         "Golden State Warriors +5.5 (-110)"),
        ("Hakeem Profit", "Washington Wizards Season Wins", "Wizards over 34.5 wins (-105)")]


def test_find_free_pick():
    f = FakeFetcher()
    (a,) = wt.find(f, D, [GS_LAL, MIL_WSH])            # the season-wins future is not a game pick
    assert f.urls == [wt.LISTING]                        # the page is the listing and the article: one GET
    assert a["url"] == wt.LISTING + "#jimmy-adams" and a["author"] == "Jimmy Adams" and a["published"] is None
    assert a["excerpt"].startswith("NBA free picks and predictions from WagerTalk")
    (p,) = a["picks"]
    assert (p["source"], p["kind"], p["market"], p["side"], p["line"]) == ("wagertalk.art", "expert", "spread", "away", 5.5)
    assert a["pick_lines"] == ["Play: Golden State Warriors +5.5 (-110)"]
    assert wt.find(FakeFetcher(), dt.date(2026, 10, 13), [GS_LAL]) == []     # another slate date


def test_play_markets():
    assert wt.play("Total Under 227.5 (-110)", "Total", GS_LAL) == {"market": "total", "side": "under", "line": 227.5}
    assert wt.play("Los Angeles Lakers (-150)", "Money Line", GS_LAL) == {"market": "moneyline", "side": "home",
                                                                          "line": None}
    assert wt.play("LeBron James Over 24.5 Points", "Player Props", GS_LAL) is None
