"""Dependency Intelligence (Phase II section 7): how modeled quantities respond to a change in context, and how the
major statistics move together.

scenario(): for a base state (offensive five, defensive five, game state) and a list of variations (swap a teammate,
swap a defender, change the state) returns the modeled quantities for the player — usage, FGA / turnover / FT-trip
probability, zone shares, expected FG% by zone, expected points per attempt, expected team points per possession,
OREB continuation — with epistemic intervals (parameter draws) and the change vs the base in explicit units.
Partial dependence: the same machinery, varying one input over a grid.
correlations(): regularized within-player (demeaned by player) game-level correlations between usage, efficiency,
turnover rate and shot distance, with Fisher-z shrinkage by sample size; and the shot-level distance -> accuracy
curve from the league surface. None of it is causal.
"""
from __future__ import annotations

import math

import numpy as np

from ..metrics.scope import Scope
from ..store import db
from . import data as D
from . import service as S
from .fitlib import softmax


def _player_quantities(b: dict, pid: int, off: list[int], defl: list[int], period: int, clock_rem: float, score_diff: int, draws: int = 200, seed: int = 5) -> dict:
    """Point estimates plus epistemic sd / 90% interval from parameter draws (usage intercepts, zone shares, make offsets)."""
    um, sm, mm, pm, dm, base = b["usage"], b["selection"], b["make"], b["possession"], b["defense"], b["baselines"]
    st = S.infer_state(b, off, defl, period, clock_rem, score_diff)
    me = next(p for p in st["players"] if p["pid"] == pid)
    rng = np.random.default_rng(seed)
    # usage draws
    from .usage import row_features
    X = row_features(off, "-".join(str(x) for x in sorted(defl)), period, clock_rem, score_diff, base, dm)
    Xs = (X - um.xmean) / um.xsd
    us = np.array([um.u.get(q, 0.0) for q in off])
    usd = np.array([um.u_sd.get(q, 0.35) for q in off])
    U = softmax(us[None, :] + rng.normal(size=(draws, 5)) * usd[None, :] + (Xs @ um.beta)[None, :], 1)[:, off.index(pid)]
    # zone share draws (Dirichlet)
    c = sm.counts.get(pid, np.zeros(6)) + sm.prior_counts.get(pid, np.zeros(6)) + sm.KAPPA * sm.league if hasattr(sm, "KAPPA") else None
    from .selection import KAPPA
    alpha = sm.counts.get(pid, np.zeros(6)) + sm.prior_counts.get(pid, np.zeros(6)) + KAPPA * sm.league
    Z = rng.dirichlet(alpha, size=draws)
    # make draws per zone: logit-normal around the model p with its sd
    pz = np.array([me["zones"][z]["p_make"] for z in D.ZONES])
    sz = np.array([me["zones"][z]["p_make_sd"] for z in D.ZONES])
    logit = np.log(pz / (1 - pz))
    M = 1 / (1 + np.exp(-(logit[None, :] + rng.normal(size=(draws, 6)) * (sz / np.maximum(pz * (1 - pz), 1e-3))[None, :])))
    vals = np.array([me["zones"][z]["value"] for z in D.ZONES])
    xppa = (Z * M * vals[None, :]).sum(1)
    out = {"p_use": me["p_use"], "p_use_ci90": [float(np.quantile(U, 0.05)), float(np.quantile(U, 0.95))], "p_use_sd": float(U.std()),
           "p_fga": st["outcome"]["fga"], "p_tov": st["outcome"]["turnover"], "p_ft_trip": st["outcome"]["ft_trip"],
           "p_tov_given_use": me["p_tov_given_use"], "zones": {z: {"p_zone": me["zones"][z]["p_zone"], "p_zone_ci90": [float(np.quantile(Z[:, i], 0.05)), float(np.quantile(Z[:, i], 0.95))],
                                                                 "p_make": me["zones"][z]["p_make"], "p_make_ci90": [float(np.quantile(M[:, i], 0.05)), float(np.quantile(M[:, i], 0.95))],
                                                                 "xppa": me["zones"][z]["xppa"], "p_oreb_if_miss": me["zones"][z]["p_oreb_if_miss"]} for i, z in enumerate(D.ZONES)},
           "xppa": float(xppa.mean()), "xppa_ci90": [float(np.quantile(xppa, 0.05)), float(np.quantile(xppa, 0.95))],
           "xppp_team": st["xppp"], "p_oreb_continuation": st["p_oreb_continuation"], "def_indices": st["def_indices"],
           "eff_n": {"usage_poss": um.n_on.get(pid, 0), "shots": int((sm.counts.get(pid, np.zeros(6))).sum()), "rim_family": mm.nk.get((pid, "rim"), (0, 0))[0], "three_family": mm.nk.get((pid, "three"), (0, 0))[0]}}
    return out


