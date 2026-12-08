"""STRYKE-NCAAB read-only API (FastAPI, loopback :3011).

Readers only: every request opens the DuckDB read_only (the single writer is the CLI/nightly unit).
Run: ncaab/bin/ncaab-stryke api   (uvicorn ncaab.stryke.api.app:app --host 127.0.0.1 --port 3011)
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException

from .. import __version__
from ..config import API_PORT, data_root, db_path
from ..store.db import open_db

app = FastAPI(title="STRYKE-NCAAB", version=__version__)

from . import features as _features  # noqa: E402  advanced player stats (/api/features/*, /api/players, /api/teams)
app.include_router(_features.router)


@app.on_event("startup")
def _warm_on_start():
    import os
    if os.environ.get("NCAAB_WARM_ON_START", "1") == "1" and (data_root() / "features" / "derived.duckdb").exists():
        _features.start_background_warm()


def _q(sql: str, params: list | None = None) -> list[dict]:
    if not db_path().exists():
        raise HTTPException(503, "store not built yet")
    con = open_db(db_path(), read_only=True)
    try:
        cur = con.execute(sql, params or [])
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]
    finally:
        con.close()


@app.get("/api/health")
def health():
    return {"ok": True, "version": __version__, "port": API_PORT, "data_root": str(data_root()),
            "db": db_path().exists()}


@app.get("/api/coverage")
def coverage():
    return {"games": _q("""SELECT season, count(*) AS games, sum(CASE WHEN completed THEN 1 ELSE 0 END) AS final,
                                  sum(CASE WHEN pit_basis IS NOT NULL THEN 1 ELSE 0 END) AS with_summary,
                                  min(date_et) AS first_date, max(date_et) AS last_date
                           FROM games GROUP BY season ORDER BY season"""),
            "plays": _q("SELECT season, count(*) AS plays FROM plays GROUP BY season ORDER BY season"),
            "note": "coverage is data coverage only; it is never trading eligibility"}


@app.get("/api/games/{date_et}")
def games(date_et: str):
    return _q("""SELECT game_id, season, date_et, name, status, completed, neutral_site,
                        conference_competition, home_team_id, away_team_id, home_score, away_score
                 FROM games WHERE date_et = ? ORDER BY date_utc""", [date_et])


@app.get("/api/game/{game_id}")
def game(game_id: str):
    g = _q("SELECT * FROM games WHERE game_id = ?", [game_id])
    if not g:
        raise HTTPException(404, game_id)
    return {"game": g[0],
            "team_game": _q("SELECT * FROM team_game WHERE game_id = ?", [game_id]),
            "players": _q("SELECT * FROM player_game WHERE game_id = ? ORDER BY team_id, starter DESC, pts DESC",
                          [game_id])}


@app.get("/api/teams")
def teams(season: str = "2026-27"):
    return _q("""SELECT t.*, tc.conference_group_id AS derived_conference, c.short_name AS conference
                 FROM teams t
                 LEFT JOIN team_conference tc ON tc.season = t.season AND tc.team_id = t.team_id
                 LEFT JOIN conferences c ON c.season = t.season AND c.group_id = tc.conference_group_id
                 WHERE t.season = ? ORDER BY t.display_name""", [season])


@app.get("/api/identities/summary")
def identities_summary():
    return {"teams": _q("SELECT count(*) AS n FROM identity_teams")[0]["n"],
            "players": _q("SELECT count(*) AS n FROM identity_players")[0]["n"],
            "transfers": _q("SELECT count(*) AS n FROM identity_players WHERE transfer")[0]["n"],
            "duplicate_names": _q("SELECT count(*) AS n FROM identity_players WHERE duplicate_name")[0]["n"]}


@app.get("/api/availability/{season}")
def availability(season: str):
    return _q("""SELECT * FROM availability_signals WHERE season = ?
                 ORDER BY coalesce(publish_ts_ns, receive_ts_ns) DESC LIMIT 500""", [season])
