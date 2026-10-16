"""Player aggregates inside a Scope: counting sums -> documented rates. Used by the roster board (one row per
rostered player), the player overview, the game log and the consistency section."""
from __future__ import annotations

import math
import statistics

import numpy as np

from ..store import db
from . import formulas as f
from .scope import Scope

COUNT = ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf", "pts")
ON = ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "tov", "pts", "poss")


def _last_n_filter(scope: Scope, pid_col: str = "p.pid") -> str:
    """Window-ranked filter so last_n applies per player inside the scope."""
    if not scope.last_n:
        return ""
    return f"QUALIFY row_number() OVER (PARTITION BY {pid_col} ORDER BY g.date DESC, g.gid DESC) <= {int(scope.last_n)}"


def _player_game_rows(scope: Scope, pid: int | None = None, team: str | None = None, played_only: bool = True) -> list[dict]:
    gw, gp = scope.game_where("g")
    w = [gw]
    if pid is not None:
        w.append("p.pid = ?")
        gp.append(pid)
    if team:
        w.append("p.team = ?")
        gp.append(team)
    if scope.opp:
        w.append("p.opp = ?")
        gp.append(scope.opp)
    if scope.home is not None:
        w.append("p.home = ?")
        gp.append(scope.home)
    if played_only:
        w.append("p.min > 0")
    sql = f"""SELECT p.*, g.date, g.tip, g.home_pts, g.away_pts, g.periods, g.length_s, g.stype, g.season
              FROM player_game p JOIN games g USING (gid) WHERE {' AND '.join(w)}
              {_last_n_filter(scope)} ORDER BY g.date, g.gid"""
    return db.q(sql, gp)


def rates_from_sums(s: dict) -> dict:
    """All documented player rates from a dict of summed counting columns (+ min, on_sec, gp)."""
    mins = s.get("min") or 0.0
    poss_t = s.get("on_poss_t")
    out = {
        "gp": s.get("gp"), "gs": s.get("gs"), "min": round(mins, 1), "mpg": f.div(mins, s.get("gp")),
        "pts": s.get("pts"), "fga": s.get("fga"), "fgm": s.get("fgm"), "fg3a": s.get("fg3a"), "fg3m": s.get("fg3m"),
        "fta": s.get("fta"), "ftm": s.get("ftm"), "ast": s.get("ast"), "tov": s.get("tov"), "oreb": s.get("oreb"),
        "dreb": s.get("dreb"), "stl": s.get("stl"), "blk": s.get("blk"), "pf": s.get("pf"),
        "on_poss": poss_t, "on_poss_o": s.get("on_poss_o"),
        # per minute
        "pts_min": f.per_min(s.get("pts"), mins), "fga_min": f.per_min(s.get("fga"), mins), "fgm_min": f.per_min(s.get("fgm"), mins),
        "fg3a_min": f.per_min(s.get("fg3a"), mins), "ast_min": f.per_min(s.get("ast"), mins), "tov_min": f.per_min(s.get("tov"), mins),
        "oreb_min": f.per_min(s.get("oreb"), mins), "dreb_min": f.per_min(s.get("dreb"), mins), "stl_min": f.per_min(s.get("stl"), mins),
        "blk_min": f.per_min(s.get("blk"), mins), "fta_min": f.per_min(s.get("fta"), mins), "pf_min": f.per_min(s.get("pf"), mins),
        # per 75 / 100 on-court possessions
        "pts_75": f.per_poss(s.get("pts"), poss_t, 75), "fga_75": f.per_poss(s.get("fga"), poss_t, 75), "ast_75": f.per_poss(s.get("ast"), poss_t, 75),
        "tov_75": f.per_poss(s.get("tov"), poss_t, 75), "reb_75": f.per_poss((s.get("oreb") or 0) + (s.get("dreb") or 0), poss_t, 75),
        "pts_100": f.per_poss(s.get("pts"), poss_t, 100), "fga_100": f.per_poss(s.get("fga"), poss_t, 100), "ast_100": f.per_poss(s.get("ast"), poss_t, 100),
        "tov_100": f.per_poss(s.get("tov"), poss_t, 100),
        # usage / creation
        "usg": f.usg_pct(s.get("fga"), s.get("fta"), s.get("tov"), s.get("on_fga_t"), s.get("on_fta_t"), s.get("on_tov_t")),
        "fga_share": f.share(s.get("fga"), s.get("on_fga_t")),
        "usage_events": f.usage_events(s.get("fga"), s.get("fta"), s.get("tov")),
        "ast_pct": f.ast_pct(s.get("ast"), s.get("on_fgm_t"), s.get("fgm")), "ast_tov": f.ast_to_tov(s.get("ast"), s.get("tov")),
        "tov_pct": f.tov_pct(s.get("tov"), s.get("fga"), s.get("fta")),
        "oreb_pct": f.reb_pct(s.get("oreb"), s.get("on_oreb_t"), s.get("on_dreb_o")),
        "dreb_pct": f.reb_pct(s.get("dreb"), s.get("on_dreb_t"), s.get("on_oreb_o")),
        # efficiency
        "ts": f.ts_pct(s.get("pts"), s.get("fga"), s.get("fta")), "efg": f.efg_pct(s.get("fgm"), s.get("fg3m"), s.get("fga")),
        "fg_pct": f.fg_pct(s.get("fgm"), s.get("fga")), "fg3_pct": f.fg_pct(s.get("fg3m"), s.get("fg3a")),
        "fg2_pct": f.fg_pct((s.get("fgm") or 0) - (s.get("fg3m") or 0), (s.get("fga") or 0) - (s.get("fg3a") or 0)),
        "ft_pct": f.fg_pct(s.get("ftm"), s.get("fta")), "pts_fga": f.pts_per_fga(s.get("pts"), s.get("fga")),
        "pts_tsa": f.pts_per_tsa(s.get("pts"), s.get("fga"), s.get("fta")), "ftr": f.ftr(s.get("fta"), s.get("fga")),
        "fg3ar": f.fg3ar(s.get("fg3a"), s.get("fga")),
        # on-court team ratings
        "on_ortg": f.rating(s.get("on_pts_t"), poss_t), "on_drtg": f.rating(s.get("on_pts_o"), s.get("on_poss_o")),
        "on_pace": f.pace(poss_t, s.get("on_sec") / 60 if s.get("on_sec") else None),
        "pm": s.get("pm"),
    }
    out["on_net"] = f.delta(out["on_ortg"], out["on_drtg"])
    return out


