import datetime as dt
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nba_predictions.core import Game  # noqa: E402
from nba_predictions.articles import oddsshark as O  # noqa: E402

FX = ROOT / "tests" / "fixtures" / "articles"
URL = "https://www.oddsshark.com/nba/celtics-knicks-picks-odds-april-9-2026"
G = Game("5", "2026-04-09", "2026-04-09T23:30:00Z", "BOS", "NY", "Boston Celtics", "New York Knicks",
         "regular", "STATUS_SCHEDULED")
D = dt.date(2026, 4, 9)


class FakeFetcher:
    def __init__(self, pages):
        self.pages, self.got = pages, []

    def get(self, url, headers=None, timeout=25):
        self.got.append(url)
        v = self.pages.get(url)
        if isinstance(v, int):
            raise urllib.error.HTTPError(url, v, "err", {}, None)
        if v is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return v


def test_live_site_gone_returns_empty_after_one_tiny_request():
    f = FakeFetcher({O.PROBE: 410})
    assert O.find(f, D, [G]) == [] and f.got == [O.PROBE]


def test_listing_redirected_to_covers_returns_empty():
    f = FakeFetcher({O.PROBE: "<xml/>", O.LISTING: (FX / "oddsshark_redirected.html").read_text()})
    assert O.find(f, D, [G]) == [] and f.got == [O.PROBE, O.LISTING]


def test_legacy_candidates():
    c = O.candidates((FX / "oddsshark_legacy_listing.html").read_text(), D, [G])
    assert c == [(URL, G)]                              # dedup, other games / dates / props dropped


def test_legacy_article_pick_box():
    a = O.parse((FX / "oddsshark_legacy_article.html").read_text(), "x", G)
    assert a["url"] == URL and a["author"] == "Chris Walder"
    assert a["published"] == "2026-04-09T12:07:11+00:00"
    assert a["title"] == "Celtics vs Knicks Picks & Odds Today: New York Gets Edge At Home"
    [p] = a["picks"]
    assert (p["source"], p["author"], p["kind"], p["market"], p["side"], p["line"]) == \
        ("oddsshark.art", "Chris Walder", "expert", "spread", "home", -4.5)
    assert a["pick_lines"] == ["Celtics vs. Knicks Expert Pick Tonight: New York Knicks -4.5 (-114)"]


def test_legacy_find_end_to_end():
    f = FakeFetcher({O.PROBE: "<xml/>", O.LISTING: (FX / "oddsshark_legacy_listing.html").read_text(),
                     URL: (FX / "oddsshark_legacy_article.html").read_text()})
    [a] = O.find(f, D, [G])
    assert a["picks"][0]["line"] == -4.5 and f.got == [O.PROBE, O.LISTING, URL]
