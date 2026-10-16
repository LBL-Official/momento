"""Rotation learning: joint starting-five probability, minutes distributions reconciled to 240, substitution
statistics, and postgame evaluation of lineup predictions (replayable chronologically).

Joint starting five: candidate fives = all position-feasible 5-subsets of the top-9 projection candidates;
score(five) = Σ logit-scaled marginal start scores + LAMBDA_FIT × slot fit − penalties; P(five) = softmax(T × score)
with temperature T calibrated so that the probability of the top five matches its observed hit rate in the
chronological back-test (stored as `temperature`). Marginal P(start_j) = Σ P(five ∋ j).
Minutes: expected minutes per rostered player from the Lineup Intelligence features (exp_min), scaled so the
available players sum to 240 (regulation); sd from the player's recent minute dispersion; teammates' minutes are
negatively correlated by construction of the 240 constraint (the scaling), which the Machine note documents.
Substitutions: first-entry time distribution, stint lengths and replacement pairs are observed from stints.
"""
from __future__ import annotations

import itertools
import json
import math
import statistics

import numpy as np

from .. import config
from ..lineup import engine
from ..metrics.scope import Scope
from ..store import db

LAMBDA_FIT = engine.LAMBDA_FIT
TEMPERATURE_DEFAULT = 14.0
STATE_FILE = config.STATE / "learning" / "rotation.json"


def _state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {"temperature": TEMPERATURE_DEFAULT, "evaluations": []}


def _save(st: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, default=str))
    tmp.replace(STATE_FILE)


def joint_starting_five(scope: Scope, team: str, game: dict | None = None, known_out: set[int] | None = None, pool: int = 9, temperature: float | None = None) -> dict:
    pr = engine.project(scope, team, game=game, known_out=known_out)
    if pr.get("status") in ("NO_DATA",) or len(pr.get("starters", [])) < 5:
        return {"team": team, "status": pr.get("status"), "fives": [], "marginals": {}}
    T = temperature or _state().get("temperature", TEMPERATURE_DEFAULT)
    cands = [s for s in (pr["starters"] + pr["bench"]) if s.get("availability") not in ("out", "dnp") and s.get("score", 0) >= 0][:pool]
    pos_hist = engine._positions_history([c["pid"] for c in cands])
    fives = []
    for combo in itertools.combinations(range(len(cands)), 5):
        five = [cands[i] for i in combo]
        cf = [{"pid": c["pid"], "name": c["name"], "positions": c.get("positions") or pos_hist.get(c["pid"], []), "score": c["score"], "features": {}, "availability": c["availability"], "current": {}} for c in five]
        ordered, fit = engine.assign_slots(cf, pos_hist)
        zero = sum(1 for o in ordered if o["slot_fit"] <= 0.05)
        val = sum(c["score"] for c in five) + LAMBDA_FIT * 5 * fit - engine.ZERO_FIT_PENALTY * zero
        fives.append({"pids": [c["pid"] for c in five], "names": [c["name"] for c in five], "slots": {o["pid"]: o["slot"] for o in ordered}, "fit": fit, "value": val})
    vals = np.array([f["value"] for f in fives])
    p = np.exp(T * (vals - vals.max()))
    p /= p.sum()
    for f, pi in zip(fives, p):
        f["p"] = float(pi)
    fives.sort(key=lambda f: -f["p"])
    marg: dict[int, float] = {}
    for f in fives:
        for pid in f["pids"]:
            marg[pid] = marg.get(pid, 0.0) + f["p"]
    status = pr["status"]
    if status in ("CONFIRMED", "EXPECTED"):
        conf_pids = {s["pid"] for s in pr["starters"]}
        for f in fives:
            f["p"] = 0.97 if set(f["pids"]) == conf_pids else f["p"] * 0.03 / max(1e-9, 1 - next((x["p"] for x in fives if set(x["pids"]) == conf_pids), 0.0))
        fives.sort(key=lambda f: -f["p"])
        marg = {}
        for f in fives:
            for pid in f["pids"]:
                marg[pid] = marg.get(pid, 0.0) + f["p"]
    return {"team": team, "status": status, "attribution": pr.get("attribution"), "temperature": T, "fives": fives[:8], "n_candidate_fives": len(fives),
            "marginals": {str(k): v for k, v in sorted(marg.items(), key=lambda kv: -kv[1])}, "projection": pr}


