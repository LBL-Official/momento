"""Shot profile: primary zone distribution (shares sum to 100% of FGA), 11-zone hot-zone table, mechanics,
free throws as an independent scoring component, league baselines per zone, empirical-Bayes adjusted FG%."""
from __future__ import annotations

import numpy as np

from ..reconstruct.shots import PRIMARY_ZONES, ZONE11, ZONE11_LABEL, ZONE11_PRIMARY, MECH_KEYS
from ..store import db
from . import formulas as f
from .scope import Scope
from .shrink import estimate_kappa, shrink
from ..models.zones import rate_zone

ZONE_LABEL = {"ra": "Restricted area", "paint": "Paint (non-RA)", "mid_short": "Short midrange (<16 ft)", "mid_long": "Long two (16+ ft)",
              "corner3": "Corner three", "atb3": "Above-the-break three"}
_kappa_cache: dict[str, dict] = {}


def _shot_where(scope: Scope, pid: int | None, team: str | None = None, filters: dict | None = None) -> tuple[str, list]:
    gw, gp = scope.game_where("g")
    w = [gw]
    if pid is not None:
        w.append("s.pid = ?")
        gp.append(pid)
    if team:
        w.append("s.team = ?")
        gp.append(team)
    if scope.opp:
        w.append("s.opp = ?")
        gp.append(scope.opp)
    fl = filters or {}
    if fl.get("period"):
        w.append("s.period = ?")
        gp.append(int(fl["period"]))
    if fl.get("home") is not None:
        w.append("(s.team = g.home) = ?")
        gp.append(bool(fl["home"]))
    if fl.get("diff_abs_max") is not None:
        w.append("abs(s.score_diff) <= ?")
        gp.append(int(fl["diff_abs_max"]))
    if fl.get("diff_min") is not None:
        w.append("s.score_diff >= ?")
        gp.append(int(fl["diff_min"]))
    if fl.get("diff_max") is not None:
        w.append("s.score_diff <= ?")
        gp.append(int(fl["diff_max"]))
    if fl.get("clock_max") is not None:
        w.append("s.clock_s <= ?")
        gp.append(float(fl["clock_max"]))
    if fl.get("clock_min") is not None:
        w.append("s.clock_s >= ?")
        gp.append(float(fl["clock_min"]))
    if fl.get("dist_min") is not None:
        w.append("s.dist >= ?")
        gp.append(float(fl["dist_min"]))
    if fl.get("dist_max") is not None:
        w.append("s.dist <= ?")
        gp.append(float(fl["dist_max"]))
    if fl.get("mech"):
        w.append("s.mech_class = ?")
        gp.append(fl["mech"])
    for q in fl.get("with", []) or []:
        w.append("list_contains(string_split(s.off_lineup, '-'), ?)")
        gp.append(str(int(q)))
    for q in fl.get("without", []) or []:
        w.append("NOT list_contains(string_split(s.off_lineup, '-'), ?)")
        gp.append(str(int(q)))
    for q in fl.get("vs", []) or []:
        w.append("list_contains(string_split(s.def_lineup, '-'), ?)")
        gp.append(str(int(q)))
    for q in fl.get("vs_without", []) or []:
        w.append("NOT list_contains(string_split(s.def_lineup, '-'), ?)")
        gp.append(str(int(q)))
    if fl.get("off_lineup"):
        w.append("s.off_lineup = ?")
        gp.append(fl["off_lineup"])
    if fl.get("def_lineup"):
        w.append("s.def_lineup = ?")
        gp.append(fl["def_lineup"])
    if scope.last_n and pid is not None:
        w.append(f"""s.gid IN (SELECT gid FROM (SELECT p.gid FROM player_game p JOIN games g2 USING (gid)
                     WHERE p.pid = ? AND p.min > 0 AND {scope.game_where('g2')[0]} ORDER BY g2.date DESC, g2.gid DESC LIMIT {int(scope.last_n)}))""")
        gp.append(pid)
        gp.extend(scope.game_where("g2")[1])
    return " AND ".join(w), gp


