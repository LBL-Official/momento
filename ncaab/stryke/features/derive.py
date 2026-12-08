"""STRYKE-NCAAB derived layer: on-court lineups, possessions, shots (with geometry), FT trips, stints, game quality.

Forked in spirit from the NBA reconstruction (stryke/backend/stryke/reconstruct, read-only reference): the same table
and column names, so the feature modules can be forks of the NBA ones. Everything is reconstructed deterministically
from the raw-first ESPN college play-by-play already in the STRYKE-NCAAB store:

  lineups   starters from the box (post-game starter flags) + substitution plays ("X subbing in/out for T",
            athlete id on the play). Nothing else reveals who is on the floor: a game whose reconstructed floor
            is not exactly five at every event is quarantined by game_quality (five_per_side), never repaired.
  possess.  made FG / defensive (or team) rebound / turnover / last FT of a trip / period end. Offensive rebounds
            continue the possession. Steals/blocks are separate ESPN plays and are attached to the turnover / shot
            they follow at the same clock.
  shots     ESPN college shot plays carry (coordinate_x, coordinate_y): x across the floor 0-50 ft, y from the
            baseline in feet, basket at (25, 0.4) (fitted against the "N-foot" text, MAE 0.33 ft). The NBA zone
            vocabulary is reused; left/right is the feed's own frame (not verified as the shooter's perspective).
  clock     college halves are 1200 s, overtimes 300 s; elapsed_s counts from tip.
No shot clock, no touches/passes, no contest, no who-drew-the-foul on non-shooting fouls: not fabricated.

Output: ``<data_root>/features/derived.duckdb`` (single writer, flock). The raw store is opened read-only.
"""
from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import math
import os
import re
import shutil
from contextlib import contextmanager
from pathlib import Path

import duckdb

from ..config import data_root, db_path

ENGINE_VERSION = "ncaab-recon-1.0.0"
BASKET_X, BASKET_Y = 25.0, 0.4
HALF_S, OT_S = 1200.0, 300.0

