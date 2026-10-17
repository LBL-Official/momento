"""Realized post-cutoff rotation facts for training / evaluation ONLY (Tier D). Written to rotation_labels; never
joined into feature or snapshot tables (tests/test_rotation_leakage.py enforces the schema separation)."""
from __future__ import annotations

from collections import defaultdict

from ..availability import store as AS
from ..store import db

LABEL_VERSION = "labels-1.0.1"   # 1.0.1: zero-length segments are ignored (ESPN logs break substitutions as events at Q2 0:00, which left the Q1-closing five as a 0 s first segment: the opener and "entered" labels were wrong for 2015-16 → 2018-19)
Q2_START, Q2_END = 720.0, 1440.0


def q2_facts(gid: str) -> dict:
    """Per team: Q2-opening five, per-player Q2 minutes / entered / first entry / exits, and game minutes."""
    g = db.q("SELECT home, away FROM games WHERE gid = ?", [gid])[0]
    segs = db.q("SELECT start_s, end_s, period, home_lineup, away_lineup FROM segments WHERE gid = ? AND period = 2 ORDER BY start_s", [gid])
    out = {}
    for side, team in (("home", g["home"]), ("away", g["away"])):
        mins = defaultdict(float); first = {}; exits = defaultdict(int); prev_on = None; opener = None
        for s in segs:
            if s["end_s"] <= s["start_s"]:
                continue   # zero-length segment (break substitutions logged at 0:00): nobody played in it
            on = [int(p) for p in (s[f"{side}_lineup"] or "").split("-") if p]
            if opener is None and on:
                opener = sorted(on)
            for p in on:
                mins[p] += (s["end_s"] - s["start_s"]) / 60
                first.setdefault(p, s["start_s"])
            if prev_on is not None:
                for p in prev_on:
                    if p not in on:
                        exits[p] += 1
            prev_on = on
        gm = {int(r["pid"]): float(r["min"] or 0) for r in db.q("SELECT pid, min FROM player_game WHERE gid = ? AND team = ?", [gid, team])}
        out[team] = {"q2_open_lineup": "-".join(str(p) for p in (opener or [])), "players": {str(p): {"q2_minutes": round(mins[p], 2), "q2_entered": True, "q2_first_entry_s": first[p], "q2_exits": exits[p], "game_minutes": gm.get(p), "q2_opener": p in (opener or [])} for p in mins}
                     | {str(p): {"q2_minutes": 0.0, "q2_entered": False, "q2_first_entry_s": None, "q2_exits": 0, "game_minutes": gm.get(p), "q2_opener": False} for p in gm if p not in mins}}
    return out


def store_labels(gid: str) -> int:
    facts = q2_facts(gid)
    rows = []
    for team, d in facts.items():
        for pid, v in d["players"].items():
            rows.append({"gid": gid, "team": team, "pid": int(pid), "q2_opener": v["q2_opener"], "q2_minutes": v["q2_minutes"], "q2_entered": v["q2_entered"], "q2_first_entry_s": v["q2_first_entry_s"], "q2_exits": v["q2_exits"],
                         "game_minutes": v["game_minutes"], "q2_open_lineup": d["q2_open_lineup"], "label_version": LABEL_VERSION, "created_at": AS.now()})
    AS.delete_where("rotation_labels", "gid = ?", [gid])
    return AS.insert_rows("rotation_labels", rows)


def q1_participants(season: str, stype: str) -> set[tuple[str, int]]:
    """(gid, pid) pairs that appeared in a Q1 segment lineup of a final game — the realized label for the pregame
    availability calibration (evaluation only; read after forecasts are scored, never as an input)."""
    rows = db.q("""SELECT DISTINCT gid, TRY_CAST(pid_s AS BIGINT) AS pid FROM (
                     SELECT s.gid, UNNEST(string_split(s.home_lineup || '-' || s.away_lineup, '-')) AS pid_s
                     FROM segments s JOIN games g USING (gid) WHERE g.season = ? AND g.stype = ? AND g.final AND s.period = 1 AND s.end_s > s.start_s) t
                   WHERE TRY_CAST(pid_s AS BIGINT) IS NOT NULL""", [season, stype])
    return {(r["gid"], int(r["pid"])) for r in rows if r["pid"] is not None}
