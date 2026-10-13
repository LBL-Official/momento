"""Live rotation read: who is on court, minutes vs the usual minutes by this point of the game, foul trouble,
and deviations from the normal rotation, flagged as alerts.

Input is the game record rebuilt from the play-by-play so far (parse.build on a live game leaves on-court
players with an `open` stint) plus each team's profile. "Usual by now" is the player's heat strip summed from
tip to the current regulation minute (share of his roster games on court in each minute), scaled by
expected / full-strength minutes when teammates are out.

Alert rules (each is a plain threshold, shown with its numbers):
    foul trouble     Q1 >= 2 fouls, Q2 >= 3, Q3 >= 4, Q4/OT >= 5 (6 = fouled out)
    under            a starter / rotation player >= 6 min below his usual by now (after minute 10)
    over             any player >= 6 min above his usual by now
    early hook       a starter on the bench in a minute where his heat is >= 0.80 (first half, Q3)
    deep bench in    a player averaging < 8 min per roster game (the larger of this basis and last season) on court while the margin is < 15
    unused           a player averaging >= 15 min per roster game with 0 minutes after minute 18
    out              a player averaging >= 15 min not in the game's active list (inactive / out)
Minutes / early-hook alerts need a heat strip from >= 3 games. Garbage time (Q4, margin >= 20) is labelled and the minutes alerts are muted then.
"""
from __future__ import annotations

FOUL_LIMIT = {1: 2, 2: 3, 3: 4}


def foul_trouble(pf: int, period: int) -> str | None:
    if pf >= 6:
        return "fouled out"
    lim = FOUL_LIMIT.get(period, 5)
    return f"{pf} fouls in {'Q' + str(period) if period <= 4 else 'OT'}" if pf >= lim else None


def usual_by(heat: list | None, minute: float) -> float | None:
    if not heat:
        return None
    m = min(48.0, minute)
    i = int(m)
    return sum(heat[:i]) + (m - i) * (heat[i] if i < 48 else 0)


def player_now(rec_p: dict, now_el: float) -> tuple[float, bool]:
    """Minutes so far and on-court flag from a live record's stints."""
    sec = sum(e - s for s, e in rec_p.get("stints") or [])
    on = "open" in rec_p
    if on:
        sec += max(0.0, now_el - rec_p["open"])
    return sec / 60, on


def analyze(tri: str, rec: dict, now_el: float, period: int, margin: int, prof_players: dict,
            exp: dict, inactive: set[str] = frozenset()) -> dict:
    """-> {rows: [...], oncourt: [pid...], alerts: [...]} for one team. `margin` is from this team's view."""
    minute = now_el / 60
    garbage = period >= 4 and abs(margin) >= 20
    rows, alerts, oncourt = [], [], []
    seen = set()
    for pid, rp in rec["players"].items():
        if rp.get("team") != tri:
            continue
        seen.add(pid)
        mins, on = player_now(rp, now_el)
        prof = prof_players.get(pid) or {}
        e, full = exp.get(pid, (0.0, 0.0))
        u = usual_by(prof.get("heat"), minute)
        if u is not None and full:
            u *= e / full if full else 1
        name = rp.get("nameI") or prof.get("nameI") or pid
        mpg = prof.get("mpg_ref", prof.get("mpg_roster", 0.0))
        solid = (prof.get("heat_n") or 0) >= 3       # heat from fewer than 3 games is too thin to flag against
        row = {"pid": pid, "name": name, "min": round(mins, 1), "on": on, "pf": rp.get("pf", 0), "pts": rp.get("pts", 0),
               "usual_now": None if u is None else round(u, 1), "delta": None if u is None else round(mins - u, 1),
               "mpg_roster": mpg, "exp_min": e}
        rows.append(row)
        if on:
            oncourt.append(pid)
        ft = foul_trouble(row["pf"], period)
        if ft:
            row["foul_trouble"] = ft
            if mpg >= 10 or on:
                alerts.append({"kind": "fouls", "pid": pid, "text": f"{name}: {ft}" + (" (on court)" if on else "")})
        if garbage:
            continue
        starterish = prof.get("start_rate", 0) >= 0.5
        if u is not None and minute >= 10 and solid:
            d = mins - u
            if d <= -6 and (starterish or mpg >= 15) and pid not in inactive:
                alerts.append({"kind": "under", "pid": pid, "text": f"{name}: {mins:.1f} min, usual {u:.1f} by now ({d:+.1f})"})
            elif d >= 6:
                alerts.append({"kind": "over", "pid": pid, "text": f"{name}: {mins:.1f} min, usual {u:.1f} by now ({d:+.1f})"})
        heat = prof.get("heat")
        mi = int(min(47, minute))
        if heat and solid and starterish and not on and heat[mi] >= 0.8 and (period <= 3) and not ft:
            alerts.append({"kind": "early hook", "pid": pid,
                           "text": f"{name} on the bench in minute {mi + 1} (on court there in {heat[mi]:.0%} of games)"})
        if on and prof and mpg < 8 and abs(margin) < 15:
            alerts.append({"kind": "deep bench in", "pid": pid,
                           "text": f"{name} on court (averages {mpg:.1f} min per game)"})
        if mpg >= 15 and mins == 0 and not on and minute >= 18 and pid not in inactive:
            alerts.append({"kind": "unused", "pid": pid, "text": f"{name}: 0 min after minute {int(minute)} (averages {mpg:.1f})"})
    for pid in inactive:
        prof = prof_players.get(pid) or {}
        m = prof.get("mpg_ref", prof.get("mpg_roster", 0))
        if m >= 15:
            alerts.append({"kind": "out", "pid": pid, "text": f"{prof.get('nameI') or pid} out (averages {m:.1f} min)"})
    rows.sort(key=lambda r: (not r["on"], -r["min"]))
    return {"rows": rows, "oncourt": oncourt, "alerts": alerts, "garbage": garbage}
