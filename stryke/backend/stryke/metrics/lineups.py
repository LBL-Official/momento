"""Five-man lineup splits and on/off from the segment grain (both lineups constant). Possessions per segment come
from the feed's possession changes; points from the running score. No causal claim: on/off is a description."""
from __future__ import annotations

from ..store import db
from . import formulas as f
from .scope import Scope


def team_lineups(scope: Scope, team: str, min_poss: int = 0, limit: int = 60) -> list[dict]:
    gw, gp = scope.game_where("g")
    rows = db.q(f"""
        SELECT lineup, sum(sec) sec, sum(pts_f) pts_f, sum(pts_a) pts_a, sum(poss_f) poss_f, sum(poss_a) poss_a, count(DISTINCT gid) games
        FROM (
          SELECT s.gid, CASE WHEN g.home = ? THEN s.home_lineup ELSE s.away_lineup END lineup, s.end_s - s.start_s sec,
                 CASE WHEN g.home = ? THEN s.home_pts ELSE s.away_pts END pts_f, CASE WHEN g.home = ? THEN s.away_pts ELSE s.home_pts END pts_a,
                 CASE WHEN g.home = ? THEN s.home_poss ELSE s.away_poss END poss_f, CASE WHEN g.home = ? THEN s.away_poss ELSE s.home_poss END poss_a
          FROM segments s JOIN games g USING (gid) WHERE {gw} AND (g.home = ? OR g.away = ?) AND s.home_n = 5 AND s.away_n = 5)
        GROUP BY 1 HAVING sum(poss_f) >= ? ORDER BY sec DESC LIMIT ?""", [team] * 5 + gp + [team, team, min_poss, limit])
    return [_lineup_row(r) for r in rows]


def _lineup_row(r: dict) -> dict:
    mins = (r["sec"] or 0) / 60
    return {"lineup": r["lineup"], "pids": [int(x) for x in r["lineup"].split("-") if x], "min": round(mins, 1), "games": r.get("games"),
            "pts_f": r["pts_f"], "pts_a": r["pts_a"], "poss_f": r["poss_f"], "poss_a": r["poss_a"],
            "ortg": f.rating(r["pts_f"], r["poss_f"]), "drtg": f.rating(r["pts_a"], r["poss_a"]),
            "net": f.delta(f.rating(r["pts_f"], r["poss_f"]), f.rating(r["pts_a"], r["poss_a"])), "pace": f.pace(r["poss_f"], mins),
            "ppp": f.div(r["pts_f"], r["poss_f"])}


def player_lineups(scope: Scope, pid: int, team: str, limit: int = 25) -> list[dict]:
    gw, gp = scope.game_where("g")
    rows = db.q(f"""
        SELECT lineup, sum(sec) sec, sum(pts_f) pts_f, sum(pts_a) pts_a, sum(poss_f) poss_f, sum(poss_a) poss_a, count(DISTINCT gid) games
        FROM (
          SELECT s.gid, CASE WHEN g.home = ? THEN s.home_lineup ELSE s.away_lineup END lineup, s.end_s - s.start_s sec,
                 CASE WHEN g.home = ? THEN s.home_pts ELSE s.away_pts END pts_f, CASE WHEN g.home = ? THEN s.away_pts ELSE s.home_pts END pts_a,
                 CASE WHEN g.home = ? THEN s.home_poss ELSE s.away_poss END poss_f, CASE WHEN g.home = ? THEN s.away_poss ELSE s.home_poss END poss_a
          FROM segments s JOIN games g USING (gid) WHERE {gw} AND (g.home = ? OR g.away = ?) AND s.home_n = 5 AND s.away_n = 5)
        WHERE list_contains(string_split(lineup, '-'), ?) GROUP BY 1 ORDER BY sec DESC LIMIT ?""",
                [team] * 5 + gp + [team, team, str(pid), limit])
    return [_lineup_row(r) for r in rows]


