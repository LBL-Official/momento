"""Historical game replay: the permitted information state at a cutoff inside (or before) a stored game, and the
conditional inference for that state with a cutoff-eligible bundle.

state_at(gid, elapsed_s): score, clock, possession, both fives, player fouls, bonus (team fouls in period >= 5),
per-player stats to that moment, the events up to that moment (all from the stored reconstruction, never modified).
Replay integrity: in-game states are "reconstructed_intragame" (event wallclocks + documented latency); pregame
states use the game's tip as cutoff. Everything is deterministic for fixed data, bundle and seed.
"""
from __future__ import annotations

import datetime as dt

from ..metrics import pit
from ..metrics.scope import Scope
from ..models import service as S
from ..store import db


def game_meta(gid: str) -> dict | None:
    g = db.q("SELECT gid, season, stype, date, tip, final_at, home, away, home_id, away_id, home_pts, away_pts, periods, length_s, source_pbp, engine_version, ingested_at FROM games WHERE gid = ?", [gid])
    return g[0] if g else None


def state_at(gid: str, elapsed_s: float, mode: str = "reconstructed_intragame") -> dict | None:
    g = game_meta(gid)
    if not g:
        return None
    evs = db.q("SELECT * FROM events WHERE gid = ? AND elapsed_s <= ? ORDER BY period, order_number", [gid, elapsed_s])
    segs = db.q("SELECT * FROM segments WHERE gid = ? AND start_s <= ? ORDER BY seg_idx", [gid, elapsed_s])
    poss = db.q("SELECT * FROM possessions WHERE gid = ? AND end_s <= ? ORDER BY poss_idx", [gid, elapsed_s])
    shots = db.q("SELECT * FROM shots WHERE gid = ? AND elapsed_s <= ? ORDER BY elapsed_s", [gid, elapsed_s])
    players = db.q("SELECT pid, name, name_i, team, starter, pos, jersey, stints FROM player_game WHERE gid = ?", [gid])
    cur = segs[-1] if segs else None
    last = evs[-1] if evs else None
    period = last["period"] if last else 1
    # fouls per player and team fouls in the current period (bonus proxy)
    pf: dict[int, int] = {}
    team_pf: dict[str, int] = {g["home"]: 0, g["away"]: 0}
    for e in evs:
        if e["action_type"] == "foul" and e["sub_type"] not in ("technical",) and e["pid"]:
            pf[e["pid"]] = pf.get(e["pid"], 0) + 1
            if e["period"] == period and e["team"] in team_pf and e["sub_type"] != "offensive":
                team_pf[e["team"]] += 1
    stats: dict[int, dict] = {}
    for s in shots:
        d = stats.setdefault(s["pid"], {"fga": 0, "fgm": 0, "pts": 0, "fg3a": 0})
        d["fga"] += 1
        d["fgm"] += 1 if s["made"] else 0
        d["pts"] += s["pts"]
        d["fg3a"] += 1 if s["is3"] else 0
    for e in evs:
        if e["action_type"] == "freethrow" and e["pid"]:
            d = stats.setdefault(e["pid"], {"fga": 0, "fgm": 0, "pts": 0, "fg3a": 0})
            d.setdefault("fta", 0)
            d["fta"] += 1
            if e["shot_result"] == "Made":
                d["pts"] += 1
        if e["action_type"] == "turnover" and e["pid"]:
            stats.setdefault(e["pid"], {"fga": 0, "fgm": 0, "pts": 0, "fg3a": 0}).setdefault("tov", 0)
            stats[e["pid"]]["tov"] = stats[e["pid"]].get("tov", 0) + 1
    on_min: dict[int, float] = {}
    for p in players:
        tot = 0.0
        for part in (p["stints"] or "").split(";"):
            if "-" in part:
                a, b = (float(x) for x in part.split("-"))
                tot += max(0.0, min(b, elapsed_s) - a)
        on_min[p["pid"]] = round(tot / 60, 2)
    wall = last["time_actual"] if last else None
    cutoff = None
    if wall:
        try:
            cutoff = (dt.datetime.fromisoformat(wall.replace("Z", "+00:00")) + pit.LATENCY).isoformat()
        except ValueError:
            cutoff = None
    return {"gid": gid, "game": {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in g.items()}, "elapsed_s": elapsed_s, "period": period,
            "clock_s": (last["clock_s"] if last else 720.0), "score": {"home": last["score_home"] if last else 0, "away": last["score_away"] if last else 0},
            "possession": (poss[-1]["def"] if poss and poss[-1]["outcome"] in ("made_fg", "turnover", "ft_trip") else (last["possession"] if last else None)),
            "lineups": {"home": [int(x) for x in cur["home_lineup"].split("-")] if cur else [], "away": [int(x) for x in cur["away_lineup"].split("-")] if cur else []},
            "fouls": {str(k): v for k, v in pf.items()}, "team_fouls_period": team_pf, "bonus": {t: n >= 5 for t, n in team_pf.items()},
            "stats": {str(k): v for k, v in stats.items()}, "minutes": {str(k): v for k, v in on_min.items()}, "n_events": len(evs), "n_possessions": len(poss),
            "names": {str(p["pid"]): p["name_i"] for p in players}, "teams": {str(p["pid"]): p["team"] for p in players},
            "last_event": {k: last[k] for k in ("action_number", "description", "action_type", "elapsed_s", "time_actual")} if last else None,
            "event_wallclock": wall, "information_cutoff": cutoff, "replay_integrity": pit.describe(mode if cutoff else "completed_game", dt.datetime.fromisoformat(cutoff) if cutoff else None)}