def minutes_distribution(scope: Scope, team: str, projection: dict, regulation: int = 240) -> dict:
    """Expected minutes per available player, reconciled to 240, with a per-player sd from recent dispersion."""
    gw, gp = scope.game_where("g")
    players = [s for s in projection["starters"] + projection["bench"] if s.get("availability") not in ("out", "dnp")]
    if not players:
        return {"players": [], "note": "no available players"}
    pids = [p["pid"] for p in players]
    rows = db.q(f"""SELECT p.pid, p.min FROM player_game p JOIN games g USING (gid) WHERE {gw} AND p.pid IN (SELECT UNNEST(?::BIGINT[])) AND p.min > 0
                    QUALIFY row_number() OVER (PARTITION BY p.pid ORDER BY g.date DESC) <= 10""", gp + [pids])
    hist: dict[int, list] = {}
    for r in rows:
        hist.setdefault(r["pid"], []).append(r["min"])
    exp = np.array([max(0.0, p.get("exp_min") or p.get("l10_min") or 0.0) for p in players])
    if exp.sum() <= 0:
        exp = np.full(len(players), regulation / len(players))
    scale = regulation / exp.sum()
    exp = np.minimum(exp * scale, 42.0)
    exp *= regulation / exp.sum()
    out = []
    for p, e in zip(players, exp):
        h = hist.get(p["pid"], [])
        sd = float(statistics.pstdev(h)) if len(h) >= 3 else 6.0
        out.append({"pid": p["pid"], "name": p["name"], "slot": p.get("slot"), "exp_min": float(e), "sd_min": sd, "n_recent": len(h), "p_play": 1.0 if e > 1 else 0.5})
    return {"players": out, "sum": float(sum(x["exp_min"] for x in out)), "regulation": regulation, "scale_applied": float(scale),
            "note": "minutes reconciled to 240; the reconciliation makes teammates' minutes negatively correlated; overtime handled separately by Machine"}


def substitution_stats(scope: Scope, team: str, min_games: int = 3) -> dict:
    gw, gp = scope.game_where("g")
    rows = db.q(f"SELECT p.pid, any_value(p.name_i) AS name, p.gid, p.stints, p.starter FROM player_game p JOIN games g USING (gid) WHERE {gw} AND p.team = ? AND p.min > 0 GROUP BY 1,3,4,5", gp + [team])
    by: dict[int, dict] = {}
    for r in rows:
        st = [tuple(float(x) for x in part.split("-")) for part in (r["stints"] or "").split(";") if "-" in part]
        d = by.setdefault(r["pid"], {"name": r["name"], "first": [], "stint_len": [], "n_stints": [], "games": 0})
        d["games"] += 1
        if st:
            d["first"].append(st[0][0])
            d["stint_len"].extend(e - s for s, e in st)
            d["n_stints"].append(len(st))
    out = []
    for pid, d in by.items():
        if d["games"] < min_games:
            continue
        out.append({"pid": pid, "name": d["name"], "games": d["games"], "first_entry_q": [float(np.quantile(d["first"], q)) for q in (0.25, 0.5, 0.75)] if d["first"] else None,
                    "stint_len_q": [float(np.quantile(d["stint_len"], q)) for q in (0.25, 0.5, 0.75)] if d["stint_len"] else None, "stints_per_game": float(np.mean(d["n_stints"])) if d["n_stints"] else None})
    out.sort(key=lambda x: (x["first_entry_q"] or [9e9])[1])
    return {"team": team, "players": out}


