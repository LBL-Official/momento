"""Verify stored player / team records against an independent source: ESPN's boxscore (game summary).

    python3 research/nba_rotations/tools/verify_sources.py [n_games]

Samples finished 2025-26 regular-season games that have an ESPN event id (backtest/espn_closes.json), compares
every player's MIN / PTS / REB / AST / STL / BLK / TOV / PF / FGM-A / 3PM-A / FTM-A and the team points, and writes
backtest/verify_sources.json. Names are matched after normalization; unmatched players are listed.
"""
from __future__ import annotations

import gzip
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from nba_rotations import build, core, db  # noqa: E402

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event="


def espn_box(eid: str) -> dict:
    p = core.DATA / "raw" / "espn" / f"summary_{eid}.json.gz"
    if p.exists():
        s = json.loads(gzip.decompress(p.read_bytes()))
    else:
        b = core.http_get(ESPN + eid)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(gzip.compress(b))
        s = json.loads(b)
        time.sleep(0.25)
    out = {}
    for t in (s.get("boxscore") or {}).get("players", []):
        tri = build.ESPN_TO_NBA.get(t["team"]["abbreviation"], t["team"]["abbreviation"])
        st = t["statistics"][0]
        keys = st.get("names") or st.get("labels")
        for a in st.get("athletes", []):
            if not a.get("stats"):
                continue
            row = dict(zip(keys, a["stats"]))
            out[(tri, build.norm_name(a["athlete"]["displayName"]))] = row
    return out


def split(x):
    a, b = str(x).split("-")
    return int(a), int(b)


def main(n=40):
    closes = core.read_json(core.DATA / "backtest" / "espn_closes.json", {}) or {}
    c = db.connect()
    gids = [r[0] for r in c.execute("SELECT gid FROM games WHERE season='2025-26' AND stype='regular' AND has_box=1")]
    gids = [g for g in gids if g in closes]
    random.Random(7).shuffle(gids)
    gids = gids[:n]
    fields = ["min", "pts", "reb", "ast", "stl", "blk", "tov", "pf", "fg", "fg3", "ft"]
    mism, checked, unmatched, team_bad = [], 0, [], []
    for gid in gids:
        try:
            eb = espn_box(closes[gid]["espn"])
        except (core.HttpError, ValueError, KeyError) as e:
            print("espn", gid, e)
            continue
        rows = c.execute("""SELECT p.name, pg.tri, pg.min_box, pg.pts, pg.oreb + pg.dreb, pg.ast, pg.stl, pg.blk, pg.tov, pg.pf,
                                   pg.fgm, pg.fga, pg.fg3m, pg.fg3a, pg.ftm, pg.fta
                            FROM player_game pg JOIN players p ON p.pid = pg.pid WHERE pg.gid=? AND pg.min_box > 0""", (gid,)).fetchall()
        for r in rows:
            e = eb.get((r[1], build.norm_name(r[0])))
            if not e:
                unmatched.append((gid, r[1], r[0]))
                continue
            checked += 1
            mine = {"min": round(r[2]), "pts": r[3], "reb": r[4], "ast": r[5], "stl": r[6], "blk": r[7], "tov": r[8], "pf": r[9],
                    "fg": (r[10], r[11]), "fg3": (r[12], r[13]), "ft": (r[14], r[15])}
            espn = {"min": int(e.get("MIN") or 0), "pts": int(e.get("PTS")), "reb": int(e.get("REB")), "ast": int(e.get("AST")),
                    "stl": int(e.get("STL")), "blk": int(e.get("BLK")), "tov": int(e.get("TO")), "pf": int(e.get("PF")),
                    "fg": split(e.get("FG")), "fg3": split(e.get("3PT")), "ft": split(e.get("FT"))}
            for f in fields:
                ok = abs(mine[f] - espn[f]) <= 1 if f == "min" else mine[f] == espn[f]
                if not ok:
                    mism.append({"gid": gid, "player": r[0], "field": f, "ours": mine[f], "espn": espn[f]})
        for tri, pts in c.execute("SELECT tri, pts FROM team_game WHERE gid=?", (gid,)):
            s = sum(v["PTS"] and int(v["PTS"]) or 0 for (t, _), v in eb.items() if t == tri)
            if s != pts:
                team_bad.append({"gid": gid, "tri": tri, "ours": pts, "espn_sum": s})
    rep = {"games": len(gids), "player_lines_checked": checked, "field_mismatches": len(mism), "mismatches": mism[:50],
           "unmatched_names": unmatched[:50], "n_unmatched": len(unmatched), "team_points_mismatch": team_bad,
           "note": "MIN compared within 1 (ESPN rounds); every other field exact"}
    core.write_json(core.DATA / "backtest" / "verify_sources.json", rep, indent=1)
    print(json.dumps({k: v for k, v in rep.items() if k not in ("mismatches", "unmatched_names")}, indent=1))
    for m in mism[:10]:
        print(m)
    print(unmatched[:10])


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 40)