def teammate_on_off(scope: Scope, pid: int, team: str, limit: int = 14) -> list[dict]:
    """The player's own usage and team net rating with / without each teammate (segments where he is on court)."""
    gw, gp = scope.game_where("g")
    rows = db.q(f"""
        WITH seg AS (
          SELECT s.gid, CASE WHEN g.home = ? THEN s.home_lineup ELSE s.away_lineup END lineup, s.end_s - s.start_s sec,
                 CASE WHEN g.home = ? THEN s.home_pts ELSE s.away_pts END pts_f, CASE WHEN g.home = ? THEN s.away_pts ELSE s.home_pts END pts_a,
                 CASE WHEN g.home = ? THEN s.home_poss ELSE s.away_poss END poss_f, CASE WHEN g.home = ? THEN s.away_poss ELSE s.home_poss END poss_a,
                 s.seg_idx
          FROM segments s JOIN games g USING (gid) WHERE {gw} AND (g.home = ? OR g.away = ?) AND s.home_n = 5 AND s.away_n = 5
            AND list_contains(string_split(CASE WHEN g.home = ? THEN s.home_lineup ELSE s.away_lineup END, '-'), ?)),
        mates AS (SELECT seg.*, UNNEST(string_split(lineup, '-')) mate FROM seg),
        usage AS (
          SELECT e.gid, e.seg_idx, sum(CASE WHEN e.pid = ? AND e.action_type IN ('2pt','3pt') THEN 1 ELSE 0 END) fga,
                 sum(CASE WHEN e.pid = ? AND e.action_type = 'freethrow' THEN 1 ELSE 0 END) fta,
                 sum(CASE WHEN e.pid = ? AND e.action_type = 'turnover' THEN 1 ELSE 0 END) tov,
                 sum(CASE WHEN e.team = ? AND e.action_type IN ('2pt','3pt') THEN 1 ELSE 0 END) t_fga,
                 sum(CASE WHEN e.team = ? AND e.action_type = 'freethrow' THEN 1 ELSE 0 END) t_fta,
                 sum(CASE WHEN e.team = ? AND e.action_type = 'turnover' THEN 1 ELSE 0 END) t_tov
          FROM events e WHERE e.gid IN (SELECT DISTINCT gid FROM seg) GROUP BY 1,2)
        SELECT m.mate, sum(m.sec) sec, sum(m.pts_f) pts_f, sum(m.pts_a) pts_a, sum(m.poss_f) poss_f, sum(m.poss_a) poss_a,
               sum(u.fga) fga, sum(u.fta) fta, sum(u.tov) tov, sum(u.t_fga) t_fga, sum(u.t_fta) t_fta, sum(u.t_tov) t_tov
        FROM mates m LEFT JOIN usage u ON u.gid = m.gid AND u.seg_idx = m.seg_idx GROUP BY 1 ORDER BY sec DESC""",
                [team] * 5 + gp + [team, team, team, str(pid), pid, pid, pid, team, team, team])
    total = next((r for r in rows if r["mate"] == str(pid)), None)
    out = []
    for r in rows:
        if r["mate"] == str(pid):
            continue
        with_ = {"min": round((r["sec"] or 0) / 60, 1), "net": f.delta(f.rating(r["pts_f"], r["poss_f"]), f.rating(r["pts_a"], r["poss_a"])),
                 "usg": f.usg_pct(r["fga"], r["fta"], r["tov"], r["t_fga"], r["t_fta"], r["t_tov"]), "poss": r["poss_f"]}
        wo = None
        if total:
            d = {k: (total[k] or 0) - (r[k] or 0) for k in ("sec", "pts_f", "pts_a", "poss_f", "poss_a", "fga", "fta", "tov", "t_fga", "t_fta", "t_tov")}
            wo = {"min": round(d["sec"] / 60, 1), "net": f.delta(f.rating(d["pts_f"], d["poss_f"]), f.rating(d["pts_a"], d["poss_a"])),
                  "usg": f.usg_pct(d["fga"], d["fta"], d["tov"], d["t_fga"], d["t_fta"], d["t_tov"]), "poss": d["poss_f"]}
        out.append({"pid": int(r["mate"]), "with": with_, "without": wo})
    out.sort(key=lambda x: -x["with"]["min"])
    return out[:limit]


def player_on_segments_usage(scope: Scope, pid: int, team: str) -> dict:
    """Possession-level usage: share of on-court team possessions the player ended (independent of the 0.44 estimate)."""
    gw, gp = scope.game_where("g")
    r = db.q(f"""SELECT count(*) n, sum(CASE WHEN p.end_pid = ? THEN 1 ELSE 0 END) ended,
                        sum(CASE WHEN p.end_pid = ? AND p.outcome = 'turnover' THEN 1 ELSE 0 END) tov_ended,
                        sum(CASE WHEN p.end_pid = ? AND p.outcome IN ('made_fg','missed_fg') THEN 1 ELSE 0 END) fga_ended,
                        sum(CASE WHEN p.end_pid = ? AND p.outcome = 'ft_trip' THEN 1 ELSE 0 END) ft_ended,
                        sum(CASE WHEN p.end_pid = ? THEN p.pts ELSE 0 END) pts_when_ended
                 FROM possessions p JOIN games g USING (gid) WHERE {gw} AND p.off = ? AND list_contains(string_split(p.off_lineup, '-'), ?)""",
                [pid, pid, pid, pid, pid] + gp + [team, str(pid)])[0]
    return {"on_poss": r["n"], "ended": r["ended"], "poss_usg": f.share(r["ended"], r["n"]), "tov_ended": r["tov_ended"], "fga_ended": r["fga_ended"],
            "ft_ended": r["ft_ended"], "ppp_when_ended": f.div(r["pts_when_ended"], r["ended"])}
