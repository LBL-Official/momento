"""Yahoo Sports article finder (no network; trimmed fixtures in fixtures/articles/yahoo_*).
The 'Prediction:' line in yahoo_preview.html is added to the real page head to exercise pick parsing."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nba_predictions.core import Game  # noqa: E402
from nba_predictions.articles import common, yahoo  # noqa: E402

FX = ROOT / "tests" / "fixtures" / "articles"
OCT12 = [Game("4", "2026-10-12", "2026-10-13T01:00:00Z", "SA", "UTAH", "San Antonio Spurs", "Utah Jazz",
              "preseason", "STATUS_SCHEDULED"),
         Game("5", "2026-10-12", "2026-10-13T02:00:00Z", "GS", "LAL", "Golden State Warriors", "Los Angeles Lakers",
              "preseason", "STATUS_SCHEDULED")]
PREVIEW = "https://sports.yahoo.com/articles/game-preview-utah-jazz-vs-180000684.html"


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


def test_feed_listing_parses_rss():
    items = common.listing(fx("yahoo_nba_rss.xml"))
    first = items[0]
    assert first["url"] == PREVIEW and first["title"] == "Game Preview: Utah Jazz vs San Antonio Spurs"
    assert first["source"] == "SB Nation" and first["published"].startswith("2026-10-12T18:00:00")


def test_candidates():
    got = yahoo.candidates(common.listing(fx("yahoo_nba_rss.xml")), dt.date(2026, 10, 12), OCT12)
    # Covers syndication is skipped (own module), the Oct 6 Lakers piece is outside the pregame window,
    # season predictions / report cards are not game previews
    assert [(u, g.event_id, p) for u, g, p in got] == [(PREVIEW, "4", "SB Nation")]


def test_single_and_provider_note():
    a = yahoo.single(None, PREVIEW, OCT12[0], "SB Nation", page=fx("yahoo_preview.html"))
    assert a["author"] == "Grant Nielson" and a["published"] == "2026-10-12T18:00:00+00:00"
    assert [(p["market"], p["side"], p["line"], p["note"]) for p in a["picks"]] == [
        ("spread", "home", 4.5, "article via SB Nation")]
    assert yahoo.single(None, "u", OCT12[0], "", page=fx("yahoo_covers.html")) is None   # provider COVERS in JSON-LD


def test_find_end_to_end():
    f = FakeFetcher({yahoo.FEED: fx("yahoo_nba_rss.xml"), PREVIEW: fx("yahoo_preview.html")})
    arts = yahoo.find(f, dt.date(2026, 10, 12), OCT12)
    assert [a["url"] for a in arts] == [PREVIEW] and f.got == [yahoo.FEED, PREVIEW]
