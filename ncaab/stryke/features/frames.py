"""[STRYKE-NCAAB fork of stryke/features/frames.py (NBA, read-only reference): same frames over the derived NCAAB tables;
team ids are ESPN ids, no shot clock / seg_idx / feed area label; shots carry `located`.]

Point-in-time opportunity frames. Everything in the feature engine is computed from these three per-player frames,
built by DuckDB queries under a Scope (season / competition / as-of cutoff / knowledge mode):

  possession frame  one row per team possession while the player is on court (offence or defence), with the
                    player's credited events inside it, the possession origin, lineups, game state and stint age;
  shot frame        one row per field-goal attempt by the player (geometry, family, context, stint age, origin);
  stint frame       one row per on-court stint (entry / exit times) from the reconstructed segments.

Nothing is read from games after the cutoff (Scope.game_where). Origin = how the possession began, reconstructed
from the previous possession's terminal event in the same period (period start otherwise)."""
from __future__ import annotations

import datetime as dt
from functools import lru_cache

from .scope import Scope
from . import db

ORIGINS = ("period_start", "after_made_fg", "def_rebound", "live_tov", "dead_tov", "after_ft", "other")
MARGIN_BANDS = ((-999, -16, "down_16+"), (-15, -6, "down_6_15"), (-5, 5, "close"), (6, 15, "up_6_15"), (16, 999, "up_16+"))


def margin_band(d: int | None) -> str:
    if d is None:
        return "unknown"
    for lo, hi, name in MARGIN_BANDS:
        if lo <= d <= hi:
            return name
    return "unknown"


def _origin_sql(alias_prev: str = "pp") -> str:
    """SQL CASE on the previous possession (same game & period) -> origin label."""
    return f"""CASE WHEN {alias_prev}.poss_idx IS NULL OR {alias_prev}.period <> p.period THEN 'period_start'
                    WHEN {alias_prev}.outcome = 'made_fg' THEN 'after_made_fg'
                    WHEN {alias_prev}.outcome = 'missed_fg' THEN 'def_rebound'
                    WHEN {alias_prev}.outcome = 'turnover' AND {alias_prev}.live_tov THEN 'live_tov'
                    WHEN {alias_prev}.outcome = 'turnover' THEN 'dead_tov'
                    WHEN {alias_prev}.outcome = 'ft_trip' THEN 'after_ft'
                    ELSE 'other' END"""