def _sum_rows(rows: list[dict]) -> dict:
    s: dict = {k: 0 for k in COUNT}
    for k in ON:
        s[f"on_{k}_t"] = 0
        s[f"on_{k}_o"] = 0
    s.update(min=0.0, on_sec=0.0, gp=0, gs=0, pm=0)
    for r in rows:
        for k in COUNT:
            s[k] += r.get(k) or 0
        for k in ON:
            s[f"on_{k}_t"] += r.get(f"on_{k}_t") or 0
            s[f"on_{k}_o"] += r.get(f"on_{k}_o") or 0
        s["min"] += r.get("min") or 0.0
        s["on_sec"] += r.get("on_sec") or 0.0
        s["gp"] += 1 if (r.get("min") or 0) > 0 else 0
        s["gs"] += 1 if r.get("starter") else 0
        s["pm"] += r.get("pm") or 0
    return s


def off_court_sums(scope: Scope, pid: int, team: str, gids: list[str]) -> dict:
    """Team totals in the player's games minus his on-court totals -> off-court ratings."""
    if not gids:
        return {}
    rows = db.q("""SELECT sum(t.pbp_pts) pts, sum(t.poss) poss, sum(o.pbp_pts) opp_pts, sum(o.poss) opp_poss
                   FROM team_game t JOIN team_game o ON o.gid = t.gid AND o.team = t.opp
                   WHERE t.team = ? AND t.gid IN (SELECT UNNEST(?::VARCHAR[]))""", [team, gids])
    return rows[0] if rows else {}


