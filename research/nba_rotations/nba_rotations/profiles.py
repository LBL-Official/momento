"""Team rotation profiles and ratings from stored game records.

Everything is computed from a list of game records (store.load_season), so the same code runs live (all games so
far) and in the backtest (only games strictly before the date being predicted).

Per player, over the team games he was on the roster for (he appears in that game's boxscore, DNP included):
    gp / mpg         games played and minutes per game played
    mpg_roster       minutes per roster game (a DNP counts as 0): this is the "expected minutes" scale
    l5 / l10         mean minutes over his last 5 / 10 roster games
    start_rate       share of roster games started
    ppm              points per minute (shrunk toward the league rate, k = 150 min)
    onoff            on-court minus off-court team net rating, points per 100 possessions, from the same on-court
                     sums the player page shows (record `on`); shrunk by on-court possessions (K = 3000). Noisy:
                     used only to move a team rating when a player is out
    heat[0..47]      share of roster games he was on court in each regulation minute (from rebuilt stints)

Per team: ORtg / DRtg (points per 100 possessions), pace (possessions per 48), shrunk toward a prior
(last season's rating regressed 1/3 to the league mean) with K = 1000 possessions.
"""
from __future__ import annotations

from collections import defaultdict

LG_PPM = 0.46          # league points per player-minute (~ 115 pts / 240 min); shrink target
K_PPM = 150.0
K_ONOFF = 3000.0      # on-court possessions
K_RATING = 1000.0
REGRESS_PRIOR = 1 / 3


def _team_games(games: list[dict], tri: str) -> list[dict]:
    return [g for g in games if tri in (g["home"], g["away"])]


def league(games: list[dict]) -> dict:
    pts = poss = minutes = n = 0.0
    for g in games:
        for tri, t in g["team"].items():
            if t.get("poss"):
                pts += t["pts"] or 0
                poss += t["poss"]
        minutes += (g.get("length_s") or (2880 if (g.get("periods") or 4) <= 4 else 2880 + 300 * (g["periods"] - 4))) / 60
        n += 1
    if not poss:
        return {"ppp": 1.14, "pace": 99.5, "n_games": 0}
    return {"ppp": round(pts / poss, 4), "pace": round(poss / 2 / minutes * 48, 2), "n_games": int(n)}


def ratings(games: list[dict], prior: dict | None = None, lg: dict | None = None) -> dict:
    """{tri: {ortg, drtg, pace, net, n, poss}} with shrinkage toward prior (or the league mean)."""
    lg = lg or league(games)
    acc = defaultdict(lambda: {"pf": 0.0, "pa": 0.0, "poss": 0.0, "min": 0.0, "n": 0})
    for g in games:
        h, a = g["home"], g["away"]
        th, ta = g["team"][h], g["team"][a]
        if not th.get("poss") or not ta.get("poss"):
            continue
        poss = (th["poss"] + ta["poss"]) / 2
        mins = (g.get("length_s") or 2880 + 300 * max(0, (g.get("periods") or 4) - 4)) / 60
        for tri, me, op in ((h, th, ta), (a, ta, th)):
            x = acc[tri]
            x["pf"] += me["pts"]
            x["pa"] += op["pts"]
            x["poss"] += poss
            x["min"] += mins
            x["n"] += 1
    out = {}
    lg_r = lg["ppp"] * 100
    for tri in set(acc) | set(prior or {}):
        x = acc.get(tri, {"pf": 0, "pa": 0, "poss": 0, "min": 0, "n": 0})
        pr = (prior or {}).get(tri)
        po = (lg_r + (pr["ortg"] - lg_r) * (1 - REGRESS_PRIOR)) if pr else lg_r
        pd = (lg_r + (pr["drtg"] - lg_r) * (1 - REGRESS_PRIOR)) if pr else lg_r
        pp = (lg["pace"] + (pr["pace"] - lg["pace"]) * (1 - REGRESS_PRIOR)) if pr else lg["pace"]
        w = x["poss"] / (x["poss"] + K_RATING)
        o = (100 * x["pf"] / x["poss"]) if x["poss"] else po
        d = (100 * x["pa"] / x["poss"]) if x["poss"] else pd
        pace = (x["poss"] / x["min"] * 48) if x["min"] else pp
        o, d = w * o + (1 - w) * po, w * d + (1 - w) * pd
        pace = w * pace + (1 - w) * pp
        out[tri] = {"ortg": round(o, 2), "drtg": round(d, 2), "net": round(o - d, 2), "pace": round(pace, 2),
                    "n": x["n"], "poss": round(x["poss"])}
    return out