def possession_frame(scope: Scope, pid: int, side: str = "off") -> list[dict]:
    """side='off': possessions of the player's team while on court; 'def': opponent possessions while on court.
    Data quality: requires 'possessions' eligibility (lineups + ordering + OREB continuation) unless the scope is an
    explicit research override (quality='none')."""
    scope = scope.require("possessions")
    gw, gp = scope.game_where("g")
    lineup_col = "pe.off_lineup" if side == "off" else "pe.def_lineup"
    team_col = "m.off" if side == "off" else "m.def"
    sql = f"""
    WITH pz AS (
      SELECT p.*, g.date, g.home AS home_team,
             LAG(p.outcome) OVER w AS prev_outcome, LAG(p.period) OVER w AS prev_period, LAG(p.poss_idx) OVER w AS prev_idx, LAG(p.end_pid) OVER w AS prev_end_pid,
             LAG(p.end_event) OVER w AS prev_end_event, LAG(p.def) OVER w AS prev_def
      FROM possessions p JOIN games g USING (gid)
      WHERE {gw}
      WINDOW w AS (PARTITION BY p.gid ORDER BY p.poss_idx)
    ),
    pe AS (
      SELECT pz.*,
             CASE WHEN prev_idx IS NULL OR prev_period <> pz.period THEN 'period_start'
                  WHEN prev_outcome = 'made_fg' THEN 'after_made_fg'
                  WHEN prev_outcome = 'missed_fg' THEN 'def_rebound'
                  WHEN prev_outcome = 'turnover' AND EXISTS (SELECT 1 FROM events e WHERE e.gid = pz.gid AND e.action_number = pz.prev_end_event AND e.steal_pid IS NOT NULL AND e.steal_pid <> 0) THEN 'live_tov'
                  WHEN prev_outcome = 'turnover' THEN 'dead_tov'
                  WHEN prev_outcome = 'ft_trip' THEN 'after_ft'
                  ELSE 'other' END AS origin
      FROM pz
    ),
    mine AS (
      SELECT pe.* FROM pe WHERE list_contains(string_split({lineup_col}, '-'), CAST(? AS VARCHAR))
    ),
    sh AS (
      SELECT s.gid, s.poss_idx, count(*) AS p_fga, sum(CASE WHEN s.made THEN 1 ELSE 0 END) AS p_fgm, sum(CASE WHEN s.is3 THEN 1 ELSE 0 END) AS p_fg3a,
             sum(s.pts) AS p_shot_pts, sum(CASE WHEN s.and_one THEN 1 ELSE 0 END) AS p_and1
      FROM shots s JOIN mine m ON m.gid = s.gid AND m.poss_idx = s.poss_idx WHERE s.pid = ? GROUP BY 1, 2
    ),
    ft AS (
      SELECT t.gid, t.poss_idx, count(*) AS p_trips, sum(t.n) AS p_fta, sum(t.made) AS p_ftm,
             sum(CASE WHEN t.type IN ('technical', 'flagrant') THEN 1 ELSE 0 END) AS p_trips_tech
      FROM ft_trips t JOIN mine m ON m.gid = t.gid AND m.poss_idx = t.poss_idx WHERE t.pid = ? GROUP BY 1, 2
    ),
    tv AS (
      SELECT e.gid, e.poss_idx, count(*) AS p_tov, sum(CASE WHEN e.steal_pid IS NOT NULL AND e.steal_pid <> 0 THEN 1 ELSE 0 END) AS p_tov_live,
             max(e.sub_type) AS p_tov_type
      FROM events e JOIN mine m ON m.gid = e.gid AND m.poss_idx = e.poss_idx WHERE e.pid = ? AND e.action_type = 'turnover' GROUP BY 1, 2
    ),
    orb AS (
      SELECT e.gid, e.poss_idx, count(*) AS p_oreb FROM events e JOIN mine m ON m.gid = e.gid AND m.poss_idx = e.poss_idx
      WHERE e.pid = ? AND e.action_type = 'rebound' AND e.sub_type = 'offensive' GROUP BY 1, 2
    ),
    tfl AS (
      SELECT t.gid, t.poss_idx, count(*) AS team_trips, sum(CASE WHEN t.pid IS NULL OR t.pid = 0 THEN 1 ELSE 0 END) AS team_trips_unassigned
      FROM ft_trips t JOIN mine m ON m.gid = t.gid AND m.poss_idx = t.poss_idx GROUP BY 1, 2
    )
    SELECT m.gid, m.date, m.poss_idx, m.period, m.start_s, m.end_s, (m.end_s - m.start_s) AS dur, m.off, m.def, m.off_lineup, m.def_lineup,
           m.score_diff_start, m.outcome, m.end_pid, m.end_kind, m.pts, m.fga, m.fgm, m.fg3a, m.fta, m.ftm, m.oreb, m.tov, m.origin,
           (m.home_team = {team_col}) AS is_home,
           coalesce(sh.p_fga, 0) AS p_fga, coalesce(sh.p_fgm, 0) AS p_fgm, coalesce(sh.p_fg3a, 0) AS p_fg3a, coalesce(sh.p_shot_pts, 0) AS p_shot_pts, coalesce(sh.p_and1, 0) AS p_and1,
           coalesce(ft.p_trips, 0) AS p_trips, coalesce(ft.p_fta, 0) AS p_fta, coalesce(ft.p_ftm, 0) AS p_ftm, coalesce(ft.p_trips_tech, 0) AS p_trips_tech,
           coalesce(tv.p_tov, 0) AS p_tov, coalesce(tv.p_tov_live, 0) AS p_tov_live, tv.p_tov_type,
           coalesce(orb.p_oreb, 0) AS p_oreb, coalesce(tfl.team_trips, 0) AS team_trips, coalesce(tfl.team_trips_unassigned, 0) AS team_trips_unassigned
    FROM mine m LEFT JOIN sh USING (gid, poss_idx) LEFT JOIN ft USING (gid, poss_idx) LEFT JOIN tv USING (gid, poss_idx) LEFT JOIN orb USING (gid, poss_idx) LEFT JOIN tfl USING (gid, poss_idx)
    ORDER BY m.date, m.gid, m.poss_idx"""
    rows = db.q(sql, gp + [pid, pid, pid, pid, pid])
    stints = stint_frame(scope, pid)
    _attach_stint_age(rows, stints, "start_s")
    for r in rows:
        r["margin_band"] = margin_band(r.get("score_diff_start"))
        r["date"] = str(r["date"])
        r["ended_by_player"] = r["end_pid"] == pid
        r["team_attributed_end"] = r["end_pid"] in (None, 0)
        r["off_pids"] = frozenset(lineup_pids(r["off_lineup"])); r["def_pids"] = frozenset(lineup_pids(r["def_lineup"]))
    return rows


