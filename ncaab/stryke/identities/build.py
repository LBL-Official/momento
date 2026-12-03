"""Permanent cross-provider identity maps. The ESPN id is the spine; Kalshi tickers and NCAA ids are slots
filled later (the Kalshi mapping belongs to the archive/market side, not this build).

Teams: every ESPN team id ever observed (teams list + game competitors), with first/last season seen.
Players: every ESPN athlete id observed in rosters or box scores; transfers appear as the same athlete id on
different (season, team) roster/box rows (n_team_seasons > seasons involved → transfer flag); duplicate
names are first-class because identity is the id, never the name. Coaching changes: ESPN's public site API
exposes no coach feed — recorded as a gap in README; slot kept in identity_teams via canonical_slug history.
"""

from __future__ import annotations

from ..config import db_path
from ..store.db import open_db, writer_lock


def build_identities(*, log=print) -> dict:
    with writer_lock(db_path()):
        con = open_db(db_path(), read_only=False)
        con.execute("""
            INSERT OR REPLACE INTO identity_teams
            SELECT team_id, any_value(slug), any_value(display_name),
                   min(first_season), max(last_season),
                   (SELECT kalshi_ticker FROM identity_teams it WHERE it.espn_team_id = u.team_id),
                   (SELECT ncaa_org_id FROM identity_teams it WHERE it.espn_team_id = u.team_id)
            FROM (
                SELECT team_id, slug, display_name, season AS first_season, season AS last_season
                  FROM teams
                UNION ALL
                SELECT home_team_id, NULL, NULL, season, season FROM games WHERE home_team_id IS NOT NULL
                UNION ALL
                SELECT away_team_id, NULL, NULL, season, season FROM games WHERE away_team_id IS NOT NULL
            ) u
            GROUP BY team_id
        """)
        con.execute("""
            INSERT OR REPLACE INTO identity_players
            SELECT athlete_id, any_value(name),
                   min(season), max(season),
                   count(DISTINCT season || '/' || team_id) AS n_team_seasons,
                   count(DISTINCT team_id) > 1 AS transfer,
                   FALSE,
                   (SELECT kalshi_ref FROM identity_players ip WHERE ip.espn_athlete_id = u.athlete_id),
                   (SELECT ncaa_org_id FROM identity_players ip WHERE ip.espn_athlete_id = u.athlete_id)
            FROM (
                SELECT athlete_id, full_name AS name, season, team_id FROM rosters
                UNION ALL
                SELECT athlete_id, display_name, season, team_id FROM player_game
            ) u
            WHERE athlete_id IS NOT NULL AND athlete_id <> 'None'
            GROUP BY athlete_id
        """)
        # duplicate-name flag: same full_name shared by more than one athlete id
        con.execute("""
            UPDATE identity_players SET duplicate_name = TRUE
            WHERE full_name IN (
                SELECT full_name FROM identity_players
                WHERE full_name IS NOT NULL GROUP BY full_name HAVING count(*) > 1)
        """)
        counts = {
            "teams": con.execute("SELECT count(*) FROM identity_teams").fetchone()[0],
            "players": con.execute("SELECT count(*) FROM identity_players").fetchone()[0],
            "transfers": con.execute("SELECT count(*) FROM identity_players WHERE transfer").fetchone()[0],
            "duplicate_names": con.execute(
                "SELECT count(*) FROM identity_players WHERE duplicate_name").fetchone()[0],
        }
        con.close()
    log(f"identities: {counts}")
    return counts