def league_zone_baselines(scope: Scope) -> dict:
    """{zone11: {n, fg, ppa}, zone: {...}} over the whole scope (this season / competition)."""
    gw, gp = scope.game_where("g")
    rows = db.q(f"SELECT zone11, zone, count(*) n, avg(made::int) fg, avg(pts) ppa FROM shots s JOIN games g USING (gid) WHERE {gw} GROUP BY 1,2", gp)
    z11 = {r["zone11"]: {"n": r["n"], "fg": r["fg"], "ppa": r["ppa"]} for r in rows}
    agg: dict = {}
    for r in rows:
        a = agg.setdefault(r["zone"], {"n": 0, "mk": 0.0, "pts": 0.0})
        a["n"] += r["n"]
        a["mk"] += r["fg"] * r["n"]
        a["pts"] += r["ppa"] * r["n"]
    zp = {k: {"n": v["n"], "fg": v["mk"] / v["n"], "ppa": v["pts"] / v["n"]} for k, v in agg.items() if v["n"]}
    tot = sum(v["n"] for v in zp.values()) or 1
    for k in zp:
        zp[k]["share"] = zp[k]["n"] / tot
    return {"zone11": z11, "zone": zp}


def zone_kappas(scope: Scope) -> dict:
    """Prior strength per zone11 from the between-player spread of FG% in scope (cached per scope key)."""
    key = scope.season + "|" + scope.stype
    if key in _kappa_cache:
        return _kappa_cache[key]
    gw, gp = scope.game_where("g")
    rows = db.q(f"SELECT zone11, pid, count(*) n, sum(made::int) k FROM shots s JOIN games g USING (gid) WHERE {gw} GROUP BY 1,2", gp)
    by: dict[str, list] = {}
    for r in rows:
        by.setdefault(r["zone11"], []).append((r["k"], r["n"]))
    out = {z: estimate_kappa(np.array([k for k, _ in v]), np.array([n for _, n in v])) for z, v in by.items()}
    _kappa_cache[key] = out
    return out


def profile(scope: Scope, pid: int, filters: dict | None = None, baselines: dict | None = None) -> dict:
    sw, sp = _shot_where(scope, pid, filters=filters)
    rows = db.q(f"""SELECT zone, zone11, count(*) n, sum(made::int) made, sum(pts) pts, sum(and_one::int) and_ones,
                           sum(m_assisted::int) assisted
                    FROM shots s JOIN games g USING (gid) WHERE {sw} GROUP BY 1,2""", sp)
    base = baselines or league_zone_baselines(scope)
    kap = zone_kappas(scope)
    mins = db.q(f"""SELECT sum(p.min) min, sum(p.fta) fta, sum(p.ftm) ftm, sum(p.pts) pts, sum(p.fga) fga
                    FROM player_game p JOIN games g USING (gid) WHERE p.pid = ? AND {scope.game_where('g')[0]}
                    {('QUALIFY row_number() OVER (ORDER BY g.date DESC, g.gid DESC) <= ' + str(int(scope.last_n))) if scope.last_n else ''}""",
                [pid] + scope.game_where("g")[1])[0]
    minutes = mins["min"] or 0.0
    total_fga = sum(r["n"] for r in rows)
    total_fg_pts = sum(r["pts"] for r in rows)
    ft_pts = mins["ftm"] or 0
    total_pts = total_fg_pts + ft_pts
    z11 = {}
    for z in ZONE11:
        rs = [r for r in rows if r["zone11"] == z]
        n = sum(r["n"] for r in rs)
        mk = sum(r["made"] for r in rs)
        pts = sum(r["pts"] for r in rs)
        b = base["zone11"].get(z, {})
        sh = shrink(mk, n, b.get("fg"), kap.get(z, 500.0))
        val = 3 if ZONE11_PRIMARY[z] in ("corner3", "atb3") else 2
        z11[z] = {"zone": z, "label": ZONE11_LABEL[z], "primary": ZONE11_PRIMARY[z], "fga": n, "fgm": mk, "pts": pts,
                  "fg": f.fg_pct(mk, n), "ppa": f.div(pts, n), "fga_min": f.per_min(n, minutes), "fga_share": f.share(n, total_fga),
                  "pts_share": f.share(pts, total_pts), "league_fg": b.get("fg"), "league_ppa": b.get("ppa"),
                  "fg_vs_league": f.delta(f.fg_pct(mk, n), b.get("fg")), "adj_fg": sh["posterior"], "adj_lo": sh["lo"], "adj_hi": sh["hi"],
                  "shrink_weight": sh["weight"], "kappa": sh["kappa"], "adj_ppa": (sh["posterior"] * val if sh["posterior"] is not None else None),
                  "and_ones": sum(r["and_ones"] for r in rs), "assisted": sum(r["assisted"] for r in rs), "value": val,
                  "rating": rate_zone(n, mk, sh["posterior"], b.get("fg"), kap.get(z, 500.0), val)}
    prim = {}
    for z in PRIMARY_ZONES:
        rs = [r for r in rows if r["zone"] == z]
        n = sum(r["n"] for r in rs)
        mk = sum(r["made"] for r in rs)
        pts = sum(r["pts"] for r in rs)
        b = base["zone"].get(z, {})
        prim[z] = {"zone": z, "label": ZONE_LABEL[z], "fga": n, "fgm": mk, "pts": pts, "fg": f.fg_pct(mk, n), "ppa": f.div(pts, n),
                   "fga_min": f.per_min(n, minutes), "fga_share": f.share(n, total_fga), "pts_share": f.share(pts, total_pts),
                   "league_fg": b.get("fg"), "league_share": b.get("share"), "fg_vs_league": f.delta(f.fg_pct(mk, n), b.get("fg")),
                   "share_vs_league": f.delta(f.share(n, total_fga), b.get("share"))}
    mech = db.q(f"""SELECT mech_class, count(*) n, sum(made::int) made, sum(pts) pts FROM shots s JOIN games g USING (gid)
                    WHERE {sw} GROUP BY 1 ORDER BY 2 DESC""", sp)
    flags = db.q(f"""SELECT {', '.join(f'sum(m_{k}::int) {k}, sum(CASE WHEN m_{k} THEN made::int END) {k}_made' for k in MECH_KEYS)}
                     FROM shots s JOIN games g USING (gid) WHERE {sw}""", sp)[0]
    mech_flags = {k: {"n": flags.get(k) or 0, "made": flags.get(f"{k}_made") or 0, "fg": f.fg_pct(flags.get(f"{k}_made"), flags.get(k))} for k in MECH_KEYS}
    return {"pid": pid, "minutes": round(minutes, 1), "fga": total_fga, "fg_pts": total_fg_pts, "ft_pts": ft_pts, "fta": mins["fta"],
            "ft_pct": f.fg_pct(mins["ftm"], mins["fta"]), "total_pts": total_pts,
            "ft_pts_share": f.share(ft_pts, total_pts), "ft_per_min": f.per_min(mins["fta"], minutes),
            "zones": prim, "zone11": z11,
            "mechanics": [{"mech": m["mech_class"], "n": m["n"], "made": m["made"], "pts": m["pts"], "fg": f.fg_pct(m["made"], m["n"]),
                           "share": f.share(m["n"], total_fga)} for m in mech],
            "mech_flags": mech_flags, "filters": filters or {}, "note_unavailable": [
                "catch-and-shoot vs off-dribble: not in public play-by-play (assisted makes shown as a proxy only)",
                "contested / defender distance: unavailable", "shot clock at release: unavailable"]}


