import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nba_predictions.core import Game  # noqa: E402
from nba_predictions.articles import covers  # noqa: E402

FX = ROOT / "tests" / "fixtures" / "articles"


def G(eid, date, away, home, an, hn, tip="23:00:00Z"):
    return Game(eid, date, f"{date}T{tip}", away, home, an, hn, "regular", "STATUS_SCHEDULED")


OCT11 = [G("1", "2026-10-11", "DAL", "HOU", "Dallas Mavericks", "Houston Rockets", "08:00:00Z"),
         G("2", "2026-10-11", "ORL", "CLE", "Orlando Magic", "Cleveland Cavaliers"),
         G("3", "2026-10-11", "MIL", "CHA", "Milwaukee Bucks", "Charlotte Hornets"),
         G("4", "2026-10-11", "CHI", "DEN", "Chicago Bulls", "Denver Nuggets")]
APR10 = [G("9", "2026-04-10", "PHI", "IND", "Philadelphia 76ers", "Indiana Pacers")]


class FakeFetcher:
    def __init__(self, pages):
        self.pages, self.got = pages, []

    def get(self, url, headers=None, timeout=25):
        self.got.append(url)
        return self.pages[url]


def test_slug_date():
    assert covers.slug_date("76ers-vs-pacers-prediction-picks-best-bets-sgp-friday-4-10-2026", 2026) == dt.date(2026, 4, 10)
    assert covers.slug_date("bulls-vs-knicks-prediction-picks-best-bets-sgp-friday-4-03-2026", 2026) == dt.date(2026, 4, 3)
    assert covers.slug_date("preseason-moneyline-predictions-picks-sunday-oct-11-2026", 2026) == dt.date(2026, 10, 11)
    assert covers.slug_date("76ers-vs-celtics-win-probability-odds-april-19-2026", 2026) == dt.date(2026, 4, 19)
    assert covers.slug_date("no-date-here", 2026) is None


def test_candidates_filters_by_date_sport_and_type():
    sm = (FX / "covers_editorial_sitemap.xml").read_text()
    c = covers.candidates(sm, dt.date(2026, 4, 10), APR10)
    assert [u for u, _ in c] == ["https://www.covers.com/nba/76ers-vs-pacers-prediction-picks-best-bets-sgp-friday-4-10-2026"]
    assert c[0][1].event_id == "9"                       # props, win-probability, other games and NFL dropped
    c = covers.candidates(sm, dt.date(2026, 10, 11), OCT11)
    assert [u for u, _ in c] == ["https://www.covers.com/nba/preseason-moneyline-predictions-picks-sunday-oct-11-2026"]
    assert c[0][1] is None                               # a slate roundup
    assert covers.candidates(sm, dt.date(2026, 10, 13), OCT11) == []


def test_single_game_article():
    page = (FX / "covers_single_game.html").read_text()
    [a] = covers.parse(page, "x", APR10[0], APR10)
    assert a["url"] == "https://www.covers.com/nba/76ers-vs-pacers-prediction-picks-best-bets-sgp-friday-4-10-2026"
    assert a["author"] == "Phil Naessens"
    assert a["published"] == "2026-04-10T13:28:00+00:00"
    assert a["title"].startswith("76ers vs Pacers Prediction")
    assert a["excerpt"] and len(a["excerpt"]) <= 280
    [p] = a["picks"]
    assert (p["source"], p["author"], p["kind"], p["market"], p["side"], p["line"]) == \
        ("covers.art", "Phil Naessens", "expert", "spread", "home", 15.0)


def test_roundup_one_record_per_game():
    page = (FX / "covers_roundup.html").read_text()
    arts = covers.parse(page, "x", None, OCT11)
    got = {a["event_id"]: [(p["market"], p["side"]) for p in a["picks"]] for a in arts}
    assert got == {"1": [("moneyline", "home")], "2": [("moneyline", "home")],
                   "3": [("moneyline", "away")], "4": [("moneyline", "home")]}
    assert {a["author"] for a in arts} == {"Ed Scimia"}
    assert all(a["picks"][0]["source"] == "covers.art" for a in arts)


def test_find_one_listing_plus_one_get_per_article():
    url = "https://www.covers.com/nba/preseason-moneyline-predictions-picks-sunday-oct-11-2026"
    f = FakeFetcher({covers.LISTING: (FX / "covers_editorial_sitemap.xml").read_text(),
                     url: (FX / "covers_roundup.html").read_text()})
    arts = covers.find(f, dt.date(2026, 10, 11), OCT11)
    assert len(arts) == 4 and f.got == [covers.LISTING, url]


def test_find_skips_blocked_and_http_errors():
    import urllib.error

    class F(FakeFetcher):
        def get(self, url, headers=None, timeout=25):
            if url != covers.LISTING:
                raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
            return super().get(url)

    f = F({covers.LISTING: (FX / "covers_editorial_sitemap.xml").read_text()})
    assert covers.find(f, dt.date(2026, 10, 11), OCT11) == []
    assert covers.parse("<html><title>Just a moment...</title></html>", "x", None, OCT11) == []
