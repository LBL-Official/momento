"""Historical backtests with enforced information cutoffs.

pregame(season, stype, from_date, to_date, max_games): for each game, cutoff = tip; lineup input = PROJECTED starters
(as-of tip, inactive list) — eventual starters are stored separately as the evaluation target; bundle = newest
registered bundle trained before the cutoff date (or a reproducible cutoff bundle trained on demand with
train_cutoff=True); outputs per team: xPPP, per projected starter: usage / zone / make probabilities; compared with
the actual game. Every prediction is persisted with its audit record (STATE/backtests/<run_id>.json).
ingame(gid, states): inference at the given elapsed seconds using only events up to each state (replay.infer_at),
compared with the remainder of the game (points per possession from that moment, next-possession outcome).
"""
from __future__ import annotations

import datetime as dt
import json
import uuid

import numpy as np

from .. import config
from ..lineup import engine as lineup_engine
from ..metrics import pit
from ..metrics.scope import Scope
from ..models import data as D
from ..models import machine
from ..models import service as S
from ..store import db
from . import replay

OUT = config.STATE / "backtests"


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def pregame(season: str, stype: str, from_date: str, to_date: str, max_games: int = 30, train_cutoff: bool = False, mode: str = "completed_game", progress=None) -> dict:
    say = progress or (lambda *_: None)
    OUT.mkdir(parents=True, exist_ok=True)
    scope = Scope(season=season, stype=stype)
    gw, gp = scope.game_where("g")
    games = db.q(f"SELECT gid, date, tip, home, away, home_pts, away_pts FROM games g WHERE {gw} AND g.date >= ? AND g.date <= ? ORDER BY date, gid LIMIT ?", gp + [dt.date.fromisoformat(from_date), dt.date.fromisoformat(to_date), max_games])
    run_id = f"pregame-{season}-{from_date}-{uuid.uuid4().hex[:6]}"
    rows = []
    lg_ppp = None
    for i, g in enumerate(games):
        say(f"game {i + 1}/{len(games)} {g['gid']}")
        tip = g["tip"] or dt.datetime.combine(g["date"], dt.time(23, 0), tzinfo=dt.timezone.utc)
        cutoff = tip.isoformat()
        b = S.eligible_bundle(scope, tip)
        if b is None and train_cutoff:
            sc = Scope(season=season, stype=stype, as_of=tip, mode=mode)
            try:
                meta = S.fit(sc, publish=True)
                b = S.load(sc, bundle_id=meta["bundle_id"])
            except ValueError as e:
                rows.append({"gid": g["gid"], "unsupported": True, "reason": f"no eligible bundle and cold start: {e}"})
                continue
        if b is None:
            rows.append({"gid": g["gid"], "unsupported": True, "reason": "no bundle trained before the cutoff (set train_cutoff=true to train one reproducibly)"})
            continue
        proj, actual = {}, {}
        for team in (g["home"], g["away"]):
            sc = Scope(season=season, stype=stype, as_of=tip, mode=mode)
            inactive = {r["pid"] for r in db.q("SELECT pid FROM player_game WHERE gid = ? AND team = ? AND (status = 'INACTIVE' OR dnp IS NOT NULL) AND min = 0", [g["gid"], team])}
            pr = lineup_engine.project(sc, team, known_out=inactive)
            proj[team] = [s["pid"] for s in pr.get("starters", [])]
            actual[team] = [r["pid"] for r in db.q("SELECT pid FROM player_game WHERE gid = ? AND team = ? AND starter", [g["gid"], team])]
        if any(len(v) != 5 for v in proj.values()):
            rows.append({"gid": g["gid"], "unsupported": True, "reason": "fewer than five projected starters"})
            continue
        tg = {r["team"]: r for r in db.q("SELECT team, pbp_pts, poss FROM team_game WHERE gid = ?", [g["gid"]])}
        pred = {}
        for team, opp in ((g["home"], g["away"]), (g["away"], g["home"])):
            res = machine.infer(scope, [{"id": team, "off": proj[team], "def": proj[opp], "period": 1, "clock_rem": 720.0, "score_diff": 0}], bundle_id=b["meta"]["bundle_id"], cutoff=cutoff, mode=mode)
            r0 = res["results"][0]
            pred[team] = {"xppp": r0["xppp"], "obs_ppp": (tg[team]["pbp_pts"] / tg[team]["poss"]) if tg.get(team) and tg[team]["poss"] else None,
                          "usage": {str(p["pid"]): p["p_use"] for p in r0["players"]}, "projected": proj[team], "actual_starters": actual[team], "starters_matched": len(set(proj[team]) & set(actual[team]))}
        rows.append({"gid": g["gid"], "date": str(g["date"]), "cutoff": cutoff, "bundle_id": b["meta"]["bundle_id"], "train_through": b["meta"]["train_through"], "teams": pred,
                     "audit": {"prediction_timestamp": _now(), "feature_data_cutoff": cutoff, "training_data_cutoff": b["meta"]["train_through"], "model_version": b["meta"]["model_version"],
                               "max_eligible_observation": (b["meta"].get("lineage") or {}).get("max_eligible_observation"), "replay_integrity": pit.describe(mode, tip), "lineup_input": "projected starters as of tip + inactive list; eventual starters stored as target only"}})
    ok = [r for r in rows if not r.get("unsupported")]
    xs = np.array([t["xppp"] for r in ok for t in r["teams"].values() if t["obs_ppp"] is not None])
    os_ = np.array([t["obs_ppp"] for r in ok for t in r["teams"].values() if t["obs_ppp"] is not None])
    if ok:
        first_cut = min(r["cutoff"] for r in ok)
        lg = db.q(f"SELECT sum(t.pbp_pts) / sum(t.poss) ppp FROM team_game t JOIN games g USING (gid) WHERE {gw} AND g.tip < ?", gp + [dt.datetime.fromisoformat(first_cut)])[0]["ppp"]
        lg_ppp = float(lg) if lg else None
    res = {"run_id": run_id, "kind": "pregame", "season": season, "stype": stype, "window": [from_date, to_date], "mode": mode, "games": len(games), "predicted": len(ok), "unsupported": [r for r in rows if r.get("unsupported")][:10],
           "team_ppp": {"rmse_model": float(np.sqrt(((xs - os_) ** 2).mean())) if len(xs) else None, "rmse_league_pre_cutoff": float(np.sqrt(((lg_ppp - os_) ** 2).mean())) if len(xs) and lg_ppp else None, "mean_xppp": float(xs.mean()) if len(xs) else None, "mean_obs": float(os_.mean()) if len(xs) else None},
           "starters_matched_mean": float(np.mean([t["starters_matched"] for r in ok for t in r["teams"].values()])) if ok else None, "rows": rows, "ran_at": _now()}
    (OUT / f"{run_id}.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def ingame(gid: str, elapsed_points: list[float], mode: str = "reconstructed_intragame", bundle_id: str | None = None, retrospective: bool = False) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    g = replay.game_meta(gid)
    if not g:
        return {"error": "game not stored"}
    rows = []
    poss_all = db.q("SELECT poss_idx, off, start_s, end_s, outcome, pts FROM possessions WHERE gid = ? ORDER BY poss_idx", [gid])
    for e in elapsed_points:
        r = replay.infer_at(gid, e, mode=mode, bundle_id=bundle_id, retrospective=retrospective)
        later = [p for p in poss_all if p["start_s"] >= e]
        nxt = later[0] if later else None
        actual = {"remaining_possessions": len(later), "remaining_ppp": (sum(p["pts"] for p in later) / len(later)) if later else None,
                  "next_possession": {"off": nxt["off"], "outcome": nxt["outcome"], "pts": nxt["pts"]} if nxt else None}
        rows.append({"elapsed_s": e, "prediction": r, "actual_after": actual})
    run_id = f"ingame-{gid}-{uuid.uuid4().hex[:6]}"
    res = {"run_id": run_id, "kind": "ingame", "gid": gid, "mode": mode, "rows": rows, "ran_at": _now()}
    (OUT / f"{run_id}.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def results() -> list[dict]:
    out = []
    if OUT.exists():
        for p in sorted(OUT.glob("*.json")):
            try:
                r = json.loads(p.read_text())
                out.append({k: v for k, v in r.items() if k != "rows"} | {"n_rows": len(r.get("rows", []))})
            except ValueError:
                pass
    return out
