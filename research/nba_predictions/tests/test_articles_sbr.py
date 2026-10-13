"""Sportsbook Review article finder (fixtures only, no network).

Fixtures are trimmed copies of real pages: five article links from the live /picks/nba/ hub (2026-10-12), the
opening-night early prediction (Oct. 20, 2026) and two 2025-26 regular-season articles (Jan. 21 and Mar. 18, 2026)."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.articles import sbr  # noqa: E402
from nba_predictions.core import Game  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "articles"
EARLY = sbr.BASE + "/picks/nba/76ers-vs-knicks-early-prediction-picks-odds-oct-20-2026/"


def G(eid, date, tip, away, home, an, hn):
    return Game(eid, date, tip, away, home, an, hn, "regular", "STATUS_SCHEDULED")


PHI_NY = G("1", "2026-10-20", "2026-10-20T23:00:00Z", "PHI", "NY", "Philadelphia 76ers", "New York Knicks")
BOS_DET = G("2", "2026-10-20", "2026-10-20T23:30:00Z", "BOS", "DET", "Boston Celtics", "Detroit Pistons")
BKN_NY = G("3", "2026-01-21", "2026-01-22T00:30:00Z", "BKN", "NY", "Brooklyn Nets", "New York Knicks")
LAL_HOU = G("4", "2026-03-18", "2026-03-19T01:30:00Z", "LAL", "HOU", "Los Angeles Lakers", "Houston Rockets")


class FakeFetcher:
    def __init__(self):
        self.urls = []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        if url == sbr.LISTING:
            return (FX / "sbr_nba_hub.html").read_text()
        if url == EARLY:
            return (FX / "sbr_76ers_knicks_early.html").read_text()
        raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)


def test_candidates():
    hub = (FX / "sbr_nba_hub.html").read_text()
    assert sbr.candidates(hub, dt.date(2026, 10, 20), [PHI_NY, BOS_DET]) == [(EARLY, PHI_NY)]   # futures not fetched
    assert sbr.candidates(hub, dt.date(2026, 10, 13), [PHI_NY]) == []
    props = '<a href="/picks/nba/76ers-vs-knicks-player-props-best-bets-today-oct-20-2026/">x</a>'
    assert sbr.candidates(props, dt.date(2026, 10, 20), [PHI_NY]) == []


def test_find_early_prediction():
    f = FakeFetcher()
    (a,) = sbr.find(f, dt.date(2026, 10, 20), [PHI_NY, BOS_DET])
    assert f.urls == [sbr.LISTING, EARLY]
    assert a["author"] == "Corey Scott" and a["published"] == "2026-08-11T22:52:00+00:00"
    assert [(p["source"], p["market"], p["side"], p["line"]) for p in a["picks"]] == [
        ("sbr.art", "spread", "home", -4.5), ("sbr.art", "total", "under", 232.5), ("sbr.art", "moneyline", "home", None)]
    assert (a["picks"][2]["proj_home"], a["picks"][2]["proj_away"]) == (118, 111)
    assert a["pick_lines"] == ["Knicks -4.5", "Under 232.5", "Score prediction: Knicks 118, 76ers 111"]


def test_best_bets_table_props_skipped():
    a = sbr.parse((FX / "sbr_nets_knicks.html").read_text(), "u", BKN_NY)
    assert a["author"] == "Corey Scott"
    assert [(p["market"], p["side"], p["line"]) for p in a["picks"]] == [("spread", "home", -11.5)]   # props skipped


def test_play_of_the_day():
    a = sbr.parse((FX / "sbr_play_of_the_day.html").read_text(), "u", LAL_HOU)
    assert a["author"] == "LJ Blut"
    assert [(p["market"], p["side"], p["line"]) for p in a["picks"]] == [("moneyline", "home", None)]


def test_no_byline_no_picks():
    page = (FX / "sbr_nets_knicks.html").read_text().replace("Corey Scott", "")
    a = sbr.parse(page, "u", BKN_NY)
    assert a["author"] == "" and a["picks"] == []
