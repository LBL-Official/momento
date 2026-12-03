"""Normalize raw ESPN documents into the DuckDB store (single writer; idempotent per-game upsert).

PIT columns: pit_known_at_ns is when Momento can be said to have known the final row —
  recorded       the revision's true receive time (fetched within 24 h of the last play's wallclock)
  reconstructed  last play wallclock + BACKFILL_PIT_DELAY_S for backfilled games
  reconstructed_schedule  scheduled start + 5 h when no play wallclocks exist
Nothing downstream may join on anything earlier.
"""

from __future__ import annotations

import datetime as dt
import time

from ..config import BACKFILL_PIT_DELAY_S, db_path, raw_dir, season_year
from ..store.db import open_db, writer_lock
from ..store.raw import RawStore

_DAY_NS = 24 * 3600 * 1_000_000_000


def _ts_ns(iso: str | None) -> int | None:
    if not iso:
        return None
    try:
        return int(dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1e9)
    except ValueError:
        return None


def _clock_seconds(display: str | None) -> float | None:
    if not display:
        return None
    try:
        parts = display.split(":")
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        return float(parts[0])
    except ValueError:
        return None


def _pair(s: str) -> tuple[int | None, int | None]:
    try:
        a, b = s.split("-")
        return int(a), int(b)
    except (ValueError, AttributeError):
        return None, None


def _int(s) -> int | None:
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


def _minutes(s) -> float | None:
    """Box minutes: '34' -> 34.0; '34:12' -> 34.2; '-', '--', '', None -> None."""
    if s in (None, "", "-", "--"):
        return None
    try:
        if isinstance(s, str) and ":" in s:
            m, sec = s.split(":")
            return int(m) + int(sec) / 60.0
        return float(s)
    except ValueError:
        return None


