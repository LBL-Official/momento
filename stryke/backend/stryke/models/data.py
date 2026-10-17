"""Model datasets from the store, with the observation time kept (game date) so chronological holdouts are honest."""
from __future__ import annotations

import numpy as np

from ..metrics.scope import Scope
from ..store import db

ZONES = ("ra", "paint", "mid_short", "mid_long", "corner3", "atb3")
ZIDX = {z: i for i, z in enumerate(ZONES)}
FAMILY = {"ra": "rim", "paint": "paint", "mid_short": "mid", "mid_long": "mid", "corner3": "three", "atb3": "three"}
FAMILIES = ("rim", "paint", "mid", "three")
MECH = ("jump", "layup", "pullup", "runner", "running", "floater", "dunk", "stepback", "fadeaway", "hook", "tip", "putback", "turnaround", "alley_oop")


def shots(scope: Scope) -> list[dict]:
    gw, gp = scope.require("shots").game_where("g")
    return db.q(f"""SELECT s.gid, g.date, s.pid, s.team, s.opp, s.zone, s.zone11, s.x, s.y, s.dist, s.angle, s.is3, s.made, s.pts, s.mech_class,
                           s.period, s.clock_s, s.elapsed_s, s.score_diff, s.off_lineup, s.def_lineup
                    FROM shots s JOIN games g USING (gid) WHERE {gw} AND s.dist IS NOT NULL ORDER BY g.date, s.gid, s.period, s.elapsed_s""", gp)


def possessions(scope: Scope) -> list[dict]:
    gw, gp = scope.require("possessions").game_where("g")
    return db.q(f"""SELECT p.gid, g.date, p.poss_idx, p.off, p.def, p.off_lineup, p.def_lineup, p.end_pid, p.period, p.start_s, p.end_s, p.score_diff_start, p.outcome, p.fga, p.fgm, p.fta, p.ftm, p.oreb, p.pts
                    FROM possessions p JOIN games g USING (gid)
                    WHERE {gw} AND p.end_pid IS NOT NULL AND length(p.off_lineup) > 0 AND list_contains(string_split(p.off_lineup, '-'), CAST(p.end_pid AS VARCHAR))
                    ORDER BY g.date, p.gid, p.poss_idx""", gp)


def defensive_indices(scope: Scope, date_before: str | None = None) -> dict[int, dict]:
    """Per defender (unnested from def_lineup): opponents' RA attempt share, RA FG%, three share and three FG% faced,
    shrunk toward league (kappa 300 attempts). Index = log ratio to league. Only shots before `date_before` when given."""
    gw, gp = scope.game_where("g")
    extra = ""
    if date_before:
        extra = " AND g.date < ?"
        gp = gp + [date_before]
    rows = db.q(f"""WITH sh AS (SELECT s.zone, s.made, s.is3, s.def_lineup FROM shots s JOIN games g USING (gid) WHERE {gw}{extra}),
                    u AS (SELECT UNNEST(string_split(def_lineup, '-')) d, zone, made, is3 FROM sh)
                    SELECT d, count(*) n, sum(CASE WHEN zone = 'ra' THEN 1 ELSE 0 END) ra, sum(CASE WHEN zone = 'ra' AND made THEN 1 ELSE 0 END) ra_made,
                           sum(is3::int) three, sum(CASE WHEN is3 AND made THEN 1 ELSE 0 END) three_made
                    FROM u WHERE d <> '' GROUP BY 1""", gp)
    N = sum(r["n"] for r in rows) or 1
    lg = {"ra_share": sum(r["ra"] for r in rows) / N, "ra_fg": (sum(r["ra_made"] for r in rows) / max(1, sum(r["ra"] for r in rows))),
          "three_share": sum(r["three"] for r in rows) / N, "three_fg": (sum(r["three_made"] for r in rows) / max(1, sum(r["three"] for r in rows)))}
    K = 300.0
    out: dict[int, dict] = {}
    for r in rows:
        n = r["n"]
        ra_share = (r["ra"] + K * lg["ra_share"]) / (n + K)
        ra_fg = (r["ra_made"] + K * lg["ra_fg"]) / (r["ra"] + K)
        th_share = (r["three"] + K * lg["three_share"]) / (n + K)
        th_fg = (r["three_made"] + K * lg["three_fg"]) / (r["three"] + K)
        out[int(r["d"])] = {"n": n, "rim": float(np.log(ra_share / lg["ra_share"]) + np.log(ra_fg / lg["ra_fg"])),
                            "three": float(np.log(th_share / lg["three_share"]) + np.log(th_fg / lg["three_fg"]))}
    out[-1] = {"n": 0, "rim": 0.0, "three": 0.0, "league": lg}  # sentinel with league rates
    return out


def lineup_index(lineup: str, idx: dict[int, dict], key: str) -> float:
    vals = [idx.get(int(p), {}).get(key, 0.0) for p in lineup.split("-") if p]
    return float(np.mean(vals)) if vals else 0.0


def player_usage_baseline(poss: list[dict]) -> dict[int, float]:
    """Observed possession-ending share per player over the training possessions (shrunk toward 0.2 with k=150)."""
    on: dict[int, int] = {}
    end: dict[int, int] = {}
    for p in poss:
        for q in p["off_lineup"].split("-"):
            qi = int(q)
            on[qi] = on.get(qi, 0) + 1
        end[p["end_pid"]] = end.get(p["end_pid"], 0) + 1
    return {pid: (end.get(pid, 0) + 150 * 0.2) / (n + 150) for pid, n in on.items()}


def split_dates(rows: list[dict], frac: float = 0.8) -> tuple[str, str]:
    """(last train date, first holdout date) so that ~frac of games are in train."""
    dates = sorted({str(r["date"]) for r in rows})
    if len(dates) < 5:
        return dates[-1] if dates else "", ""
    k = max(1, int(len(dates) * frac))
    return dates[k - 1], dates[k] if k < len(dates) else dates[-1]


def miss_zone_by_possession(scope: Scope) -> dict[tuple[str, int], str]:
    """Zone of the first missed FGA of each possession (for the offensive-rebound continuation model)."""
    gw, gp = scope.game_where("g")
    rows = db.q(f"""SELECT s.gid, s.poss_idx, arg_min(s.zone, s.elapsed_s) AS zone FROM shots s JOIN games g USING (gid)
                    WHERE {gw} AND NOT s.made AND s.poss_idx IS NOT NULL GROUP BY 1,2""", gp)
    return {(r["gid"], r["poss_idx"]): r["zone"] for r in rows}


def made_value_by_possession(scope: Scope) -> dict[tuple[str, int], int]:
    """Value (2 or 3) of the last made shot of each possession that ended with a made field goal."""
    gw, gp = scope.game_where("g")
    rows = db.q(f"""SELECT s.gid, s.poss_idx, arg_max(CASE WHEN s.is3 THEN 3 ELSE 2 END, s.elapsed_s) AS val FROM shots s JOIN games g USING (gid)
                    WHERE {gw} AND s.made AND s.poss_idx IS NOT NULL GROUP BY 1,2""", gp)
    return {(r["gid"], r["poss_idx"]): int(r["val"]) for r in rows}
