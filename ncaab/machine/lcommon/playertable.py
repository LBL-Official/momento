"""Point-in-time player table from STRYKE-NCAAB `player_game` (2026-27 only, games strictly before the decision date).

athlete_id -> (team_id, game_score_per_40, minutes_per_game) over games the player appeared in. Used by L6 (on-court five) and to value
availability items (avail.value_from_box). Read-only DuckDB, memory-capped. Absent players (never seen) are simply absent: unknown, not zero.
"""
from __future__ import annotations
from . import avail as AV


def build(db, before_date_et: str, team_ids, season: str = "2026-27", mem: str = "512MB") -> dict:
    import duckdb
    con = duckdb.connect(str(db), read_only=True)
    try:
        con.execute(f"PRAGMA memory_limit='{mem}'")
        rows = con.execute(
            "SELECT p.athlete_id, p.team_id, count(*) g, sum(coalesce(p.minutes,0)) mins, sum(coalesce(p.pts,0)) pts, sum(coalesce(p.fgm,0)) fgm, sum(coalesce(p.fga,0)) fga, "
            "sum(coalesce(p.ftm,0)) ftm, sum(coalesce(p.fta,0)) fta, sum(coalesce(p.oreb,0)) oreb, sum(coalesce(p.dreb,0)) dreb, sum(coalesce(p.stl,0)) stl, "
            "sum(coalesce(p.ast,0)) ast, sum(coalesce(p.blk,0)) blk, sum(coalesce(p.pf,0)) pf, sum(coalesce(p.tov,0)) tov "
            "FROM player_game p JOIN games g USING (game_id) WHERE p.season = ? AND g.date_et < CAST(? AS DATE) AND p.team_id IN (SELECT UNNEST(?::VARCHAR[])) "
            "AND coalesce(p.minutes,0) > 0 GROUP BY 1,2", [season, before_date_et, [str(t) for t in team_ids]]).fetchall()
    finally:
        con.close()
    out = {}
    for aid, tid, g, mins, pts, fgm, fga, ftm, fta, oreb, dreb, stl, ast, blk, pf, tov in rows:
        if mins < 20:
            continue
        out[str(aid)] = (str(tid), AV.game_score40(pts, fgm, fga, ftm, fta, oreb, dreb, stl, ast, blk, pf, tov, mins), mins / g)
    return out


def items_from_signals(players: list[dict], table: dict, receipt_ns: int = 0) -> list:
    """AvailItems from the registry's GameInputs.availability['players'] ({team, player(athlete id), status, confirmation}); value from the table
    (0 and flagged by margin_shift when the player is not in it)."""
    from .interface import AvailItem
    p_out = {"out": 1.0, "doubtful": 0.8, "questionable": 0.45, "day-to-day": 0.45, "probable": 0.2}
    items = []
    for r in players or []:
        s = str(r.get("status", "")).lower()
        aid = str(r.get("player") or r.get("athlete_id") or "")
        tid, g40, mpg = table.get(aid, (str(r.get("team")), None, 0.0))
        v = AV.value_from_box(g40, mpg) if g40 is not None else 0.0
        items.append(AvailItem(str(r.get("team") or tid), aid, s.upper(), p_out.get(s, 0.45), v, min(mpg / 40.0, 1.0), receipt_ns, r.get("confirmation", "")))
    return items