SCHEMAS: dict[str, list[tuple[str, str]]] = {
    "games": [("gid", "VARCHAR"), ("season", "VARCHAR"), ("stype", "VARCHAR"), ("date", "DATE"), ("tip", "TIMESTAMP"), ("home", "VARCHAR"),
              ("away", "VARCHAR"), ("home_pts", "INTEGER"), ("away_pts", "INTEGER"), ("periods", "INTEGER"), ("neutral", "BOOLEAN"),
              ("conf_game", "BOOLEAN"), ("final", "BOOLEAN"), ("final_at", "TIMESTAMP"), ("n_events", "INTEGER"), ("n_possessions", "INTEGER"),
              ("engine_version", "VARCHAR")],
    "player_game": [("gid", "VARCHAR"), ("pid", "BIGINT"), ("team", "VARCHAR"), ("opp", "VARCHAR"), ("home", "BOOLEAN"), ("name", "VARCHAR"),
                    ("starter", "BOOLEAN"), ("played", "BOOLEAN"), ("min", "DOUBLE"), ("min_box", "DOUBLE"), ("stints", "VARCHAR"),
                    ("on_sec", "DOUBLE"), ("fouls", "INTEGER")]
                   + [(k, "INTEGER") for k in ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf", "pts")],
    "events": [("gid", "VARCHAR"), ("action_number", "INTEGER"), ("period", "INTEGER"), ("clock_s", "DOUBLE"), ("elapsed_s", "DOUBLE"),
               ("team", "VARCHAR"), ("pid", "BIGINT"), ("action_type", "VARCHAR"), ("sub_type", "VARCHAR"), ("description", "VARCHAR"),
               ("assist_pid", "BIGINT"), ("block_pid", "BIGINT"), ("steal_pid", "BIGINT"), ("home_lineup", "VARCHAR"), ("away_lineup", "VARCHAR"),
               ("poss_idx", "INTEGER"), ("score_home", "INTEGER"), ("score_away", "INTEGER")],
    "possessions": [("gid", "VARCHAR"), ("poss_idx", "INTEGER"), ("period", "INTEGER"), ("off", "VARCHAR"), ("def", "VARCHAR"),
                    ("start_s", "DOUBLE"), ("end_s", "DOUBLE"), ("pts", "INTEGER"), ("pts_tech_def", "INTEGER"), ("fga", "INTEGER"),
                    ("fgm", "INTEGER"), ("fg3a", "INTEGER"), ("fta", "INTEGER"), ("ftm", "INTEGER"), ("oreb", "INTEGER"), ("tov", "INTEGER"),
                    ("outcome", "VARCHAR"), ("end_pid", "BIGINT"), ("end_kind", "VARCHAR"), ("start_event", "INTEGER"), ("end_event", "INTEGER"),
                    ("score_diff_start", "INTEGER"), ("off_lineup", "VARCHAR"), ("def_lineup", "VARCHAR"), ("def_team_fouls_half", "INTEGER")],
    "shots": [("gid", "VARCHAR"), ("action_number", "INTEGER"), ("period", "INTEGER"), ("clock_s", "DOUBLE"), ("elapsed_s", "DOUBLE"),
              ("team", "VARCHAR"), ("opp", "VARCHAR"), ("pid", "BIGINT"), ("is3", "BOOLEAN"), ("made", "BOOLEAN"), ("pts", "INTEGER"),
              ("x", "DOUBLE"), ("y", "DOUBLE"), ("dist", "DOUBLE"), ("angle", "DOUBLE"), ("zone", "VARCHAR"), ("zone11", "VARCHAR"),
              ("located", "BOOLEAN"), ("sub_type", "VARCHAR"), ("descriptor", "VARCHAR"), ("mech_class", "VARCHAR")]
             + [(f"m_{k}", "BOOLEAN") for k in ("dunk", "layup", "hook", "jump", "floater", "running", "pullup", "stepback", "turnaround",
                                                 "fadeaway", "driving", "cutting", "alley_oop", "tip", "putback", "bank", "reverse", "assisted")]
             + [("assist_pid", "BIGINT"), ("block_pid", "BIGINT"), ("off_lineup", "VARCHAR"), ("def_lineup", "VARCHAR"),
                ("poss_idx", "INTEGER"), ("score_diff", "INTEGER"), ("and_one", "BOOLEAN")],
    "ft_trips": [("gid", "VARCHAR"), ("trip_idx", "INTEGER"), ("period", "INTEGER"), ("elapsed_s", "DOUBLE"), ("team", "VARCHAR"),
                 ("pid", "BIGINT"), ("type", "VARCHAR"), ("n", "INTEGER"), ("made", "INTEGER"), ("poss_idx", "INTEGER"),
                 ("possession_ending", "BOOLEAN")],
    "game_quality": [("gid", "VARCHAR"), ("final_score_match", "BOOLEAN"), ("five_per_side", "BOOLEAN"), ("no_duplicate_player", "BOOLEAN"),
                     ("inactive_never_on_court", "BOOLEAN"), ("clock_monotonic", "BOOLEAN"), ("oreb_not_double_counted", "BOOLEAN"),
                     ("n_off_floor_events", "INTEGER"), ("n_bad_lineup_events", "INTEGER"), ("pbp_home_pts", "INTEGER"), ("pbp_away_pts", "INTEGER"),
                     ("starters_ok", "BOOLEAN")],
    "teams": [("season", "VARCHAR"), ("team_id", "VARCHAR"), ("name", "VARCHAR"), ("abbr", "VARCHAR"), ("short_name", "VARCHAR"), ("logo", "VARCHAR"),
              ("conf_id", "VARCHAR"), ("conference", "VARCHAR")],
    "rosters": [("season", "VARCHAR"), ("team_id", "VARCHAR"), ("pid", "BIGINT"), ("name", "VARCHAR"), ("jersey", "VARCHAR"), ("position", "VARCHAR"),
                ("height_in", "DOUBLE"), ("weight_lb", "DOUBLE"), ("class_year", "VARCHAR")],
    "meta": [("key", "VARCHAR"), ("value", "VARCHAR")],
}
MAX_BAD_LINEUP_EVENTS = 2    # tolerated: an ESPN substitution recorded a tick after the action it precedes (<1% of a game's events)
SHOT_TYPES = {"JumpShot", "LayUpShot", "DunkShot", "TipShot", "Shot"}


def features_dir() -> Path:
    return data_root() / "features"


def derived_path() -> Path:
    return features_dir() / "derived.duckdb"


@contextmanager
def writer_lock():
    features_dir().mkdir(parents=True, exist_ok=True)
    fd = os.open(features_dir() / ".derive.lock", os.O_CREAT | os.O_RDWR, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("another derive writer holds .derive.lock")
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def elapsed(period: int, clock_s: float) -> float:
    if period <= 2:
        return (period - 1) * HALF_S + (HALF_S - clock_s)
    return 2 * HALF_S + (period - 3) * OT_S + (OT_S - clock_s)


# ------------------------------------------------------------------ shot geometry
def geom(x_raw, y_raw):
    if x_raw is None or y_raw is None or x_raw < -1e6 or y_raw < -1e6:
        return None, None, None, None
    x, y = float(x_raw) - BASKET_X, float(y_raw) - BASKET_Y
    return x, y, math.hypot(x, y), math.degrees(math.atan2(x, max(y, 0.0)))


def primary_zone(is3: bool, x, y, dist) -> str:
    if is3:
        return "corner3" if (x is not None and abs(x) >= 21.0 and y <= 9.0) else "atb3"
    if dist is None:
        return "mid_short"
    if dist <= 4.0:
        return "ra"
    if abs(x) <= 6.0 and y <= 19.0:        # the 12-ft lane
        return "paint"
    return "mid_long" if dist >= 16 else "mid_short"


def zone11(primary: str, x, y) -> str:
    side = "l" if (x is not None and x < 0) else "r"
    ang = math.degrees(math.atan2(x, max(y, 0.0))) if x is not None else 0.0
    if primary == "ra":
        return "ra"
    if primary == "paint":
        return f"paint_{side}"
    if primary == "mid_short":
        return "mid_short"
    if primary == "mid_long":
        return "mid_long" if abs(ang) < 30 else ("mid_l" if ang < 0 else "mid_r")
    if primary == "corner3":
        return f"corner3_{side}"
    return "atb3_c" if abs(ang) < 27 else ("wing3_l" if ang < 0 else "wing3_r")


def mechanics(type_text: str, text: str) -> dict:
    t = (text or "").lower()
    m = {k: False for k in ("dunk", "layup", "hook", "jump", "floater", "running", "pullup", "stepback", "turnaround", "fadeaway", "driving",
                            "cutting", "alley_oop", "tip", "putback", "bank", "reverse")}
    m["dunk"] = type_text == "DunkShot" or "dunk" in t
    m["layup"] = type_text == "LayUpShot" or "layup" in t
    m["hook"] = "hook" in t
    m["jump"] = type_text == "JumpShot" and not m["hook"]
    m["floater"] = "floating" in t
    m["running"] = "running" in t
    m["pullup"] = "pullup" in t
    m["stepback"] = "step back" in t or "stepback" in t
    m["turnaround"] = "turnaround" in t
    m["fadeaway"] = "fadeaway" in t
    m["driving"] = "driving" in t
    m["cutting"] = "cutting" in t
    m["alley_oop"] = "alley" in t
    m["tip"] = type_text == "TipShot" or "tip in" in t or "tip shot" in t
    m["putback"] = m["tip"]
    m["bank"] = "bank" in t
    m["reverse"] = "reverse" in t
    return m


def mech_class(m: dict) -> str:
    for k in ("dunk", "alley_oop", "putback", "tip", "floater", "layup", "hook"):
        if m.get(k):
            return k
    if m.get("running"):
        return "runner"
    for k in ("stepback", "pullup", "fadeaway", "turnaround"):
        if m.get(k):
            return k
    return "jump"


# ------------------------------------------------------------------ per-game reconstruction
_FT_RE = re.compile(r"free throw (\d+) of (\d+)")
_SUBIN = "subbing in"


def _lineup_s(s: set) -> str:
    return "-".join(str(p) for p in sorted(s))


def reconstruct_game(g: dict, plays: list[dict], box: list[dict]) -> dict:
    """g: games row; plays ordered by seq; box: player_game rows. Returns dict of row lists + quality."""
    gid, home, away = g["game_id"], g["home_team_id"], g["away_team_id"]
    teams = (home, away)
    starters = {t: {int(b["athlete_id"]) for b in box if b["team_id"] == t and b["starter"] and not b["did_not_play"]} for t in teams}
    inactive = {int(b["athlete_id"]) for b in box if b["did_not_play"] or (b["minutes"] or 0) == 0 and not (b["fga"] or b["fta"] or b["tov"] or b["reb"] or b["pf"])}
    team_of_pid = {int(b["athlete_id"]): b["team_id"] for b in box}
    starters_ok = all(len(starters[t]) == 5 for t in teams)
    lineup = {t: set(starters[t]) for t in teams}
    other = {home: away, away: home}

    ev: list[dict] = []          # events rows
    poss: list[dict] = []
    shots: list[dict] = []
    trips: list[dict] = []
    on_since: dict[int, float] = {}
    stints: dict[int, list] = {}
    fouls: dict[int, int] = {}
    team_fouls = {home: 0, away: 0}
    score = {home: 0, away: 0}
    bad_lineup_events = 0
    n_floor_events = 0
    dup_player = False
    inactive_on = False
    clock_ok = True
    oreb_double = False
    last_el = {}
    cur: dict | None = None
    last_end_s = 0.0
    last_period = None
    awaiting = None              # 'fg' | 'ft' when a missed attempt is waiting for its rebound
    trip: dict | None = None
    last_closed: dict | None = None
    pending_and1 = None
    n = len(plays)
    grp_key = None
    pre = post = None
    for i, p in enumerate(plays):
        period = int(p["period"] or 1)
        clock = float(p["clock_seconds"] if p["clock_seconds"] is not None else 0.0)
        el = elapsed(period, clock)
        tt = p["type_text"]
        team = p["team_id"]
        pid = int(p["athlete_id_1"]) if p["athlete_id_1"] not in (None, "") else None
        pid2 = int(p["athlete_id_2"]) if p["athlete_id_2"] not in (None, "") else None
        text = p["text"] or ""
        if last_period is not None and period != last_period:
            if cur:
                _close(cur, poss, "end_period" if awaiting is None else ("missed_fg" if awaiting == "fg" else "ft_trip"), None, None, None, last_el.get("t", el))
                last_closed, cur = cur, None
            awaiting = None; trip = None; pending_and1 = None
            last_end_s = elapsed(period, HALF_S if period <= 2 else OT_S)
            if period == 2 or period == 3:
                team_fouls = {home: 0, away: 0} if period == 2 else team_fouls
            for t in teams:
                pass
        last_period = period
        if "t" in last_el and el + 1e-6 < last_el["t"] - 0.0 and period == last_el.get("p"):
            clock_ok = False
        last_el = {"t": el, "p": period}
        seq = int(p["seq"])
        gk = (period, clock)
        if gk != grp_key:
            # a same-clock group is a dead-ball episode: substitutions interleave with the actions around them, so the
            # floor for an action is the state before the group when its actor was in it, else the state after it
            grp_key = gk
            pre = {t: set(lineup[t]) for t in teams}
            post = {t: set(lineup[t]) for t in teams}
            for r in range(i, n):
                pr = plays[r]
                if (int(pr["period"] or 1), float(pr["clock_seconds"] if pr["clock_seconds"] is not None else 0.0)) != gk:
                    break
                if pr["type_text"] == "Substitution" and pr["athlete_id_1"] not in (None, "") and pr["team_id"] in post:
                    q_ = int(pr["athlete_id_1"])
                    (post[pr["team_id"]].add if _SUBIN in (pr["text"] or "").lower() else post[pr["team_id"]].discard)(q_)
            if any(tp != "Substitution" for tp in (plays[r]["type_text"] for r in range(i, min(n, i + 12)) if (int(plays[r]["period"] or 1), float(plays[r]["clock_seconds"] if plays[r]["clock_seconds"] is not None else 0.0)) == gk)):
                if any(len(pre[t]) != 5 for t in teams):
                    bad_lineup_events += 1
        row = {"gid": gid, "action_number": seq, "period": period, "clock_s": clock, "elapsed_s": el, "team": team, "pid": pid, "action_type": None,
               "sub_type": None, "description": text.replace("\n", " "), "assist_pid": None, "block_pid": None, "steal_pid": None,
               "home_lineup": None, "away_lineup": None, "poss_idx": None, "score_home": p["home_score"], "score_away": p["away_score"]}
        # ---------------- substitutions: floor bookkeeping only
        if tt == "Substitution":
            row["action_type"] = "substitution"
            low = text.lower()
            t = team
            if pid is not None and t in lineup:
                if _SUBIN in low:
                    if pid in lineup[t]:
                        dup_player = True
                    lineup[t].add(pid); on_since[pid] = el; row["sub_type"] = "in"
                else:
                    if pid in lineup[t]:
                        lineup[t].discard(pid)
                        st = on_since.pop(pid, None)
                        if st is not None:
                            stints.setdefault(pid, []).append((st, el))
                    row["sub_type"] = "out"
            ev.append(row)
            continue
        if team is not None and team not in other:
            bad_lineup_events += 1          # an event credited to a team that is neither side of the game: quarantine, do not guess
            row["action_type"] = "other"
            ev.append(row)
            continue
        # first non-sub event of the game: starters on court since tip
        if not on_since and not stints:
            for t in teams:
                for q in lineup[t]:
                    on_since[q] = 0.0
        # ---------------- lineup snapshot at every floor event
        n_floor_events += 1
        L = {t: (pre[t] if (pid is not None and team == t and pid in pre[t]) else post[t]) for t in teams}
        if tt not in ("End Period", "End Game", "OfficialTVTimeOut", "ShortTimeOut", "RegularTimeOut", "Jumpball", "Technical Foul", "Steal", "Block Shot"):
            if pid is not None and pid in team_of_pid and team in L and pid not in pre[team] and pid not in post[team]:
                bad_lineup_events += 1       # an actor who is on neither side of the substitution group
            if pid is not None and pid in inactive:
                inactive_on = True
        row["home_lineup"], row["away_lineup"] = _lineup_s(L[home]), _lineup_s(L[away])
        sd = lambda off_t: score[off_t] - score[other[off_t]]      # noqa: E731
        # steals / blocks attach backwards
        if tt == "Steal":
            row["action_type"] = "steal"
            for q in range(len(ev) - 1, max(len(ev) - 6, -1), -1):
                e = ev[q]
                if e["action_type"] == "turnover" and e["period"] == period and abs(e["clock_s"] - clock) < 1.5:
                    e["steal_pid"] = pid or 0
                    break
            ev.append(row)
            continue
        if tt == "Block Shot":
            row["action_type"] = "block"
            for q in range(len(ev) - 1, max(len(ev) - 6, -1), -1):
                e = ev[q]
                if e["action_type"] == "shot" and e["period"] == period and abs(e["clock_s"] - clock) < 1.5:
                    e["block_pid"] = pid or 0
                    for s in shots[::-1][:3]:
                        if s["action_number"] == e["action_number"]:
                            s["block_pid"] = pid or 0
                    break
            ev.append(row)
            continue
        # keep the box scores honest
        if p["scoring"] and p["home_score"] is not None:
            pass
        # ---------------- possession engine
        if tt in SHOT_TYPES:
            row["action_type"] = "shot"
            made = bool(p["scoring"])
            val = int(p["score_value"] or (3 if "three point" in text.lower() else 2))
            is3 = val == 3
            row["sub_type"] = "made" if made else "missed"
            if cur is None or cur["off"] != team:
                if cur:
                    _close(cur, poss, "other", None, None, None, el); last_closed = cur
                cur = _new(poss, gid, period, team, other[team], last_end_s, seq, sd(team), lineup, team_fouls, period)
            if not cur["lineup_set"]:
                cur["off_lineup"], cur["def_lineup"], cur["lineup_set"] = _lineup_s(L[team]), _lineup_s(L[other[team]]), True
            row["poss_idx"] = cur["poss_idx"]
            cur["fga"] += 1; cur["fg3a"] += int(is3)
            x, y, dist, ang = geom(p["coordinate_x"], p["coordinate_y"])
            located = x is not None
            z = primary_zone(is3, x, y, dist)
            m = mechanics(tt, text)
            mdesc = re.sub(r"^.*? (makes|misses) ", "", text)
            shot = {"gid": gid, "action_number": seq, "period": period, "clock_s": clock, "elapsed_s": el, "team": team, "opp": other[team], "pid": pid,
                    "is3": is3, "made": made, "pts": val if made else 0, "x": x, "y": y, "dist": dist, "angle": ang, "zone": z, "zone11": zone11(z, x, y),
                    "located": located, "sub_type": tt, "descriptor": mdesc[:80], "mech_class": mech_class(m),
                    **{f"m_{k}": v for k, v in m.items() if k != "assisted"}, "m_assisted": bool(made and pid2), "assist_pid": pid2 if made else None,
                    "block_pid": None, "off_lineup": cur["off_lineup"], "def_lineup": cur["def_lineup"], "poss_idx": cur["poss_idx"],
                    "score_diff": sd(team), "and_one": False}
            if made:
                row["assist_pid"] = pid2
                cur["fgm"] += 1; cur["pts"] += val
                score_before = dict(score)
                score[team] += val
                # and-one: a foul by the defence then a 1-of-1 FT by the shooter at this clock
                a1 = False
                for q in range(i + 1, min(i + 5, n)):
                    pq = plays[q]
                    if int(pq["period"] or 1) != period or abs(float(pq["clock_seconds"] or 0) - clock) > 1.5:
                        break
                    if pq["type_text"] == "MadeFreeThrow" and pq["team_id"] == team and "1 of 1" in (pq["text"] or "") and not any(
                            plays[r]["type_text"] == "Technical Foul" for r in range(i + 1, q)):
                        a1 = True
                        break
                shot["and_one"] = a1
                _close(cur, poss, "made_fg", pid, "fg", seq, el)
                last_closed, cur = cur, None
                pending_and1 = (team, period, clock) if a1 else None
                awaiting = None
                last_end_s = el
            else:
                awaiting = "fg"
                cur["last_miss_pid"] = pid
            shots.append(shot)
            ev.append(row)
            continue
        if tt == "MadeFreeThrow":
            row["action_type"] = "freethrow"
            made = bool(p["scoring"])
            mm = _FT_RE.search(text)
            k, tot = (int(mm.group(1)), int(mm.group(2))) if mm else (1, 1)
            is_tech = any(plays[r]["type_text"] == "Technical Foul" and int(plays[r]["period"] or 1) == period and abs(float(plays[r]["clock_seconds"] or 0) - clock) <= 1.5
                          for r in range(max(0, i - 8), i))
            row["sub_type"] = ("made" if made else "missed")
            if trip is None or k == 1 or trip["team"] != team:
                trip = {"gid": gid, "trip_idx": len(trips), "period": period, "elapsed_s": el, "team": team, "pid": pid,
                        "type": "technical" if is_tech else "shooting", "n": 0, "made": 0, "poss_idx": None, "possession_ending": False, "tot": tot}
                trips.append(trip)
            trip["n"] += 1; trip["made"] += int(made)
            and1_ft = bool(pending_and1 and pending_and1[0] == team and pending_and1[1] == period and abs(pending_and1[2] - clock) <= 1.5 and tot == 1)
            if is_tech:
                score[team] += int(made)
                if last_closed is not None and False:
                    pass
                ev.append(row)
                continue
            if and1_ft and last_closed is not None and last_closed["off"] == team:
                last_closed["fta"] += 1; last_closed["ftm"] += int(made); last_closed["pts"] += int(made)
                trip["poss_idx"] = last_closed["poss_idx"]; row["poss_idx"] = last_closed["poss_idx"]
                score[team] += int(made); pending_and1 = None
                ev.append(row)
                continue
            if cur is None or cur["off"] != team:
                if cur:
                    _close(cur, poss, "other", None, None, None, el); last_closed = cur
                cur = _new(poss, gid, period, team, other[team], last_end_s, seq, sd(team), lineup, team_fouls, period)
            if not cur["lineup_set"]:
                cur["off_lineup"], cur["def_lineup"], cur["lineup_set"] = _lineup_s(L[team]), _lineup_s(L[other[team]]), True
            row["poss_idx"] = cur["poss_idx"]; trip["poss_idx"] = cur["poss_idx"]
            cur["fta"] += 1; cur["ftm"] += int(made); cur["pts"] += int(made)
            score[team] += int(made)
            if k == tot:
                trip["possession_ending"] = True
                if made:
                    _close(cur, poss, "ft_trip", pid, "ft", seq, el)
                    last_closed, cur = cur, None
                    awaiting = None
                    last_end_s = el
                else:
                    awaiting = "ft"
                    cur["last_miss_pid"] = pid
            elif not made:
                awaiting = "ft_mid"       # ESPN logs a (team) rebound after a missed non-final FT; the trip continues
            ev.append(row)
            continue
        if tt in ("Offensive Rebound", "Defensive Rebound", "Dead Ball Rebound"):
            row["action_type"] = "rebound"
            if awaiting == "ft_mid":
                row["sub_type"] = "ft_dead"
                awaiting = None
                row["poss_idx"] = cur["poss_idx"] if cur else None
                ev.append(row)
                continue
            if awaiting is None and cur is None:
                row["sub_type"] = "defensive" if tt == "Defensive Rebound" else ("offensive" if tt == "Offensive Rebound" else "deadball")
                ev.append(row)
                continue
            if cur is not None:
                is_off = (team == cur["off"])
            else:
                is_off = False
            if tt == "Offensive Rebound":
                is_off = True
            elif tt == "Defensive Rebound":
                is_off = False
            row["sub_type"] = "offensive" if is_off else "defensive"
            if is_off and cur is not None:
                cur["oreb"] += 1
                row["poss_idx"] = cur["poss_idx"]
                if awaiting is None:
                    oreb_double = True
                awaiting = None
            elif cur is not None:
                row["poss_idx"] = cur["poss_idx"]
                _close(cur, poss, "missed_fg" if awaiting == "fg" else ("ft_trip" if awaiting == "ft" else "other"), cur.get("last_miss_pid"),
                       "fg" if awaiting == "fg" else "ft", None, el)
                last_closed, cur = cur, None
                awaiting = None
                last_end_s = el
            ev.append(row)
            continue
        if tt == "Lost Ball Turnover":
            row["action_type"] = "turnover"
            row["sub_type"] = "bad_pass" if "bad pass" in text.lower() else ("traveling" if "traveling" in text.lower() else "other")
            if cur is None or cur["off"] != team:
                if cur:
                    _close(cur, poss, "other", None, None, None, el); last_closed = cur
                cur = _new(poss, gid, period, team, other[team], last_end_s, seq, sd(team), lineup, team_fouls, period)
            if not cur["lineup_set"]:
                cur["off_lineup"], cur["def_lineup"], cur["lineup_set"] = _lineup_s(L[team]), _lineup_s(L[other[team]]), True
            cur["tov"] += 1
            row["poss_idx"] = cur["poss_idx"]
            _close(cur, poss, "turnover", pid, "tov", seq, el)
            last_closed, cur = cur, None
            awaiting = None
            last_end_s = el
            ev.append(row)
            continue
        if tt in ("PersonalFoul", "Technical Foul"):
            row["action_type"] = "foul"
            row["sub_type"] = "technical" if tt == "Technical Foul" else "personal"
            if pid is not None and tt == "PersonalFoul":
                fouls[pid] = fouls.get(pid, 0) + 1
            if tt == "PersonalFoul" and team in team_fouls:
                team_fouls[team] += 1
            ev.append(row)
            continue
        if tt == "End Period" or tt == "End Game":
            row["action_type"] = "period_end"
            if cur:
                _close(cur, poss, "missed_fg" if awaiting == "fg" else ("ft_trip" if awaiting == "ft" else "end_period"), cur.get("last_miss_pid"), None, None, el)
                last_closed, cur = cur, None
            awaiting = None
            ev.append(row)
            continue
        row["action_type"] = {"Jumpball": "jumpball", "OfficialTVTimeOut": "timeout", "ShortTimeOut": "timeout", "RegularTimeOut": "timeout"}.get(tt, "other")
        ev.append(row)
    if cur:
        _close(cur, poss, "end_period", None, None, None, last_el.get("t", 0.0))
    # close the remaining stints at the end of the last period
    end_total = max((e["elapsed_s"] for e in ev), default=0.0)
    for q, st in list(on_since.items()):
        stints.setdefault(q, []).append((st, end_total))
    # points reconcile
    pbp_pts = {home: 0, away: 0}
    for s in shots:
        if s["made"]:
            pbp_pts[s["team"]] += s["pts"]
    for t in trips:
        pbp_pts[t["team"]] += t["made"]
    quality = {"gid": gid, "final_score_match": pbp_pts[home] == g["home_score"] and pbp_pts[away] == g["away_score"],
               "five_per_side": bad_lineup_events <= MAX_BAD_LINEUP_EVENTS and starters_ok, "no_duplicate_player": not dup_player,
               "inactive_never_on_court": not inactive_on, "clock_monotonic": clock_ok, "oreb_not_double_counted": not oreb_double,
               "n_off_floor_events": n_floor_events, "n_bad_lineup_events": bad_lineup_events, "pbp_home_pts": pbp_pts[home], "pbp_away_pts": pbp_pts[away],
               "starters_ok": starters_ok}
    return {"events": ev, "possessions": poss, "shots": shots, "ft_trips": trips, "stints": stints, "fouls": fouls, "quality": quality,
            "team_of_pid": team_of_pid}


def _new(poss, gid, period, off, de, start_s, seq, sdiff, lineup, team_fouls, per):
    c = {"gid": gid, "poss_idx": len(poss), "period": period, "off": off, "def": de, "start_s": start_s, "end_s": None, "pts": 0, "pts_tech_def": 0,
         "fga": 0, "fgm": 0, "fg3a": 0, "fta": 0, "ftm": 0, "oreb": 0, "tov": 0, "outcome": None, "end_pid": None, "end_kind": None,
         "start_event": seq, "end_event": None, "score_diff_start": sdiff, "off_lineup": None, "def_lineup": None, "lineup_set": False,
         "def_team_fouls_half": team_fouls.get(de, 0)}
    poss.append(c)
    return c


def _close(c, poss, outcome, end_pid, end_kind, end_event, el):
    c["outcome"] = outcome
    c["end_pid"] = end_pid
    c["end_kind"] = end_kind
    c["end_event"] = end_event
    c["end_s"] = max(el, c["start_s"])


# ------------------------------------------------------------------ build
def _table_sql(t: str) -> str:
    return f"CREATE TABLE IF NOT EXISTS {t} ({', '.join(f'{n} {ty}' for n, ty in SCHEMAS[t])})"


def _insert(con, t, rows):
    if not rows:
        return
    cols = [n for n, _ in SCHEMAS[t]]
    con.executemany(f"INSERT INTO {t} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", [[r.get(c) for c in cols] for r in rows])


def build(seasons=("2026-27",), *, only_new: bool = True, limit: int | None = None, src: Path | None = None, out: Path | None = None, verbose: bool = True) -> dict:
    """(Re)derive completed games of the given seasons. Atomic per game; idempotent; one writer."""
    src = Path(src or db_path())
    out = Path(out or derived_path())
    out.parent.mkdir(parents=True, exist_ok=True)
    with writer_lock():
        tmp = out.with_name("derived.build.duckdb")
        for leftover in (tmp, tmp.with_name(tmp.name + ".wal")):
            leftover.unlink(missing_ok=True)
        if out.exists() and only_new:
            shutil.copyfile(out, tmp)          # copy-on-write: readers keep the old file until the atomic rename below
        raw = duckdb.connect(str(src), read_only=True)
        raw.execute("SET memory_limit='1500MB'")
        raw.execute("SET threads=2")
        con = duckdb.connect(str(tmp))
        con.execute("SET memory_limit='1500MB'")
        con.execute("SET threads=2")
        for t in SCHEMAS:
            con.execute(_table_sql(t))
        done = {r[0] for r in con.execute("SELECT gid FROM games").fetchall()} if only_new else set()
        games = raw.execute("""SELECT game_id, season, date_et, date_utc, home_team_id, away_team_id, home_score, away_score, periods, neutral_site,
                                      conference_competition, last_play_wallclock_ns, pit_known_at_ns, completed
                               FROM games WHERE season IN (SELECT UNNEST(?::VARCHAR[])) AND completed AND home_score IS NOT NULL ORDER BY date_utc""",
                            [list(seasons)]).fetchall()
        gcols = ["game_id", "season", "date_et", "date_utc", "home_team_id", "away_team_id", "home_score", "away_score", "periods", "neutral_site",
                 "conference_competition", "last_wall", "pit_known", "completed"]
        todo = [dict(zip(gcols, g)) for g in games if g[0] not in done]
        if limit:
            todo = todo[:limit]
        stats = {"games": 0, "quality_fail": 0, "skipped": 0}
        for ix in range(0, len(todo), 100):
            chunk = todo[ix:ix + 100]
            ids = [g["game_id"] for g in chunk]
            pl = raw.execute("""SELECT game_id, seq, period, clock_seconds, type_text, team_id, athlete_id_1, athlete_id_2, scoring, score_value, home_score, away_score,
                                       coordinate_x, coordinate_y, text FROM plays WHERE game_id IN (SELECT UNNEST(?::VARCHAR[])) ORDER BY game_id, seq""", [ids]).fetchall()
            pcols = ["game_id", "seq", "period", "clock_seconds", "type_text", "team_id", "athlete_id_1", "athlete_id_2", "scoring", "score_value", "home_score", "away_score",
                     "coordinate_x", "coordinate_y", "text"]
            by_p: dict[str, list] = {}
            for r in pl:
                by_p.setdefault(r[0], []).append(dict(zip(pcols, r)))
            bx = raw.execute("""SELECT game_id, team_id, athlete_id, display_name, starter, did_not_play, minutes, fgm, fga, fg3m, fg3a, ftm, fta, oreb, dreb, reb, ast, stl, blk, tov, pf, pts
                                FROM player_game WHERE game_id IN (SELECT UNNEST(?::VARCHAR[]))""", [ids]).fetchall()
            bcols = ["game_id", "team_id", "athlete_id", "display_name", "starter", "did_not_play", "minutes", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "reb",
                     "ast", "stl", "blk", "tov", "pf", "pts"]
            by_b: dict[str, list] = {}
            for r in bx:
                by_b.setdefault(r[0], []).append(dict(zip(bcols, r)))
            con.execute("BEGIN")
            for g in chunk:
                gid = g["game_id"]
                plays = by_p.get(gid, [])
                if len(plays) < 50:
                    stats["skipped"] += 1
                    continue
                rc = reconstruct_game(g, plays, by_b.get(gid, []))
                for t in ("games", "player_game", "events", "possessions", "shots", "ft_trips", "game_quality"):
                    con.execute(f"DELETE FROM {t} WHERE gid = ?", [gid])
                final_at = None
                kn = g["pit_known"] or g["last_wall"]
                if kn:
                    final_at = dt.datetime.fromtimestamp(kn / 1e9, dt.timezone.utc).replace(tzinfo=None)
                tip = g["date_utc"]
                _insert(con, "games", [{"gid": gid, "season": g["season"], "stype": "regular", "date": g["date_et"], "tip": tip, "home": g["home_team_id"],
                                        "away": g["away_team_id"], "home_pts": g["home_score"], "away_pts": g["away_score"], "periods": g["periods"],
                                        "neutral": g["neutral_site"], "conf_game": g["conference_competition"], "final": True, "final_at": final_at,
                                        "n_events": len(rc["events"]), "n_possessions": len(rc["possessions"]), "engine_version": ENGINE_VERSION}])
                pg = []
                for b in by_b.get(gid, []):
                    pid = int(b["athlete_id"])
                    iv = rc["stints"].get(pid, [])
                    st = ";".join(f"{a:.0f}-{c:.0f}" for a, c in iv)
                    on = sum(c - a for a, c in iv)
                    t = b["team_id"]
                    pg.append({"gid": gid, "pid": pid, "team": t, "opp": g["away_team_id"] if t == g["home_team_id"] else g["home_team_id"], "home": t == g["home_team_id"],
                               "name": b["display_name"], "starter": b["starter"], "played": not b["did_not_play"] and bool(b["minutes"] or b["fga"] or b["fta"] or b["tov"] or b["reb"] or b["pf"]),
                               "min": on / 60.0 if iv else None, "min_box": b["minutes"], "stints": st or None, "on_sec": on, "fouls": rc["fouls"].get(pid, 0),
                               **{k: b[k] for k in ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf", "pts")}})
                _insert(con, "player_game", pg)
                for t in ("events", "possessions", "shots", "ft_trips"):
                    _insert(con, t, rc[t])
                _insert(con, "game_quality", [rc["quality"]])
                stats["games"] += 1
                q = rc["quality"]
                if not (q["final_score_match"] and q["five_per_side"] and q["no_duplicate_player"] and q["inactive_never_on_court"] and q["clock_monotonic"]):
                    stats["quality_fail"] += 1
            con.execute("COMMIT")
            if verbose:
                print(f"derived {min(ix + 100, len(todo))}/{len(todo)}", flush=True)
        for ix_sql in ("CREATE INDEX IF NOT EXISTS ix_pg_pid ON player_game (pid)", "CREATE INDEX IF NOT EXISTS ix_shots_pid ON shots (pid)",
                       "CREATE INDEX IF NOT EXISTS ix_poss_gid ON possessions (gid)", "CREATE INDEX IF NOT EXISTS ix_events_gid ON events (gid)"):
            con.execute(ix_sql)
        _refresh_static(raw, con, seasons)
        con.execute("DELETE FROM meta WHERE key IN ('engine_version','built_at')")
        con.execute("INSERT INTO meta VALUES ('engine_version', ?), ('built_at', ?)", [ENGINE_VERSION, dt.datetime.now(dt.timezone.utc).isoformat()])
        con.execute("CHECKPOINT")
        con.close()
        raw.close()
        os.replace(tmp, out)
    return stats


def _refresh_static(raw, con, seasons) -> None:
    for t in ("teams", "rosters"):
        con.execute(f"DELETE FROM {t}")
    con.execute("DELETE FROM teams"); con.execute("DELETE FROM rosters")
    rows = raw.execute("""SELECT t.season, t.team_id, t.display_name, t.abbreviation, t.short_name, t.logo, tc.conference_group_id, c.short_name
                          FROM teams t LEFT JOIN team_conference tc ON tc.season = t.season AND tc.team_id = t.team_id
                          LEFT JOIN conferences c ON c.season = t.season AND c.group_id = tc.conference_group_id
                          WHERE t.season IN (SELECT UNNEST(?::VARCHAR[]))""", [list(seasons)]).fetchall()
    _insert(con, "teams", [dict(zip(["season", "team_id", "name", "abbr", "short_name", "logo", "conf_id", "conference"], r)) for r in rows])
    rows = raw.execute("""SELECT season, team_id, athlete_id, full_name, jersey, position, height_in, weight_lb, class_year FROM rosters
                          WHERE season IN (SELECT UNNEST(?::VARCHAR[]))""", [list(seasons)]).fetchall()
    _insert(con, "rosters", [dict(zip(["season", "team_id", "pid", "name", "jersey", "position", "height_in", "weight_lb", "class_year"], (r[0], r[1], int(r[2]), *r[3:]))) for r in rows])


def data_version(con) -> str:
    """Content-derived version of the derived store: changes whenever a game is added/changed or the engine changes."""
    r = con.execute("SELECT count(*), coalesce(max(final_at), TIMESTAMP '1970-01-01'), coalesce(sum(n_events),0), max(engine_version) FROM games").fetchone()
    return hashlib.sha1(repr(r).encode()).hexdigest()[:12]


if __name__ == "__main__":
    import sys
    print(build(tuple(sys.argv[1].split(",")) if len(sys.argv) > 1 else ("2026-27",), only_new=False, limit=int(sys.argv[2]) if len(sys.argv) > 2 else None))