def shot_frame(scope: Scope, pid: int) -> list[dict]:
    scope = scope.require("shots")     # scoring reconciles with the box (no missing made shots)
    gw, gp = scope.game_where("g")
    sql = f"""
    WITH pz AS (
      SELECT p.gid, p.poss_idx, p.period, p.outcome, p.start_s, p.oreb,
             LAG(p.outcome) OVER w AS prev_outcome, LAG(p.period) OVER w AS prev_period, LAG(p.poss_idx) OVER w AS prev_idx, LAG(p.end_event) OVER w AS prev_end_event
      FROM possessions p JOIN games g USING (gid) WHERE {gw}
      WINDOW w AS (PARTITION BY p.gid ORDER BY p.poss_idx)
    )
    SELECT s.gid, g.date, s.action_number, s.period, s.clock_s, s.elapsed_s, s.team, s.opp, s.is3, s.made, s.pts, s.x, s.y, s.dist, s.angle, s.zone, s.zone11,
           s.located, s.sub_type, s.descriptor, s.mech_class, s.assist_pid, s.block_pid, s.off_lineup, s.def_lineup, s.poss_idx, s.score_diff, s.and_one,
           s.m_putback, s.m_dunk, s.m_layup, s.m_pullup, s.m_stepback, s.m_floater, s.m_hook, s.m_jump, s.m_turnaround, s.m_fadeaway, s.m_running, s.m_alley_oop, s.m_tip,
           (g.home = s.team) AS is_home,
           CASE WHEN pz.prev_idx IS NULL OR pz.prev_period <> pz.period THEN 'period_start'
                WHEN pz.prev_outcome = 'made_fg' THEN 'after_made_fg'
                WHEN pz.prev_outcome = 'missed_fg' THEN 'def_rebound'
                WHEN pz.prev_outcome = 'turnover' AND EXISTS (SELECT 1 FROM events e WHERE e.gid = pz.gid AND e.action_number = pz.prev_end_event AND e.steal_pid IS NOT NULL AND e.steal_pid <> 0) THEN 'live_tov'
                WHEN pz.prev_outcome = 'turnover' THEN 'dead_tov'
                WHEN pz.prev_outcome = 'ft_trip' THEN 'after_ft'
                ELSE 'other' END AS origin,
           (s.elapsed_s - pz.start_s) AS secs_into_possession,
           EXISTS (SELECT 1 FROM events e2 WHERE e2.gid = s.gid AND e2.poss_idx = s.poss_idx AND e2.action_type = 'rebound' AND e2.sub_type = 'offensive' AND e2.elapsed_s <= s.elapsed_s AND e2.action_number < s.action_number) AS after_oreb
    FROM shots s JOIN games g USING (gid) LEFT JOIN pz ON pz.gid = s.gid AND pz.poss_idx = s.poss_idx
    WHERE {gw} AND s.pid = ?
    ORDER BY g.date, s.gid, s.period, s.elapsed_s"""
    rows = db.q(sql, gp + gp + [pid])
    stints = stint_frame(scope, pid)
    _attach_stint_age(rows, stints, "elapsed_s")
    for r in rows:
        r["margin_band"] = margin_band(r.get("score_diff"))
        r["date"] = str(r["date"])
        r["transition_proxy"] = bool(r["origin"] in ("live_tov", "def_rebound") and (r.get("secs_into_possession") or 99) <= 8)
        r["assisted"] = bool(r["made"] and r.get("assist_pid"))      # made-only label; never a shot-quality input
        r["family"] = _family(r)
        r["off_pids"] = frozenset(lineup_pids(r["off_lineup"])); r["def_pids"] = frozenset(lineup_pids(r["def_lineup"]))
    return rows