def scenario(scope: Scope, pid: int, off: list[int], defl: list[int], period: int = 1, clock_rem: float = 720.0, score_diff: int = 0, variations: list[dict] | None = None) -> dict | None:
    b = S.load(scope)
    if b is None:
        return None
    base_q = _player_quantities(b, pid, off, defl, period, clock_rem, score_diff)
    out = {"pid": pid, "base": {"off": off, "def": defl, "period": period, "clock_rem": clock_rem, "score_diff": score_diff, "q": base_q}, "variations": [],
           "model_version": b["meta"]["model_version"], "train_through": b["meta"]["train_through"],
           "support": _support(scope, pid, off, defl)}
    for v in variations or []:
        o2, d2 = list(off), list(defl)
        per, clk, sd = period, clock_rem, score_diff
        if v.get("swap_teammate"):
            a, bb = v["swap_teammate"]
            o2 = [bb if x == a else x for x in o2]
        if v.get("swap_defender"):
            a, bb = v["swap_defender"]
            d2 = [bb if x == a else x for x in d2]
        if v.get("def_lineup"):
            d2 = list(v["def_lineup"])
        if v.get("period") is not None:
            per = int(v["period"])
        if v.get("clock_rem") is not None:
            clk = float(v["clock_rem"])
        if v.get("score_diff") is not None:
            sd = int(v["score_diff"])
        q = _player_quantities(b, pid, o2, d2, per, clk, sd)
        delta = {"p_use": q["p_use"] - base_q["p_use"], "p_tov": q["p_tov"] - base_q["p_tov"], "p_fga": q["p_fga"] - base_q["p_fga"],
                 "xppa": q["xppa"] - base_q["xppa"], "xppp_team": q["xppp_team"] - base_q["xppp_team"],
                 "rim_share": q["zones"]["ra"]["p_zone"] - base_q["zones"]["ra"]["p_zone"], "three_share": (q["zones"]["corner3"]["p_zone"] + q["zones"]["atb3"]["p_zone"]) - (base_q["zones"]["corner3"]["p_zone"] + base_q["zones"]["atb3"]["p_zone"]),
                 "rim_xfg": q["zones"]["ra"]["p_make"] - base_q["zones"]["ra"]["p_make"], "three_xfg": q["zones"]["atb3"]["p_make"] - base_q["zones"]["atb3"]["p_make"]}
        out["variations"].append({"label": v.get("label") or str(v), "spec": v, "state": {"off": o2, "def": d2, "period": per, "clock_rem": clk, "score_diff": sd}, "q": q, "delta": delta,
                                  "support": _support(scope, pid, o2, d2)})
    return out


def _support(scope: Scope, pid: int, off: list[int], defl: list[int]) -> dict:
    """Observed evidence behind a scenario: possessions with exactly this offensive five, with this defensive five, and both."""
    gw, gp = scope.game_where("g")
    ok = "-".join(str(x) for x in sorted(off))
    dk = "-".join(str(x) for x in sorted(defl))
    r = db.q(f"""SELECT sum(CASE WHEN off_lineup = ? THEN 1 ELSE 0 END) n_off, sum(CASE WHEN def_lineup = ? THEN 1 ELSE 0 END) n_def,
                        sum(CASE WHEN off_lineup = ? AND def_lineup = ? THEN 1 ELSE 0 END) n_both,
                        sum(CASE WHEN off_lineup = ? AND end_pid = ? THEN 1 ELSE 0 END) k_off
                 FROM possessions p JOIN games g USING (gid) WHERE {gw} AND (off_lineup = ? OR def_lineup = ?)""", [ok, dk, ok, dk, ok, pid] + gp + [ok, dk])[0]
    return {"poss_with_this_offense": int(r["n_off"] or 0), "poss_vs_this_defense": int(r["n_def"] or 0), "poss_exact_matchup": int(r["n_both"] or 0),
            "observed_usage_in_this_offense": ((r["k_off"] or 0) / r["n_off"]) if r["n_off"] else None}