def _minute_seconds(stints) -> list[float]:
    sec = [0.0] * 48
    for s, e in stints or []:
        s, e = max(0.0, s), min(2880.0, e)
        m = int(s // 60)
        while s < e and m < 48:
            nxt = min(e, (m + 1) * 60.0)
            sec[m] += nxt - s
            s, m = nxt, m + 1
    return sec


def players(games: list[dict], tri: str) -> dict:
    """Per player stats over this team's games (records sorted by date)."""
    tg = _team_games(games, tri)
    acc: dict[str, dict] = {}
    for g in tg:
        me, op = g["team"][tri], g["team"][g["away"] if tri == g["home"] else g["home"]]
        for pid, p in g["players"].items():
            if p.get("team") != tri:
                continue
            x = acc.setdefault(pid, {"pid": pid, "name": p.get("name"), "nameI": p.get("nameI"), "pos": p.get("pos"),
                                     "roster": [], "gp": 0, "min": 0.0, "pts": 0, "pf": 0, "starts": 0,
                                     "on_pf": 0.0, "on_pa": 0.0, "on_pt": 0.0, "on_po": 0.0,
                                     "off_pf": 0.0, "off_pa": 0.0, "off_pt": 0.0, "off_po": 0.0,
                                     "heat_s": [0.0] * 48, "heat_n": 0})
            x["name"] = p.get("name") or x["name"]
            x["pos"] = p.get("pos") or x["pos"]
            m = p.get("min") or 0.0
            x["roster"].append((g["date"], m, p.get("dnp")))
            if m > 0:
                x["gp"] += 1
            x["min"] += m
            x["pts"] += p.get("pts") or 0
            x["pf"] += p.get("pf") or 0
            x["starts"] += bool(p.get("starter"))
            on = p.get("on")
            if on and m > 0 and me.get("poss") and op.get("poss"):
                pt = on["t"]["fga"] + 0.44 * on["t"]["fta"] - on["t"]["oreb"] + on["t"]["tov"]
                po = on["o"]["fga"] + 0.44 * on["o"]["fta"] - on["o"]["oreb"] + on["o"]["tov"]
                x["on_pf"] += on["t"]["pts"]
                x["on_pa"] += on["o"]["pts"]
                x["on_pt"] += pt
                x["on_po"] += po
                x["off_pf"] += me["pts"] - on["t"]["pts"]
                x["off_pa"] += op["pts"] - on["o"]["pts"]
                x["off_pt"] += me["poss"] - pt
                x["off_po"] += op["poss"] - po
            if p.get("stints") is not None:
                for i, s in enumerate(_minute_seconds(p["stints"])):
                    x["heat_s"][i] += s
                x["heat_n"] += 1
    out = {}
    for pid, x in acc.items():
        mins = [m for _, m, _ in x["roster"]]
        n = len(mins)
        ok = min(x["on_pt"], x["on_po"], x["off_pt"], x["off_po"]) > 0
        raw = (100 * (x["on_pf"] / x["on_pt"] - x["on_pa"] / x["on_po"])
               - 100 * (x["off_pf"] / x["off_pt"] - x["off_pa"] / x["off_po"])) if ok else 0.0
        on_poss = (x["on_pt"] + x["on_po"]) / 2
        out[pid] = {
            "pid": pid, "name": x["name"], "nameI": x["nameI"], "pos": x["pos"],
            "n_roster": n, "gp": x["gp"], "mpg": round(x["min"] / x["gp"], 1) if x["gp"] else 0.0,
            "mpg_roster": round(x["min"] / n, 2) if n else 0.0,
            "l5": round(sum(mins[-5:]) / len(mins[-5:]), 1) if n else None,
            "l10": round(sum(mins[-10:]) / len(mins[-10:]), 1) if n else None,
            "last": round(mins[-1], 1) if n else None, "last_dnp": x["roster"][-1][2] if n else None,
            "start_rate": round(x["starts"] / n, 2) if n else 0.0,
            "ppg": round(x["pts"] / x["gp"], 1) if x["gp"] else 0.0,
            "ppm": round((x["pts"] + K_PPM * LG_PPM) / (x["min"] + K_PPM), 3),
            "pf36": round(x["pf"] / x["min"] * 36, 1) if x["min"] > 0 else None,
            "onoff": round(raw * on_poss / (on_poss + K_ONOFF), 2), "onoff_raw": round(raw, 1), "on_poss": round(on_poss),
            "heat": [round(s / 60 / x["heat_n"], 3) for s in x["heat_s"]] if x["heat_n"] else None,
            "heat_n": x["heat_n"], "last_date": x["roster"][-1][0] if n else None,
        }
    return out


def depth(pl: dict) -> dict:
    """Rotation depth: players averaging >= 10 / >= 20 minutes per roster game; minutes share of the top 8."""
    ms = sorted((p["mpg_roster"] for p in pl.values()), reverse=True)
    tot = sum(ms) or 1
    return {"n10": sum(m >= 10 for m in ms), "n20": sum(m >= 20 for m in ms), "top8_share": round(sum(ms[:8]) / tot, 3)}


def role(p: dict) -> str:
    if p["n_roster"] == 0:
        return "new"
    if p["start_rate"] >= 0.5:
        return "starter"
    if p["mpg_roster"] >= 12:
        return "rotation"
    if p["mpg_roster"] >= 4:
        return "fringe"
    return "deep bench"


def expected_minutes(base: dict, out: set = frozenset(), total: float = 240.0, cap: float = 42.0) -> dict:
    """base {pid: minutes} -> {pid: (minutes, full_strength_minutes)}: outs set to 0, then each set scaled so the
    team sums to `total` (cap 42 per player, the overflow re-spread over the others)."""

    def scale(vals):
        vals = dict(vals)
        for _ in range(12):
            fixed = sum(v for v in vals.values() if v >= cap)
            free = [k for k, v in vals.items() if 0 < v < cap]
            fs = sum(vals[k] for k in free)
            if not fs:
                break
            f = (total - fixed) / fs
            vals = {k: (min(cap, v * f) if k in free else min(v, cap)) for k, v in vals.items()}
            if abs(sum(vals.values()) - total) < 0.01:
                break
        return vals

    full = scale(base)
    now = scale({k: (0.0 if k in out else v) for k, v in base.items()})
    return {k: (round(now[k], 2), round(full[k], 2)) for k in base}


def players_any(games: list[dict]) -> dict:
    """Season totals per player across every team he played for; heat / on-off from the team with the most
    roster games (normally the one he ended the season with)."""
    teams = {t for g in games for t in (g["home"], g["away"])}
    out: dict[str, dict] = {}
    for tri in teams:
        for pid, p in players(games, tri).items():
            p = dict(p, team=tri)
            o = out.get(pid)
            if not o:
                out[pid] = p
                continue
            n, gp = o["n_roster"] + p["n_roster"], o["gp"] + p["gp"]
            tot_min = o["mpg_roster"] * o["n_roster"] + p["mpg_roster"] * p["n_roster"]
            tot_pts = o["ppg"] * o["gp"] + p["ppg"] * p["gp"]
            keep = p if (p["n_roster"], p["last_date"] or "") > (o["n_roster"], o["last_date"] or "") else o
            merged = dict(keep, n_roster=n, gp=gp, mpg_roster=round(tot_min / n, 2) if n else 0.0,
                          mpg=round(tot_min / gp, 1) if gp else 0.0, ppg=round(tot_pts / gp, 1) if gp else 0.0,
                          ppm=round((tot_pts + K_PPM * LG_PPM) / (tot_min + K_PPM), 3),
                          teams=sorted(set(o.get("teams", [o["team"]])) | {tri}))
            out[pid] = merged
    return out


def heat_minutes(heat: list[float] | None, from_minute: float, length: float = 48.0) -> float:
    """Expected minutes from `from_minute` to the end of regulation under a heat strip."""
    if not heat:
        return 0.0
    i = int(from_minute)
    if i >= 48:
        return 0.0
    part = (i + 1 - from_minute) * heat[i]
    return part + sum(heat[i + 1:48])