def player_summary(scope: Scope, pid: int) -> dict:
    rows = _player_game_rows(scope, pid=pid)
    if not rows:
        return {"pid": pid, "gp": 0, "rates": None, "games": []}
    s = _sum_rows(rows)
    rates = rates_from_sums(s)
    team = rows[-1]["team"]
    off = off_court_sums(scope, pid, team, [r["gid"] for r in rows if r["team"] == team])
    on_t = [r for r in rows if r["team"] == team]
    so = _sum_rows(on_t)
    if off and off.get("poss"):
        off_pts = (off["pts"] or 0) - so["on_pts_t"]
        off_poss = (off["poss"] or 0) - so["on_poss_t"]
        off_opp_pts = (off["opp_pts"] or 0) - so["on_pts_o"]
        off_opp_poss = (off["opp_poss"] or 0) - so["on_poss_o"]
        rates["off_ortg"] = f.rating(off_pts, off_poss)
        rates["off_drtg"] = f.rating(off_opp_pts, off_opp_poss)
        rates["off_net"] = f.delta(rates["off_ortg"], rates["off_drtg"])
        rates["onoff_net"] = f.delta(rates["on_net"], rates["off_net"])
        rates["off_poss"] = off_poss
    last = rows[-1]
    return {"pid": pid, "name": last["name"], "name_i": last["name_i"], "team": team, "pos": _mode([r["pos"] for r in rows if r["pos"]]),
            "jersey": last["jersey"], "rates": rates, "n_games": len(rows), "first_date": str(rows[0]["date"]), "last_date": str(last["date"])}


def _mode(xs: list):
    xs = [x for x in xs if x]
    if not xs:
        return None
    return max(set(xs), key=xs.count)


def team_board_rows(scope: Scope, team: str) -> list[dict]:
    """One aggregate per player who appeared on this team's boxscores in scope (DNP included: gp may be 0)."""
    rows = _player_game_rows(scope, team=team, played_only=False)
    by: dict[int, list[dict]] = {}
    for r in rows:
        by.setdefault(r["pid"], []).append(r)
    out = []
    for pid, rs in by.items():
        played = [r for r in rs if (r.get("min") or 0) > 0]
        s = _sum_rows(played)
        rates = rates_from_sums(s) if played else None
        last = rs[-1]
        recent = played[-10:]
        out.append({"pid": pid, "name": last["name"], "name_i": last["name_i"], "first_name": last["first_name"], "last_name": last["last_name"],
                    "pos": _mode([r["pos"] for r in rs]), "pos_recent": last["pos"], "jersey": last["jersey"],
                    "status": last["status"], "dnp": last["dnp"], "roster_games": len(rs), "gp": len(played), "gs": s["gs"],
                    "min_total": round(s["min"], 1), "mpg": f.div(s["min"], len(played)),
                    "l5_min": round(sum(r["min"] for r in played[-5:]) / max(len(played[-5:]), 1), 1) if played else None,
                    "l10_min": round(sum(r["min"] for r in recent) / max(len(recent), 1), 1) if played else None,
                    "last_date": str(last["date"]), "last_gid": last["gid"], "rates": rates})
    return out


def game_log(scope: Scope, pid: int) -> list[dict]:
    rows = _player_game_rows(scope, pid=pid, played_only=False)
    out = []
    for r in rows:
        s = {k: r.get(k) for k in COUNT}
        s.update({f"on_{k}_t": r.get(f"on_{k}_t") for k in ON})
        s.update({f"on_{k}_o": r.get(f"on_{k}_o") for k in ON})
        s.update(min=r.get("min") or 0.0, on_sec=r.get("on_sec") or 0.0, gp=1 if (r.get("min") or 0) > 0 else 0,
                 gs=1 if r.get("starter") else 0, pm=r.get("pm"))
        rt = rates_from_sums(s) if s["min"] > 0 else None
        tm_pts, opp_pts = (r["home_pts"], r["away_pts"]) if r["home"] else (r["away_pts"], r["home_pts"])
        out.append({"gid": r["gid"], "date": str(r["date"]), "team": r["team"], "opp": r["opp"], "home": r["home"],
                    "result": f"{'W' if tm_pts > opp_pts else 'L'} {tm_pts}-{opp_pts}", "starter": r["starter"], "pos": r["pos"],
                    "min": r["min"], "min_box": r["min_box"], "status": r["status"], "dnp": r["dnp"], "pm": r["pm"],
                    "stints": r["stints"], "q_min": r["q_min"], "counts": {k: r.get(k) for k in COUNT}, "rates": rt})
    return out


