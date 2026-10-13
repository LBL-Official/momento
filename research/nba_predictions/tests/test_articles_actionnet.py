"""Action Network article finder (no network; trimmed fixtures in fixtures/articles/actionnet_*)."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nba_predictions.core import Game  # noqa: E402
from nba_predictions.articles import actionnet, common  # noqa: E402

FX = ROOT / "tests" / "fixtures" / "articles"
AN = "https://www.actionnetwork.com/nba/"


def G(eid, date, away, home, an, hn, tip="23:00:00Z", st="regular"):
    return Game(eid, date, f"{date}T{tip}", away, home, an, hn, st, "STATUS_SCHEDULED")


OCT12 = [G("1", "2026-10-12", "MIN", "NY", "Minnesota Timberwolves", "New York Knicks", "23:30:00Z", "preseason"),
         G("2", "2026-10-12", "SA", "UTAH", "San Antonio Spurs", "Utah Jazz", "23:59:00Z", "preseason"),
         G("3", "2026-10-12", "GS", "LAL", "Golden State Warriors", "Los Angeles Lakers", "02:00:00Z", "preseason")]
JAN14 = [G("11", "2026-01-14", "CLE", "PHI", "Cleveland Cavaliers", "Philadelphia 76ers"),
         G("12", "2026-01-14", "TOR", "IND", "Toronto Raptors", "Indiana Pacers"),
         G("13", "2026-01-14", "DEN", "DAL", "Denver Nuggets", "Dallas Mavericks"),
         G("14", "2026-01-14", "NY", "SAC", "New York Knicks", "Sacramento Kings", "23:59:00Z")]


class FakeFetcher:
    def __init__(self, pages):
        self.pages, self.got = pages, []

    def get(self, url, headers=None, timeout=25):
        self.got.append(url)
        if url not in self.pages:
            raise urllib.error.HTTPError(url, 404, "nf", {}, None)
        if isinstance(self.pages[url], Exception):
            raise self.pages[url]
        return self.pages[url]


def fx(n):
    return (FX / n).read_text()


def test_candidates_filter_by_slug_date_and_kind():
    singles, roundups = actionnet.candidates(fx("actionnet_sitemap.xml"), dt.date(2026, 10, 12), OCT12)
    slugs = sorted(u.rsplit("/", 1)[-1] for u, _ in singles)
    assert slugs == ["spurs-vs-jazz-prediction-pick-odds-for-nba-preseason-on-monday-october-12",
                     "timberwolves-vs-knicks-prediction-pick-odds-for-nba-preseason-on-monday-october-12"]
    assert roundups == []   # the Oct 6 Lakers-Warriors preview names another date; awards / NHL are dropped
    singles, roundups = actionnet.candidates(fx("actionnet_sitemap.xml"), dt.date(2026, 1, 14), JAN14)
    assert [u.rsplit("/", 1)[-1] for u, _ in singles] == [
        "new-york-knicks-vs-sacramento-kings-prediction-pick-odds-wednesday-january-14"]
    assert roundups == [AN + "nba-picks-props-odds-predictions-for-wednesday-january-14"]   # not Jan 15, not props


def test_single_article_pick_and_metadata():
    g = OCT12[1]
    a = actionnet.single(None, AN + "x", g, page=fx("actionnet_single.html"))
    assert a["author"] == "Michael Crosson"
    assert a["title"].startswith("Spurs vs Jazz Prediction")
    assert a["published"] == "2026-10-12T17:10:10+00:00"
    assert len(a["excerpt"]) <= common.EXCERPT_MAX
    assert [(p["market"], p["side"], p["line"], p["source"], p["kind"], p["author"]) for p in a["picks"]] == [
        ("total", "under", 227.5, "actionnet.art", "expert", "Michael Crosson")]


def test_roundup_gives_each_game_only_its_own_pick():
    arts = actionnet.roundup(fx("actionnet_roundup.html"), AN + "r", JAN14)
    got = {(a["away"], a["home"]): [(p["market"], p["side"], p["line"]) for p in a["picks"]] for a in arts}
    assert got[("CLE", "PHI")] == []                       # player prop -> skipped
    assert got[("TOR", "IND")] == [("spread", "home", 2.5)]
    assert got[("DEN", "DAL")] == [("total", "over", 226.0)]  # the Over is not given to the other games
    assert got[("NY", "SAC")] == [("spread", "away", -11.0)]
    assert all(a["author"] == "Action Network Staff" for a in arts)


def test_find_end_to_end_and_skips_a_failed_article():
    sm = actionnet.SITEMAP.format(y=2026, m=10)
    ok = AN + "spurs-vs-jazz-prediction-pick-odds-for-nba-preseason-on-monday-october-12"
    bad = AN + "timberwolves-vs-knicks-prediction-pick-odds-for-nba-preseason-on-monday-october-12"
    f = FakeFetcher({sm: fx("actionnet_sitemap.xml"), ok: fx("actionnet_single.html"),
                     bad: urllib.error.HTTPError(bad, 403, "forbidden", {}, None)})
    arts = actionnet.find(f, dt.date(2026, 10, 12), OCT12)
    assert [a["url"] for a in arts] == [ok]
    assert f.got == [sm, ok, bad]                           # one listing + one request per article


def test_previous_month_sitemap_on_the_first():
    assert actionnet._months(dt.date(2026, 11, 1)) == [(2026, 11), (2026, 10)]
    assert actionnet._months(dt.date(2026, 11, 5)) == [(2026, 11)]


def test_common_date_helpers():
    d = dt.date(2026, 10, 13)
    assert common.date_in("spurs-vs-jazz-prediction-for-nba-preseason-on-tuesday-october-13", d) is True
    assert common.date_in("Knicks vs. Raptors odds for Tuesday, Oct. 13", d) is True
    assert common.date_in("lakers-vs-warriors-prediction-on-tuesday-october-6", d) is False
    assert common.date_in("october-1", dt.date(2026, 10, 13)) is False          # 1 is not 13
    assert common.date_in("score 113-110, week 7", d) is None
    g = OCT12[0]   # tip 2026-10-12T23:30Z
    assert common.pregame("2026-10-12T15:00:00Z", g) and not common.pregame("2026-10-13T01:00:00Z", g)
    assert not common.pregame("2026-10-08T15:00:00Z", g) and not common.pregame(None, g)
    assert common.for_date("x on monday october 12", "2026-10-01T00:00:00Z", g, dt.date(2026, 10, 12))