def _family(s: dict) -> str:
    if s.get("m_dunk") or s.get("m_alley_oop"):
        return "dunk"
    if s.get("m_putback") or s.get("m_tip"):
        return "putback"
    if s.get("m_layup"):
        return "layup"
    if s.get("m_floater") or s.get("m_running"):
        return "floater"
    if s.get("m_hook"):
        return "hook"
    if s.get("m_stepback"):
        return "stepback"
    if s.get("m_pullup"):
        return "pullup"
    if s.get("m_turnaround") or s.get("m_fadeaway"):
        return "turnaround"
    return "jump"


def stint_frame(scope: Scope, pid: int) -> dict[str, list[tuple[float, float]]]:
    """gid -> [(entry_s, exit_s), ...] from player_game.stints (reconstructed from substitutions)."""
    scope = scope.require("possessions")
    gw, gp = scope.game_where("g")
    rows = db.q(f"SELECT pg.gid, pg.stints FROM player_game pg JOIN games g USING (gid) WHERE {gw} AND pg.pid = ? AND pg.stints IS NOT NULL", gp + [pid])
    out = {}
    for r in rows:
        iv = []
        for part in (r["stints"] or "").split(";"):
            if "-" in part:
                a, b = part.split("-")
                try:
                    iv.append((float(a), float(b)))
                except ValueError:
                    continue
        out[r["gid"]] = iv
    return out


def _attach_stint_age(rows: list[dict], stints: dict, tkey: str) -> None:
    for r in rows:
        t = r.get(tkey)
        age = None
        for a, b in stints.get(r["gid"], []):
            if t is not None and a - 0.5 <= t <= b + 0.5:
                age = max(0.0, t - a)
                break
        r["stint_age_s"] = age


def team_frame(scope: Scope, team: str) -> list[dict]:
    """Team offensive possessions (all lineups) with origin and the reboundable-miss / OREB bookkeeping; for
    team-level features (ORRP, POE, SCEV) and as the comparison population for player features."""
    scope = scope.require("possessions")
    gw, gp = scope.game_where("g")
    sql = f"""
    WITH pz AS (
      SELECT p.*, g.date, LAG(p.outcome) OVER w AS prev_outcome, LAG(p.period) OVER w AS prev_period, LAG(p.poss_idx) OVER w AS prev_idx, LAG(p.end_event) OVER w AS prev_end_event,
             LEAD(p.pts) OVER w AS next_pts, LEAD(p.off) OVER w AS next_off
      FROM possessions p JOIN games g USING (gid) WHERE {gw}
      WINDOW w AS (PARTITION BY p.gid ORDER BY p.poss_idx)
    )
    SELECT gid, date, poss_idx, period, start_s, end_s, (end_s - start_s) AS dur, off, def, off_lineup, def_lineup, score_diff_start, outcome, end_pid, end_kind, pts, fga, fgm, fg3a, fta, ftm, oreb, tov,
           CASE WHEN prev_idx IS NULL OR prev_period <> period THEN 'period_start' WHEN prev_outcome = 'made_fg' THEN 'after_made_fg' WHEN prev_outcome = 'missed_fg' THEN 'def_rebound'
                WHEN prev_outcome = 'turnover' AND EXISTS (SELECT 1 FROM events e WHERE e.gid = pz.gid AND e.action_number = pz.prev_end_event AND e.steal_pid IS NOT NULL AND e.steal_pid <> 0) THEN 'live_tov'
                WHEN prev_outcome = 'turnover' THEN 'dead_tov' WHEN prev_outcome = 'ft_trip' THEN 'after_ft' ELSE 'other' END AS origin,
           CASE WHEN next_off = def THEN next_pts ELSE NULL END AS opp_next_pts
    FROM pz WHERE off = ? ORDER BY date, gid, poss_idx"""
    rows = db.q(sql, gp + [team])
    for r in rows:
        r["margin_band"] = margin_band(r.get("score_diff_start"))
        r["date"] = str(r["date"])
    return rows


