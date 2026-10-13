"""Action Network expert picks (archived regular-season page, 2026-01-19, trimmed to 3 experts); no network."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions.core import Game  # noqa: E402
from nba_predictions.sources import actionnet_experts as X  # noqa: E402

PAGE = (Path(__file__).parent / "fixtures" / "actionnet_experts_20260119.html").read_text()
GAMES = [Game("1", "2026-01-19", "2026-01-19T17:00:00Z", "BOS", "DET", "Boston Celtics", "Detroit Pistons", "regular", "S"),
         Game("2", "2026-01-19", "2026-01-20T00:30:00Z", "OKC", "CLE", "Oklahoma City Thunder", "Cleveland Cavaliers",
              "regular", "S"),
         Game("3", "2026-01-19", "2026-01-19T20:00:00Z", "DAL", "NY", "Dallas Mavericks", "New York Knicks", "regular", "S"),
         Game("4", "2026-01-19", "2026-01-19T19:30:00Z", "MIL", "ATL", "Milwaukee Bucks", "Atlanta Hawks", "regular", "S")]


def test_named_experts_full_game_picks():
    ps = X.parse(PAGE, GAMES)
    got = {(p["author"], p["away"], p["market"], p["side"], p["line"]) for p in ps}
    assert ("Matt Moore", "DAL", "spread", "away", 10.5) in got
    assert ("Matt Moore", "BOS", "moneyline", "away", None) in got
    assert ("Brandon Kravitz", "BOS", "spread", "away", 3.5) in got
    assert ("Picks Office", "OKC", "total", "under", 234.5) in got
    assert all(p["kind"] == "expert" and p["source"] == "actionnet.experts" for p in ps)
    assert all(p["capture"] == "pre_tip" for p in ps)      # stamped with the pick's own created_at


def test_props_live_and_halves_are_dropped():
    ps = X.parse(PAGE, GAMES)
    assert not any("firsthalf" in (p["note"] or "") for p in ps)
    assert len({(p["event_id"], p["author"], p["market"]) for p in ps}) == len(ps)   # one per expert per market
