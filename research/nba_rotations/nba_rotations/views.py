"""Player / team view files for the desk page, generated from the SQLite store.

    views/index.json            every player and team with coverage, for search and links
    views/player/<pid>.json     every player_game row (with the team's game totals, for on/off), the lineups he played in
    views/team/<tri>.json       team_game rows, the team's player_game rows, lineup_game rows

Rows are columnar ({"cols": [...], "rows": [[...]]}) and hold counting stats only: the page sums the rows that pass
its filters and derives every rate from the sums, so the numbers always match the filter. NULL = not available.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import core, db

PG_COLS = ["gid", "date", "season", "stype", "tri", "opp", "home", "win", "starter", "status", "dnp", "src", "min", "pm",
           *db.OWN, "on_sec", *db.ON, "q_min", "q_pts", "cl_sec", "cl_pts", "cl_pf", "cl_pa"]
TG_JOIN = ["t_pts", "t_opp_pts", "t_poss", "t_opp_poss", "t_minutes"]
TEAM_COLS = ["gid", "date", "season", "stype", "opp", "home", "win", *db.TEAM, "poss", *[f"opp_{k}" for k in db.TEAM],
             "opp_poss", "minutes", "starters", "bench_pts", "q_pts"]
LU_COLS = ["gid", "date", "season", "stype", "lineup", "sec", "pts_f", "pts_a", "poss_f", "poss_a"]
JSON_COLS = {"q_min", "q_pts", "starters", "stints"}


def _cols(c, sql, args, cols):
    rows = []
    for r in c.execute(sql, args).fetchall():
        rows.append([json.loads(v) if k in JSON_COLS and isinstance(v, str) else v for k, v in zip(cols, r)])
    return {"cols": cols, "rows": rows}


def _names(c, pids) -> dict:
    pids = list(pids)
    out = {}
    for i in range(0, len(pids), 500):
        ch = pids[i:i + 500]
        for pid, name, nameI in c.execute(f"SELECT pid, name, nameI FROM players WHERE pid IN ({','.join('?' * len(ch))})", ch):
            out[pid] = nameI or name
    return out


def player_view(c, pid: str) -> dict | None:
    info = c.execute("SELECT pid, name, nameI, pos, jersey, last_team, first_date, last_date FROM players WHERE pid=?", (pid,)).fetchone()
    if not info:
        return None
    sel = ", ".join(f"pg.{k}" for k in PG_COLS) + ", tg.pts, tg.opp_pts, tg.poss, tg.opp_poss, tg.minutes, pg.stints"
    games = _cols(c, f"""SELECT {sel} FROM player_game pg JOIN team_game tg ON tg.gid = pg.gid AND tg.tri = pg.tri
                          WHERE pg.pid = ? ORDER BY pg.date""", (pid,), PG_COLS + TG_JOIN + ["stints"])
    lus = _cols(c, f"""SELECT {", ".join(LU_COLS)}, tri FROM lineup_game WHERE '-' || lineup || '-' LIKE ? ORDER BY date""",
                (f"%-{pid}-%",), LU_COLS + ["tri"])
    mates = {x for r in lus["rows"] for x in r[4].split("-")}
    return {"kind": "player", "pid": pid, "name": info[1], "nameI": info[2], "pos": info[3], "jersey": info[4],
            "team": info[5], "first_date": info[6], "last_date": info[7], "games": games, "lineups": lus,
            "names": _names(c, mates), "generated": core.now_utc().isoformat(timespec="seconds")}


def team_view(c, tri: str) -> dict:
    games = _cols(c, f"SELECT {', '.join(TEAM_COLS)} FROM team_game WHERE tri=? ORDER BY date", (tri,), TEAM_COLS)
    pcols = ["pid"] + PG_COLS
    pg = _cols(c, f"SELECT pid, {', '.join(PG_COLS)} FROM player_game WHERE tri=? ORDER BY date", (tri,), pcols)
    st = c.execute("SELECT pid, gid, stints FROM player_game WHERE tri=? AND stints IS NOT NULL", (tri,)).fetchall()
    stints = {f"{gid}:{pid}": json.loads(s) for pid, gid, s in st if s and s != "[]"}
    lus = _cols(c, f"SELECT {', '.join(LU_COLS)} FROM lineup_game WHERE tri=? ORDER BY date", (tri,), LU_COLS)
    pids = {r[0] for r in pg["rows"]} | {x for r in lus["rows"] for x in r[4].split("-")}
    # current roster = the team's latest boxscore (DNP / inactive included): the default player set on the page
    last = c.execute("SELECT gid, date, season, stype FROM team_game WHERE tri=? ORDER BY date DESC, gid DESC LIMIT 1", (tri,)).fetchone()
    roster = [r[0] for r in c.execute("SELECT pid FROM player_game WHERE gid=? AND tri=?", (last[0], tri))] if last else []
    pos = {r[0]: r[1] for r in c.execute(f"SELECT pid, pos FROM players WHERE pid IN ({','.join('?' * len(pids))})", list(pids))} if pids else {}
    from .build import ref_positions
    pos = {pid: (pos.get(pid) or ref_positions().get(pid)) for pid in pids}
    return {"kind": "team", "tri": tri, "games": games, "players": pg, "stints": stints, "lineups": lus,
            "names": _names(c, pids), "pos": pos, "roster": roster,
            "roster_from": {"gid": last[0], "date": last[1], "season": last[2], "stype": last[3]} if last else None,
            "generated": core.now_utc().isoformat(timespec="seconds")}


def write_all(data: Path = core.DATA, pids: set | None = None, tris: set | None = None, log=print) -> dict:
    """All views (or only the given players / teams) plus the index."""
    c = db.connect(data)
    out = data / "views"
    (out / "player").mkdir(parents=True, exist_ok=True)
    (out / "team").mkdir(parents=True, exist_ok=True)
    all_p = [r[0] for r in c.execute("SELECT pid FROM players")]
    all_t = [r[0] for r in c.execute("SELECT tri FROM teams")]
    n = 0
    for pid in (pids if pids is not None else all_p):
        v = player_view(c, pid)
        if v:
            core.write_json(out / "player" / f"{pid}.json", v)
            n += 1
    for tri in (tris if tris is not None else all_t):
        core.write_json(out / "team" / f"{tri}.json", team_view(c, tri))
    players = [{"pid": r[0], "name": r[1], "nameI": r[2], "pos": r[3], "team": r[4], "last_date": r[5], "gp": r[6], "seasons": r[7]}
               for r in c.execute("""SELECT p.pid, p.name, p.nameI, p.pos, p.last_team, p.last_date,
                                     SUM(CASE WHEN pg.min > 0 THEN 1 ELSE 0 END), GROUP_CONCAT(DISTINCT pg.season)
                                     FROM players p JOIN player_game pg ON pg.pid = p.pid GROUP BY p.pid ORDER BY p.name""")]
    teams = [{"tri": r[0], "games": r[1], "last_date": r[2]} for r in
             c.execute("SELECT tri, COUNT(*), MAX(date) FROM team_game GROUP BY tri ORDER BY tri")]
    c.close()
    core.write_json(out / "index.json", {"generated": core.now_utc().isoformat(timespec="seconds"), "players": players,
                                         "teams": teams, "coverage": db.coverage(data)})
    log(f"views: {n} players, {len(tris if tris is not None else all_t)} teams")
    return {"players": n}


def read_view(kind: str, ident: str, data: Path = core.DATA) -> dict | None:
    """Safe reader for the desk endpoint: ids are validated, paths never come from the request."""
    import re
    if kind == "index":
        p = data / "views" / "index.json"
    elif kind == "player" and re.fullmatch(r"\d{1,10}", ident or ""):
        p = data / "views" / "player" / f"{ident}.json"
    elif kind == "team" and re.fullmatch(r"[A-Z]{2,4}", ident or ""):
        p = data / "views" / "team" / f"{ident}.json"
    else:
        return None
    return core.read_json(p)
