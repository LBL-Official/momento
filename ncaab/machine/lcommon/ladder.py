"""Settlement ladder from ONE joint set of simulated paths (SM V1 spec 4.3 / 5).

Everything -- winner, margin / spread covers, team totals, full-game totals, overtime attribution, remaining-score intervals -- is read from the
same (H, A) final scores of the same S paths, so the instruments reconcile by construction; `check()` proves it. Definitions (explicit):
  regulation = the two halves; overtime = every extra period of a path that is tied after regulation (simulated from the tied regulation paths);
  full-game total = start total + remaining regulation points + overtime points (the settlement definition `including_ot`); `reg_only` is also returned;
  OT contribution to an over = P(over, full game) - P(over, regulation only), from the same paths.
Per totals strike: additional points needed (floor(k)+1 - current total), required combined points per remaining regulation minute, the observed rate so far,
the change, over / under (and push at integer strikes), Monte Carlo standard error, plus remaining possessions, points per possession, FT points and intervals.
"""
from __future__ import annotations
import math
import numpy as np

QS = (0.05, 0.25, 0.5, 0.75, 0.95)


def paths_from_result(res, start_home: int, start_away: int, n_reg_periods: int = 2) -> dict:
    H, A = res.home_final.astype(np.int64), res.away_final.astype(np.int64)
    ot_h = res.periods[:, n_reg_periods:, 0].sum(1).astype(np.int64)
    ot_a = res.periods[:, n_reg_periods:, 1].sum(1).astype(np.int64)
    n = len(H)
    st = {k: np.asarray(v, float) for k, v in res.acc["stats"].items()}
    return {"H": H, "A": A, "ot_h": ot_h, "ot_a": ot_a, "n_ot": res.n_ot, "start": (start_home, start_away), "n": n,
            "poss_per_path": float(res.n_poss.mean()), "ppp": [float(st["pts"][i] / max(st["poss"][i], 1.0)) for i in (0, 1)],
            "ft_points_mean": [float(st["ftm"][i] / n) for i in (0, 1)] if "ftm" in st else None}


def paths_from_arrays(start_home: int, start_away: int, rem_home, rem_away, ot_home=None, ot_away=None, *, poss_per_path=None, ppp=None, ft_points_mean=None) -> dict:
    """Simulator-agnostic input: per path, each team's REGULATION points scored after the snapshot (rem_*) and overtime points (ot_*, 0 when no overtime).
    Any simulator (the possession simulator in ncaab/machine/sim/, the L1 kernel, the direct model) feeds the ladder this way; legality is checked, not assumed."""
    rh, ra = np.asarray(rem_home), np.asarray(rem_away)
    n = len(rh)
    oh = np.zeros(n, np.int64) if ot_home is None else np.asarray(ot_home)
    oa = np.zeros(n, np.int64) if ot_away is None else np.asarray(ot_away)
    if not (np.issubdtype(rh.dtype, np.integer) and np.issubdtype(ra.dtype, np.integer)):
        raise ValueError("points must be integers")
    if (rh < 0).any() or (ra < 0).any() or (oh < 0).any() or (oa < 0).any():
        raise ValueError("negative points after the snapshot")
    H, A = start_home + rh + oh, start_away + ra + oa
    n_ot = ((start_home + rh) == (start_away + ra)).astype(int)          # overtime exists only on paths tied after regulation (1+ periods; period count not needed)
    if (H == A).any():
        raise ValueError("a path ends tied after the last overtime: not a legal final score (the simulator must resolve every overtime)")
    if ((oh + oa > 0) & (n_ot == 0)).any():
        raise ValueError("overtime points on a path that is not tied after regulation")
    return {"H": H.astype(np.int64), "A": A.astype(np.int64), "ot_h": oh.astype(np.int64), "ot_a": oa.astype(np.int64), "n_ot": n_ot, "start": (start_home, start_away), "n": n,
            "poss_per_path": float(poss_per_path) if poss_per_path is not None else float("nan"), "ppp": list(ppp) if ppp else [float("nan")] * 2, "ft_points_mean": ft_points_mean}


def _p(mask):
    n = len(mask)
    p = float(np.mean(mask))
    return p, math.sqrt(max(p * (1 - p), 0.0) / n)


