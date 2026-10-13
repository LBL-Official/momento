"""NBA liveData boxscore + play-by-play -> one normalized game record (schema 2).

Stable ids: the NBA gameId, personId and team tricode (teamId kept too). Everything per player is in one dict:

    box        official boxscore line (None when no boxscore was available: then `pbp` is the only source)
    pbp        the same counting stats counted from the play-by-play (cross-check / fallback)
    min, pts, pf   minutes (from the rebuilt stints), points, fouls
    stints     on-court intervals [start, end] in elapsed game seconds
    on         on-court accumulators: seconds, and the team's (t) and opponent's (o) counting stats while he was
               on court: fgm fga fg3m fg3a ftm fta oreb dreb tov pts. On-court possessions, on/off, usage, AST%,
               REB% are all derived from these.
    q_min / q_pts   minutes and points per period
    clutch     last 5 minutes of the 4th quarter or OT with the margin within 5: seconds, points, on-court +/-

Per team: the same counting stats, possessions (FGA + 0.44 FTA - OREB + TOV), the starting five, bench points,
points per period. Lineups: every 5-man unit's seconds, points for / against and counting stats for / against.

Who is on court at the start of a period is not in the feed. It is inferred: a player whose first appearance in
the period is anything other than a sub-in started the period; if fewer than five are found, the end-of-previous-
period five who were not subbed in fill the gap (`inferred_gaps`). Rebuilt minutes are checked against the
boxscore (`check`): on 41 games checked the largest difference was 0.01 min.
"""
from __future__ import annotations

import re

from .core import season_of, stype_of

SCHEMA = 2
REG = 720
OT = 300
STATS = ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "tov", "pts")
OWN = ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf", "pts")
_SKIP = {"substitution", "timeout", "period", "game", "instantreplay", "stoppage", "memo", "ejection"}
_EXTRA_IDS = ("assistPersonId", "blockPersonId", "stealPersonId", "foulDrawnPersonId",
              "jumpBallWonPersonId", "jumpBallLostPersonId")
BOX_MAP = {"fgm": "fieldGoalsMade", "fga": "fieldGoalsAttempted", "fg3m": "threePointersMade",
           "fg3a": "threePointersAttempted", "ftm": "freeThrowsMade", "fta": "freeThrowsAttempted",
           "oreb": "reboundsOffensive", "dreb": "reboundsDefensive", "ast": "assists", "stl": "steals",
           "blk": "blocks", "tov": "turnovers", "pf": "foulsPersonal", "pts": "points"}


def clock_s(c: str | None) -> float:
    """'PT11M48.00S' -> 708.0 seconds left in the period."""
    if not c:
        return 0.0
    m = re.match(r"PT(?:(\d+)M)?(?:([\d.]+)S)?", c)
    return (int(m.group(1) or 0) * 60 + float(m.group(2) or 0)) if m else 0.0


def period_start(p: int) -> int:
    return REG * min(p - 1, 4) + OT * max(0, p - 5)


def period_len(p: int) -> int:
    return REG if p <= 4 else OT


def elapsed(p: int, clock: str | None) -> float:
    return period_start(p) + period_len(p) - clock_s(clock)


def minutes_of(iso: str | None) -> float:
    return round(clock_s(iso) / 60, 2) if iso else 0.0


def _technical(a: dict) -> bool:
    return a.get("actionType") == "foul" and "technical" in (a.get("subType") or "").lower()


def _z():
    return {k: 0 for k in STATS}


def _box_players(box: dict | None) -> dict:
    out = {}
    if not box:
        return out
    for side in ("homeTeam", "awayTeam"):
        t = box[side]
        for p in t.get("players", []):
            s = p.get("statistics", {})
            out[p["personId"]] = {
                "name": p.get("name"), "nameI": p.get("nameI"), "team": t["teamTricode"], "pos": p.get("position"),
                "jersey": p.get("jerseyNum"), "starter": p.get("starter") == "1", "status": p.get("status"),
                "played": p.get("played") == "1", "dnp": p.get("notPlayingReason"),
                "dnp_desc": p.get("notPlayingDescription"), "oncourt": p.get("oncourt") == "1",
                "min_box": minutes_of(s.get("minutes")),
                "box": {**{k: s.get(v) for k, v in BOX_MAP.items()}, "pm": s.get("plusMinusPoints"),
                        "min": minutes_of(s.get("minutes"))} if s else None,
            }
    return out


