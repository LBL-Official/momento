"""Possession reconstruction from STRYKE-NCAAB play-by-play (ESPN men's college), for the V1 model fit.

Turns one game's ordered plays into (a) per-team box rows in the shape `estimation.fit` consumes and (b) possession
durations by terminal outcome (fga / ft_trip / turnover), measured on the GAME clock between consecutive terminal
events inside a period (stoppages do not count; they do not in the kernel either).

Possession definition (matches the kernel's terminal distribution `t` = (fga, ft_trip, turnover), model.py):
  * made field goal                                  -> terminal `fga` (and-one FT "1 of 1" at the same clock is NOT a trip)
  * missed field goal + defensive (or opponent team) rebound, or the period ends -> terminal `fga`
  * missed field goal + offensive (or own-team) rebound -> continuation (`oreb_cont`), possession goes on
  * free-throw trip = first FT of an n>=2 sequence      -> terminal `ft_trip` (v0: trips are terminal; an offensive
    rebound of a missed last FT starts a NEW possession, mirroring the kernel's v0 simplification)
  * turnover (ESPN "Lost Ball Turnover")              -> terminal `turnover`
Technical FTs and and-ones ("1 of 1") are counted separately (`ft1of1`, `and1`) and never start a possession.
Known noise (declared, not corrected): ESPN event order can be off by a play; team deadball rebounds after a missed
shot are credited by team id; a possession cut by the buzzer after a missed shot is closed at the shot's clock.
"""
from __future__ import annotations

import re

SHOT_TYPES = {"JumpShot", "LayUpShot", "DunkShot", "TipShot", "Shot"}
FT_RE = re.compile(r"free throw (\d) of (\d)")
OT_START = 300.0
REG_START = 1200.0


