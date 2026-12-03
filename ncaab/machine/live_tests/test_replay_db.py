"""Real-data checks on the archived 2026-27 play-by-play (skipped when the local STRYKE copy is absent). Read-only, memory-capped."""
import pathlib, pytest
from lcommon import events as EV, core
from lcommon.snapshot import freeze
from lcommon.interface import METHODS
from lcommon.deadline import Budget
from helpers import *
import l3, l4

DB = pathlib.Path.home() / "MomentoArchive/ncaab/machine/v1/db/ncaab_stryke.duckdb"
pytestmark = pytest.mark.skipif(not DB.exists(), reason="local STRYKE-NCAAB copy not present")
COLS = "game_id, seq, period, clock_seconds, type_text, text, team_id, athlete_id_1, scoring, score_value, away_score, home_score, wallclock_ns"


@pytest.fixture(scope="module")
def game():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    con.execute("PRAGMA memory_limit='512MB'")
    g = con.execute("SELECT game_id, home_team_id, away_team_id, home_score, away_score FROM games WHERE season='2026-27' AND completed AND date_et >= DATE '2026-11-18' "
                    "AND periods = 2 AND home_team_id IS NOT NULL ORDER BY game_id LIMIT 1").fetchone()
    pl = con.execute(f"SELECT {COLS} FROM plays WHERE game_id = ? ORDER BY seq", [g[0]]).fetchdf().to_dict("records")
    con.close()
    return g, pl


def test_final_state_matches_the_box_score(game):
    g, pl = game
    s = EV.state_at(pl, g[0], g[1], g[2])
    assert (s.home, s.away) == (g[3], g[4]) and s.is_final and s.period == 2


def test_triggers_are_tip_tv_halftime(game):
    g, pl = game
    kinds = [t["kind"] for t in EV.triggers(pl, g[0], g[1], g[2])]
    assert kinds[0] == "TIP" and "HALFTIME" in kinds and kinds.count("MEDIA_TIMEOUT") >= 4 and kinds.count("MEDIA_TIMEOUT") <= 10


def test_real_game_pit_every_trigger(game):
    """At every trigger, deleting every later event leaves the state and the forecasts bit-identical."""
    g, pl = game
    k = contract(margin=2.0, total=147.0)
    for t in EV.triggers(pl, g[0], g[1], g[2]):
        cut = t["receipt_ns"]
        trunc = [e for e in pl if EV.receipt_of(e) <= cut]
        s2 = EV.state_at(trunc, g[0], g[1], g[2])
        assert s2.to_json() == t["state"].to_json()
        a, b = freeze(t["state"], k, cut), freeze(s2, k, cut)
        assert a.sha256 == b.sha256
        for lid in ("L3", "L4"):
            assert METHODS[lid]().forecast(a, Budget()).p_home == METHODS[lid]().forecast(b, Budget()).p_home


def test_receipt_order_is_nondecreasing_enough(game):
    g, pl = game
    r = [EV.receipt_of(e) for e in sorted(pl, key=lambda e: e["seq"])]
    back = sum(1 for a, b in zip(r, r[1:]) if b < a)
    assert back / len(r) < 0.05            # wallclock is batched/coarse in the archive; a few inversions are tolerated and counted, not hidden