def partial_dependence(scope: Scope, pid: int, off: list[int], defl: list[int], variable: str, grid: list[float], period: int = 1, clock_rem: float = 720.0, score_diff: int = 0) -> dict | None:
    """Vary one game-state input over a grid (score_diff, clock_rem, period)."""
    vs = [{"label": f"{variable}={g}", variable: g} for g in grid]
    return scenario(scope, pid, off, defl, period, clock_rem, score_diff, vs)


def correlations(scope: Scope, min_games: int = 15, min_min: float = 12.0) -> dict:
    """Within-player, game-level correlations (player means removed) between usage, TS%, TOV%, FGA/min, mean shot
    distance and points per minute; Fisher-z shrinkage toward 0 with n_eff = games - 1 per player summed."""
    gw, gp = scope.game_where("g")
    rows = db.q(f"""WITH pg AS (SELECT p.pid, p.gid, p.min, p.fga, p.fta, p.tov, p.pts, p.on_fga_t, p.on_fta_t, p.on_tov_t FROM player_game p JOIN games g USING (gid) WHERE {gw} AND p.min >= ?),
                    sd AS (SELECT pid, gid, avg(dist) mean_dist FROM shots s JOIN games g USING (gid) WHERE {gw} GROUP BY 1,2)
                    SELECT pg.*, sd.mean_dist FROM pg LEFT JOIN sd USING (pid, gid)""", gp + [min_min] + gp)
    by: dict[int, list] = {}
    for r in rows:
        ue = r["fga"] + 0.44 * r["fta"] + r["tov"]
        oue = r["on_fga_t"] + 0.44 * r["on_fta_t"] + r["on_tov_t"]
        if not ue or not oue or not r["fga"]:
            continue
        by.setdefault(r["pid"], []).append({"usg": ue / oue, "ts": r["pts"] / (2 * (r["fga"] + 0.44 * r["fta"])), "tov_pct": r["tov"] / ue, "fga_min": r["fga"] / r["min"],
                                            "dist": r["mean_dist"], "pts_min": r["pts"] / r["min"]})
    keys = ["usg", "ts", "tov_pct", "fga_min", "dist", "pts_min"]
    demeaned = []
    n_eff = 0
    for pid, gs in by.items():
        if len(gs) < min_games:
            continue
        arr = np.array([[g[k] if g[k] is not None else np.nan for k in keys] for g in gs], float)
        arr = arr - np.nanmean(arr, 0)
        demeaned.append(arr)
        n_eff += len(gs) - 1
    if not demeaned:
        return {"n_players": 0}
    X = np.vstack(demeaned)
    out = {"n_players": len(demeaned), "n_games": int(X.shape[0]), "n_eff": n_eff, "keys": keys, "pairs": []}
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            m = ~np.isnan(X[:, i]) & ~np.isnan(X[:, j])
            if m.sum() < 50:
                continue
            r = float(np.corrcoef(X[m, i], X[m, j])[0, 1])
            z = math.atanh(max(-0.999, min(0.999, r)))
            n = int(m.sum())
            z_shr = z * n / (n + 50)           # mild shrinkage toward 0
            se = 1 / math.sqrt(max(n - 3, 1))
            out["pairs"].append({"a": keys[i], "b": keys[j], "r": r, "r_shrunk": math.tanh(z_shr), "ci95": [math.tanh(z_shr - 1.96 * se), math.tanh(z_shr + 1.96 * se)], "n": n})
    return out


def distance_curve(scope: Scope, is3_split: bool = True) -> dict | None:
    """League surface: P(make) and expected points vs distance (from the fitted make model, mechanics = jump, angle 0)."""
    b = S.load(scope)
    if b is None:
        return None
    mm = b["make"]
    pts = []
    for d in np.arange(1, 31, 1.0):
        is3 = d >= 23.75
        shot = {"dist": float(d), "angle": 0.0, "zone": "ra" if d <= 4 else "paint" if d <= 9 else "mid_short" if d < 16 else "mid_long" if not is3 else "atb3", "mech_class": "layup" if d <= 4 else "jump", "is3": is3, "made": False}
        from .fitlib import sigmoid
        p = float(sigmoid(mm.surface([shot]))[0])
        pts.append({"dist": float(d), "p_make": p, "xpts": p * (3 if is3 else 2)})
    return {"curve": pts, "note": "league surface only (no player, no defence); mechanics fixed to layup <= 4 ft, jump shot otherwise"}
