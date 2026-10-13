"""Box scores, graded prop picks, author records and board accuracy.

Box score: cdn.nba.com liveData boxscore_<gameId>.json (personId-keyed, so a matched player needs no name
logic); kept in DATA/box/<gameId>.json once the game is final. A player who did not play voids the pick (V),
as the books and boards do.

Pick grading reuses research/nba_predictions/grade.py: the same latest-pre-tip rule, the same W-L-P / Wilson
95% / Brier / Beta(20, 20) shrunk-skill record (`benchmarks`). The record key there is (source, author,
market); here market = the stat code, plus an "all" row per author across stats.

Board accuracy: for each site, its last pre-tip main line on every player stat vs the box score: how often
the over hit (Wilson interval; a well-set line sits near 50%), mean signed miss (actual - line) and mean
absolute miss.
"""
from __future__ import annotations

import json
from collections import defaultdict

from nba_predictions import grade as pgrade

from . import core, store

BOX_URL = "https://cdn.nba.com/static/json/liveData/boxscore/boxscore_{gid}.json"


def box_path(gid: str):
    return core.DATA / "box" / f"{gid}.json"


def load_box(gid: str) -> dict | None:
    p = box_path(gid)
    return json.loads(p.read_text()) if p.exists() else None


def fetch_box(f: core.Fetcher, gid: str) -> dict | None:
    """The final box score, compacted to {personId: {name, team, played, statistics}}; None until final."""
    try:
        d = f.json(BOX_URL.format(gid=gid), core.NBA_HEADERS)["game"]
    except Exception:  # noqa: BLE001 - not posted yet / 403 / network: try again next run
        return None
    if d.get("gameStatus") != 3:
        return None
    players = {}
    for side in ("homeTeam", "awayTeam"):
        t = d[side]
        for p in t.get("players", []):
            players[str(p["personId"])] = {"name": p.get("name") or f'{p.get("firstName")} {p.get("familyName")}',
                                           "team": t.get("teamTricode"), "played": p.get("played") == "1",
                                           "statistics": p.get("statistics") or {}}
    out = {"game_id": gid, "final": True, "status_text": d.get("gameStatusText"), "players": players,
           "fetched_at": core.iso(core.now_utc())}
    box_path(gid).parent.mkdir(parents=True, exist_ok=True)
    box_path(gid).write_text(json.dumps(out, separators=(",", ":")))
    return out


def person_of(box: dict, pkey: str, name: str | None) -> dict | None:
    if pkey.startswith("nba:"):
        return box["players"].get(pkey[4:])
    n = pkey[5:] if pkey.startswith("name:") else core.norm_name(name)
    hits = [p for p in box["players"].values() if core.norm_name(p["name"]) == n]
    return hits[0] if len(hits) == 1 else None


def actual(box: dict, pkey: str, stat: str, name: str | None = None) -> tuple[float | None, str]:
    """(value, status): status 'ok' | 'dnp' (void) | 'missing' | 'ungradable'."""
    if not core.gradable(stat):
        return None, "ungradable"
    p = person_of(box, pkey, name)
    if not p:
        return None, "missing"
    if not p["played"]:
        return None, "dnp"
    return core.stat_value(stat, p["statistics"]), "ok"


def latest_per_key(picks: list[dict]) -> list[dict]:
    best: dict[tuple, dict] = {}
    for p in picks:
        k = (p["game_id"], p["source"], p["author"], p["pkey"], p["stat"])
        cur = best.get(k)
        rank = (p["capture"] == "pre_tip", p["captured_at"])
        if cur is None or rank > (cur["capture"] == "pre_tip", cur["captured_at"]):
            best[k] = p
    return list(best.values())


def grade_pick(p: dict, box: dict | None) -> dict:
    if not box or p["line"] is None:
        return {**p, "result": None}
    v, st = actual(box, p["pkey"], p["stat"], p.get("name"))
    if st != "ok":
        return {**p, "result": "V" if st == "dnp" else None, "actual": None, "grade_note": st}
    d = v - p["line"] if p["side"] == "over" else p["line"] - v
    return {**p, "actual": v, "result": "P" if d == 0 else "W" if d > 0 else "L", "y": int(d > 0)}


def graded(picks: list[dict], boxes: dict[str, dict]) -> list[dict]:
    return [grade_pick(p, boxes.get(p["game_id"])) for p in latest_per_key(picks)]


def author_records(rows: list[dict]) -> list[dict]:
    """nba_predictions.grade.benchmarks over prop rows: market = stat, plus an 'all' row per author."""
    rr = []
    for r in rows:
        if r["result"] not in ("W", "L", "P"):
            continue
        base = {**r, "market": r["stat"]}
        rr.append(base)
        rr.append({**base, "market": "all"})
    return pgrade.benchmarks(rr)


def board_accuracy(games: list[dict], boxes: dict[str, dict]) -> list[dict]:
    """Per (site, stat) and per (site, 'all'): the closing main line against the box score."""
    acc: dict[tuple, list] = defaultdict(list)
    for g in games:
        box = boxes.get(g["game_id"])
        if not box:
            continue
        close = store.line_at(store.read_series(g["game_id"]), g["tip"])
        for (pkey, stat, site, variant), r in close.items():
            if variant != "main" or r.get("line") is None:
                continue
            v, st = actual(box, pkey, stat)
            if st != "ok":
                continue
            row = {"over": v > r["line"], "push": v == r["line"], "miss": v - r["line"], "kind": r["kind"],
                   "season_type": g["season_type"]}
            acc[(site, stat)].append(row)
            acc[(site, "all")].append(row)
    out = []
    for (site, stat), rs in acc.items():
        n = sum(not x["push"] for x in rs)
        w = sum(x["over"] for x in rs)
        lo, hi = pgrade.wilson(w, n)
        out.append({"site": site, "kind": rs[0]["kind"], "stat": stat, "n": len(rs), "over": w, "pushes": len(rs) - n,
                    "over_rate": round(w / n, 4) if n else None, "ci_lo": lo, "ci_hi": hi,
                    "mean_miss": round(sum(x["miss"] for x in rs) / len(rs), 3),
                    "mae": round(sum(abs(x["miss"]) for x in rs) / len(rs), 3)})
    out.sort(key=lambda b: (b["stat"] != "all", b["stat"], -b["n"]))
    return out