def consistency(scope: Scope, pid: int, thresholds: dict | None = None) -> dict:
    """Game-to-game dispersion of rate statistics (observed, not predictive). Minutes-weighted where noted."""
    logs = [g for g in game_log(scope, pid) if g["rates"] and (g["min"] or 0) >= 5]
    n = len(logs)
    if n == 0:
        return {"n": 0}
    keys = ("pts_min", "usg", "ts", "tov_pct", "fga_min", "ast_min", "pts", "min", "fg3ar", "ftr")
    def _val(g, k):
        if k == "pts":
            return g["counts"]["pts"]
        if k == "min":
            return g["min"]
        v = g["rates"].get(k)
        return float("nan") if v is None else v
    series = {k: np.array([_val(g, k) for g in logs], float) for k in keys}
    mins = np.array([g["min"] for g in logs], float)
    out: dict = {"n": n, "dates": [g["date"] for g in logs], "stats": {}}
    for k, v in series.items():
        v = v.astype(float)
        ok = ~np.isnan(v)
        vv, mm = v[ok], mins[ok]
        if len(vv) == 0:
            continue
        mean = float(np.average(vv, weights=mm)) if k not in ("pts", "min") else float(vv.mean())
        sd = float(vv.std(ddof=1)) if len(vv) > 1 else None
        med = float(np.median(vv))
        mad = float(np.median(np.abs(vv - med)))
        d = {"mean": mean, "sd": sd, "median": med, "mad": mad,
             "cv": (sd / mean if sd is not None and mean and mean > 0 else None),
             "p10": float(np.quantile(vv, 0.1)), "p90": float(np.quantile(vv, 0.9)), "n": int(len(vv)),
             "series": [None if math.isnan(x) else float(x) for x in v],
             "roll3": _roll(v, 3), "roll5": _roll(v, 5), "roll10": _roll(v, 10),
             "se_mean": (sd / math.sqrt(len(vv)) if sd is not None else None)}
        out["stats"][k] = d
    th = thresholds or {"pts": [10, 15, 20, 25, 30], "pts_min": [0.4, 0.5, 0.6, 0.7], "ts": [0.5, 0.55, 0.6, 0.65], "usg": [0.2, 0.25, 0.3]}
    out["threshold_rates"] = {}
    for k, ts in th.items():
        if k in series:
            v = series[k]
            v = v[~np.isnan(v)]
            out["threshold_rates"][k] = [{"ge": t, "p": float((v >= t).mean()), "n": int(len(v))} for t in ts]
    out["usg_games"] = [g["rates"]["usg"] for g in logs]
    out["min_games"] = [g["min"] for g in logs]
    return out


def _roll(v: np.ndarray, w: int) -> list:
    out = []
    for i in range(len(v)):
        win = v[max(0, i - w + 1): i + 1]
        win = win[~np.isnan(win)]
        out.append(float(win.mean()) if len(win) else None)
    return out


def league_baselines(scope: Scope) -> dict:
    gw, gp = scope.game_where("g")
    r = db.q(f"""SELECT sum(p.pts) pts, sum(p.fga) fga, sum(p.fgm) fgm, sum(p.fg3a) fg3a, sum(p.fg3m) fg3m, sum(p.fta) fta,
                        sum(p.ftm) ftm, sum(p.tov) tov, sum(p.ast) ast, sum(p.min) min, sum(p.oreb) oreb, sum(p.dreb) dreb
                 FROM player_game p JOIN games g USING (gid) WHERE {gw}""", gp)[0]
    t = db.q(f"""SELECT sum(t.pbp_pts) pts, sum(t.poss) poss, sum(t.pbp_fga) fga, sum(t.pbp_fta) fta, sum(t.pbp_tov) tov, count(*) n
                 FROM team_game t JOIN games g USING (gid) WHERE {gw}""", gp)[0]
    mins = r["min"] or 0
    return {"ts": f.ts_pct(r["pts"], r["fga"], r["fta"]), "efg": f.efg_pct(r["fgm"], r["fg3m"], r["fga"]),
            "tov_pct": f.tov_pct(r["tov"], r["fga"], r["fta"]), "ft_pct": f.fg_pct(r["ftm"], r["fta"]),
            "fg3_pct": f.fg_pct(r["fg3m"], r["fg3a"]), "pts_min": f.per_min(r["pts"], mins), "fga_min": f.per_min(r["fga"], mins),
            "ast_min": f.per_min(r["ast"], mins), "tov_min": f.per_min(r["tov"], mins), "usg": 0.2,
            "ortg": f.rating(t["pts"], t["poss"]), "ppp": f.div(t["pts"], t["poss"]), "pace": f.div(t["poss"], t["n"]),
            "team_games": t["n"], "fg3ar": f.fg3ar(r["fg3a"], r["fga"]), "ftr": f.ftr(r["fta"], r["fga"])}
