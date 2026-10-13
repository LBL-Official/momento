"""CBS Sports article finder (no network; trimmed fixtures in fixtures/articles/cbs_*)."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nba_predictions.core import Game  # noqa: E402
from nba_predictions.articles import cbs, common  # noqa: E402

FX = ROOT / "tests" / "fixtures" / "articles"


def G(eid, date, away, home, an, hn, tip="23:59:00Z"):
    return Game(eid, date, f"{date}T{tip}", away, home, an, hn, "regular", "STATUS_SCHEDULED")


JAN27 = [G("1", "2026-01-27", "SAC", "NY", "Sacramento Kings", "New York Knicks"),
         G("2", "2026-01-27", "DET", "DEN", "Detroit Pistons", "Denver Nuggets"),
         G("3", "2026-01-27", "BKN", "PHX", "Brooklyn Nets", "Phoenix Suns"),
         G("4", "2026-01-27", "NO", "OKC", "New Orleans Pelicans", "Oklahoma City Thunder"),
         G("5", "2026-01-27", "LAC", "UTAH", "LA Clippers", "Utah Jazz")]


class FakeFetcher:
    def __init__(self, pages):
        self.pages, self.got = pages, []

    def get(self, url, headers=None, timeout=25):
        self.got.append(url)
        if url not in self.pages:
            raise urllib.error.HTTPError(url, 404, "nf", {}, None)
        return self.pages[url]


def fx(n):
    return (FX / n).read_text()


def test_candidates():
    singles, roundups = cbs.candidates(common.listing(fx("cbs_news_sitemap.xml")), dt.date(2026, 1, 27), JAN27)
    assert sorted(u for u, _ in singles) == [
        "https://www.cbssports.com/betting/news/kings-vs-knicks-picks-prediction-odds-from-expert-tuesday/",
        "https://www.cbssports.com/nba/news/knicks-kings-odds-prediction-spread-time-2026-nba-picks-january-27/"]
    # trade-deadline piece ("deadline" is not "line"), SGP, the Jan 25 game and the NFL piece are dropped
    assert roundups == ["https://www.cbssports.com/nba/news/nba-predictions-best-bets-pelicans-vs-thunder-spread-bet-"
                        "among-top-picks-you-can-make-for-tuesday-jan-27/"]


def test_single_reads_free_model_lean_only_from_the_body():
    a = cbs.single(None, "u", JAN27[0], page=fx("cbs_single.html"))
    assert a["author"] == "Ross Kelly"
    assert a["published"] == "2026-01-27T22:15:31+00:00"
    assert [(p["author"], p["kind"], p["market"], p["side"], p["line"], p["source"]) for p in a["picks"]] == [
        ("SportsLine Projection Model", "model", "total", "over", 227.5, "cbs.art")]
    # the gated ATS pick is not invented, and the sidebar "Pick: Lakers -5" is outside the body
    assert all(p["market"] != "spread" for p in a["picks"])


def test_roundup_heading_picks():
    arts = cbs.roundup(fx("cbs_roundup.html"), "u", JAN27)
    got = {(a["away"], a["home"]): [(p["kind"], p["market"], p["side"], p["line"]) for p in a["picks"]] for a in arts}
    assert got == {("DET", "DEN"): [("model", "spread", "away", -7.0)],
                   ("BKN", "PHX"): [("model", "total", "over", 210.5)],
                   ("NO", "OKC"): [("model", "spread", "home", -14.5)]}
    assert {a["author"] for a in arts} == {"James Holliman"}


def test_heading_pick():
    g = JAN27[1]
    assert cbs.heading_pick("Pistons -7 vs. Nuggets", g) == {"market": "spread", "side": "away", "line": -7.0}
    assert cbs.heading_pick("Nuggets ML vs. Pistons", g)["market"] == "moneyline"
    assert cbs.heading_pick("Pistons vs. Nuggets Under 231.5", g) == {"market": "total", "side": "under", "line": 231.5}


def test_find_end_to_end():
    single = "https://www.cbssports.com/nba/news/knicks-kings-odds-prediction-spread-time-2026-nba-picks-january-27/"
    roundup = ("https://www.cbssports.com/nba/news/nba-predictions-best-bets-pelicans-vs-thunder-spread-bet-among-top-"
               "picks-you-can-make-for-tuesday-jan-27/")
    f = FakeFetcher({cbs.SITEMAPS[0]: fx("cbs_news_sitemap.xml"), single: fx("cbs_single.html"),
                     roundup: fx("cbs_roundup.html")})   # betting sitemap 404s, the expert article 404s
    arts = cbs.find(f, dt.date(2026, 1, 27), JAN27)
    assert sum(len(a["picks"]) for a in arts) == 4
    assert len(f.got) == 5
