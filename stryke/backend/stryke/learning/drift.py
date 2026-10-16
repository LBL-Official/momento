"""Drift detection: distribution drift in player behaviour (usage share, zone mix, minutes) against the champion
bundle's training baselines, team defensive-structure drift, and predictive-degradation drift (the champion's
rolling log loss on newly arrived games vs its baselines). Data drift and predictive degradation are reported
separately because one does not imply the other."""
from __future__ import annotations

import math

import numpy as np

from ..metrics.scope import Scope
from ..models import data as D
from ..store import db


def _js(p: np.ndarray, q: np.ndarray) -> float:
    p = np.clip(p, 1e-9, 1); q = np.clip(q, 1e-9, 1)
    p, q = p / p.sum(), q / q.sum()
    m = (p + q) / 2
    return float(0.5 * (p * np.log(p / m)).sum() + 0.5 * (q * np.log(q / m)).sum())


def player_drift(scope: Scope, bundle: dict, since_date: str, min_poss: int = 60, min_shots: int = 30) -> dict:
    """Recent window (games on/after since_date) vs the bundle's baselines."""
    gw, gp = scope.game_where("g")
    base, sm = bundle["baselines"], bundle["selection"]
    rows = db.q(f"""SELECT p.pid, any_value(p.name_i) AS name, sum(p.fga) fga, sum(p.fta) fta, sum(p.tov) tov, sum(p.on_fga_t) ofga, sum(p.on_fta_t) ofta, sum(p.on_tov_t) otov,
                           sum(p.min) min, count(*) gp FROM player_game p JOIN games g USING (gid) WHERE {gw} AND g.date >= ? AND p.min > 0 GROUP BY 1""", gp + [since_date])
    zones = db.q(f"""SELECT s.pid, s.zone, count(*) n FROM shots s JOIN games g USING (gid) WHERE {gw} AND g.date >= ? GROUP BY 1,2""", gp + [since_date])
    zc: dict[int, np.ndarray] = {}
    for r in zones:
        zc.setdefault(r["pid"], np.zeros(6))[D.ZIDX[r["zone"]]] += r["n"]
    out = []
    for r in rows:
        ue = r["fga"] + 0.44 * r["fta"] + r["tov"]
        oue = r["ofga"] + 0.44 * r["ofta"] + r["otov"]
        if not oue or ue < 20:
            continue
        b = base.get(r["pid"])
        usg = ue / oue
        # usage drift: z of the recent share vs baseline, binomial-ish sd on usage events
        sd = math.sqrt(max(b["usg"] * (1 - b["usg"]), 0.01) / max(oue / 5, 1))
        z = (usg - b["usg"]) / sd if sd > 0 else 0.0
        zd = None
        c = zc.get(r["pid"])
        if c is not None and c.sum() >= min_shots:
            zd = _js(c, sm.probs(r["pid"]))
        mpg = r["min"] / r["gp"]
        base_mpg = (b["min"] / max(1, b["min"] / 24)) if b.get("min") else None
        flag = abs(z) >= 2.5 or (zd is not None and zd > 0.05)
        out.append({"pid": r["pid"], "name": r["name"], "gp": r["gp"], "usg_recent": usg, "usg_baseline": b["usg"], "usg_z": z, "zone_js": zd, "mpg_recent": mpg, "flag": flag})
    out.sort(key=lambda x: -(abs(x["usg_z"]) + 20 * (x["zone_js"] or 0)))
    return {"since": since_date, "players": out[:60], "n_flagged": sum(1 for x in out if x["flag"]), "n_players": len(out)}


def team_defense_drift(scope: Scope, bundle: dict, since_date: str) -> dict:
    dm = bundle["defense"]
    gw, gp = scope.game_where("g")
    rows = db.q(f"""SELECT s.opp AS team, count(*) n, avg(CASE WHEN zone = 'ra' THEN 1 ELSE 0 END) rim_share, avg(is3::int) three_share FROM shots s JOIN games g USING (gid)
                    WHERE {gw} AND g.date >= ? GROUP BY 1""", gp + [since_date])
    lg = dm.league
    out = []
    for r in rows:
        t = dm.teams.get(r["team"], {})
        rp = math.log(max(r["rim_share"], 1e-6) / lg["rim_share"])
        tp = math.log(max(r["three_share"], 1e-6) / lg["three_share"])
        out.append({"team": r["team"], "n_shots": r["n"], "rim_prevent_recent": rp, "rim_prevent_baseline": t.get("rim_prevent", {}).get("v", 0.0),
                    "three_prevent_recent": tp, "three_prevent_baseline": t.get("three_prevent", {}).get("v", 0.0), "flag": abs(rp - t.get("rim_prevent", {}).get("v", 0.0)) > 0.15 and r["n"] >= 300})
    out.sort(key=lambda x: -abs(x["rim_prevent_recent"] - x["rim_prevent_baseline"]))
    return {"since": since_date, "teams": out, "n_flagged": sum(1 for x in out if x["flag"])}


def predictive_drift(monitor_rows: list[dict], window: int = 30) -> dict:
    """monitor_rows: per-game {date, make_ll_model, make_ll_league, usage_ll_model, usage_ll_player, zone_ll_model, zone_ll_league}. Rolling comparison."""
    if not monitor_rows:
        return {"n": 0, "degraded": False}
    rows = monitor_rows[-window:]
    def mean(k):
        v = [r[k] for r in rows if r.get(k) is not None]
        return float(np.mean(v)) if v else None
    mk, ml = mean("make_ll_model"), mean("make_ll_league")
    um, up = mean("usage_ll_model"), mean("usage_ll_player")
    zm, zl = mean("zone_ll_model"), mean("zone_ll_league")
    degraded = (mk is not None and ml is not None and mk > ml) or (um is not None and up is not None and um > up + 0.002) or (zm is not None and zl is not None and zm > zl)
    return {"n": len(rows), "make": {"model": mk, "league": ml}, "usage": {"model": um, "player": up}, "zone": {"model": zm, "league": zl}, "degraded": degraded,
            "rule": "degraded when the champion's rolling log loss exceeds its baseline over the window"}