def timeline(gid: str) -> dict | None:
    g = game_meta(gid)
    if not g:
        return None
    evs = db.q("SELECT action_number, period, elapsed_s, clock_s, team, pid, action_type, sub_type, description, score_home, score_away, poss_idx, seg_idx, time_actual FROM events WHERE gid = ? ORDER BY period, order_number", [gid])
    poss = db.q("SELECT poss_idx, period, off, def, start_s, end_s, outcome, end_pid, pts FROM possessions WHERE gid = ? ORDER BY poss_idx", [gid])
    return {"gid": gid, "events": evs, "possessions": poss, "length_s": g["length_s"], "periods": g["periods"]}


def infer_at(gid: str, elapsed_s: float | None, mode: str = "reconstructed_intragame", bundle_id: str | None = None, retrospective: bool = False, offense: str | None = None) -> dict | None:
    """Conditional inference for the state at elapsed_s (or pregame when None) with a cutoff-eligible bundle."""
    from ..models import machine
    g = game_meta(gid)
    if not g:
        return None
    scope = Scope(season=g["season"], stype=g["stype"])
    if elapsed_s is None:
        st = None
        cutoff = g["tip"].isoformat() if g["tip"] else (g["date"].isoformat() + "T23:00:00+00:00")
        starters = db.q("SELECT pid, team FROM player_game WHERE gid = ? AND starter", [gid])
        home = [r["pid"] for r in starters if r["team"] == g["home"]]
        away = [r["pid"] for r in starters if r["team"] == g["away"]]
        note = "pregame state uses the game's eventual starters only as the LINEUP INPUT for this diagnostic; pregame backtests use projected starters (see historical.backtest)"
        off_five, def_five, per, clk, diff = (home, away, 1, 720.0, 0) if (offense or g["home"]) == g["home"] else (away, home, 1, 720.0, 0)
        mode_used = "completed_game"
    else:
        st = state_at(gid, elapsed_s, mode)
        cutoff = st["information_cutoff"] or (g["tip"].isoformat() if g["tip"] else None)
        off_team = offense or st["possession"] or g["home"]
        off_five = st["lineups"]["home"] if off_team == g["home"] else st["lineups"]["away"]
        def_five = st["lineups"]["away"] if off_team == g["home"] else st["lineups"]["home"]
        per, clk = st["period"], st["clock_s"]
        diff = (st["score"]["home"] - st["score"]["away"]) if off_team == g["home"] else (st["score"]["away"] - st["score"]["home"])
        note = None
        mode_used = mode
    if len(off_five) != 5 or len(def_five) != 5:
        return {"gid": gid, "unsupported": True, "reason": "fewer than five players reconstructed on a side at this state", "state": st}
    try:
        res = machine.infer(scope, [{"id": f"{gid}@{elapsed_s}", "off": off_five, "def": def_five, "period": per, "clock_rem": clk, "score_diff": diff}], bundle_id=bundle_id, cutoff=cutoff, mode=mode_used, retrospective=retrospective)
    except machine.CutoffViolation as e:
        return {"gid": gid, "rejected": True, "reason": str(e), "cutoff": cutoff}
    audit = {"prediction_timestamp": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "feature_data_cutoff": cutoff, "training_data_cutoff": (res or {}).get("train_through"),
             "bundle_id": (res or {}).get("bundle_id"), "model_version": (res or {}).get("model_version"), "max_eligible_observation": (res or {}).get("max_eligible_observation"),
             "replay_integrity": (res or {}).get("replay_integrity") or pit.describe(mode_used, None), "retrospective": retrospective, "source": g["source_pbp"], "engine_version": g["engine_version"],
             "excluded": ["events after the state's wallclock + latency", "games tipping after the cutoff", "lineup confirmations (not in historical feeds)", "injuries / availability (not in historical feeds)"], "note": note}
    return {"gid": gid, "state": st, "inference": res, "audit": audit}
