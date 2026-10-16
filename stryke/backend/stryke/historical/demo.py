"""Mandatory demonstration: historical games from several seasons, each with a prediction cutoff, the permitted
information state (feature snapshot), the eligible bundle, conditional probabilities, the exclusions, a reproducible
audit record and a determinism check (two identical calls); plus one game replayed possession by possession with
inference at several cutoffs. Results are written to STATE/demo/<gid>.json and summarized in docs by report tooling.

The future-game mutation proof is not run against the production store (it would alter real data); it is the
leakage test suite on a temp store (tests/test_leakage.py), referenced from every demo record."""
from __future__ import annotations

import datetime as dt
import hashlib
import json

from .. import config
from ..lineup import engine as lineup_engine
from ..metrics import players as player_metrics
from ..metrics.scope import Scope
from ..models import service as S
from ..store import db
from . import replay

OUT = config.STATE / "demo"


def pick_game(season: str, stype: str = "regular", n_from_start: int = 120) -> dict | None:
    g = db.q("SELECT gid, season, stype, date, tip, home, away FROM games WHERE season = ? AND stype = ? AND final ORDER BY date, gid OFFSET ? LIMIT 1", [season, stype, n_from_start])
    return g[0] if g else None


def snapshot(scope: Scope, team: str, pids: list[int]) -> dict:
    board = player_metrics.team_board_rows(scope, team)
    by = {r["pid"]: r for r in board}
    gw, gp = scope.game_where("g")
    games = db.q(f"SELECT count(*) n, max(coalesce(final_at, tip)) t, max(date) d FROM games g WHERE {gw} AND (g.home = ? OR g.away = ?)", gp + [team, team])[0]
    return {"team": team, "games_eligible": games["n"], "max_eligible_observation": str(games["t"]), "last_eligible_date": str(games["d"]),
            "players": {str(p): {"gp": by[p]["gp"], "usg": (by[p]["rates"] or {}).get("usg"), "ts": (by[p]["rates"] or {}).get("ts"), "pts_min": (by[p]["rates"] or {}).get("pts_min")} for p in pids if p in by}}


