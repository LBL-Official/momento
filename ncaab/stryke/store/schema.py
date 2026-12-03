"""DuckDB schema for STRYKE-NCAAB.

Season-versioned everywhere (conference membership, rosters); ESPN ids are the identity spine, with explicit
slots for Kalshi tickers and NCAA ids. PIT columns: fetched_at_ns is the true receive time of the revision a
row was built from; pit_known_at_ns is the knowledge time to join on (recorded for live-forward rows,
reconstructed = end wallclock + delay for backfill), with pit_basis saying which. Schema leaves room for a
women's ruleset / model family later via the league column (default 'ncaab-m').
"""

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS games (
        league TEXT DEFAULT 'ncaab-m', season TEXT, game_id TEXT PRIMARY KEY,
        date_utc TIMESTAMP, date_et DATE, name TEXT,
        status TEXT, completed BOOLEAN, periods INTEGER,
        neutral_site BOOLEAN, conference_competition BOOLEAN,
        venue_id TEXT, venue_name TEXT, venue_city TEXT, venue_state TEXT, attendance INTEGER,
        home_team_id TEXT, away_team_id TEXT, home_score INTEGER, away_score INTEGER,
        home_conf_id TEXT, away_conf_id TEXT,
        first_play_wallclock_ns BIGINT, last_play_wallclock_ns BIGINT,
        fetched_at_ns BIGINT, pit_known_at_ns BIGINT, pit_basis TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS team_game (
        season TEXT, game_id TEXT, team_id TEXT, home BOOLEAN, points INTEGER,
        fgm INTEGER, fga INTEGER, fg3m INTEGER, fg3a INTEGER, ftm INTEGER, fta INTEGER,
        oreb INTEGER, dreb INTEGER, reb INTEGER, ast INTEGER, stl INTEGER, blk INTEGER,
        tov INTEGER, pf INTEGER,
        PRIMARY KEY (game_id, team_id)
    )""",
    """CREATE TABLE IF NOT EXISTS player_game (
        season TEXT, game_id TEXT, team_id TEXT, athlete_id TEXT, display_name TEXT,
        starter BOOLEAN, did_not_play BOOLEAN, dnp_reason TEXT, minutes DOUBLE,
        fgm INTEGER, fga INTEGER, fg3m INTEGER, fg3a INTEGER, ftm INTEGER, fta INTEGER,
        oreb INTEGER, dreb INTEGER, reb INTEGER, ast INTEGER, stl INTEGER, blk INTEGER,
        tov INTEGER, pf INTEGER, pts INTEGER,
        PRIMARY KEY (game_id, athlete_id)
    )""",
    # seq = ordinal position in ESPN's play list (the PK with game_id); espn_seq = ESPN's own sequenceNumber,
    # kept verbatim. ESPN reuses a sequenceNumber for two DISTINCT plays (distinct play ids) after an edit,
    # e.g. game 401721342 'End Period' + 'End Game' both 102999911, so espn_seq is NOT a key.
    """CREATE TABLE IF NOT EXISTS plays (
        season TEXT, game_id TEXT, seq BIGINT, play_id TEXT, espn_seq BIGINT,
        period INTEGER, clock_display TEXT, clock_seconds DOUBLE,
        type_id TEXT, type_text TEXT, text TEXT,
        team_id TEXT, athlete_id_1 TEXT, athlete_id_2 TEXT,
        scoring BOOLEAN, score_value INTEGER, away_score INTEGER, home_score INTEGER,
        shooting BOOLEAN, coordinate_x DOUBLE, coordinate_y DOUBLE,
        wallclock_ns BIGINT,
        PRIMARY KEY (game_id, seq)
    )""",
    """CREATE TABLE IF NOT EXISTS teams (
        season TEXT, team_id TEXT, slug TEXT, abbreviation TEXT, display_name TEXT,
        short_name TEXT, location TEXT, conference_group_id TEXT, is_active BOOLEAN,
        logo TEXT, fetched_at_ns BIGINT,
        PRIMARY KEY (season, team_id)
    )""",
    """CREATE TABLE IF NOT EXISTS conferences (
        season TEXT, group_id TEXT, name TEXT, short_name TEXT, parent_group_id TEXT,
        PRIMARY KEY (season, group_id)
    )""",
    # season-versioned conference membership derived from observed games (never hardcoded)
    """CREATE TABLE IF NOT EXISTS team_conference (
        season TEXT, team_id TEXT, conference_group_id TEXT, games_observed INTEGER, source TEXT,
        PRIMARY KEY (season, team_id)
    )""",
    """CREATE TABLE IF NOT EXISTS rosters (
        season TEXT, team_id TEXT, athlete_id TEXT, full_name TEXT, jersey TEXT,
        position TEXT, height_in DOUBLE, weight_lb DOUBLE, class_year TEXT, experience_years INTEGER,
        birth_city TEXT, birth_state TEXT, fetched_at_ns BIGINT,
        PRIMARY KEY (season, team_id, athlete_id)
    )""",
    # permanent identity maps: ESPN id is the spine; slots for Kalshi / NCAA ids
    """CREATE TABLE IF NOT EXISTS identity_teams (
        espn_team_id TEXT PRIMARY KEY, canonical_slug TEXT, display_name TEXT,
        first_seen_season TEXT, last_seen_season TEXT,
        kalshi_ticker TEXT, ncaa_org_id TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS identity_players (
        espn_athlete_id TEXT PRIMARY KEY, full_name TEXT,
        first_seen_season TEXT, last_seen_season TEXT,
        n_team_seasons INTEGER, transfer BOOLEAN, duplicate_name BOOLEAN,
        kalshi_ref TEXT, ncaa_org_id TEXT
    )""",
    # availability / news layer (modest v1, full schema): absence of a report is NOT availability
    """CREATE TABLE IF NOT EXISTS availability_signals (
        signal_id TEXT PRIMARY KEY, season TEXT, team_id TEXT, athlete_id TEXT, player_name TEXT,
        game_id TEXT, status TEXT, detail TEXT,
        source TEXT, source_url TEXT, publish_ts_ns BIGINT, receive_ts_ns BIGINT,
        confidence DOUBLE, confirmation TEXT CHECK (confirmation IN ('confirmed','inferred')),
        minutes_scenarios TEXT
    )""",
    # migration for stores created before espn_seq existed (2026-11-04); loads insert BY NAME
    "ALTER TABLE plays ADD COLUMN IF NOT EXISTS espn_seq BIGINT",
    """CREATE TABLE IF NOT EXISTS ingest_runs (
        run_id TEXT, kind TEXT, season TEXT, started_at_ns BIGINT, finished_at_ns BIGINT,
        requests INTEGER, stored INTEGER, errors INTEGER, note TEXT
    )""",
]