def evaluate_game(scope: Scope, gid: str) -> dict | None:
    """Postgame: predict both teams' starters / minutes with as_of = tip and compare with what happened."""
    g = db.q("SELECT gid, tip, date, home, away FROM games WHERE gid = ? AND final", [gid])
    if not g:
        return None
    g = g[0]
    res = {"gid": gid, "date": str(g["date"]), "teams": {}}
    for team in (g["home"], g["away"]):
        sc = Scope(season=scope.season, stype=scope.stype, as_of=g["tip"])
        inactive = {r["pid"] for r in db.q("SELECT pid FROM player_game WHERE gid = ? AND team = ? AND (status = 'INACTIVE' OR dnp IS NOT NULL) AND min = 0", [gid, team])}
        jf = joint_starting_five(sc, team, known_out=inactive)
        actual = {r["pid"]: r for r in db.q("SELECT pid, starter, min, stints FROM player_game WHERE gid = ? AND team = ?", [gid, team])}
        act_start = {p for p, r in actual.items() if r["starter"]}
        top = set(jf["fives"][0]["pids"]) if jf["fives"] else set()
        md = minutes_distribution(sc, team, jf["projection"]) if jf.get("projection") else {"players": []}
        errs = [abs(x["exp_min"] - (actual.get(x["pid"], {}).get("min") or 0.0)) for x in md["players"]]
        covered = [abs(x["exp_min"] - (actual.get(x["pid"], {}).get("min") or 0.0)) <= 1.28 * x["sd_min"] for x in md["players"] if x["n_recent"] >= 3]
        p_top = jf["fives"][0]["p"] if jf["fives"] else None
        res["teams"][team] = {"status": jf["status"], "exact_five": top == act_start, "starters_matched": len(top & act_start), "p_top_five": p_top,
                              "marginal_ll": float(-np.mean([math.log(max(1e-6, float(jf["marginals"].get(str(p), 0.0)))) for p in act_start])) if act_start else None,
                              "minutes_mae": float(np.mean(errs)) if errs else None, "minutes_80_coverage": (float(np.mean(covered)) if covered else None), "n_rotation": sum(1 for r in actual.values() if (r["min"] or 0) > 0)}
    st = _state()
    st["evaluations"] = (st.get("evaluations", []) + [res])[-600:]
    _save(st)
    return res


def calibrate_temperature(scope: Scope, n_games: int = 60) -> dict:
    """Pick the softmax temperature so that mean P(top five) ≈ observed exact-five hit rate (chronological, as-of tip)."""
    gw, gp = scope.game_where("g")
    games = db.q(f"SELECT gid, tip, home, away FROM games g WHERE {gw} ORDER BY date DESC LIMIT ?", gp + [n_games])
    hits, pts = [], {T: [] for T in (6.0, 10.0, 14.0, 20.0, 30.0)}
    for g in games:
        for team in (g["home"], g["away"]):
            sc = Scope(season=scope.season, stype=scope.stype, as_of=g["tip"])
            inactive = {r["pid"] for r in db.q("SELECT pid FROM player_game WHERE gid = ? AND team = ? AND (status = 'INACTIVE' OR dnp IS NOT NULL) AND min = 0", [g["gid"], team])}
            act = {r["pid"] for r in db.q("SELECT pid FROM player_game WHERE gid = ? AND team = ? AND starter", [g["gid"], team])}
            for T in pts:
                jf = joint_starting_five(sc, team, known_out=inactive, temperature=T)
                if not jf["fives"] or jf["status"] != "PROJECTED":
                    continue
                pts[T].append(jf["fives"][0]["p"])
                if T == 14.0:
                    hits.append(set(jf["fives"][0]["pids"]) == act)
    hit = float(np.mean(hits)) if hits else None
    best = min(pts, key=lambda T: abs((np.mean(pts[T]) if pts[T] else 0) - (hit or 0)))
    st = _state()
    st["temperature"] = float(best)
    st["temperature_calibration"] = {"hit_rate_top_five": hit, "mean_p_top_by_T": {str(T): float(np.mean(v)) if v else None for T, v in pts.items()}, "chosen": float(best), "n": len(hits)}
    _save(st)
    return st["temperature_calibration"]


def summary() -> dict:
    st = _state()
    ev = st.get("evaluations", [])
    teams = [t for e in ev for t in e["teams"].values()]
    proj = [t for t in teams if t["status"] == "PROJECTED"]
    def m(k, rows):
        v = [r[k] for r in rows if r.get(k) is not None]
        return float(np.mean(v)) if v else None
    return {"temperature": st.get("temperature", TEMPERATURE_DEFAULT), "temperature_calibration": st.get("temperature_calibration"), "n_games_evaluated": len(ev),
            "projected": {"n": len(proj), "exact_five_rate": m("exact_five", proj), "starters_matched_mean": m("starters_matched", proj), "mean_p_top_five": m("p_top_five", proj),
                          "marginal_logloss": m("marginal_ll", proj), "minutes_mae": m("minutes_mae", proj), "minutes_80_coverage": m("minutes_80_coverage", proj)},
            "all": {"n": len(teams), "exact_five_rate": m("exact_five", teams), "minutes_mae": m("minutes_mae", teams)}, "recent": ev[-10:]}
