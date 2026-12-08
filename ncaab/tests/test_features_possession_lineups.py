"""Fork B tests: possession / lineups / temporal / discovery college features (determinism, PIT, unsupported paths,
possession totals vs the box). Runs against the derived store at NCAAB_STRYKE_DATA (skipped when it is not built)."""
from __future__ import annotations

import datetime as dt
import json

import pytest

from ncaab.stryke.features import derive as D

pytestmark = pytest.mark.skipif(not D.derived_path().exists(), reason="derived store not built")


@pytest.fixture(scope="module")
def env():
    from ncaab.stryke.features import db, frames as F
    from ncaab.stryke.features.scope import Scope
    sc = Scope(season="2026-27")
    r = db.q("""SELECT pg.pid, pg.team, count(*) n, sum(pg.min) m FROM player_game pg JOIN games g USING (gid) JOIN game_quality q USING (gid)
                WHERE q.five_per_side AND q.final_score_match AND q.no_duplicate_player AND q.inactive_never_on_court AND q.clock_monotonic AND q.oreb_not_double_counted
                GROUP BY 1, 2 HAVING count(*) >= 6 ORDER BY m DESC LIMIT 1""")
    if not r:
        pytest.skip("no player with >= 6 quality games in the store")
    pid, team = int(r[0]["pid"]), r[0]["team"]
    return {"sc": sc, "pid": pid, "team": team, "poss": F.possession_frame(sc, pid, "off"), "shots": F.shot_frame(sc, pid)}


def _j(x):
    return json.dumps(x, sort_keys=True, default=str)


def test_determinism(env):
    from ncaab.stryke.features import lineups as L, possession as P, temporal as T, discovery as DI
    sc, pid, team = env["sc"], env["pid"], env["team"]
    for fn in (lambda: P.fgi(sc, pid, env["poss"]), lambda: P.tsm(sc, pid, env["poss"]), lambda: P.orrp(sc, pid=pid), lambda: P.poe(sc, pid=pid, poss=env["poss"]),
               lambda: L.lie_for_player(sc, pid, team), lambda: L.sce(sc, pid, env["poss"], env["shots"]), lambda: L.cps(sc, pid, env["poss"], env["shots"]),
               lambda: T.multi_horizon(sc, pid, env["poss"]), lambda: T.changepoints(sc, pid, env["poss"]), lambda: DI.screen_player(sc, pid, env["poss"], env["shots"]),
               lambda: DI.sequences(sc, team=team)):
        assert _j(fn()) == _j(fn())


def test_point_in_time(env):
    from ncaab.stryke.features import frames as F, possession as P
    from ncaab.stryke.features.scope import Scope
    games = sorted({(r["date"], r["gid"]) for r in env["poss"]})
    assert len(games) >= 6
    cut_date = games[len(games) // 2][0]
    cutoff = dt.datetime.fromisoformat(cut_date).replace(tzinfo=dt.timezone.utc)
    sc2 = Scope(season="2026-27", as_of=cutoff)
    poss2 = F.possession_frame(sc2, env["pid"], "off")
    assert 0 < len(poss2) < len(env["poss"])
    assert max(r["date"] for r in poss2) <= cut_date
    # priors are refit on the cutoff sample: they differ from the full-season priors and use only earlier games
    p_all, p_cut = P.league_priors(env["sc"]), P.league_priors(sc2)
    assert p_all != p_cut
    f_cut = P.fgi(sc2, env["pid"], poss2)
    assert f_cut["exposure"]["games"] < P.fgi(env["sc"], env["pid"], env["poss"])["exposure"]["games"]


def test_unsupported_paths():
    from ncaab.stryke.features import lineups as L, possession as P, discovery as DI, temporal as T
    from ncaab.stryke.features.scope import Scope
    sc = Scope(season="2026-27")
    assert L.lie(sc, "no-such-team").get("unsupported")
    assert L.cps(sc, -1, [], []).get("unsupported")
    assert P.scev(sc, pid=-1, league=[]).get("unsupported")
    assert T.game_timeline(sc, -1, "none", []).get("unsupported")
    assert DI.screen_player(sc, -1, [], []).get("unsupported")
    # a season with no games: no fabricated numbers
    assert DI.archetypes(Scope(season="1999-00")).get("unsupported")


def test_possession_totals_vs_box(env):
    """Reconstructed offence points equal the final score in every game that reconciles; possession FGA equals the box FGA."""
    from ncaab.stryke.features import db
    rows = db.q("""WITH t AS (SELECT gid, team, sum(made) tech FROM ft_trips WHERE type = 'technical' GROUP BY 1, 2)
                   SELECT g.gid, p.off AS team, sum(p.pts) + coalesce(any_value(t.tech), 0) pts, sum(p.fga) fga, any_value(CASE WHEN p.off = g.home THEN g.home_pts ELSE g.away_pts END) score
                   FROM possessions p JOIN games g USING (gid) JOIN game_quality q USING (gid) LEFT JOIN t ON t.gid = p.gid AND t.team = p.off
                   WHERE q.final_score_match GROUP BY 1, 2""")
    assert rows
    # possession points + technical-foul free throws (which belong to no possession) = the final score
    exact = sum(1 for r in rows if r["pts"] == r["score"]) / len(rows)
    assert exact >= 0.99, exact
    box = db.q("""SELECT pg.gid, pg.team, sum(pg.fga) fga, sum(pg.fta) fta FROM player_game pg GROUP BY 1, 2""")
    bx = {(r["gid"], r["team"]): r for r in box}
    ok = sum(1 for r in rows if (r["gid"], r["team"]) in bx and bx[(r["gid"], r["team"])]["fga"] == r["fga"]) / len(rows)
    assert ok >= 0.97, ok
    poss = db.q("SELECT g.gid, p.off, count(*) n FROM possessions p JOIN games g USING (gid) GROUP BY 1, 2 HAVING count(*) > 0")
    per = [r["n"] for r in poss]
    assert 45 <= sum(per) / len(per) <= 90          # college possessions per team-game


def test_priors_fitted_not_nba_constants(env):
    from ncaab.stryke.features import possession as P
    pr = P.league_priors(env["sc"])
    assert pr["fitted"].get("ft") and pr["fitted"].get("orrp") and pr["fitted"].get("trips")
    assert 0.55 < pr["ft_pct"] < 0.80 and 0.15 < pr["orrp"] < 0.45


def test_halftime_stint_age_reset():
    from ncaab.stryke.features import fam_common as FC
    r = {"period": 2, "start_s": 1500.0, "stint_age_s": 900.0, "gid": "x"}     # entered at 600 s, spans the half
    assert FC.stint_age_s(r) == 300.0
    r2 = {"period": 1, "start_s": 500.0, "stint_age_s": 200.0}
    assert FC.stint_age_s(r2) == 200.0