def _utc_str(iso: str | None) -> str | None:
    """'2025-01-16T00:00Z' -> '2025-01-16 00:00:00' (duckdb<2 rejects the bare-Z ISO form)."""
    ts = _ts_ns(iso)
    if ts is None:
        return None
    return dt.datetime.fromtimestamp(ts / 1e9, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _et_date(utc_iso: str) -> str | None:
    ts = _ts_ns(utc_iso)
    if ts is None:
        return None
    # ET offset without zoneinfo dependency surprises: ET is UTC-5 (EST) or UTC-4 (EDT); game dates only
    # need the slate day, so use UTC-5 uniformly (an 00:00-05:00 UTC tip is the previous ET evening).
    return (dt.datetime.fromtimestamp(ts / 1e9, dt.timezone.utc) - dt.timedelta(hours=5)).strftime("%Y-%m-%d")


TEAM_STATS = {"fieldGoalsMade-fieldGoalsAttempted": "fg", "threePointFieldGoalsMade-threePointFieldGoalsAttempted": "fg3",
              "freeThrowsMade-freeThrowsAttempted": "ft", "totalRebounds": "reb", "offensiveRebounds": "oreb",
              "defensiveRebounds": "dreb", "assists": "ast", "steals": "stl", "blocks": "blk",
              "totalTurnovers": "tov", "fouls": "pf"}


def _season_label(year: int) -> str:
    return f"{year - 1}-{str(year)[2:]}"


def load_season(season: str, *, log=print) -> dict:
    """Parse every stored scoreboard + summary revision (newest) for a season into DuckDB."""
    store = RawStore(raw_dir())
    yr = season_year(season)
    stats = {"games": 0, "team_game": 0, "player_game": 0, "plays": 0, "skipped": 0,
             "plays_shared_espn_seq": 0, "plays_duplicate_id_dropped": 0}
    with writer_lock(db_path()):
        con = open_db(db_path(), read_only=False)
        # --- games from scoreboards (schedule + results + conferenceId) ---
        sb_dir = raw_dir() / "espn_scoreboard"
        days = sorted(p.name for p in sb_dir.iterdir()) if sb_dir.is_dir() else []
        game_rows: dict[str, dict] = {}
        for day in days:
            path = store.latest("espn_scoreboard", day)
            if path is None:
                continue
            doc = store.read(path)
            for e in doc.get("events", []):
                sy = ((e.get("season") or {}).get("year"))
                if sy != yr:
                    continue
                comp = (e.get("competitions") or [{}])[0]
                st = (comp.get("status") or {}).get("type") or {}
                home = away = {}
                for c in comp.get("competitors", []):
                    if c.get("homeAway") == "home":
                        home = c
                    elif c.get("homeAway") == "away":
                        away = c
                venue = comp.get("venue") or {}
                addr = venue.get("address") or {}
                game_rows[str(e["id"])] = dict(
                    season=_season_label(yr), game_id=str(e["id"]),
                    date_utc=e.get("date"), date_et=_et_date(e.get("date")), name=e.get("name"),
                    status=st.get("name"), completed=bool(st.get("completed")),
                    periods=(comp.get("status") or {}).get("period"),
                    neutral_site=bool(comp.get("neutralSite")),
                    conference_competition=bool(comp.get("conferenceCompetition")),
                    venue_id=str(venue.get("id")) if venue.get("id") is not None else None,
                    venue_name=venue.get("fullName"), venue_city=addr.get("city"), venue_state=addr.get("state"),
                    attendance=_int(comp.get("attendance")),
                    home_team_id=str((home.get("team") or {}).get("id")) if home else None,
                    away_team_id=str((away.get("team") or {}).get("id")) if away else None,
                    home_score=_int(home.get("score")), away_score=_int(away.get("score")),
                    home_conf_id=str((home.get("team") or {}).get("conferenceId") or "") or None,
                    away_conf_id=str((away.get("team") or {}).get("conferenceId") or "") or None,
                )
        # --- summaries: box + plays + PIT. Rows are buffered and bulk-inserted through registered Arrow
        # tables: per-row execute()/executemany() at this scale (3M plays/season) blew the unit's runtime
        # cap on 2026-11-03, so the whole season is DELETEd once and re-inserted in chunks.
        import pyarrow as _pa

        PLAY_COLS = ["season", "game_id", "seq", "play_id", "espn_seq", "period", "clock_display", "clock_seconds",
                     "type_id", "type_text", "text", "team_id", "athlete_id_1", "athlete_id_2", "scoring",
                     "score_value", "away_score", "home_score", "shooting", "coordinate_x", "coordinate_y",
                     "wallclock_ns"]
        PLAY_TYPES = [_pa.string(), _pa.string(), _pa.int64(), _pa.string(), _pa.int64(), _pa.int32(), _pa.string(),
                      _pa.float64(), _pa.string(), _pa.string(), _pa.string(), _pa.string(), _pa.string(),
                      _pa.string(), _pa.bool_(), _pa.int32(), _pa.int32(), _pa.int32(), _pa.bool_(),
                      _pa.float64(), _pa.float64(), _pa.int64()]
        TG_COLS = ["season", "game_id", "team_id", "home", "points", "fgm", "fga", "fg3m", "fg3a", "ftm",
                   "fta", "oreb", "dreb", "reb", "ast", "stl", "blk", "tov", "pf"]
        PG_COLS = ["season", "game_id", "team_id", "athlete_id", "display_name", "starter", "did_not_play",
                   "dnp_reason", "minutes", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb",
                   "reb", "ast", "stl", "blk", "tov", "pf", "pts"]

        def _flush(table_name: str, cols: list[str], rows: list[tuple], types=None) -> None:
            if not rows:
                return
            arrays = []
            for i, c in enumerate(cols):
                vals = [r[i] for r in rows]
                arrays.append(_pa.array(vals, type=types[i]) if types else _pa.array(vals))
            at = _pa.table(dict(zip(cols, arrays)))
            con.register("_staging", at)
            con.execute(f"INSERT INTO {table_name} BY NAME SELECT * FROM _staging")
            con.unregister("_staging")
            rows.clear()

        con.execute("DELETE FROM plays WHERE season = ?", [season])
        con.execute("DELETE FROM team_game WHERE season = ?", [season])
        con.execute("DELETE FROM player_game WHERE season = ?", [season])
        play_buf: list[tuple] = []
        tg_buf: list[tuple] = []
        pg_buf: list[tuple] = []
        seen_pg: set[tuple] = set()
        for gid, g in game_rows.items():
            path = store.latest("espn_summary", gid)
            if path is None:
                g.update(first_play_wallclock_ns=None, last_play_wallclock_ns=None,
                         fetched_at_ns=None, pit_known_at_ns=None, pit_basis=None)
                continue
            meta = store.latest_meta("espn_summary", gid)
            doc = store.read(path)
            plays = doc.get("plays") or []
            wallclocks = [w for w in (_ts_ns(p.get("wallclock")) for p in plays) if w]
            first_w = min(wallclocks) if wallclocks else None
            last_w = max(wallclocks) if wallclocks else None
            fetched = meta["received_at_ns"]
            if last_w and fetched - last_w < _DAY_NS:
                pit, basis = fetched, "recorded"
            elif last_w:
                pit, basis = last_w + BACKFILL_PIT_DELAY_S * 1_000_000_000, "reconstructed"
            else:
                sched = _ts_ns(g["date_utc"])
                pit = (sched + 5 * 3600 * 1_000_000_000) if sched else fetched
                basis = "reconstructed_schedule"
            g.update(first_play_wallclock_ns=first_w, last_play_wallclock_ns=last_w,
                     fetched_at_ns=fetched, pit_known_at_ns=pit, pit_basis=basis)

            season_lbl = g["season"]
            # Play identity (investigated 2026-11-04 over all 12,802 stored summaries): ESPN play ids are unique
            # within a game; ESPN sequenceNumbers are not — 2 games reuse one for two DISTINCT plays (401721342:
            # 'End Period' + 'End Game'; 401745814: a foul + a dead-ball rebound, an edited play keeping an old
            # number), and 8,892 games list sequenceNumbers out of numeric order. So: both plays are kept, the
            # key is seq = ordinal position in ESPN's list (the revision's own order; only the newest revision
            # is normalized, older revisions stay in the raw store), and the ESPN number is kept as espn_seq.
            # A repeated play id (never observed) would be a true duplicate: the first occurrence is kept.
            seen_ids: set[str] = set()
            seen_espn_seq: set = set()
            ordinal = 0
            for p in plays:
                pid = str(p.get("id")) if p.get("id") is not None else None
                if pid is not None:
                    if pid in seen_ids:
                        stats["plays_duplicate_id_dropped"] += 1
                        continue
                    seen_ids.add(pid)
                espn_seq = _int(p.get("sequenceNumber"))
                if espn_seq is not None:
                    if espn_seq in seen_espn_seq:
                        stats["plays_shared_espn_seq"] += 1
                    seen_espn_seq.add(espn_seq)
                i = ordinal
                ordinal += 1
                part = p.get("participants") or []
                coord = p.get("coordinate") or {}
                play_buf.append((season_lbl, gid, i, pid or str(i), espn_seq,
                                 (p.get("period") or {}).get("number"),
                                 (p.get("clock") or {}).get("displayValue"),
                                 _clock_seconds((p.get("clock") or {}).get("displayValue")),
                                 str((p.get("type") or {}).get("id") or ""), (p.get("type") or {}).get("text"),
                                 p.get("text"), str((p.get("team") or {}).get("id") or "") or None,
                                 str(((part[0] if part else {}).get("athlete") or {}).get("id") or "") or None,
                                 str(((part[1] if len(part) > 1 else {}).get("athlete") or {}).get("id") or "") or None,
                                 bool(p.get("scoringPlay")), _int(p.get("scoreValue")),
                                 _int(p.get("awayScore")), _int(p.get("homeScore")),
                                 bool(p.get("shootingPlay")), coord.get("x"), coord.get("y"),
                                 _ts_ns(p.get("wallclock"))))
            stats["plays"] += ordinal
            if len(play_buf) >= 200_000:
                _flush("plays", PLAY_COLS, play_buf, PLAY_TYPES)

            for tm in (doc.get("boxscore") or {}).get("teams", []):
                tid = str((tm.get("team") or {}).get("id"))
                vals = {}
                for s in tm.get("statistics", []):
                    key = TEAM_STATS.get(s.get("name"))
                    if key is None:
                        continue
                    if key in ("fg", "fg3", "ft"):
                        m, a = _pair(s.get("displayValue"))
                        vals[key + "m"], vals[key + "a"] = m, a
                    else:
                        vals[key] = _int(s.get("displayValue"))
                home = tid == g["home_team_id"]
                pts = g["home_score"] if home else g["away_score"]
                tg_buf.append((season_lbl, gid, tid, home, pts,
                               vals.get("fgm"), vals.get("fga"), vals.get("fg3m"), vals.get("fg3a"),
                               vals.get("ftm"), vals.get("fta"), vals.get("oreb"), vals.get("dreb"),
                               vals.get("reb"), vals.get("ast"), vals.get("stl"), vals.get("blk"),
                               vals.get("tov"), vals.get("pf")))
                stats["team_game"] += 1

            for pl in (doc.get("boxscore") or {}).get("players", []):
                tid = str((pl.get("team") or {}).get("id"))
                for block in pl.get("statistics", [])[:1]:
                    keys = block.get("keys") or []
                    idx = {k: i for i, k in enumerate(keys)}

                    def sv(st, name):
                        i = idx.get(name)
                        return st[i] if i is not None and i < len(st) else None

                    for a in block.get("athletes", []):
                        ath = a.get("athlete") or {}
                        aid = str(ath.get("id"))
                        if (gid, aid) in seen_pg:       # same athlete listed twice: keep the first
                            continue
                        seen_pg.add((gid, aid))
                        st = a.get("stats") or []
                        fgm, fga = _pair(sv(st, "fieldGoalsMade-fieldGoalsAttempted"))
                        f3m, f3a = _pair(sv(st, "threePointFieldGoalsMade-threePointFieldGoalsAttempted"))
                        ftm, fta = _pair(sv(st, "freeThrowsMade-freeThrowsAttempted"))
                        pg_buf.append((season_lbl, gid, tid, aid, ath.get("displayName"),
                                       bool(a.get("starter")), bool(a.get("didNotPlay")),
                                       (a.get("reason") or None), _minutes(sv(st, "minutes")),
                                       fgm, fga, f3m, f3a, ftm, fta,
                                       _int(sv(st, "offensiveRebounds")), _int(sv(st, "defensiveRebounds")),
                                       _int(sv(st, "rebounds")), _int(sv(st, "assists")), _int(sv(st, "steals")),
                                       _int(sv(st, "blocks")), _int(sv(st, "turnovers")), _int(sv(st, "fouls")),
                                       _int(sv(st, "points"))))
                        stats["player_game"] += 1
            if len(pg_buf) >= 100_000:
                _flush("player_game", PG_COLS, pg_buf)
            if len(tg_buf) >= 100_000:
                _flush("team_game", TG_COLS, tg_buf)

        _flush("plays", PLAY_COLS, play_buf, PLAY_TYPES)
        _flush("team_game", TG_COLS, tg_buf)
        _flush("player_game", PG_COLS, pg_buf)

        con.execute("DELETE FROM games WHERE season = ?", [season])
        G_COLS = ["league", "season", "game_id", "date_utc", "date_et", "name", "status", "completed",
                  "periods", "neutral_site", "conference_competition", "venue_id", "venue_name", "venue_city",
                  "venue_state", "attendance", "home_team_id", "away_team_id", "home_score", "away_score",
                  "home_conf_id", "away_conf_id", "first_play_wallclock_ns", "last_play_wallclock_ns",
                  "fetched_at_ns", "pit_known_at_ns", "pit_basis"]
        g_buf = [("ncaab-m", g["season"], g["game_id"], _utc_str(g["date_utc"]),
                  str(g["date_et"]) if g["date_et"] else None, g["name"], g["status"],
                  g["completed"], g["periods"], g["neutral_site"], g["conference_competition"],
                  g["venue_id"], g["venue_name"], g["venue_city"], g["venue_state"], g["attendance"],
                  g["home_team_id"], g["away_team_id"], g["home_score"], g["away_score"],
                  g["home_conf_id"], g["away_conf_id"],
                  g.get("first_play_wallclock_ns"), g.get("last_play_wallclock_ns"),
                  g.get("fetched_at_ns"), g.get("pit_known_at_ns"), g.get("pit_basis"))
                 for g in game_rows.values()]
        _flush("games", G_COLS, g_buf)
        stats["games"] = len(game_rows)

        # season-versioned conference membership, derived from this season's observed games (never hardcoded)
        con.execute("""INSERT OR REPLACE INTO team_conference
            SELECT season, team_id, conference_group_id, games_observed, 'derived_from_scoreboard' FROM (
                SELECT season, team_id, conf AS conference_group_id,
                       count(*) AS games_observed,
                       row_number() OVER (PARTITION BY season, team_id ORDER BY count(*) DESC, conf) AS rn
                FROM (
                    SELECT season, home_team_id AS team_id, home_conf_id AS conf FROM games WHERE season = ?
                    UNION ALL
                    SELECT season, away_team_id, away_conf_id FROM games WHERE season = ?
                ) WHERE conf IS NOT NULL AND team_id IS NOT NULL
                GROUP BY season, team_id, conf
            ) WHERE rn = 1""", [season, season])

        con.execute("INSERT INTO ingest_runs VALUES (?,?,?,?,?,?,?,?,?)",
                    [f"load-{time.time_ns()}", "load_season", season, time.time_ns(), time.time_ns(),
                     0, stats["games"], 0, str(stats)])
        con.close()
    log(f"load {season}: {stats}")
    return stats


def load_reference(*, log=print) -> dict:
    """Teams, conferences and rosters snapshots into DuckDB (tagged with the current season label)."""
    from ..config import CURRENT_SEASON
    store = RawStore(raw_dir())
    out = {"teams": 0, "conferences": 0, "rosters": 0}
    with writer_lock(db_path()):
        con = open_db(db_path(), read_only=False)
        tpath = store.latest("espn_teams", "all")
        if tpath:
            meta = store.latest_meta("espn_teams", "all")
            doc = store.read(tpath)
            for item in doc["sports"][0]["leagues"][0]["teams"]:
                t = item["team"]
                con.execute("INSERT OR REPLACE INTO teams VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            [CURRENT_SEASON, str(t["id"]), t.get("slug"), t.get("abbreviation"),
                             t.get("displayName"), t.get("shortDisplayName"), t.get("location"),
                             None, bool(t.get("isActive")),
                             (t.get("logos") or [{}])[0].get("href"), meta["received_at_ns"]])
                out["teams"] += 1
        cpath = store.latest("espn_conferences", "all")
        if cpath:
            doc = store.read(cpath)
            for c in doc.get("conferences", []):
                con.execute("INSERT OR REPLACE INTO conferences VALUES (?,?,?,?,?)",
                            [CURRENT_SEASON, str(c.get("groupId")), c.get("name"), c.get("shortName"),
                             str(c.get("parentGroupId") or "") or None])
                out["conferences"] += 1
        rdir = raw_dir() / "espn_roster"
        for d in sorted(rdir.iterdir()) if rdir.is_dir() else []:
            tid = d.name
            path = store.latest("espn_roster", tid)
            if path is None:
                continue
            meta = store.latest_meta("espn_roster", tid)
            doc = store.read(path)
            for a in doc.get("athletes", []):
                bp = a.get("birthPlace") or {}
                con.execute("INSERT OR REPLACE INTO rosters VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            [CURRENT_SEASON, tid, str(a.get("id")), a.get("fullName"), a.get("jersey"),
                             ((a.get("position") or {}).get("abbreviation")), a.get("height"), a.get("weight"),
                             ((a.get("experience") or {}).get("displayValue")),
                             ((a.get("experience") or {}).get("years")),
                             bp.get("city"), bp.get("state"), meta["received_at_ns"]])
                out["rosters"] += 1
        con.close()
    log(f"load reference: {out}")
    return out