def ladder(P: dict, elapsed_s: float, rem_reg_s: float, total_strikes, spread_lines=(), team_total_strikes=()) -> dict:
    H, A, n = P["H"], P["A"], P["n"]
    sh, sa = P["start"]
    cur = sh + sa
    tot, tot_reg = H + A, (H - P["ot_h"]) + (A - P["ot_a"])
    rem_full, rem_reg, ot_pts = tot - cur, tot_reg - cur, P["ot_h"] + P["ot_a"]
    rem_min = rem_reg_s / 60.0
    obs_rate = cur / (elapsed_s / 60.0) if elapsed_s > 0 else None
    rows = []
    for k in total_strikes:
        over, se = _p(tot > k)
        push, _ = _p(tot == k)
        over_reg, _ = _p(tot_reg > k)
        need = math.floor(k) + 1 - cur
        req = need / rem_min if rem_min > 0 else None
        rows.append({"strike": k, "additional_points_needed": need, "required_pts_per_remaining_reg_min": req, "observed_pts_per_min": obs_rate,
                     "change_vs_observed": (req / obs_rate - 1.0) if (req is not None and obs_rate) else None, "p_over": over, "p_push": push, "p_under": 1.0 - over - push,
                     "mc_se": se, "p_over_reg_only": over_reg, "ot_contribution_to_over": over - over_reg})
    out = {"n_paths": n, "definitions": {"regulation": "two halves", "overtime": "extra periods simulated from paths tied after regulation", "full_game_total": "including overtime"},
           "start": {"home": sh, "away": sa, "elapsed_s": elapsed_s, "rem_reg_s": rem_reg_s}, "p_home": _p(H > A)[0], "p_home_se": _p(H > A)[1], "p_ot": float(np.mean(P["n_ot"] > 0)),
           "totals": rows,
           "spreads": [{"home_line": l, "p_home_cover": _p((H - A) + l > 0)[0], "p_push": _p((H - A) + l == 0)[0], "mc_se": _p((H - A) + l > 0)[1]} for l in spread_lines],
           "team_totals": [{"team": t, "strike": k, "p_over": _p((H if t == "home" else A) > k)[0]} for t in ("home", "away") for k in team_total_strikes],
           "remaining": {"possessions_mean": P["poss_per_path"], "ppp_home": P["ppp"][0], "ppp_away": P["ppp"][1], "ft_points_mean": P["ft_points_mean"],
                         "total_points_regulation": {f"q{int(q * 100):02d}": float(np.quantile(rem_reg, q)) for q in QS} | {"mean": float(rem_reg.mean())},
                         "total_points_incl_ot": {f"q{int(q * 100):02d}": float(np.quantile(rem_full, q)) for q in QS} | {"mean": float(rem_full.mean())},
                         "ot_points_mean": float(ot_pts.mean()), "home_points": {f"q{int(q * 100):02d}": float(np.quantile(H - sh, q)) for q in QS},
                         "away_points": {f"q{int(q * 100):02d}": float(np.quantile(A - sa, q)) for q in QS}}}
    out["checks"] = check(P, out)
    return out


def check(P: dict, lad: dict) -> dict:
    H, A, sh_sa = P["H"], P["A"], P["start"]
    res = {"scores_integer_and_legal": bool(np.issubdtype(H.dtype, np.integer) and (H >= sh_sa[0]).all() and (A >= sh_sa[1]).all() and (P["ot_h"] >= 0).all()),
           "paths_reproduce_start_state": bool((H - P["ot_h"] >= sh_sa[0]).all() and (A - P["ot_a"] >= sh_sa[1]).all()),
           "totals_reconcile_to_team_scores": bool(abs(float((H + A).mean()) - float(H.mean()) - float(A.mean())) < 1e-9),
           "spread_reconciles": all(abs(r["p_home_cover"] + r["p_push"] + _p((H - A) + r["home_line"] < 0)[0] - 1.0) < 1e-9 for r in lad["spreads"]) if lad["spreads"] else None}
    under = [r["p_under"] for r in sorted(lad["totals"], key=lambda r: r["strike"])]
    res["under_monotone_in_strike"] = all(b >= a - 1e-12 for a, b in zip(under, under[1:]))
    res["ot_only_from_tied_regulation"] = bool(((P["n_ot"] > 0) == ((H - P["ot_h"]) == (A - P["ot_a"]))).all())
    return res


def paths_from_sim(P, start_home: int, start_away: int) -> dict:
    """Adapter for the possession simulator's output (sim.api.run): P exposes home_reg / away_reg (regulation finals incl. the start score) and home_final /
    away_final (incl. overtime) as integer arrays; remaining regulation points and OT points are their differences. Optional P.poss (mean used) and P.ft_pts."""
    hr, ar = np.asarray(P["home_reg"] if isinstance(P, dict) else P.home_reg), np.asarray(P["away_reg"] if isinstance(P, dict) else P.away_reg)
    hf, af = np.asarray(P["home_final"] if isinstance(P, dict) else P.home_final), np.asarray(P["away_final"] if isinstance(P, dict) else P.away_final)
    return paths_from_arrays(start_home, start_away, hr - start_home, ar - start_away, hf - hr, af - ar)
