"""Efficiency Intelligence and Possession Intelligence (Phase II sections 9-10): observed possession structure from
the store, next to the fitted models' expectations for the same possessions. Observed and modeled values are always
labelled; expected values carry the model version and the sample they were computed over."""
from __future__ import annotations

import numpy as np

from ..models import data as D
from ..models import service as S
from ..store import db
from . import formulas as f
from .scope import Scope


def possession_structure(scope: Scope, pid: int, team: str, filters: dict | None = None) -> dict:
    """Observed: how the player's on-court possessions end, his involvement, points when he ends vs not, OREB continuation,
    duration; optional splits (period, close score, teammate on/off, vs defender)."""
    gw, gp = scope.game_where("g")
    fl = filters or {}
    w = [gw, "p.off = ?", "list_contains(string_split(p.off_lineup, '-'), ?)"]
    gp = gp + [team, str(pid)]
    if fl.get("period"):
        w.append("p.period = ?")
        gp.append(int(fl["period"]))
    if fl.get("close"):
        w.append("abs(p.score_diff_start) <= 5")
    for q in fl.get("with", []) or []:
        w.append("list_contains(string_split(p.off_lineup, '-'), ?)")
        gp.append(str(int(q)))
    for q in fl.get("without", []) or []:
        w.append("NOT list_contains(string_split(p.off_lineup, '-'), ?)")
        gp.append(str(int(q)))
    for q in fl.get("vs", []) or []:
        w.append("list_contains(string_split(p.def_lineup, '-'), ?)")
        gp.append(str(int(q)))
    r = db.q(f"""SELECT count(*) n, sum(pts) pts, sum(CASE WHEN end_pid = ? THEN 1 ELSE 0 END) ended, sum(CASE WHEN end_pid = ? THEN pts ELSE 0 END) pts_ended,
                        sum(CASE WHEN outcome = 'turnover' THEN 1 ELSE 0 END) tov, sum(CASE WHEN outcome = 'turnover' AND end_pid = ? THEN 1 ELSE 0 END) tov_own,
                        sum(CASE WHEN outcome = 'ft_trip' THEN 1 ELSE 0 END) ft, sum(CASE WHEN outcome = 'ft_trip' AND end_pid = ? THEN 1 ELSE 0 END) ft_own,
                        sum(CASE WHEN outcome IN ('made_fg','missed_fg') THEN 1 ELSE 0 END) fga_end, sum(CASE WHEN outcome IN ('made_fg','missed_fg') AND end_pid = ? THEN 1 ELSE 0 END) fga_own,
                        sum(CASE WHEN oreb > 0 THEN 1 ELSE 0 END) with_oreb, sum(CASE WHEN fga - fgm > 0 THEN 1 ELSE 0 END) with_miss, sum(CASE WHEN oreb > 0 THEN pts ELSE 0 END) pts_second,
                        avg(end_s - start_s) dur, sum(CASE WHEN end_pid = ? THEN end_s - start_s ELSE 0 END) dur_own, sum(fga) fga, sum(fta) fta
                 FROM possessions p JOIN games g USING (gid) WHERE {' AND '.join(w)}""", [pid, pid, pid, pid, pid, pid] + gp)[0]
    n = r["n"] or 0
    return {"n_poss": n, "pts": r["pts"], "ppp": f.div(r["pts"], n), "share_ended": f.div(r["ended"], n), "ppp_when_ended": f.div(r["pts_ended"], r["ended"]),
            "ppp_when_not": f.div((r["pts"] or 0) - (r["pts_ended"] or 0), n - (r["ended"] or 0)), "p_turnover": f.div(r["tov"], n), "p_turnover_own": f.div(r["tov_own"], n),
            "p_ft_trip": f.div(r["ft"], n), "p_ft_trip_own": f.div(r["ft_own"], n), "p_fga_end": f.div(r["fga_end"], n), "p_fga_end_own": f.div(r["fga_own"], n),
            "p_oreb_continuation": f.div(r["with_oreb"], r["with_miss"]), "second_chance_ppp": f.div(r["pts_second"], r["with_oreb"]), "mean_duration_s": r["dur"],
            "mean_duration_when_ended_s": f.div(r["dur_own"], r["ended"]), "fga_per_poss": f.div(r["fga"], n), "fta_per_poss": f.div(r["fta"], n), "filters": fl}


