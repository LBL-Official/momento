"""Pickdawgz article finder (fixtures only, no network).

Fixtures: two real 2025-26 regular-season previews (ATL at MIL 2026-03-04 by Randy Chambers, DAL at ORL 2026-03-05
by Peter Tran, whose pick names the city only), trimmed; the news sitemap keeps two real 2026-10-13 entries and adds
those previews (plus a June one) with their own URL / title / publication time."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.articles import pickdawgz as pd  # noqa: E402
from nba_predictions.core import Game  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "articles"
B = "https://pickdawgz.com/nba-picks/"
ATL_MIL = B + "atlanta-hawks-vs-milwaukee-bucks-prediction-3-4-2026-todays-nba-picks-2026-03-04/"
DAL_ORL = B + "dallas-mavericks-vs-orlando-magic-prediction-3-5-2026-todays-nba-picks-2026-03-05/"
PAGES = {pd.SITEMAP: "pickdawgz_news_sitemap.xml", ATL_MIL: "pickdawgz_preview.html", DAL_ORL: "pickdawgz_city.html"}


def G(eid, date, tip, away, home, an, hn):
    return Game(eid, date, tip, away, home, an, hn, "regular", "STATUS_SCHEDULED")


MAR4 = [G("1", "2026-03-04", "2026-03-05T01:00:00Z", "ATL", "MIL", "Atlanta Hawks", "Milwaukee Bucks")]
MAR5 = [G("2", "2026-03-05", "2026-03-06T00:00:00Z", "DAL", "ORL", "Dallas Mavericks", "Orlando Magic")]


class FakeFetcher:
    def __init__(self):
        self.urls = []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        if url in PAGES:
            return (FX / PAGES[url]).read_text()
        raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)


def test_slug_date():
    assert pd.slug_date("new-york-knicks-vs-san-antonio-spurs-prediction-6-13-2026-todays-nba-picks") == \
        dt.date(2026, 6, 13)
    assert pd.slug_date("atlanta-hawks-vs-milwaukee-bucks-prediction-3-4-2026-todays-nba-picks-2026-03-04") == \
        dt.date(2026, 3, 4)


def test_candidates():
    xml = (FX / "pickdawgz_news_sitemap.xml").read_text()
    assert pd.candidates(xml, dt.date(2026, 3, 4), MAR4) == [(ATL_MIL, MAR4[0])]
    assert pd.candidates(xml, dt.date(2026, 3, 5), MAR5) == [(DAL_ORL, MAR5[0])]
    assert pd.candidates(xml, dt.date(2026, 3, 6), MAR5) == []          # slug date 3-5


def test_find():
    f = FakeFetcher()
    (a,) = pd.find(f, dt.date(2026, 3, 4), MAR4)
    assert f.urls == [pd.SITEMAP, ATL_MIL]
    assert (a["author"], a["published"]) == ("Randy Chambers", "2026-03-04T09:41:04+00:00")
    assert a["excerpt"].startswith("The Atlanta Hawks and Milwaukee Bucks meet Wednesday")
    (p,) = a["picks"]
    assert (p["source"], p["author"], p["market"], p["side"], p["line"]) == (
        "pickdawgz.art", "Randy Chambers", "spread", "away", 1.5)


def test_city_only_pick():
    (a,) = pd.find(FakeFetcher(), dt.date(2026, 3, 5), MAR5)
    assert a["author"] == "Peter Tran"
    assert [(p["market"], p["side"], p["line"]) for p in a["picks"]] == [("spread", "away", 8.5)]   # "Pick: Dallas +8.5"


def test_city_names_two_la_teams_left_alone():
    g = G("3", "2026-03-05", "2026-03-06T03:30:00Z", "LAC", "LAL", "LA Clippers", "Los Angeles Lakers")
    assert pd.city_names("Pick: Los Angeles +3", g) == "Pick: Los Angeles +3"
    g = G("4", "2026-03-05", "2026-03-06T03:30:00Z", "NY", "LAL", "New York Knicks", "Los Angeles Lakers")
    assert pd.city_names("Pick: Los Angeles +3; New York Knicks", g) == "Pick: Los Angeles Lakers +3; New York Knicks"
