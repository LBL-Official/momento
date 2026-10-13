"""NBC Sports betting article finder (no network).

Fixtures: two real 2025-26 regular-season previews, trimmed (Knicks at Cavaliers 2026-02-24, Timberwolves at Nets
2025-11-03; byline Vaughn Dalzell), and a news sitemap in the site's format with those posts next to two live
2026-10-12 entries. Publication times of the entries that are never fetched are illustrative.
"""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.articles import nbcsports  # noqa: E402
from nba_predictions.core import Game  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "articles"
B = "https://www.nbcsports.com/betting/nba/news/"
FEB24 = B + "cavaliers-vs-knicks-predictions-odds-recent-stats-trends-and-best-bets-for-february-24"
NOV3 = B + "timberwolves-at-nets-predictions-odds-recent-stats-trends-and-best-bets-for-november-3"


def G(eid, date, tip, away, home, an, hn):
    return Game(eid, date, tip, away, home, an, hn, "regular", "STATUS_SCHEDULED")


FEB = [G("1", "2026-02-24", "2026-02-25T00:30:00Z", "NY", "CLE", "New York Knicks", "Cleveland Cavaliers"),
       G("2", "2026-02-24", "2026-02-25T01:00:00Z", "OKC", "DET", "Oklahoma City Thunder", "Detroit Pistons")]
NOV = [G("3", "2025-11-03", "2025-11-04T00:30:00Z", "MIN", "BKN", "Minnesota Timberwolves", "Brooklyn Nets")]


class FakeFetcher:
    def __init__(self, pages):
        self.pages, self.urls = pages, []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        if url not in self.pages:
            raise urllib.error.HTTPError(url, 404, "nf", {}, None)
        return self.pages[url]


def fx(n):
    return (FX / n).read_text()


def test_candidates():
    xml = fx("nbcsports_news_sitemap.xml")
    assert [(u, g.event_id) for u, g in nbcsports.candidates(xml, dt.date(2026, 2, 24), FEB)] == [(FEB24, "1")]
    #   Thunder-Pistons names February 25; power rankings are skipped
    assert [(u, g.event_id) for u, g in nbcsports.candidates(xml, dt.date(2025, 11, 3), NOV)] == [(NOV3, "3")]


def test_find_model_best_bets():
    f = FakeFetcher({nbcsports.SITEMAP: fx("nbcsports_news_sitemap.xml"), FEB24: fx("nbcsports_preview.html")})
    (a,) = nbcsports.find(f, dt.date(2026, 2, 24), FEB)
    assert f.urls == [nbcsports.SITEMAP, FEB24]
    assert (a["author"], a["published"], a["event_id"]) == ("Vaughn Dalzell", "2026-02-24T14:15:23+00:00", "1")
    assert a["excerpt"] == "New York Knicks at Cleveland Cavaliers Game Preview"
    got = [(p["source"], p["kind"], p["author"], p["market"], p["side"], p["line"]) for p in a["picks"]]
    assert got == [("nbcsports.art", "model", nbcsports.MODEL, "moneyline", "home", None),
                   ("nbcsports.art", "model", nbcsports.MODEL, "spread", "home", -3.5),
                   ("nbcsports.art", "model", nbcsports.MODEL, "total", "over", 231.5)]


def test_nov_wording_writer_quarter_bet_skipped():
    a = nbcsports.parse(fx("nbcsports_preview_nov.html"), NOV3, NOV[0])
    # "Vaughn Dalzell (@VmoneySports) likes the Nets to cover the first quarter spread" is no full-game pick;
    # "Spread: Timbervoles -8.5" (sic) names no team -> no spread pick
    assert [(p["kind"], p["market"], p["side"], p["line"], p["note"]) for p in a["picks"]] == [
        ("model", "moneyline", "away", None, "article (model best bet, medium confidence)"),
        ("model", "total", "under", 226.5, "article (model best bet, low confidence)")]


def test_writer_full_game_pick():
    body = ("Rotoworld Best Bet\nVaughn Dalzell (@VmoneySports) likes the Nets +6.5 tonight because of the rest edge.\n"
            "Jay Croucher (@croucherJD) likes the Under 226.5: “...”\n")
    ps, _ = nbcsports.writer_picks(body, NOV[0], NOV3)
    assert [(p["kind"], p["author"], p["market"], p["side"], p["line"]) for p in ps] == [
        ("expert", "Vaughn Dalzell", "spread", "home", 6.5), ("expert", "Jay Croucher", "total", "under", 226.5)]


def test_model_block_naming_another_team_is_dropped():
    page = fx("nbcsports_preview.html").replace("Cavaliers’ Moneyline", "Knicks’ Moneyline").replace(
        "Cavaliers -3.5 ATS", "Lakers -3.5 ATS")
    assert nbcsports.parse(page, FEB24, FEB[0])["picks"] == []