def league_possessions(scope: Scope) -> list[dict]:
    """All possessions in scope with origin and next-possession opponent points (for league reference strata)."""
    scope = scope.require("possessions")
    gw, gp = scope.game_where("g")
    sql = f"""
    WITH pz AS (
      SELECT p.gid, g.date, p.poss_idx, p.period, p.off, p.def, p.start_s, p.end_s, p.score_diff_start, p.outcome, p.pts, p.fga, p.fgm, p.fta, p.oreb, p.tov, p.end_pid,
             LAG(p.outcome) OVER w AS prev_outcome, LAG(p.period) OVER w AS prev_period, LAG(p.poss_idx) OVER w AS prev_idx, LAG(p.end_event) OVER w AS prev_end_event,
             LEAD(p.pts) OVER w AS next_pts, LEAD(p.off) OVER w AS next_off, p.end_event
      FROM possessions p JOIN games g USING (gid) WHERE {gw}
      WINDOW w AS (PARTITION BY p.gid ORDER BY p.poss_idx)
    )
    SELECT gid, date, poss_idx, period, off, def, start_s, end_s, (end_s - start_s) AS dur, score_diff_start, outcome, pts, fga, fgm, fta, oreb, tov, end_pid,
           CASE WHEN prev_idx IS NULL OR prev_period <> period THEN 'period_start' WHEN prev_outcome = 'made_fg' THEN 'after_made_fg' WHEN prev_outcome = 'missed_fg' THEN 'def_rebound'
                WHEN prev_outcome = 'turnover' AND EXISTS (SELECT 1 FROM events e WHERE e.gid = pz.gid AND e.action_number = pz.prev_end_event AND e.steal_pid IS NOT NULL AND e.steal_pid <> 0) THEN 'live_tov'
                WHEN prev_outcome = 'turnover' THEN 'dead_tov' WHEN prev_outcome = 'ft_trip' THEN 'after_ft' ELSE 'other' END AS origin,
           CASE WHEN next_off = def THEN next_pts ELSE NULL END AS opp_next_pts,
           EXISTS (SELECT 1 FROM events e WHERE e.gid = pz.gid AND e.action_number = pz.end_event AND e.steal_pid IS NOT NULL AND e.steal_pid <> 0) AS live_tov
    FROM pz ORDER BY date, gid, poss_idx"""
    rows = db.q(sql, gp)
    for r in rows:
        r["margin_band"] = margin_band(r.get("score_diff_start"))
        r["date"] = str(r["date"])
    return rows


def player_team(scope: Scope, pid: int) -> str | None:
    gw, gp = scope.game_where("g")
    r = db.q(f"SELECT pg.team, count(*) n FROM player_game pg JOIN games g USING (gid) WHERE {gw} AND pg.pid = ? AND pg.min > 0 GROUP BY 1 ORDER BY n DESC LIMIT 1", gp + [pid])
    return r[0]["team"] if r else None


def player_names(pids: list[int]) -> dict[int, str]:
    if not pids:
        return {}
    rows = db.q(f"SELECT pid, max(name) AS name FROM player_game WHERE pid IN ({','.join('?' * len(pids))}) GROUP BY 1", list(pids))
    return {int(r["pid"]): r["name"] for r in rows}


def lineup_pids(s: str | None) -> list[int]:
    return [int(x) for x in (s or "").split("-") if x]
