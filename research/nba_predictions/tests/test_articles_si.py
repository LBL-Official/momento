"""Sports Illustrated article finder (no network; trimmed fixtures in fixtures/articles/si_*).
The 'Prediction:' line in si_team_preview.html is added to the real page head to exercise pick parsing."""
import datetime as dt
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nba_predictions.core import Game  # noqa: E402
from nba_predictions.articles import common, si  # noqa: E402

FX = ROOT / "tests" / "fixtures" / "articles"


def G(eid, date, away, home, an, hn, tip):
    return Game(eid, date, tip, away, home, an, hn, "preseason", "STATUS_SCHEDULED")


OCT12 = [G("1", "2026-10-12", "OKC", "ATL", "Oklahoma City Thunder", "Atlanta Hawks", "2026-10-12T23:30:00Z"),
         G("2", "2026-10-12", "BKN", "WSH", "Brooklyn Nets", "Washington Wizards", "2026-10-12T23:00:00Z"),
         G("3", "2026-10-12", "MIN", "NY", "Minnesota Timberwolves", "New York Knicks", "2026-10-12T23:30:00Z"),
         G("4", "2026-10-12", "SA", "UTAH", "San Antonio Spurs", "Utah Jazz", "2026-10-13T01:00:00Z")]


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


def test_candidates_keep_pregame_previews_only():
    singles, roundups = si.candidates(common.listing(fx("si_news_sitemap.xml")), dt.date(2026, 10, 12), OCT12)
    got = sorted(u.rsplit("/", 1)[-1] for u, _ in singles)
    assert got == ["everything-to-know-ahead-of-wizards-vs-nets-01m4r9jw918y",
                   "hawks-vs-thunder-preview-how-to-watch-and-projected-starters-for-tonight-s-preseason-game-01m4pw8sesff",
                   "preview-how-to-watch-san-antonio-spurs-seek-first-preseason-win-vs-jazz",
                   "spurs-vs-jazz-prediction-odds-and-best-nba-prop-bets-for-monday-october-12"]
    # dropped: player grades, injury notes, a recap of an earlier game, college football, the Oct 10 preview
    assert roundups == []


def test_paywalled_betting_article_keeps_metadata_but_no_picks():
    a = si.single(None, "u", OCT12[3], page=fx("si_betting.html"))
    assert common.paywalled(fx("si_betting.html"))
    assert a["author"] == "Peter Dewey" and a["title"].startswith("Celtics vs. Hawks Prediction")
    assert a["picks"] == [] and a["pick_lines"] == []
    assert a["excerpt"].startswith("Betting odds, pick and prediction")


def test_free_team_preview_uses_the_page_article_not_related_ones():
    page = fx("si_team_preview.html")
    md = common.meta(page)
    assert md["title"].startswith("Hawks Vs Thunder: Preview")
    assert md["author"] == "Jackson Caudell"                # not "Unknown" from the related-article JSON-LD
    a = si.single(None, "u", OCT12[0], page=page)
    assert [(p["market"], p["side"], p["line"], p["source"]) for p in a["picks"]] == [("spread", "home", -3.5, "si.art")]


def test_find_end_to_end():
    pre = ("https://www.si.com/nba/hawks/onsi/hawks-vs-thunder-preview-how-to-watch-and-projected-starters-for-"
           "tonight-s-preseason-game-01m4pw8sesff")
    bet = "https://www.si.com/betting/spurs-vs-jazz-prediction-odds-and-best-nba-prop-bets-for-monday-october-12"
    f = FakeFetcher({si.SITEMAP: fx("si_news_sitemap.xml"), pre: fx("si_team_preview.html"), bet: fx("si_betting.html")})
    arts = si.find(f, dt.date(2026, 10, 12), OCT12)
    assert sorted(a["url"] for a in arts) == sorted([pre, bet])   # the two others 404 and are skipped
    assert len(f.got) == 5
