"""VSiN article finder (fixtures only, no network).

Article fixtures are trimmed copies of real pages: Zachary Cohen's daily column for 2026-01-13 and 2025-12-26
(2025-26 regular season) and his 2026-04-14 play-in preview. The news-sitemap fixture is the live sitemap's own
format: three real entries plus entries for those pages (URL, title, publication time as the pages state them) and
for a Makinen trend report / a prop column / another day's column, which must be skipped."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.articles import vsin  # noqa: E402
from nba_predictions.core import Game  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "articles"
JAN13 = "https://vsin.com/nba/nba-picks-predictions-today-jan-13-best-bets-on-sides-totals/"
DEC26 = "https://vsin.com/nba/nba-picks-predictions-today-dec-26-best-bets-on-sides-totals/"
PLAYIN = "https://vsin.com/nba/hornets-vs-heat-picks-2025-26-eastern-conference-play-in-tournament/"


def G(eid, date, tip, away, home, an, hn, st="regular"):
    return Game(eid, date, tip, away, home, an, hn, st, "STATUS_SCHEDULED")


J13 = [G("19", "2026-01-13", "2026-01-14T00:30:00Z", "PHX", "MIA", "Phoenix Suns", "Miami Heat"),
       G("21", "2026-01-13", "2026-01-14T01:00:00Z", "MIN", "MIL", "Minnesota Timberwolves", "Milwaukee Bucks"),
       G("22", "2026-01-13", "2026-01-14T01:00:00Z", "DEN", "NO", "Denver Nuggets", "New Orleans Pelicans"),
       G("24", "2026-01-13", "2026-01-14T03:30:00Z", "ATL", "LAL", "Atlanta Hawks", "Los Angeles Lakers"),
       G("25", "2026-01-13", "2026-01-14T04:00:00Z", "POR", "GS", "Portland Trail Blazers", "Golden State Warriors")]
D26 = [G("78", "2025-12-26", "2025-12-27T00:00:00Z", "MIA", "ATL", "Miami Heat", "Atlanta Hawks"),
       G("83", "2025-12-26", "2025-12-27T01:00:00Z", "MIL", "MEM", "Milwaukee Bucks", "Memphis Grizzlies"),
       G("84", "2025-12-26", "2025-12-27T01:00:00Z", "PHX", "NO", "Phoenix Suns", "New Orleans Pelicans"),
       G("85", "2025-12-26", "2025-12-27T02:30:00Z", "DET", "UTAH", "Detroit Pistons", "Utah Jazz"),
       G("86", "2025-12-26", "2025-12-27T03:00:00Z", "LAC", "POR", "LA Clippers", "Portland Trail Blazers")]
PI = G("90", "2026-04-14", "2026-04-14T23:30:00Z", "MIA", "CHA", "Miami Heat", "Charlotte Hornets", "play-in")


class FakeFetcher:
    pages = {vsin.SITEMAP: "vsin_news_sitemap.xml", JAN13: "vsin_daily_jan13.html", DEC26: "vsin_daily_dec26.html",
             PLAYIN: "vsin_single_playin.html"}

    def __init__(self):
        self.urls = []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        if url in self.pages:
            return (FX / self.pages[url]).read_text()
        raise urllib.error.HTTPError(url, 404, "not found", {}, None)


def test_candidates():
    xml = (FX / "vsin_news_sitemap.xml").read_text()
    assert vsin.candidates(xml, dt.date(2026, 1, 13), J13) == ([JAN13], [])   # Makinen trends + prop column skipped
    assert vsin.candidates(xml, dt.date(2026, 4, 14), [PI]) == ([], [(PLAYIN, PI)])


def test_find_daily_column():
    f = FakeFetcher()
    arts = vsin.find(f, dt.date(2026, 1, 13), J13)
    assert f.urls == [vsin.SITEMAP, JAN13]
    by = {a["event_id"]: a for a in arts}
    assert set(by) == {"21", "22"}                    # the parlay legs (Hawks / Warriors) are not picks
    a = by["21"]
    assert a["author"] == "Zachary Cohen" and a["published"] == "2026-01-13T17:37:29+00:00"
    assert a["title"] == "NBA Picks & Predictions Today (Jan. 13): Best Bets on Sides & Totals"
    assert [(p["source"], p["market"], p["side"], p["line"]) for p in a["picks"]] == [("vsin.art", "spread", "home", -3.5)]
    assert a["pick_lines"] == ["Bucks -3.5 (-108) vs. Timberwolves"]
    assert [(p["market"], p["side"], p["line"]) for p in by["22"]["picks"]] == [("moneyline", "home", None)]


def test_daily_total_and_parlays_skipped():
    arts = vsin.daily((FX / "vsin_daily_dec26.html").read_text(), DEC26, D26)
    got = {a["event_id"]: [(p["market"], p["side"], p["line"]) for p in a["picks"]] for a in arts}
    assert got == {"78": [("total", "over", 248.0)], "85": [("spread", "home", 10.0)]}


def test_single_game_prop_best_bet_is_not_a_pick():
    (a,) = vsin.find(FakeFetcher(), dt.date(2026, 4, 14), [PI])
    assert a["author"] == "Zachary Cohen" and a["picks"] == []      # "Best Bet: Norman Powell Over 17.5 Points"
    assert a["excerpt"].startswith("Zachary Cohen previews a battle between the Hornets and Heat")
    page = (FX / "vsin_single_playin.html").read_text().replace(
        "Best Bet: Norman Powell Over 17.5 Points (-120)", "Best Bet: Hornets -5.5 (-110)")
    p, = vsin.single(page, PLAYIN, PI)["picks"]                     # the odds box ("Spread: Hornets -5.5") is not read
    assert (p["market"], p["side"], p["line"], p["author"]) == ("spread", "home", -5.5, "Zachary Cohen")


def test_no_byline_no_picks():
    page = (FX / "vsin_daily_jan13.html").read_text().replace("Zachary Cohen", "")
    arts = vsin.daily(page, JAN13, J13)
    assert arts and all(a["author"] == "" and a["picks"] == [] for a in arts)
