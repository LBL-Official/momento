"""Continuous in-Q2 state (pre-MACHINE mandate section 16): the point-in-time basketball state at ANY legitimate cutoff
inside Q2, not only Q2 12:00. Predictive module: it reads the store's event rows of periods 1-2 only, admits an
event only when its feed wallclock + latency <= the decision time, and never reads labels.

Two ways to place a cutoff:
  game clock  `cutoff_clock_s` (Q2 remaining, e.g. 480 = Q2 8:00): the decision time T is the wallclock at which the
              game clock passed that point (first Q2 event with clock < cutoff); events are admitted when
              wallclock + latency <= T. With latency > 0 the most recent events may not be visible yet — the state
              reports which events were withheld (staleness), never back-dates them.
  wall clock  `decision_time` (ISO): admitted events = wallclock + latency <= decision_time.
Event time (the game clock / feed wallclock of the play) and receipt time (when a live consumer saw it) are different
things: historically only the event wallclock exists, so the latency is an explicit, documented assumption (default
45 s) and readiness.inq2 measures how sensitive the state is to it."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict

from ..store import db

STATE_VERSION = "q2-state-1.0.0"
DEFAULT_LATENCY_S = 45.0


def _ts(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def decision_time_at_clock(gid: str, cutoff_clock_s: float) -> dt.datetime | None:
    """Wallclock at which the Q2 game clock passed `cutoff_clock_s`: the first event after the crossing happened
    (clock_cross − clock_event) seconds of live play after it, so T = its wallclock minus that amount, bounded below by
    the wallclock of the last event at or before the crossing. The first post-cutoff event is therefore never admitted
    at zero latency."""
    a = db.q("""SELECT time_actual, clock_s FROM events WHERE gid = ? AND period = 2 AND clock_s < ? AND time_actual IS NOT NULL ORDER BY elapsed_s, order_number LIMIT 1""", [gid, cutoff_clock_s])
    if not a:
        return None
    t_after = _ts(a[0]["time_actual"])
    b = db.q("""SELECT time_actual FROM events WHERE gid = ? AND period <= 2 AND (period = 1 OR clock_s >= ?) AND time_actual IS NOT NULL ORDER BY period DESC, elapsed_s DESC, order_number DESC LIMIT 1""", [gid, cutoff_clock_s])
    t_before = _ts(b[0]["time_actual"]) if b else None
    if t_after is None:
        return None
    T = t_after - dt.timedelta(seconds=max(0.001, float(cutoff_clock_s) - float(a[0]["clock_s"])))
    if t_before is not None and T < t_before:
        T = t_before
    return T if T < t_after else t_after - dt.timedelta(milliseconds=1)


def state_at(gid: str, cutoff_clock_s: float | None = None, decision_time: dt.datetime | None = None, latency_s: float = DEFAULT_LATENCY_S) -> dict:
    g = db.q("SELECT gid, season, stype, home, away FROM games WHERE gid = ?", [gid])
    if not g:
        return {"gid": gid, "unsupported": True, "reason": "unknown game"}
    g = g[0]
    T = decision_time or (decision_time_at_clock(gid, cutoff_clock_s) if cutoff_clock_s is not None else None)
    if T is None:
        return {"gid": gid, "unsupported": True, "reason": "cutoff cannot be placed: no wallclock at that game clock"}
    lat = dt.timedelta(seconds=latency_s)
    ev = db.q("""SELECT action_number, period, clock_s, elapsed_s, team, pid, action_type, sub_type, descriptor, score_home, score_away, home_lineup, away_lineup, possession, time_actual
                 FROM events WHERE gid = ? AND period <= 2 ORDER BY period, elapsed_s, order_number, action_number""", [gid])
    admitted, withheld = [], []
    for e in ev:
        t = _ts(e["time_actual"])
        if t is None:
            (admitted if (cutoff_clock_s is not None and e["period"] == 1) else withheld).append(e)
            continue
        (admitted if t + lat <= T else withheld).append(e)
    q2_withheld = [e for e in withheld if e["period"] == 2 and (cutoff_clock_s is None or e["clock_s"] >= cutoff_clock_s)]
    last = admitted[-1] if admitted else None
    score = {"home": (last or {}).get("score_home") or 0, "away": (last or {}).get("score_away") or 0}
    for e in reversed(admitted):
        if e["score_home"] is not None:
            score = {"home": e["score_home"], "away": e["score_away"]}
            break
    fouls = defaultdict(int); team_fouls_q2 = {g["home"]: 0, g["away"]: 0}
    for e in admitted:
        if e["action_type"] == "foul" and e["pid"] and (e["sub_type"] or "") != "technical":
            fouls[int(e["pid"])] += 1
            if e["period"] == 2 and e["team"] in team_fouls_q2 and (e["sub_type"] or "") != "offensive":
                team_fouls_q2[e["team"]] += 1
    lineups = {"home": [int(p) for p in ((last or {}).get("home_lineup") or "").split("-") if p], "away": [int(p) for p in ((last or {}).get("away_lineup") or "").split("-") if p]}
    horizon_elapsed = float((last or {}).get("elapsed_s") or 0.0)
    q2_clock = float(last["clock_s"]) if (last and last["period"] == 2) else 720.0
    mins = defaultdict(float)
    for s in db.q("SELECT start_s, end_s, home_lineup, away_lineup FROM segments WHERE gid = ? AND period <= 2 AND start_s < ? ORDER BY start_s", [gid, horizon_elapsed]):
        a, b = s["start_s"], min(s["end_s"], horizon_elapsed)
        if b > a:
            for side in ("home_lineup", "away_lineup"):
                for p in (s[side] or "").split("-"):
                    if p:
                        mins[int(p)] += (b - a) / 60
    return {"schema": STATE_VERSION, "gid": gid, "season": g["season"], "home": g["home"], "away": g["away"], "decision_time": T.isoformat(), "latency_s": latency_s, "requested_clock_s": cutoff_clock_s,
            "observed_clock_s": q2_clock, "observed_period": (last or {}).get("period"), "score": score, "lineups": lineups, "possession": (last or {}).get("possession"), "player_fouls": {str(k): v for k, v in fouls.items()},
            "team_fouls_q2": team_fouls_q2, "bonus": {t: n >= 5 for t, n in team_fouls_q2.items()}, "minutes_so_far": {str(k): round(v, 2) for k, v in mins.items()},
            "n_admitted": len(admitted), "n_withheld_before_cutoff": len(q2_withheld), "stale_by_s": (q2_clock - cutoff_clock_s) if cutoff_clock_s is not None else None,
            "last_admitted_action": (last or {}).get("action_number"),
            "excluded": ["events with feed wallclock + latency after the decision time", "every event of periods 3-4", "box-score final fields", "Q2 labels"]}


def remaining_forecast(state: dict, q2_forecast: dict, q1_score: dict) -> dict:
    """Remaining-Q2 joint Gaussian from the frozen Q2 12:00 forecast scaled by the remaining fraction, plus what has
    already been observed in Q2. Baseline for continuous updating (the event kernel is the mechanism MACHINE will use)."""
    rem = max(0.0, min(720.0, state["observed_clock_s"])); f = rem / 720.0
    so_far_h = state["score"]["home"] - q1_score["home"]; so_far_a = state["score"]["away"] - q1_score["away"]
    mh, ma = q2_forecast["mu_home"] * f, q2_forecast["mu_away"] * f
    sh, sa = q2_forecast["sd_home"] * f ** 0.5, q2_forecast["sd_away"] * f ** 0.5
    return {"mu_home": so_far_h + mh, "mu_away": so_far_a + ma, "sd_home": max(sh, 0.3), "sd_away": max(sa, 0.3), "rho": q2_forecast["rho"], "remaining_fraction": f, "q2_so_far": {"home": so_far_h, "away": so_far_a}}
