"""Sporting News article finder (fixtures only, no network).

Fixtures: two real 2025-26 regular-season previews by Alex Payton (OKC at MIN 2026-01-29, NY at LAC 2026-03-09),
trimmed; the news sitemap keeps three real 2026-10-12 entries and adds those previews (plus a player-props article)
with their own URL / title / publication time."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.articles import sportingnews  # noqa: E402
from nba_predictions.core import Game  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "articles"
SN = "https://www.sportingnews.com/us/betting/news/"
OKC_MIN = SN + "thunder-vs-timberwolves-prediction-odds-best-bets-jan-29/fd4b811d1e6854a144ca3325"
NY_LAC = SN + "knicks-vs-clippers-prediction-odds-picks-monday-night-basketball-preview/51d010881ab239dc8785c5a8"
PAGES = {sportingnews.SITEMAP: "sportingnews_news_sitemap.xml", OKC_MIN: "sportingnews_preview.html",
         NY_LAC: "sportingnews_best_bet.html"}


def G(eid, date, tip, away, home, an, hn):
    return Game(eid, date, tip, away, home, an, hn, "regular", "STATUS_SCHEDULED")


JAN29 = [G("1", "2026-01-29", "2026-01-30T02:30:00Z", "OKC", "MIN", "Oklahoma City Thunder", "Minnesota Timberwolves"),
         G("2", "2026-01-29", "2026-01-30T00:00:00Z", "CLE", "ORL", "Cleveland Cavaliers", "Orlando Magic")]
MAR9 = [G("3", "2026-03-09", "2026-03-10T03:00:00Z", "NY", "LAC", "New York Knicks", "LA Clippers")]


class FakeFetcher:
    def __init__(self):
        self.urls = []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        if url in PAGES:
            return (FX / PAGES[url]).read_text()
        raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)


def test_candidates():
    xml = (FX / "sportingnews_news_sitemap.xml").read_text()
    assert sportingnews.candidates(xml, dt.date(2026, 1, 29), JAN29) == [(OKC_MIN, JAN29[0])]   # props skipped
    assert sportingnews.candidates(xml, dt.date(2026, 3, 9), MAR9) == [(NY_LAC, MAR9[0])]   # no date: published < 36 h
    assert sportingnews.candidates(xml, dt.date(2026, 1, 30), [G("1", "2026-01-30", "2026-01-31T00:00:00Z", "OKC",
                                                                   "MIN", "Oklahoma City Thunder",
                                                                   "Minnesota Timberwolves")]) == []   # "jan-29"


def test_find_pick_line():
    f = FakeFetcher()
    (a,) = sportingnews.find(f, dt.date(2026, 1, 29), JAN29)
    assert f.urls == [sportingnews.SITEMAP, OKC_MIN]
    assert (a["author"], a["published"], a["event_id"]) == ("Alex Payton", "2026-01-29T20:00:02+00:00", "1")
    assert a["title"] == "Thunder vs. Timberwolves Prediction, Odds & Best Bets (Jan 29)"
    assert a["excerpt"].startswith("Follow along with this expert breakdown")
    (p,) = a["picks"]                                   # the "Moneyline: ..." odds line is not a pick
    assert (p["source"], p["kind"], p["author"], p["market"], p["side"], p["line"]) == (
        "sportingnews.art", "expert", "Alex Payton", "spread", "away", -7.5)


def test_find_best_bet_skips_prop():
    (a,) = sportingnews.find(FakeFetcher(), dt.date(2026, 3, 9), MAR9)
    assert [(p["market"], p["side"], p["line"]) for p in a["picks"]] == [("spread", "away", -2.5)]
    assert a["pick_lines"] == ["Best Bet: New York Knicks -2.5 (-106)"]   # "Top Player Prop: Kawhi ..." is not read


def test_blocked_article_skipped():
    class Blocked(FakeFetcher):
        def get(self, url, headers=None, timeout=None):
            if url == OKC_MIN:
                raise urllib.error.HTTPError(url, 429, "too many", {}, None)
            return super().get(url, headers, timeout)
    assert sportingnews.find(Blocked(), dt.date(2026, 1, 29), JAN29) == []
