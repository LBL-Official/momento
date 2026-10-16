"""Store, scope and lineup tests on a temp DuckDB with three real games."""
from __future__ import annotations

import datetime as dt

from stryke.metrics import players, shotprofile, lineups
from stryke.metrics.scope import Scope


def test_idempotent_upsert_and_coverage(store_with_games):
    db = store_with_games
    cov = db.coverage()
    assert sum(c["games"] for c in cov) == 3
    n_events = db.q("SELECT count(*) n FROM events")[0]["n"]
    from stryke.ingest import raw
    from stryke.reconstruct import game as recon
    gid = "0022500500"
    box, acts, prov = raw.load_game(gid, fetch=False)
    r = recon.build(gid, acts, box)
    r["provenance"] = prov
    db.upsert_results([r])
    assert db.q("SELECT count(*) n FROM events")[0]["n"] == n_events
    assert db.q("SELECT count(*) n FROM games WHERE gid = ?", [gid])[0]["n"] == 1


def test_season_selection_changes_every_query(store_with_games):
    sc = Scope(season="2025-26", stype="regular")
    other = Scope(season="2024-25", stype="regular")
    pid = store_with_games.q("SELECT pid FROM player_game WHERE gid = '0022500500' AND min > 20 ORDER BY min DESC LIMIT 1")[0]["pid"]
    assert players.player_summary(sc, pid)["rates"] is not None
    assert players.player_summary(other, pid)["rates"] is None
    assert shotprofile.profile(other, pid)["fga"] == 0
    assert players.team_board_rows(other, "MIL") == []
    assert lineups.team_lineups(other, "MIL") == []


def test_pregame_cutoff_excludes_the_game_and_later(store_with_games):
    g = store_with_games.q("SELECT gid, tip, home FROM games WHERE gid = '0022500500'")[0]
    pid = store_with_games.q("SELECT pid FROM player_game WHERE gid = '0022500500' AND team = ? AND min > 20 LIMIT 1", [g["home"]])[0]["pid"]
    before = Scope(season="2025-26", stype="regular", as_of=g["tip"])
    after = Scope(season="2025-26", stype="regular", as_of=g["tip"] + dt.timedelta(hours=5))
    nb = players.player_summary(before, pid)
    na = players.player_summary(after, pid)
    assert (nb.get("rates") or {}).get("gp", 0) < na["rates"]["gp"]
    assert all(dt.datetime.fromisoformat(x["date"] + "T00:00:00+00:00") < g["tip"] for x in players.game_log(before, pid))


def test_usage_denominator_is_on_court_not_team_total(store_with_games):
    rows = store_with_games.q("SELECT pid, team, fga, fta, tov, on_fga_t, on_fta_t, on_tov_t, min FROM player_game WHERE gid = '0022500500' AND min > 0 AND min < 20")
    tm = {t["team"]: t for t in store_with_games.q("SELECT team, pbp_fga, pbp_fta, pbp_tov FROM team_game WHERE gid = '0022500500'")}
    for r in rows:
        t = tm[r["team"]]
        assert r["on_fga_t"] < t["pbp_fga"]       # a sub's on-court denominator is smaller than the team total
        assert r["fga"] <= r["on_fga_t"]


def test_official_lineup_and_bench_order(store_with_games):
    from stryke.lineup import engine
    off = engine.official("0022500500", "MIL")
    assert off["status"] == "OFFICIAL" and len(off["starters"]) == 5
    assert sorted(s["slot"] for s in off["starters"]) == ["C", "PF", "PG", "SF", "SG"]
    ranks = [b["rank"] for b in off["bench"] if b["rank"]]
    assert ranks == sorted(ranks)
    firsts = [b["first_entry"] for b in off["bench"] if b["rank"]]
    assert firsts == sorted(firsts)


def test_registry_impls_exist():
    import importlib
    from stryke.metrics import registry
    for m in registry.METRICS:
        parts = m["impl"].split(".")
        obj = None
        for i in range(len(parts), 0, -1):
            try:
                obj = importlib.import_module(".".join(parts[:i]))
                rest = parts[i:]
                break
            except ModuleNotFoundError:
                continue
        assert obj is not None, m["impl"]
        for a in rest:
            assert hasattr(obj, a), f"{m['id']}: {m['impl']} missing ({a})"
            obj = getattr(obj, a)
        for k in ("formula", "numerator", "denominator", "source", "inclusion", "min_sample", "limitations", "missing", "version", "kind"):
            assert m.get(k), f"{m['id']} lacks {k}"


def test_api_smoke(store_with_games):
    import warnings
    warnings.filterwarnings("ignore")
    from fastapi.testclient import TestClient
    from stryke.api.app import app
    c = TestClient(app)
    assert c.get("/api/methodology").status_code == 200
    b = c.get("/api/teams/MIL/board?season=2025-26&stype=regular").json()
    assert b["lineup"]["status"] in ("SEASON", "OFFICIAL", "PROJECTED") and len(b["players"]) > 10
    pid = b["players"][0]["pid"]
    for path in (f"/api/players/{pid}/overview", f"/api/players/{pid}/shots", f"/api/players/{pid}/usage", f"/api/players/{pid}/lineups", f"/api/players/{pid}/consistency", f"/api/players/{pid}/gamelog"):
        r = c.get(path + "?season=2025-26&stype=regular")
        assert r.status_code == 200, path
    assert c.get(f"/api/players/{pid}/conditional?season=2025-26&stype=regular").status_code == 404   # no models fitted in the temp store: not fabricated
    assert c.get("/api/games/0022500500").status_code == 200
    assert c.get("/api/games/0000000000").status_code == 404