def shot_list(scope: Scope, pid: int, filters: dict | None = None, limit: int = 2000) -> list[dict]:
    sw, sp = _shot_where(scope, pid, filters=filters)
    return db.q(f"""SELECT s.gid, g.date, s.opp, s.period, s.clock_s, s.x, s.y, s.dist, s.zone, s.zone11, s.made, s.pts, s.mech_class,
                           s.descriptor, s.sub_type, s.qualifiers, s.score_diff, s.off_lineup, s.def_lineup, s.assist_pid, s.block_pid,
                           s.and_one, s.action_number
                    FROM shots s JOIN games g USING (gid) WHERE {sw} ORDER BY g.date, s.gid, s.period, s.elapsed_s LIMIT {int(limit)}""", sp)


def rolling_by_game(scope: Scope, pid: int, zone11: str | None = None) -> list[dict]:
    sw, sp = _shot_where(scope, pid)
    zf = ""
    if zone11:
        zf = " AND s.zone11 = ?"
        sp = sp + [zone11]
    return db.q(f"""SELECT g.date, s.gid, count(*) n, sum(made::int) made, sum(pts) pts
                    FROM shots s JOIN games g USING (gid) WHERE {sw}{zf} GROUP BY 1,2 ORDER BY 1,2""", sp)


def team_shot_mix(scope: Scope, team: str) -> dict[int, dict]:
    """{pid: {zone: share, ..., fga}} primary-zone attempt shares for every player of a team in scope (card shot-mix bars)."""
    gw, gp = scope.game_where("g")
    rows = db.q(f"""SELECT s.pid, s.zone, count(*) n, sum(made::int) made FROM shots s JOIN games g USING (gid)
                    WHERE {gw} AND s.team = ? GROUP BY 1,2""", gp + [team])
    out: dict[int, dict] = {}
    for r in rows:
        d = out.setdefault(r["pid"], {"fga": 0, "zones": {}})
        d["fga"] += r["n"]
        d["zones"][r["zone"]] = {"n": r["n"], "made": r["made"]}
    for d in out.values():
        for z, v in d["zones"].items():
            v["share"] = v["n"] / d["fga"]
            v["fg"] = v["made"] / v["n"]
    return out
