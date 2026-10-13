import datetime as dt
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nba_predictions.core import Game  # noqa: E402
from nba_predictions.articles import pickswise as P  # noqa: E402

FX = ROOT / "tests" / "fixtures" / "articles"
FB = "https://www.pickswise.com/nba/news/knicks-vs-spurs-first-basket-prediction-best-bets-for-2026-nba-finals-game-5/"
G = Game("7", "2026-06-13", "2026-06-14T00:30:00Z", "NY", "SA", "New York Knicks", "San Antonio Spurs",
         "postseason", "STATUS_SCHEDULED")
D = dt.date(2026, 6, 13)


class FakeFetcher:
    def __init__(self, pages):
        self.pages, self.got = pages, []

    def get(self, url, headers=None, timeout=25):
        self.got.append(url)
        if url not in self.pages:
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
        return self.pages[url]


def test_candidates_title_teams_and_pub_window():
    sm = (FX / "pickswise_news_sitemap.xml").read_text()
    urls = [u for u, _, _ in P.candidates(sm, D, [G])]
    assert FB in urls and len(urls) == 3                # game 5 first basket, parlay, props (game 4 too old)
    assert not any("championship" in u or "timberwolves" in u for u in urls)
    assert P.candidates(sm, dt.date(2026, 10, 13), [G]) == []


def test_game_date_from_linked_game_slug_is_utc():
    page = (FX / "pickswise_news_article.html").read_text()
    assert P.game_date(page) == D                       # ...-nba-2026-06-14-0030 = 8:30 pm ET on 6/13


def test_first_basket_article_metadata_no_picks():
    a = P.parse((FX / "pickswise_news_article.html").read_text(), "x", G, D, dt.date(2026, 6, 12))
    assert a["url"] == FB and a["author"] == "Filip Tomic" and a["published"] == "2026-06-12T07:22:44+00:00"
    assert a["title"].startswith("Knicks vs Spurs First Basket Prediction")
    assert a["picks"] == [] and a["event_id"] == "7"
    assert P.parse((FX / "pickswise_news_article.html").read_text(), "x", G, dt.date(2026, 6, 11), None) is None


def test_straight_prediction_article_parses_pick_from_body_only():
    page = (FX / "pickswise_news_article.html").read_text()
    page = page.replace("first-basket-prediction-best-bets-for-2026-nba-finals-game-5", "prediction-picks-odds-game-5")
    page = page.replace("first basket best bet: Devin Vassell (+700)", "best bet: Knicks +3.5 (-110)")
    a = P.parse(page, "x", G, D, D)
    [p] = a["picks"]
    assert (p["source"], p["author"], p["market"], p["side"], p["line"]) == \
        ("pickswise.art", "Filip Tomic", "spread", "away", 3.5)


def test_find_skips_http_errors():
    f = FakeFetcher({P.LISTING: (FX / "pickswise_news_sitemap.xml").read_text(),
                     FB: (FX / "pickswise_news_article.html").read_text()})
    arts = P.find(f, D, [G])
    assert [a["url"] for a in arts] == [FB]             # the other two 403 -> skipped
    assert f.got[0] == P.LISTING and len(f.got) == 4
