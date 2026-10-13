"""Pick-parser regressions (from the 2026-10-13 bug review); no network."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.core import Game  # noqa: E402
from nba_predictions.articles import common as C  # noqa: E402

BOS = Game("1", "2026-10-21", "2026-10-21T23:30:00Z", "NY", "BOS", "New York Knicks", "Boston Celtics", "regular", "S")
MIA = Game("2", "2026-10-21", "2026-10-21T23:00:00Z", "MIA", "ORL", "Miami Heat", "Orlando Magic", "regular", "S")
LAC = Game("3", "2026-10-21", "2026-10-22T02:30:00Z", "DEN", "LAC", "Denver Nuggets", "LA Clippers", "regular", "S")
LON = Game("4", "2026-10-12", "2026-10-13T02:00:00Z", "LON", "POR", "London Lions", "Portland Trail Blazers",
           "preseason", "S")


def test_unsigned_numbers_are_not_spreads():
    for s in ("Prediction: Celtics 3-point shooting carries them", "Pick: Celtics (7-1 ATS at home) to cover",
              "Prediction: Celtics 4th straight win", "Prediction: Celtics 2 units"):
        assert C.parse_pick(s, BOS) is None, s
    assert C.parse_pick("Pick: Celtics -4.5 (-110)", BOS) == {"market": "spread", "side": "home", "line": -4.5}
    assert C.parse_pick("Pick: Knicks +4.5", BOS) == {"market": "spread", "side": "away", "line": 4.5}


def test_team_total_is_not_the_game_total():
    assert C.parse_pick("Best bet: Celtics team total over 112.5", BOS) is None
    assert C.parse_pick("Prediction: Celtics over 112.5 team total", BOS) is None
    assert C.parse_pick("Best bet: Over 224.5", BOS) == {"market": "total", "side": "over", "line": 224.5}


def test_pick_and_roll_is_not_a_label():
    assert C.pick_sentences("The pick-and-roll defense of the Celtics 7-1 at home this year.") == []
    assert C.pick_sentences("The play-in Celtics -3 were good.") == []
    assert C.pick_sentences("Pick - Celtics -3") == ["Pick - Celtics -3"]


def test_la_abbreviation_does_not_end_the_sentence():
    ss = C.pick_sentences("Our pick: L.A. Clippers -3.5 (-110) tonight. More text.")
    assert ss and C.parse_pick(ss[0], LAC) == {"market": "spread", "side": "home", "line": -3.5}


def test_exhibition_opponent_nickname_matches():
    assert C.game_for("trail-blazers-vs-lions-prediction", [LON]) is LON


def test_lowercase_common_word_is_not_a_team():
    assert C.parse_pick("Pick: Magic -3 as Miami's heat check guys go cold", MIA) == \
        {"market": "spread", "side": "home", "line": -3.0}


def test_published_times_normalised_to_utc():
    a = C.article(BOS, "x", "https://x", {"published": "2026-10-12T13:00:00-06:00"}, [], [])
    assert a["published"] == "2026-10-12T19:00:00+00:00"


TOR = Game("5", "2026-10-21", "2026-10-21T23:30:00Z", "NY", "TOR", "New York Knicks", "Toronto Raptors", "regular", "S")


def test_final_score_prediction_is_a_moneyline_pick_with_projection():
    assert C.parse_pick("Prediction: Knicks 112, Raptors 105", TOR) == \
        {"market": "moneyline", "side": "away", "line": None, "proj_home": 105, "proj_away": 112}
    assert C.parse_pick("Final score prediction: Raptors 110 - Knicks 108", TOR)["side"] == "home"
    assert C.parse_pick("Projected score: New York Knicks 118-109", TOR)["proj_away"] == 118
    for s in ("Prediction: Raptors 110, Knicks 110", "Final score: Knicks 3rd straight", "Pick: Knicks (7-1 ATS)"):
        assert C.parse_pick(s, TOR) is None, s
    ps, _ = C.picks_from("Prediction: Knicks 112, Raptors 105.", TOR, "x", "Jane Doe", "https://x")
    assert ps[0]["proj_home"] == 105 and ps[0]["proj_away"] == 112 and "projected" in ps[0]["note"]


def test_article_cache_reuses_pages_but_never_listings(tmp_path, monkeypatch):
    from nba_predictions import core
    from nba_predictions.sources import articles as S
    monkeypatch.setattr(core, "DATA", tmp_path)

    class F:
        calls = []

        def get(self, url, headers=None, timeout=None):
            self.calls.append(url)
            return "<html>" + url + "</html>"
    f = F()
    c = S.CachedFetcher(f)
    for _ in range(2):
        c.get("https://www.covers.com/editorial-sitemap.xml")
        c.get("https://www.covers.com/nba/knicks-vs-raptors-prediction")
    assert f.calls.count("https://www.covers.com/editorial-sitemap.xml") == 2       # listing: always fresh
    assert f.calls.count("https://www.covers.com/nba/knicks-vs-raptors-prediction") == 1
    late = S.CachedFetcher(f, now=c.now + S.CACHE_TTL + 1)                           # expired -> fetched again
    late.get("https://www.covers.com/nba/knicks-vs-raptors-prediction")
    assert f.calls.count("https://www.covers.com/nba/knicks-vs-raptors-prediction") == 2