def possession_intel(scope: Scope, pid: int, team: str) -> dict:
    """Observed structure overall + splits, and the model's expectation for the player's most common five against the
    league-average defence (the Dependency view gives specific opponents)."""
    base = possession_structure(scope, pid, team)
    splits = {"q1": possession_structure(scope, pid, team, {"period": 1}), "q4": possession_structure(scope, pid, team, {"period": 4}), "close": possession_structure(scope, pid, team, {"close": True})}
    off = possession_structure_off(scope, pid, team)
    gw, gp = scope.game_where("g")
    top = db.q(f"""SELECT off_lineup, count(*) n FROM possessions p JOIN games g USING (gid) WHERE {gw} AND p.off = ? AND list_contains(string_split(off_lineup, '-'), ?)
                   GROUP BY 1 ORDER BY n DESC LIMIT 1""", gp + [team, str(pid)])
    model = None
    b = S.load(scope)
    if b and top:
        five = [int(x) for x in top[0]["off_lineup"].split("-")]
        # league-average defence: an empty defensive lineup gives index 0 everywhere
        st = S.infer_state(b, five, [0, 0, 0, 0, 0], 1, 720.0, 0)
        me = next(p for p in st["players"] if p["pid"] == pid)
        model = {"lineup": five, "n_poss_lineup": top[0]["n"], "p_use": me["p_use"], "p_use_sd": me["p_use_sd"], "outcome": st["outcome"], "xppp_team": st["xppp"],
                 "p_oreb_continuation": st["p_oreb_continuation"], "p_tov_given_use": me["p_tov_given_use"], "p_ft_trip_given_use": me["p_ft_trip_given_use"],
                 "exp_pts_per_fga": me["exp_pts_per_fga"], "zones": {z: {"p_zone": v["p_zone"], "p_make": v["p_make"]} for z, v in me["zones"].items()},
                 "duration": st["duration"], "model_version": st["model_version"], "train_through": st["train_through"], "note": "most common five vs a league-average defence"}
    return {"observed": base, "splits": splits, "off_court": off, "model": model}


def possession_structure_off(scope: Scope, pid: int, team: str) -> dict:
    gw, gp = scope.game_where("g")
    r = db.q(f"""SELECT count(*) n, sum(pts) pts, sum(CASE WHEN outcome = 'turnover' THEN 1 ELSE 0 END) tov, sum(CASE WHEN oreb > 0 THEN 1 ELSE 0 END) with_oreb,
                        sum(CASE WHEN fga - fgm > 0 THEN 1 ELSE 0 END) with_miss, avg(end_s - start_s) dur
                 FROM possessions p JOIN games g USING (gid) WHERE {gw} AND p.off = ? AND NOT list_contains(string_split(p.off_lineup, '-'), ?)
                   AND p.gid IN (SELECT gid FROM player_game WHERE pid = ? AND min > 0)""", gp + [team, str(pid), pid])[0]
    return {"n_poss": r["n"], "ppp": f.div(r["pts"], r["n"]), "p_turnover": f.div(r["tov"], r["n"]), "p_oreb_continuation": f.div(r["with_oreb"], r["with_miss"]), "mean_duration_s": r["dur"]}