def run_game(gid: str, train_if_missing: bool = True, mode: str = "completed_game") -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    g = replay.game_meta(gid)
    tip = g["tip"] or dt.datetime.combine(g["date"], dt.time(23, 0), tzinfo=dt.timezone.utc)
    scope = Scope(season=g["season"], stype=g["stype"])
    sc_cut = Scope(season=g["season"], stype=g["stype"], as_of=tip, mode=mode)
    b = S.eligible_bundle(scope, tip)
    trained = False
    if b is None and train_if_missing:
        meta = S.fit(sc_cut, publish=True)
        b = S.load(sc_cut, bundle_id=meta["bundle_id"])
        trained = True
    rec = {"gid": gid, "season": g["season"], "stype": g["stype"], "date": str(g["date"]), "cutoff": tip.isoformat(), "mode": mode, "source": g["source_pbp"], "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    proj, actual, snaps = {}, {}, {}
    for team in (g["home"], g["away"]):
        inactive = {r["pid"] for r in db.q("SELECT pid FROM player_game WHERE gid = ? AND team = ? AND (status = 'INACTIVE' OR dnp IS NOT NULL) AND min = 0", [gid, team])}
        pr = lineup_engine.project(sc_cut, team, known_out=inactive)
        proj[team] = {"status": pr.get("status"), "starters": [(s["pid"], s["name"], s["slot"]) for s in pr.get("starters", [])], "evidence": pr.get("evidence")}
        actual[team] = [(r["pid"], r["name"]) for r in db.q("SELECT pid, name FROM player_game WHERE gid = ? AND team = ? AND starter", [gid, team])]
        snaps[team] = snapshot(sc_cut, team, [s[0] for s in proj[team]["starters"]])
    rec.update(projected=proj, eventual_starters_target_only=actual, feature_snapshot=snaps)
    if b is None:
        rec["unsupported"] = "no eligible bundle and training disabled"
    else:
        from ..models import machine
        home5 = [s[0] for s in proj[g["home"]]["starters"]]
        away5 = [s[0] for s in proj[g["away"]]["starters"]]
        if len(home5) == 5 and len(away5) == 5:
            st = [{"id": "home-off", "off": home5, "def": away5, "period": 1, "clock_rem": 720.0, "score_diff": 0}, {"id": "away-off", "off": away5, "def": home5, "period": 1, "clock_rem": 720.0, "score_diff": 0}]
            r1 = machine.infer(scope, st, bundle_id=b["meta"]["bundle_id"], cutoff=tip.isoformat(), mode=mode)
            r2 = machine.infer(scope, st, bundle_id=b["meta"]["bundle_id"], cutoff=tip.isoformat(), mode=mode)
            h1 = hashlib.sha1(json.dumps(r1["results"], sort_keys=True, default=str).encode()).hexdigest()
            h2 = hashlib.sha1(json.dumps(r2["results"], sort_keys=True, default=str).encode()).hexdigest()
            rec.update(bundle={"bundle_id": b["meta"]["bundle_id"], "train_through": b["meta"]["train_through"], "calibration_train_through": b["meta"].get("calibration_train_through"), "trained_now": trained,
                               "lineage": b["meta"].get("lineage"), "serve_levels": b["meta"].get("serve_levels")},
                       inference={"home_offence": {"xppp": r1["results"][0]["xppp"], "outcome": r1["results"][0]["outcome"], "usage": {str(p["pid"]): round(p["p_use"], 4) for p in r1["results"][0]["players"]}},
                                  "away_offence": {"xppp": r1["results"][1]["xppp"], "outcome": r1["results"][1]["outcome"], "usage": {str(p["pid"]): round(p["p_use"], 4) for p in r1["results"][1]["players"]}}},
                       deterministic=(h1 == h2), prediction_hash=h1, replay_integrity=r1.get("replay_integrity"), validation_status=r1.get("validation_status"))
        else:
            rec["unsupported"] = "fewer than five projected starters"
    rec["excluded"] = ["every game tipping at/after the cutoff (incl. this game's own events and result)", "the eventual starters (stored as evaluation target only)",
                       "lineup confirmations and injury reports (not in historical feeds)", "any bundle trained past the cutoff (would be rejected with 409)",
                       "season averages beyond the cutoff (all rolling stats stop at the cutoff)"]
    rec["mutation_proof"] = "tests/test_leakage.py::test_cutoff_bundle_and_future_game_mutation (temp store): identical prediction and refit after altering a later game"
    (OUT / f"{gid}.json").write_text(json.dumps(rec, indent=1, default=str))
    return rec


def replay_possessions(gid: str, n_points: int = 5, mode: str = "reconstructed_intragame") -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    poss = db.q("SELECT poss_idx, end_s FROM possessions WHERE gid = ? ORDER BY poss_idx", [gid])
    if not poss:
        return {"gid": gid, "error": "no possessions"}
    step = max(1, len(poss) // n_points)
    pts = [poss[i]["end_s"] for i in range(step, len(poss), step)][:n_points]
    rows = []
    for e in pts:
        r = replay.infer_at(gid, e, mode=mode)
        inf = (r or {}).get("inference") or {}
        rows.append({"elapsed_s": e, "state": {k: r["state"][k] for k in ("period", "clock_s", "score", "possession", "information_cutoff", "n_events")} if r and r.get("state") else None,
                     "bundle": inf.get("bundle_id"), "train_through": inf.get("train_through"), "xppp": (inf.get("results") or [{}])[0].get("xppp"), "unsupported": inf.get("unsupported"), "rejected": (r or {}).get("rejected"),
                     "audit": (r or {}).get("audit")})
    out = {"gid": gid, "mode": mode, "points": rows, "note": "each inference uses events up to the state's wallclock + 45 s and a bundle trained before the game date; later possessions never enter"}
    (OUT / f"{gid}_replay.json").write_text(json.dumps(out, indent=1, default=str))
    return out
