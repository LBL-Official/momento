"""Dimers article finder (fixtures only, no network)."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.articles import dimers  # noqa: E402
from nba_predictions.core import Game  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "articles"
D = dt.date(2026, 3, 11)


def G(eid, away, home, an, hn):
    return Game(eid, D.isoformat(), "2026-03-11T23:30:00Z", away, home, an, hn, "regular", "STATUS_SCHEDULED")


GAMES = [G("1", "CLE", "ORL", "Cleveland Cavaliers", "Orlando Magic"),
         G("2", "CHA", "SAC", "Charlotte Hornets", "Sacramento Kings"),
         G("3", "MIN", "LAC", "Minnesota Timberwolves", "LA Clippers")]
PAGES = {
    dimers.NEWS: "dimers_news_sitemap.xml",
    "https://www.dimers.com/nba/news/cleveland-cavaliers-vs-orlando-magic-prediction-nba-wednesday-03-11-2026-ac":
        "dimers_preview.html",
    "https://www.dimers.com/nba/news/nba-best-bets-wednesday-03-11-2026-ac": "dimers_best_bets.html",
}


class FakeFetcher:
    def __init__(self):
        self.urls = []

    def get(self, url, headers=None):
        self.urls.append(url)
        if url not in PAGES:
            raise urllib.error.HTTPError(url, 404, "not found", {}, None)
        return (FX / PAGES[url]).read_text()


def test_find_preview_pick_box_and_best_bets():
    f = FakeFetcher()
    arts = dimers.find(f, D, GAMES)
    assert f.urls == [dimers.NEWS, *list(PAGES)[1:]]   # props / first basket / MVP / other dates / WNBA skipped
    pv = [a for a in arts if "cavaliers-vs-orlando" in a["url"]][0]
    assert pv["author"] == "Dave Garofolo" and pv["event_id"] == "1"
    assert pv["published"].startswith("2026-03-11T11:05:19")
    ps = {p["market"]: p for p in pv["picks"]}
    assert (ps["spread"]["side"], ps["spread"]["line"], ps["spread"]["prob"]) == ("away", -3.5, 0.51)
    ml = ps["moneyline"]
    assert (ml["side"], ml["prob"], ml["proj_away"], ml["proj_home"]) == ("away", 0.63, 115, 111)
    assert "best bet" in ml["note"] and ml["source"] == "dimers.art" and ml["kind"] == "expert"
    assert (ps["total"]["side"], ps["total"]["line"]) == ("over", 226.5)

    bb = {a["event_id"]: a for a in arts if "best-bets" in a["url"]}
    # the Thursday 76ers play is not on this slate; the Wednesday plays are
    assert set(bb) == {"1", "2", "3"}
    (p,) = bb["2"]["picks"]
    assert (p["author"], p["market"], p["side"], p["line"], p["prob"]) == ("Mac Douglass", "spread", "home", 14.5, 0.57)
    (p,) = bb["3"]["picks"]
    assert (p["market"], p["side"], p["prob"]) == ("moneyline", "home", 0.562)
    (p,) = bb["1"]["picks"]
    assert (p["market"], p["side"], p["line"]) == ("total", "over", 226.5)


def test_no_nba_articles_is_empty():
    class Empty(FakeFetcher):
        def get(self, url, headers=None):
            self.urls.append(url)
            return '<urlset><url><loc>https://www.dimers.com/wnba/news/x-prediction-10-12-2026-ac</loc></url></urlset>'
    f = Empty()
    assert dimers.find(f, dt.date.today(), GAMES) == [] and f.urls == [dimers.NEWS]