def parse_game(plays: list[dict], home_id: str, away_id: str) -> dict:
    """`plays`: ordered dicts with period, clock_seconds, type_text, team_id, scoring, score_value, shooting, text.
    Returns {"teams": {team_id: counts}, "poss": [(team_id, outcome, duration_s, period)], "last": {...}}."""
    cnt = {t: dict(fg2a=0, fg2m=0, fg3a=0, fg3m=0, fta=0, ftm=0, ft_trips=0, tov=0, oreb_cont=0, and1=0, ft1of1=0,
                   trips3=0, poss=0, term_fga=0, made_fg=0, ft_miss_oreb=0, pf=0, tov_foul=0) for t in (home_id, away_id)}
    poss: list[tuple] = []
    ext: list[dict] = []                 # per-possession STATE at its start (period, clock, home margin, defence team fouls) for state-effect fits
    tf = {home_id: 0, away_id: 0}        # team fouls in the current half (reset at the half, carried into OT: NCAA rule)
    score = [0, 0]                       # latest (home, away) score seen
    st = {"clock": REG_START, "margin": 0, "fouls": dict(tf)}
    start = REG_START
    trip_ref = None
    cur_period = 1
    pending = None            # ("fgmiss", team, clock) | ("ftmiss", team, final: bool) | ("madefg", team, clock)
    pend_clock = None

    def close(team, outcome, clock, period):
        nonlocal start, st
        d = start - clock
        if d < 0:
            d = 0.0
        poss.append((team, outcome, float(d), period))
        opp = away_id if team == home_id else home_id
        ext.append({"team": team, "outcome": outcome, "dur": float(d), "period": period, "start_clock": st["clock"],
                    "margin_off": (st["margin"] if team == home_id else -st["margin"]), "def_fouls": st["fouls"][opp], "off_fouls": st["fouls"][team]})
        st = {"clock": clock, "margin": score[0] - score[1], "fouls": dict(tf)}
        cnt[team]["poss"] += 1
        if outcome == "fga":
            cnt[team]["term_fga"] += 1
        start = clock

    for p in plays:
        per, clk, tt, tm = p["period"], p["clock_seconds"], p["type_text"], p["team_id"]
        if per is None or clk is None:
            continue
        if per != cur_period:
            # buzzer: a missed shot still pending at the period end closes as a terminal fga
            if pending and pending[0] == "fgmiss":
                close(pending[1], "fga", pending[2], cur_period)
            pending = None
            cur_period = per
            start = REG_START if per <= 2 else OT_START
            if per == 2:
                tf = {home_id: 0, away_id: 0}
            st = {"clock": start, "margin": score[0] - score[1], "fouls": dict(tf)}
        if p.get("home_score") is not None and p.get("away_score") is not None:
            score[0], score[1] = int(p["home_score"]), int(p["away_score"])
        if tm not in cnt and tt not in ("Dead Ball Rebound",):
            if tt in SHOT_TYPES or tt in ("MadeFreeThrow", "Lost Ball Turnover", "Offensive Rebound", "Defensive Rebound"):
                continue                      # an unknown team id: skip the play rather than guess
        if tt in SHOT_TYPES and p.get("shooting") and tm in cnt:
            # a new shot closes a still-pending missed shot only through a rebound; a shot without one is event-order noise
            made = bool(p.get("scoring"))
            val = p.get("score_value") or 0
            c = cnt[tm]
            if val == 3:
                c["fg3a"] += 1
                c["fg3m"] += int(made)
            else:
                c["fg2a"] += 1
                c["fg2m"] += int(made)
            if made:
                c["made_fg"] += 1
                close(tm, "fga", clk, per)
                pending = ("madefg", tm, clk)
            else:
                pending = ("fgmiss", tm, clk)
        elif tt == "MadeFreeThrow" and tm in cnt:
            m = FT_RE.search(p.get("text") or "")
            k, n = (int(m.group(1)), int(m.group(2))) if m else (1, 2)
            made = bool(p.get("scoring"))
            c = cnt[tm]
            c["fta"] += 1
            c["ftm"] += int(made)
            if n == 1:
                c["ft1of1"] += 1
                if pending and pending[0] == "madefg" and pending[1] == tm and pending[2] == clk:
                    c["and1"] += 1
                pending = ("ftmiss", tm, True) if not made else None
            else:
                if k == 1:
                    c["ft_trips"] += 1
                    if n == 3:
                        c["trips3"] += 1
                    close(tm, "ft_trip", clk, per)
                    trip_ref = ext[-1]; trip_ref["fta"] = 0; trip_ref["ftm"] = 0
                if trip_ref is not None and trip_ref["team"] == tm:
                    trip_ref["fta"] += 1; trip_ref["ftm"] += int(made)
                pending = ("ftmiss", tm, k == n) if not made else None
        elif tt == "PersonalFoul" and tm in cnt:
            cnt[tm]["pf"] += 1                  # fouls COMMITTED by this team (counts offensive fouls too)
            tf[tm] += 1
        elif tt == "Lost Ball Turnover" and tm in cnt:
            cnt[tm]["tov"] += 1
            if "foul" in (p.get("text") or "").lower():
                cnt[tm]["tov_foul"] += 1
            close(tm, "turnover", clk, per)
            pending = None
        elif tt in ("Offensive Rebound", "Defensive Rebound", "Dead Ball Rebound"):
            if pending and pending[0] == "fgmiss":
                shooter = pending[1]
                same = (tm == shooter) if tt != "Defensive Rebound" else False
                if tt == "Offensive Rebound":
                    same = tm == shooter
                if same:
                    cnt[shooter]["oreb_cont"] += 1
                else:
                    close(shooter, "fga", clk, per)
            elif pending and pending[0] == "ftmiss" and pending[2] and tt == "Offensive Rebound" and tm == pending[1]:
                cnt[tm]["ft_miss_oreb"] += 1
            pending = None
        # all other plays (subs, fouls, timeouts, steals, blocks, jump balls, challenges) do not move the state
    if pending and pending[0] == "fgmiss":
        close(pending[1], "fga", pending[2], cur_period)
    return {"teams": cnt, "poss": poss, "poss_ext": ext}
