"""On-disk layout under DATA (default ~/MomentoArchive/rotations/data):

    games/<season>/<gid>.json      compact game record (parse.build / box_record), one per finished game
    raw/<season>/<gid>_{box,pbp}.json.gz   raw liveData of games this package fetched itself (raw-first)
    schedule.json                  NBA season schedule (staticData), refreshed daily
    profiles.json                  per-team rotation profiles + ratings (profiles.build)
    live/<date>/<gid>.jsonl        one line per live poll: state, alerts, MCS summary, Kalshi mid
    latest.json                    what the desk ROTATIONS page reads
    backtest/                      MCS validation on last season
"""
from __future__ import annotations

import gzip
import json
import time
from pathlib import Path

from . import core, parse


def game_path(gid: str, data: Path = core.DATA) -> Path:
    return data / "games" / core.season_of(gid) / f"{gid}.json"


def save_raw(gid: str, box: dict | None, actions: list | None, data: Path = core.DATA) -> None:
    d = data / "raw" / core.season_of(gid)
    d.mkdir(parents=True, exist_ok=True)
    if box is not None:
        (d / f"{gid}_box.json.gz").write_bytes(gzip.compress(json.dumps(box).encode()))
    if actions is not None:
        (d / f"{gid}_pbp.json.gz").write_bytes(gzip.compress(json.dumps(actions).encode()))


def box_record(gid: str, box: dict) -> dict:
    """A box-only record (no stints): used for seasons where only boxscores are fetched (priors)."""
    team = {}
    players = {}
    for side in ("homeTeam", "awayTeam"):
        t = box[side]
        s = t.get("statistics", {})
        poss = s.get("fieldGoalsAttempted", 0) + 0.44 * s.get("freeThrowsAttempted", 0) \
            - s.get("reboundsOffensive", 0) + s.get("turnovers", 0) + s.get("turnoversTeam", 0)
        team[t["teamTricode"]] = {"pts": t.get("score"), "poss": round(poss, 1), "fga": s.get("fieldGoalsAttempted"),
                                  "fta": s.get("freeThrowsAttempted"), "oreb": s.get("reboundsOffensive"),
                                  "tov": s.get("turnovers", 0) + s.get("turnoversTeam", 0)}
        for p in t.get("players", []):
            st = p.get("statistics", {})
            players[str(p["personId"])] = {
                "name": p.get("name"), "nameI": p.get("nameI"), "team": t["teamTricode"], "pos": p.get("position"),
                "starter": p.get("starter") == "1", "min": parse.minutes_of(st.get("minutes")), "pts": st.get("points", 0),
                "pf": st.get("foulsPersonal", 0), "dnp": p.get("notPlayingReason"), "status": p.get("status"),
                "pm": st.get("plusMinusPoints"), "stints": None,
            }
    return {"gid": gid, "season": core.season_of(gid), "stype": core.stype_of(gid), "date": box.get("gameEt", "")[:10],
            "tip": box.get("gameTimeUTC"), "home": box["homeTeam"]["teamTricode"], "away": box["awayTeam"]["teamTricode"],
            "status": box.get("gameStatus"), "periods": box.get("period"), "team": team, "players": players,
            "box_only": True}


def fetch_game(gid: str, data: Path = core.DATA, pbp_dir: Path | None = None, box_only: bool = False,
               keep_raw: bool = True) -> dict:
    """Fetch (or read the local pbp copy of) one finished game and store its record."""
    box = core.boxscore(gid)
    if box.get("gameStatus") != 3:
        raise core.HttpError(f"{gid} not final (status {box.get('gameStatus')})")
    if box_only:
        rec = box_record(gid, box)
    else:
        actions = None
        if pbp_dir and (pbp_dir / f"{gid}.json").exists():
            actions = json.loads((pbp_dir / f"{gid}.json").read_text())["game"]["actions"]
        if actions is None:
            actions = core.playbyplay(gid)
        rec = parse.build(gid, actions, box)
        rec["source"]["fetched_at"] = core.now_utc().isoformat(timespec="seconds")
        if keep_raw:
            save_raw(gid, box, actions, data)
    core.write_json(game_path(gid, data), rec)
    if not box_only:
        from . import db
        db.upsert_game(rec, data)
    return rec


def box_digest(box: dict) -> str:
    """Hash of what a stat correction changes: both teams' player and team statistics, the score and status."""
    import hashlib
    part = {side: {"score": box[side].get("score"), "stats": box[side].get("statistics"),
                   "players": [(p.get("personId"), p.get("status"), p.get("statistics")) for p in box[side].get("players", [])]}
            for side in ("homeTeam", "awayTeam")}
    part["status"] = box.get("gameStatus")
    return hashlib.sha1(json.dumps(part, sort_keys=True).encode()).hexdigest()[:16]


def refresh_game(gid: str, data: Path = core.DATA) -> str:
    """Re-check a recently finished game: 'new' (stored for the first time), 'corrected' (the boxscore changed:
    play-by-play refetched, record + database rows replaced), 'same', or 'not final'."""
    box = core.boxscore(gid)
    if box.get("gameStatus") != 3:
        return "not final"
    rp = data / "raw" / core.season_of(gid) / f"{gid}_box.json.gz"
    old = core.read_json(rp) if rp.exists() else None
    if old and game_path(gid, data).exists() and box_digest(old) == box_digest(box):
        return "same"
    actions = core.playbyplay(gid)
    rec = parse.build(gid, actions, box)
    rec["source"]["fetched_at"] = core.now_utc().isoformat(timespec="seconds")
    save_raw(gid, box, actions, data)
    core.write_json(game_path(gid, data), rec)
    from . import db
    db.upsert_game(rec, data)
    return "corrected" if old else "new"


def load_season(season: str, data: Path = core.DATA) -> list[dict]:
    d = data / "games" / season
    out = [r for r in (core.read_json(p) for p in sorted(d.glob("*.json"))) if r]
    out.sort(key=lambda r: (r.get("tip") or r.get("date") or "", r["gid"]))
    return out


def backfill(gids: list[str], data: Path = core.DATA, pbp_dir: Path | None = None, box_only: bool = False,
             gap: float = 0.12, log=print) -> dict:
    done = err = skip = 0
    for i, gid in enumerate(gids):
        cur = core.read_json(game_path(gid, data)) if game_path(gid, data).exists() else None
        if cur and (box_only or cur.get("schema") == parse.SCHEMA):
            skip += 1
            continue
        try:
            fetch_game(gid, data, pbp_dir, box_only, keep_raw=True)
            done += 1
        except (core.HttpError, KeyError, ValueError) as e:
            err += 1
            log(f"  {gid}: {e}")
        if i % 100 == 0:
            log(f"  {i}/{len(gids)} done={done} skip={skip} err={err}")
        time.sleep(gap)
    return {"done": done, "skip": skip, "err": err}
