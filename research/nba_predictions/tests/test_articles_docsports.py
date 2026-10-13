import datetime as dt
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nba_predictions.core import Game  # noqa: E402
from nba_predictions.articles import docsports as D  # noqa: E402

FX = ROOT / "tests" / "fixtures" / "articles"
URL = "https://www.docsports.com/free-picks/nba/2026/new-york-knicks-vs-san-antonio-spurs-prediction-6-13-2026-preview-and-pick.html"
G = Game("7", "2026-06-13", "2026-06-14T00:30:00Z", "NY", "SA", "New York Knicks", "San Antonio Spurs",
         "postseason", "STATUS_SCHEDULED")


class FakeFetcher:
    def __init__(self, pages):
        self.pages, self.got = pages, []

    def get(self, url, headers=None, timeout=25):
        self.got.append(url)
        if url not in self.pages:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return self.pages[url]


def test_iso():
    assert D.iso("2026-06-11T08:35CST") == "2026-06-11T08:35:00-06:00"
    assert D.iso("2026-01-11T08:35:10EDT") == "2026-01-11T08:35:10-04:00"
    assert D.iso("2026-06-11T08:35:00-05:00") == "2026-06-11T08:35:00-05:00"
    assert D.iso(None) is None


def test_candidates_slug_date_and_teams():
    listing = (FX / "docsports_listing.html").read_text()
    assert D.candidates(listing, dt.date(2026, 6, 13), [G]) == [(URL, G)]     # the prop article is dropped
    assert D.candidates(listing, dt.date(2026, 6, 12), [G]) == []


def test_article_metadata_no_double_counted_picks():
    a = D.parse((FX / "docsports_article.html").read_text(), URL, G)
    assert a["author"] == "Guy Bruhn"
    assert a["title"] == "New York Knicks vs San Antonio Spurs Prediction, 6/13/2026 Preview and Pick"
    assert a["published"] == "2026-06-11T14:35:00+00:00"
    assert a["event_id"] == "7" and a["excerpt"].startswith("The New York Knicks")
    assert a["picks"] == []                       # sources/docsports.py owns these picks
    assert a["pick_lines"] == ["Guy Bruhn's Pick: Take San Antonio (-5.5)"]


def test_find_one_listing_one_article_and_skips_errors():
    f = FakeFetcher({D.LISTING: (FX / "docsports_listing.html").read_text(),
                     URL: (FX / "docsports_article.html").read_text()})
    arts = D.find(f, dt.date(2026, 6, 13), [G])
    assert [a["url"] for a in arts] == [URL] and f.got == [D.LISTING, URL]
    f = FakeFetcher({D.LISTING: (FX / "docsports_listing.html").read_text()})
    assert D.find(f, dt.date(2026, 6, 13), [G]) == []                       # 404 on the article -> skipped