def build(gid: str, actions: list[dict], box: dict | None = None, meta: dict | None = None) -> dict:
    """One game -> record. `meta` (date, teams) is required when no boxscore is given."""
    meta = dict(meta or {})
    if box:
        meta.update(date=box.get("gameEt", "")[:10] or meta.get("date"),
                    home=box["homeTeam"]["teamTricode"], away=box["awayTeam"]["teamTricode"],
                    home_id=box["homeTeam"]["teamId"], away_id=box["awayTeam"]["teamId"],
                    status=box.get("gameStatus"), tip=box.get("gameTimeUTC"))
    bp = _box_players(box)
    pteam: dict[int, str] = {pid: v["team"] for pid, v in bp.items()}
    names: dict[int, str] = {pid: v["nameI"] for pid, v in bp.items()}
    for a in actions:
        if a.get("personId") and a.get("teamTricode"):
            pteam.setdefault(a["personId"], a["teamTricode"])
            if a.get("playerNameI"):
                names.setdefault(a["personId"], a["playerNameI"])
    home, away = meta.get("home"), meta.get("away")
    if not home:
        raise ValueError(f"{gid}: no boxscore and no meta home/away")
    opp = {home: away, away: home}

    periods = sorted({a["period"] for a in actions if a.get("period")}) or [1]
    by_period: dict[int, list[dict]] = {p: [] for p in periods}
    for a in actions:
        if a.get("period") in by_period:
            by_period[a["period"]].append(a)

    starters = {pid for pid, v in bp.items() if v["starter"]}
    pids = set(pteam)
    P = {pid: {"stints": [], "own": {k: 0 for k in OWN}, "on_t": _z(), "on_o": _z(), "on_sec": 0.0,
               "q_sec": {}, "q_pts": {}, "cl_sec": 0.0, "cl_pts": 0, "cl_pf": 0, "cl_pa": 0} for pid in pids}
    team = {tri: dict(_z(), ast=0, stl=0, blk=0, pf=0, q_pts={}) for tri in (home, away)}
    lineups: dict[str, dict] = {home: {}, away: {}}
    on: dict[str, set] = {home: set(), away: set()}
    open_at: dict[int, float] = {}
    sh = sa = 0
    first_five: dict[str, list] = {}
    inferred_gaps = 0

    def lu(tri):
        k = "-".join(str(x) for x in sorted(on[tri]))
        d = lineups[tri].get(k)
        if d is None:
            d = lineups[tri][k] = {"sec": 0.0, "f": _z(), "a": _z()}
        return d

    def bump(tri, k, n=1):
        team[tri][k] += n
        for pid in on[tri]:
            P[pid]["on_t"][k] += n
        for pid in on[opp[tri]]:
            P[pid]["on_o"][k] += n
        if len(on[tri]) == 5:
            lu(tri)["f"][k] += n
        if len(on[opp[tri]]) == 5:
            lu(opp[tri])["a"][k] += n

    def stop(pid, t):
        s = open_at.pop(pid, None)
        if s is not None and t > s:
            P[pid]["stints"].append([round(s, 1), round(t, 1)])

    def tick(t_from, t_to, period):
        dt = t_to - t_from
        if dt <= 0:
            return
        clutch = (period >= 5 or t_from >= 2580) and abs(sh - sa) <= 5
        for tri in (home, away):
            for pid in on[tri]:
                x = P[pid]
                x["on_sec"] += dt
                x["q_sec"][period] = x["q_sec"].get(period, 0.0) + dt
                if clutch:
                    x["cl_sec"] += dt
            if len(on[tri]) == 5:
                lu(tri)["sec"] += dt

    prev_end: dict[str, list] = {home: [], away: []}
    last_t = 0.0
    for p in periods:
        acts = by_period[p]
        t0 = period_start(p)
        first: dict[int, str] = {}
        for a in acts:
            if a.get("actionType") == "substitution":
                pid = a.get("personId")
                if pid and pid not in first:
                    first[pid] = "in" if a.get("subType") == "in" else "out"
                continue
            if a.get("actionType") in _SKIP or _technical(a):
                continue
            for pid in [a.get("personId")] + [a.get(k) for k in _EXTRA_IDS]:
                if pid and pid in pteam and pid not in first:
                    first[pid] = "act"
        for tri in (home, away):
            if p == 1 and starters:
                five = [pid for pid in starters if pteam.get(pid) == tri]
            else:
                five = [pid for pid, how in first.items() if how != "in" and pteam.get(pid) == tri]
                if len(five) < 5:
                    for pid in prev_end[tri]:
                        if len(five) >= 5:
                            break
                        if pid not in five and first.get(pid) != "in":
                            five.append(pid)
                            inferred_gaps += 1
                five = five[:5]
            on[tri] = set(five)
            for pid in five:
                open_at[pid] = t0
            if p == 1:
                first_five[tri] = sorted(five)
        last_t = t0
        for a in acts:
            t = elapsed(p, a.get("clock"))
            tick(last_t, t, p)
            last_t = max(last_t, t)
            at, tri = a.get("actionType"), a.get("teamTricode")
            pid = a.get("personId")
            if at == "substitution" and pid:
                tri = pteam.get(pid, tri)
                if tri not in on:
                    continue
                if a.get("subType") == "in":
                    on[tri].add(pid)
                    open_at[pid] = t
                else:
                    on[tri].discard(pid)
                    stop(pid, t)
                continue
            own = P[pid]["own"] if pid in P else None
            if tri in team:
                made = a.get("shotResult") == "Made"
                if at in ("2pt", "3pt"):
                    bump(tri, "fga")
                    if own is not None:
                        own["fga"] += 1
                    if at == "3pt":
                        bump(tri, "fg3a")
                        if own is not None:
                            own["fg3a"] += 1
                    if made:
                        bump(tri, "fgm")
                        if at == "3pt":
                            bump(tri, "fg3m")
                        if own is not None:
                            own["fgm"] += 1
                            own["fg3m"] += at == "3pt"
                            own["pts"] += 3 if at == "3pt" else 2
                            P[pid]["q_pts"][p] = P[pid]["q_pts"].get(p, 0) + (3 if at == "3pt" else 2)
                        ap = a.get("assistPersonId")
                        if ap in P:
                            P[ap]["own"]["ast"] += 1
                            team[tri]["ast"] += 1
                elif at == "freethrow":
                    bump(tri, "fta")
                    if own is not None:
                        own["fta"] += 1
                    if made:
                        bump(tri, "ftm")
                        if own is not None:
                            own["ftm"] += 1
                            own["pts"] += 1
                            P[pid]["q_pts"][p] = P[pid]["q_pts"].get(p, 0) + 1
                elif at == "rebound" and own is not None:   # player rebounds only: team / dead-ball rebounds
                    k = "oreb" if a.get("subType") == "offensive" else "dreb"   # are not possessions
                    bump(tri, k)
                    own[k] += 1
                elif at == "turnover":
                    bump(tri, "tov")
                    if own is not None:
                        own["tov"] += 1
                elif at == "steal" and own is not None:
                    own["stl"] += 1
                    team[tri]["stl"] += 1
                elif at == "block" and own is not None:
                    own["blk"] += 1
                    team[tri]["blk"] += 1
                elif at == "foul" and own is not None and not _technical(a):
                    own["pf"] += 1
                    team[tri]["pf"] += 1
            try:
                nh, na = int(a.get("scoreHome") or sh), int(a.get("scoreAway") or sa)
            except ValueError:
                nh, na = sh, sa
            dh, da = nh - sh, na - sa
            if dh or da:
                clutch = (p >= 5 or t >= 2580) and abs(sh - sa) <= 5
                for tri_, d_ in ((home, dh), (away, da)):
                    if d_:
                        bump(tri_, "pts", d_)
                        team[tri_]["q_pts"][p] = team[tri_]["q_pts"].get(p, 0) + d_
                if clutch:
                    for tri_, f_, a_ in ((home, dh, da), (away, da, dh)):
                        for q in on[tri_]:
                            P[q]["cl_pf"] += f_
                            P[q]["cl_pa"] += a_
                    if own is not None and pid in on.get(tri, ()):
                        P[pid]["cl_pts"] += dh if tri == home else da
                sh, sa = nh, na
        game_over = box is None or meta.get("status") == 3 or p != periods[-1]
        t_end = period_start(p) + period_len(p)
        if not game_over and acts and acts[-1].get("clock"):
            t_end = elapsed(p, acts[-1]["clock"])
        tick(last_t, t_end, p)
        prev_end = {tri: sorted(on[tri]) for tri in (home, away)}
        if game_over:
            for pid in list(open_at):
                stop(pid, t_end)

    for tri in team:
        t = team[tri]
        t["poss"] = round(t["fga"] + 0.44 * t["fta"] - t["oreb"] + t["tov"], 1)
        t["starters"] = [str(x) for x in first_five.get(tri, [])]
        t["q_pts"] = [t["q_pts"].get(p, 0) for p in periods]
    players = {}
    for pid in pids | set(bp):
        x = P.get(pid) or {"stints": [], "own": {k: 0 for k in OWN}, "on_t": _z(), "on_o": _z(), "on_sec": 0.0,
                            "q_sec": {}, "q_pts": {}, "cl_sec": 0.0, "cl_pts": 0, "cl_pf": 0, "cl_pa": 0}
        b = bp.get(pid, {})
        sec = sum(e - s for s, e in x["stints"])
        tri = pteam.get(pid) or b.get("team")
        rec = {
            "name": b.get("name") or names.get(pid), "nameI": b.get("nameI") or names.get(pid), "team": tri,
            "pos": b.get("pos"), "jersey": b.get("jersey"),
            "starter": str(pid) in (team.get(tri) or {}).get("starters", []) if tri in team else bool(b.get("starter")),
            "min": round(sec / 60, 2), "pts": (b.get("box") or {}).get("pts", x["own"]["pts"]) if b.get("box") else x["own"]["pts"],
            "pf": (b.get("box") or {}).get("pf", x["own"]["pf"]) if b.get("box") else x["own"]["pf"],
            "on_pf": x["on_t"]["pts"], "on_pa": x["on_o"]["pts"], "stints": x["stints"],
            "dnp": b.get("dnp"), "dnp_desc": b.get("dnp_desc"), "status": b.get("status"),
            "box": b.get("box"), "pbp": x["own"],
            "on": {"sec": round(x["on_sec"], 1), "t": x["on_t"], "o": x["on_o"]},
            "q_min": [round(x["q_sec"].get(p, 0.0) / 60, 2) for p in periods],
            "q_pts": [x["q_pts"].get(p, 0) for p in periods],
            "clutch": {"sec": round(x["cl_sec"], 1), "pts": x["cl_pts"], "pf": x["cl_pf"], "pa": x["cl_pa"]},
        }
        if not box or meta.get("status") != 3:
            rec["pts"], rec["pf"] = x["own"]["pts"], x["own"]["pf"]   # live: the box lags; the pbp is the count so far
        if pid in open_at:
            rec["open"] = round(open_at[pid], 1)
        if b:
            rec["min_box"] = b["min_box"]
        players[str(pid)] = rec
    check = None
    if bp:
        diffs = [abs(v["min"] - v["min_box"]) for v in players.values() if "min_box" in v and v["min_box"] > 0]
        pts_d = [abs(v["box"]["pts"] - v["pbp"]["pts"]) for v in players.values() if v.get("box") and v["box"].get("pts") is not None]
        check = {"players": len(diffs), "max_min_diff": round(max(diffs), 2) if diffs else 0,
                 "n_off_by_1min": sum(d > 1 for d in diffs), "max_pts_diff_box_vs_pbp": max(pts_d) if pts_d else 0}
    last_p = periods[-1]
    lus = {tri: {k: {"sec": round(v["sec"], 1), "f": v["f"], "a": v["a"]} for k, v in d.items() if v["sec"] > 0 or any(v["f"].values())}
           for tri, d in lineups.items()}
    return {
        "schema": SCHEMA, "gid": gid, "season": season_of(gid), "stype": stype_of(gid), "date": meta.get("date"),
        "tip": meta.get("tip"), "home": home, "away": away, "home_id": meta.get("home_id"), "away_id": meta.get("away_id"),
        "status": meta.get("status"), "periods": last_p, "length_s": period_start(last_p) + period_len(last_p),
        "team": team, "players": players, "lineups": lus, "inferred_gaps": inferred_gaps, "check": check,
        "source": {"box": "nba liveData boxscore" if box else None, "pbp": "nba liveData playbyplay"},
    }


def live_state(box: dict) -> dict:
    """Live game state from the boxscore: clock, score, on-court five, fouls, timeouts, bonus."""
    p = box.get("period") or 0
    out = {"status": box.get("gameStatus"), "status_text": box.get("gameStatusText"), "period": p,
           "clock": box.get("gameClock"), "clock_s": clock_s(box.get("gameClock")),
           "elapsed_s": elapsed(p, box.get("gameClock")) if p else 0.0, "teams": {}}
    for side in ("homeTeam", "awayTeam"):
        t = box[side]
        out["teams"][t["teamTricode"]] = {
            "side": "home" if side == "homeTeam" else "away", "score": t.get("score"),
            "timeouts": t.get("timeoutsRemaining"), "bonus": t.get("inBonus") == "1",
            "oncourt": [pl["personId"] for pl in t.get("players", []) if pl.get("oncourt") == "1"],
        }
    return out
