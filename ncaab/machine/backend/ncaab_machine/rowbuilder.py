"""Team-game row builder: STRYKE-NCAAB store (read-only DuckDB) -> the rows `estimation.fit` / `releases.fit_for_release` consume.

One row per team-game for COMPLETED games of one season, built from the play-by-play (possessions.parse_game: poss, fg2/fg3, fta/ftm, ft_trips,
tov, oreb_cont, and1, trips3, pf) plus game facts (date_et, home, neutral, ESPN conference ids, venue_state, periods, points). Point-in-time by
construction when you pass `before_date`: only games dated strictly before it are returned (a game's outcome is known only after it is played).
Parsed games are cached (jsonl, append-only keyed by game_id) so a daily refresh parses only the new games; the cache stores parser outputs only.

    rows = build_rows(db_path, "2026-27", before_date="2026-12-05", cache=Path("~/MomentoArchive/ncaab/machine/rows_cache.jsonl"))
    cs   = releases.fit_for_release(spec, context.add_context(rows) if spec["settings"].get("requires_context") else rows, train_through=last_date)
Defects handled as in the V1 evaluation: games with < MIN_TEAM_POSS possessions per team (partial feeds) are dropped and reported in `stats`.
RAM: one game's plays at a time, DuckDB memory limit 2 GB.
"""
from __future__ import annotations

import json
from pathlib import Path

from .possessions import parse_game

MIN_TEAM_POSS = 45
PARSER_VERSION = "possessions-1.0"          # bump invalidates the cache


def _load_cache(p: Path | None) -> dict:
    out: dict = {}
    if p and Path(p).exists():
        for line in Path(p).read_text().splitlines():
            if line.strip():
                d = json.loads(line)
                if d.get("parser") == PARSER_VERSION:
                    out[d["game_id"]] = d
    return out


def build_rows(db_path, season: str = "2026-27", before_date: str | None = None, cache: Path | None = None, stats: dict | None = None) -> list[dict]:
    import duckdb
    con = duckdb.connect(str(db_path), read_only=True)
    con.execute("pragma memory_limit='2GB'"); con.execute("pragma threads=2")
    q = ("select game_id, strftime(date_et, '%Y-%m-%d') date, home_team_id, away_team_id, home_score, away_score, neutral_site, conference_competition, "
         "home_conf_id, away_conf_id, venue_state, periods from games where season=? and completed and home_score is not null")
    args = [season]
    if before_date:
        q += " and date_et < ?"; args.append(before_date)
    games = con.execute(q + " order by date_et, game_id", args).fetchall()
    cached = _load_cache(cache)
    new_lines, rows = [], []
    dropped = []
    for (gid, date, h, a, hs, as_, neu, confc, hc, ac, vs, per) in games:
        c = cached.get(gid)
        if c is None:
            pl = con.execute("select period, clock_seconds, type_text, team_id, scoring, score_value, shooting, text from plays where game_id=? order by seq",
                             [gid]).fetchdf().to_dict("records")
            if len(pl) < 100:
                dropped.append(gid); continue
            c = {"parser": PARSER_VERSION, "game_id": gid, "teams": parse_game(pl, h, a)["teams"]}
            new_lines.append(json.dumps(c))
        t = c["teams"]
        if min(t[h]["poss"], t[a]["poss"]) < MIN_TEAM_POSS:
            dropped.append(gid); continue
        for team, opp, home, tc, oc, pts in ((h, a, True, hc, ac, hs), (a, h, False, ac, hc, as_)):
            rows.append({"date": date, "season": season, "game_id": gid, "team": team, "opp": opp, "home": home, "neutral": bool(neu),
                         "conf": bool(confc), "venue_state": vs, "team_conf": str(tc) if tc not in (None, "None") else "NONE",
                         "opp_conf": str(oc) if oc not in (None, "None") else "NONE", "pts": int(pts), "periods": int(per or 2), **t[team]})
    con.close()
    if cache and new_lines:
        Path(cache).parent.mkdir(parents=True, exist_ok=True)
        with open(cache, "a") as f:
            f.write("\n".join(new_lines) + "\n")
    if stats is not None:
        stats.update({"games": len(rows) // 2, "dropped_defective": len(dropped), "dropped_ids": dropped[:20], "newly_parsed": len(new_lines),
                      "last_date": max((r["date"] for r in rows), default=None)})
    return rows