def efficiency_intel(scope: Scope, pid: int, team: str) -> dict:
    """Observed vs expected efficiency over the player's own attempts and his on-court possessions."""
    gw, gp = scope.game_where("g")
    b = S.load(scope)
    sums = db.q(f"""SELECT sum(p.pts) pts, sum(p.fga) fga, sum(p.fgm) fgm, sum(p.fg3m) fg3m, sum(p.fta) fta, sum(p.ftm) ftm, sum(p.tov) tov, sum(p.oreb) oreb, sum(p.min) min,
                           sum(p.on_pts_t) on_pts, sum(p.on_poss_t) on_poss, sum(p.on_pts_o) on_pts_o, sum(p.on_poss_o) on_poss_o, sum(p.ast) ast
                    FROM player_game p JOIN games g USING (gid) WHERE {gw} AND p.pid = ?""", gp + [pid])[0]
    lg = db.q(f"SELECT sum(t.pbp_pts) / sum(t.poss) ppp, sum(t.pbp_pts) pts, sum(t.pbp_fga) fga, sum(t.pbp_fta) fta FROM team_game t JOIN games g USING (gid) WHERE {gw}", gp)[0]
    out = {"observed": {"pts": sums["pts"], "fga": sums["fga"], "ts": f.ts_pct(sums["pts"], sums["fga"], sums["fta"]), "efg": f.efg_pct(sums["fgm"], sums["fg3m"], sums["fga"]),
                        "pts_per_fga": f.pts_per_fga(sums["pts"], sums["fga"]), "ft_pts": sums["ftm"], "ft_share": f.share(sums["ftm"], sums["pts"]), "tov": sums["tov"],
                        "on_ortg": f.rating(sums["on_pts"], sums["on_poss"]), "on_drtg": f.rating(sums["on_pts_o"], sums["on_poss_o"]), "on_ppp": f.div(sums["on_pts"], sums["on_poss"]),
                        "tov_adjusted_pts": (sums["pts"] or 0) - (sums["tov"] or 0) * (lg["ppp"] or 1.1), "scoring_contribution": f.share(sums["pts"], sums["on_pts"]),
                        "league_ppp": lg["ppp"], "league_pts_per_fga": f.div(lg["pts"], lg["fga"])},
           "expected": None, "variance": None}
    if b:
        rows = db.q(f"""SELECT s.gid, g.date, s.pid, s.zone, s.zone11, s.dist, s.angle, s.is3, s.made, s.pts, s.mech_class, s.period, s.clock_s, s.elapsed_s, s.score_diff, s.off_lineup, s.def_lineup
                        FROM shots s JOIN games g USING (gid) WHERE {gw} AND s.pid = ?""", gp + [pid])
        if rows:
            dm, base, fat, mm = b["defense"], b["baselines"], b["fatigue"], b["make"]
            pf, sd = mm.predict(rows, dm, base, fat, "full", with_sd=True)
            pp = mm.predict(rows, dm, base, fat, "player")
            pl = mm.predict(rows, dm, base, fat, "league")
            val = np.array([3.0 if r["is3"] else 2.0 for r in rows])
            y = np.array([1.0 if r["made"] else 0.0 for r in rows])
            diff = mm.difficulty(rows)
            xfg_pts = float((pf * val).sum())
            ft_exp = (sums["fta"] or 0) * ((sums["ftm"] or 0) + 40 * 0.78) / ((sums["fta"] or 0) + 40)
            n = len(rows)
            x_ts = (xfg_pts + ft_exp) / (2 * (n + 0.44 * (sums["fta"] or 0))) if n else None
            by_zone = {}
            for z in D.ZONES:
                m = np.array([r["zone"] == z for r in rows])
                if m.sum():
                    by_zone[z] = {"n": int(m.sum()), "obs_fg": float(y[m].mean()), "xfg": float(pf[m].mean()), "surface": float(pl[m].mean()), "xppa": float((pf[m] * val[m]).mean()),
                                  "obs_ppa": float((y[m] * val[m]).mean()), "difficulty": float(diff[m].mean())}
            out["expected"] = {"model_version": b["meta"]["model_version"], "train_through": b["meta"]["train_through"], "n_shots": n,
                               "xfg": float(pf.mean()), "xfg_sd": float(np.sqrt((sd ** 2).mean() / max(n, 1))), "obs_fg": float(y.mean()), "fg_above_expected": float(y.mean() - pf.mean()),
                               "x_pts_per_fga": float((pf * val).mean() + ft_exp / n), "obs_pts_per_fga": f.pts_per_fga(sums["pts"], sums["fga"]),
                               "x_ts": x_ts, "ts_above_expected": (f.ts_pct(sums["pts"], sums["fga"], sums["fta"]) - x_ts) if x_ts is not None else None,
                               "shot_difficulty_index": float(diff.mean()), "mean_surface_fg": float(pl.mean()), "ability_fg": float(pp.mean()),
                               "decomposition": mm.decompose(rows, dm, base, fat), "by_zone": by_zone,
                               "ft_assumption": "expected FT points = FTA x shrunk FT% (40 pseudo-attempts at 78%)",
                               "points_above_expected": float((y * val).sum() - xfg_pts)}
            # variance: game-level TS dispersion vs what binomial noise alone would give at these attempt counts
            games = db.q(f"SELECT p.gid, p.pts, p.fga, p.fta FROM player_game p JOIN games g USING (gid) WHERE {gw} AND p.pid = ? AND p.fga >= 5", gp + [pid])
            ts_g = np.array([g["pts"] / (2 * (g["fga"] + 0.44 * g["fta"])) for g in games])
            if len(ts_g) >= 5:
                out["variance"] = {"games": len(ts_g), "ts_sd": float(ts_g.std(ddof=1)), "ts_q1": float(np.quantile(ts_g, 0.25)), "ts_q3": float(np.quantile(ts_g, 0.75)),
                                   "binomial_sd_expected": float(np.mean([np.sqrt(0.47 * 0.53 / g["fga"]) for g in games])),
                                   "note": "observed game-level TS% dispersion; binomial_sd_expected is the sd FG% alone would show from attempt counts"}
    return out
