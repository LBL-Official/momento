"""The Lines article finder (no network).

Fixtures: two real 2025-26 regular-season pages, trimmed (Chris Kubala's Celtics-Knicks pick of 2026-04-09 and John
Carlo Villaruel's Cavaliers-Magic match-up of 2026-03-11), and a news sitemap in the site's format holding those
posts (URL and publication time from the site's post sitemaps) next to two live 2026-10-12 entries.
"""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.articles import thelines  # noqa: E402
from nba_predictions.core import Game  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "articles"
PICKS = "https://www.thelines.com/nba/picks/boston-celtics-vs-new-york-knicks-odds-picks-predictions/"
MATCHUP = "https://www.thelines.com/nba/match-ups/cle-at-orl-03-11-2026/"


def G(eid, date, tip, away, home, an, hn):
    return Game(eid, date, tip, away, home, an, hn, "regular", "STATUS_SCHEDULED")


APR9 = [G("1", "2026-04-09", "2026-04-09T23:30:00Z", "BOS", "NY", "Boston Celtics", "New York Knicks"),
        G("2", "2026-04-09", "2026-04-10T02:00:00Z", "PHX", "NO", "Phoenix Suns", "New Orleans Pelicans")]
MAR11 = [G("3", "2026-03-11", "2026-03-11T23:00:00Z", "CLE", "ORL", "Cleveland Cavaliers", "Orlando Magic"),
         G("4", "2026-03-11", "2026-03-12T00:00:00Z", "BOS", "NY", "Boston Celtics", "New York Knicks")]


class FakeFetcher:
    def __init__(self, pages):
        self.pages, self.urls = pages, []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        if url not in self.pages:
            raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)
        return self.pages[url]


def fx(n):
    return (FX / n).read_text()


def test_candidates_title_match_and_dates():
    xml = fx("thelines_news_sitemap.xml")
    singles, roundups = thelines.candidates(xml, dt.date(2026, 4, 9), APR9)
    assert [(u, g.event_id) for u, g in singles] == [(PICKS, "1")]     # no slug date: published 6.5 h before tip
    assert roundups == []                                              # Suns-Pelicans match-up is dated 03-06
    singles, _ = thelines.candidates(xml, dt.date(2026, 3, 11), MAR11)
    assert [(u, g.event_id) for u, g in singles] == [(MATCHUP, "3")]   # abbr slug -> matched on the title; the
    #                                                                     player-props post and the April Knicks pick
    #                                                                     (published a month later) are not kept


def test_find_picks_article():
    f = FakeFetcher({thelines.SITEMAP: fx("thelines_news_sitemap.xml"), PICKS: fx("thelines_picks.html")})
    (a,) = thelines.find(f, dt.date(2026, 4, 9), APR9)
    assert f.urls == [thelines.SITEMAP, PICKS]
    assert (a["author"], a["event_id"], a["published"]) == ("Chris Kubala", "1", "2026-04-09T17:00:57+00:00")
    assert a["title"].startswith("Boston Celtics vs. New York Knicks Odds, Picks")
    assert a["excerpt"].startswith("A pair of Atlantic") and len(a["excerpt"]) <= 280
    (p,) = a["picks"]
    assert (p["source"], p["kind"], p["author"], p["market"], p["side"], p["line"]) == (
        "thelines.art", "expert", "Chris Kubala", "spread", "home", -3.5)
    assert a["pick_lines"] == ["Prediction: Knicks -3.5 (DraftKings, -110)"]


def test_matchup_best_bet_and_projected_score():
    a = thelines.parse(fx("thelines_matchup.html"), MATCHUP, MAR11[0])
    assert a["author"] == "John Carlo Villaruel"
    got = [(p["market"], p["side"], p["line"], p["proj_home"], p["proj_away"]) for p in a["picks"]]
    assert got == [("spread", "away", -2.5, None, None),               # "best bet ... is Cleveland -2.5"
                   ("moneyline", "away", None, 115, 116)]              # "projected final score of Cleveland 116, Orlando 115"


def test_blocked_and_failed_article_skipped():
    f = FakeFetcher({thelines.SITEMAP: fx("thelines_news_sitemap.xml")})
    assert thelines.find(f, dt.date(2026, 4, 9), APR9) == []           # 403 on the article -> skipped
    assert thelines.parse("<html><title>Just a moment...</title></html>", PICKS, APR9[0]) is None


def test_no_byline_no_picks():
    page = fx("thelines_picks.html").replace('content="Chris Kubala"', 'content=""')
    a = thelines.parse(page, PICKS, APR9[0])
    assert a["author"] == "" and a["picks"] == []
