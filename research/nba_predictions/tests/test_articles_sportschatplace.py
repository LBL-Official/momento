"""Sports Chat Place article finder (fixtures only, no network).

The article fixtures are trimmed copies of real 2025-26 regular-season previews (4/5/26 and 4/6/26). The news-sitemap
fixture is the live sitemap's own format: three real entries from it plus entries for those two previews (their
URL, title and publication time as the pages state them) and a PrizePicks post that must be skipped."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.articles import sportschatplace as scp  # noqa: E402
from nba_predictions.core import Game  # noqa: E402

FX = Path(__file__).parent / "fixtures" / "articles"
D = dt.date(2026, 4, 6)
NYATL = "https://sportschatplace.com/nba-picks/hawks-vs-knicks-prediction-4-6-26-nba-picks-today/"
SACLAC = "https://sportschatplace.com/nba-picks/sacramento-kings-vs-la-clippers-prediction-4-5-26-nba-picks-today/"

G1 = Game("1", "2026-04-06", "2026-04-06T23:00:00Z", "NY", "ATL", "New York Knicks", "Atlanta Hawks", "regular",
          "STATUS_SCHEDULED")
G2 = Game("2", "2026-04-05", "2026-04-06T01:00:00Z", "LAC", "SAC", "LA Clippers", "Sacramento Kings", "regular",
          "STATUS_SCHEDULED")


class FakeFetcher:
    def __init__(self):
        self.urls = []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        if url == scp.SITEMAP:
            return (FX / "sportschatplace_news_sitemap.xml").read_text()
        if url == NYATL:
            return (FX / "sportschatplace_hawks_knicks.html").read_text()
        if url == SACLAC:
            return (FX / "sportschatplace_kings_clippers.html").read_text()
        raise urllib.error.HTTPError(url, 404, "not found", {}, None)


def test_candidates_by_slug_date():
    xml = (FX / "sportschatplace_news_sitemap.xml").read_text()
    assert scp.candidates(xml, D, [G1, G2]) == [(NYATL, G1)]          # 4-5-26 slug is another slate; PrizePicks skipped
    assert scp.candidates(xml, dt.date(2026, 4, 5), [G1, G2]) == [(SACLAC, G2)]
    assert scp.candidates(xml, dt.date(2025, 4, 6), [G1]) == []        # same M-D, other year


def test_find_free_pick():
    f = FakeFetcher()
    (a,) = scp.find(f, D, [G1])
    assert f.urls == [scp.SITEMAP, NYATL]
    assert a["title"] == "Hawks vs Knicks Prediction 4/6/26 NBA Picks Today"
    assert a["author"] == "Randy Chambers" and a["published"] == "2026-04-06T04:03:01+00:00"
    assert a["excerpt"].startswith("The NY Knicks and Atlanta Hawks meet Monday")
    (p,) = a["picks"]                                                  # "The Line: Atlanta Hawks -2.5" is not a pick
    assert (p["source"], p["author"], p["kind"], p["market"], p["side"], p["line"]) == \
        ("sportschatplace.art", "Randy Chambers", "expert", "spread", "home", -2.5)
    assert a["pick_lines"] == ["Randy Chambers's Free Pick: Atlanta Hawks -2.5"]


def test_la_clippers_road_favourite():
    (a,) = scp.find(FakeFetcher(), dt.date(2026, 4, 5), [G2])
    assert a["author"] == "Peter Tran"
    assert [(p["market"], p["side"], p["line"]) for p in a["picks"]] == [("spread", "away", -11.5)]


def test_no_byline_no_picks_and_http_error_skipped():
    page = (FX / "sportschatplace_hawks_knicks.html").read_text().replace("Randy Chambers", "")
    a = scp.parse(page, NYATL, G1)
    assert a["author"] == "" and a["picks"] == []

    class Dead(FakeFetcher):
        def get(self, url, headers=None, timeout=None):
            if url == NYATL:
                raise urllib.error.HTTPError(url, 403, "forbidden", {}, None)
            return super().get(url, headers, timeout)
    assert scp.find(Dead(), D, [G1]) == []
