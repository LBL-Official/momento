"""FanDuel Research article finder (fixtures only, no network)."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.articles import fanduel  # noqa: E402
from nba_predictions.core import Game  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "articles"
D = dt.date(2026, 2, 11)


def G(eid, away, home, an, hn):
    return Game(eid, D.isoformat(), "2026-02-12T00:30:00Z", away, home, an, hn, "regular", "STATUS_SCHEDULED")


GAMES = [G("1", "NY", "PHI", "New York Knicks", "Philadelphia 76ers"),
         G("2", "SAC", "UTAH", "Sacramento Kings", "Utah Jazz"),
         G("3", "MEM", "DEN", "Memphis Grizzlies", "Denver Nuggets")]
BASE = "https://www.fanduel.com/research/"
PAGES = {
    "sitemaps/2026/2/article-sitemap.xml": "fanduel_sitemap.xml",
    "76ers-vs-knicks-prediction-nba-odds-spread-best-bets-for-2-11-2026": "fanduel_preview.html",
    "nba-bets-bets-picks-wednesday-2-11-26": "fanduel_roundup.html",
    "nba-predictions-odds-2-11-2026": "fanduel_predictions_odds.html",
}


class FakeFetcher:
    def __init__(self):
        self.urls = []

    def get(self, url, headers=None):
        self.urls.append(url)
        name = PAGES.get(url[len(BASE):])
        if not name:
            raise urllib.error.HTTPError(url, 404, "not found", {}, None)
        return (FX / name).read_text()


def test_candidates_filter_by_slug_date_and_sport():
    urls = fanduel._URL.findall((FX / "fanduel_sitemap.xml").read_text())
    got = {u.rsplit("/", 1)[-1]: (g.event_id if g else None) for u, g in fanduel.candidates(urls, D, GAMES)}
    assert got == {"nba-bets-bets-picks-wednesday-2-11-26": None,
                   "76ers-vs-knicks-prediction-nba-odds-spread-best-bets-for-2-11-2026": "1",
                   "nba-predictions-odds-2-11-2026": None,
                   # undated playoff-style game page, lastmod on the slate date
                   "knicks-vs-76ers-nba-best-bets-picks-and-same-game-parlay": "1"}


def test_find_end_to_end():
    f = FakeFetcher()
    arts = fanduel.find(f, D, GAMES)
    assert f.urls[0].endswith("sitemaps/2026/2/article-sitemap.xml")
    assert len(f.urls) == 5  # 1 listing + 4 candidates (the SGP page 404s and is skipped)
    by = {(a["url"].rsplit("/", 1)[-1], a["event_id"]): a for a in arts}

    pv = by[("76ers-vs-knicks-prediction-nba-odds-spread-best-bets-for-2-11-2026", "1")]
    assert pv["author"] == "Data Skrive" and pv["published"] == "2026-02-11T11:45:17+00:00"
    assert pv["title"].startswith("76ers vs. Knicks Prediction")
    assert pv["excerpt"].startswith("Find 76ers vs. Knicks predictions")
    (p,) = pv["picks"]
    assert (p["source"], p["kind"], p["market"], p["side"], p["prob"]) == ("fanduel.art", "expert", "moneyline", "home", 0.563)

    rb = {e: a for (u, e), a in by.items() if u == "nba-bets-bets-picks-wednesday-2-11-26"}
    assert rb["3"]["picks"] == []                      # first-half spread is skipped
    (p,) = rb["2"]["picks"]
    assert (p["author"], p["market"], p["side"], p["line"]) == ("Austan Kas", "total", "under", 230.5)
    (p,) = rb["1"]["picks"]                            # "-- Knicks +2.5" on the heading line
    assert (p["market"], p["side"], p["line"]) == ("spread", "away", 2.5)

    po = {e: a for (u, e), a in by.items() if u == "nba-predictions-odds-2-11-2026"}
    assert set(po) == {"1", "2"}
    assert [(p["side"], p["prob"]) for p in po["2"]["picks"]] == [("home", 0.6189)]
