"""CLI.

    python3 -m nba_rotations.run daily            refresh schedule, store finished games, try stats.nba.com, write latest.json
    python3 -m nba_rotations.run live             30 s poller: runs while a game on the slate is live (or tips within
                                                  2 h), exits otherwise; one instance at a time (lock)
    python3 -m nba_rotations.run build            rewrite latest.json from what is stored (no live fetch)
    python3 -m nba_rotations.run replay <gid>     replay a finished game through the live pipeline (verification)
    python3 -m nba_rotations.run backfill <season> [--box-only] [--pbp-dir DIR]

Research only: reads public NBA / Kalshi data, writes files under DATA, submits nothing.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import fcntl
import json
import sys
import time
import traceback
from pathlib import Path

from . import build, core, db, mcs, parse, store
from . import views as vw

LIVE_GAP = 30.0


def log(*a):
    print(dt.datetime.now(core.PT).strftime("%m-%d %H:%M:%S"), *a, flush=True)


def slate_date(now: dt.datetime | None = None) -> dt.date:
    """The ET game day, rolled at 06:00 ET so a late game still counts as tonight's."""
    now = now or core.now_utc()
    return (now.astimezone(core.ET) - dt.timedelta(hours=6)).date()


# ---------------------------------------------------------------- schedule

def refresh_schedule(data: Path = core.DATA) -> dict:
    s = core.schedule()
    games = []
    for d in s["gameDates"]:
        for g in d["games"]:
            games.append({"gid": g["gameId"], "date": g["gameDateEst"][:10], "tip": g["gameDateTimeUTC"],
                          "home": g["homeTeam"]["teamTricode"], "away": g["awayTeam"]["teamTricode"],
                          "home_name": f'{g["homeTeam"].get("teamCity", "")} {g["homeTeam"].get("teamName", "")}'.strip(),
                          "away_name": f'{g["awayTeam"].get("teamCity", "")} {g["awayTeam"].get("teamName", "")}'.strip(),
                          "status": g["gameStatus"], "label": g.get("gameLabel") or ""})
    doc = {"season": s["seasonYear"], "fetched": core.now_utc().isoformat(timespec="seconds"), "games": games}
    core.write_json(data / "schedule.json", doc)
    return doc


def load_schedule(data: Path = core.DATA) -> dict:
    s = core.read_json(data / "schedule.json")
    if not s:
        s = refresh_schedule(data)
    return s


def next_day_with_games(day: dt.date, data: Path = core.DATA) -> dt.date | None:
    dates = sorted({g["date"] for g in load_schedule(data)["games"] if g["date"] > day.isoformat() and g["gid"][2] in "12456"})
    return dt.date.fromisoformat(dates[0]) if dates else None


def page_days(day: dt.date, data: Path = core.DATA) -> list[dt.date]:
    """Tonight's slate, plus the next game day once tonight's games are all stored as final (or there are none)."""
    sl = slate(day, data)
    if sl and not all(store.game_path(g["gid"], data).exists() for g in sl):
        return [day]
    nd = next_day_with_games(day, data)
    return [day] + ([nd] if nd else [])


def slate(day: dt.date, data: Path = core.DATA) -> list[dict]:
    out = []
    for g in load_schedule(data)["games"]:
        if g["date"] == day.isoformat() and g["gid"][2] in "12456":
            out.append(dict(g, stype=core.stype_of(g["gid"])))
    out.sort(key=lambda g: (g["tip"], g["gid"]))
    return out


# ---------------------------------------------------------------- context

def context(day: dt.date, data: Path = core.DATA) -> build.Context:
    cur_s = build.season_for(day)
    cur = [g for g in store.load_season(cur_s, data) if (g.get("date") or "") < day.isoformat()]
    last = store.load_season(build.prev_season(cur_s), data)
    return build.Context(cur, last)


def store_finished(data: Path = core.DATA, until: dt.date | None = None) -> int:
    """Store every finished game of the current schedule not stored yet (raw kept)."""
    n = 0
    until = until or slate_date()
    for g in load_schedule(data)["games"]:
        if g["date"] > until.isoformat() or g["gid"][2] not in "12456":
            continue
        if store.game_path(g["gid"], data).exists():
            continue
        if g["date"] < until.isoformat() or g["status"] == 3:
            try:
                store.fetch_game(g["gid"], data)
                n += 1
                time.sleep(0.2)
            except core.HttpError as e:
                log("store", g["gid"], e)
    return n


def stats_nba_probe(data: Path = core.DATA) -> dict:
    """One cheap stats.nba.com call per day; the result only goes on the page's Sources line."""
    c = core.StatsClient(data)
    d = c.get("leaguedashteamstats", {"Season": build.season_for(slate_date()), "SeasonType": "Regular Season",
                                      "MeasureType": "Advanced", "PerMode": "PerGame", "LeagueID": "00"})
    return dict(c.status(), got=bool(d))


# ---------------------------------------------------------------- latest.json

def label_of(cal: dict) -> str:
    if not cal.get("validated"):
        return "RESEARCH · UNCALIBRATED"
    k = ((cal.get("summary") or {}).get("vs_kalshi_tip") or {})
    if k.get("brier_mcs_p") is not None and k.get("brier_kalshi_tip") is not None and k["brier_mcs_p"] >= k["brier_kalshi_tip"]:
        return f"RESEARCH · BACKTEST: MARKET BETTER (Brier {k['brier_mcs_p']} vs Kalshi {k['brier_kalshi_tip']})"
    return "RESEARCH · BACKTESTED"


def write_latest(views: list[dict], day: dt.date, data: Path = core.DATA, extra: dict | None = None) -> dict:
    cal = core.read_json(data / "calibration.json") or {}
    prev = core.read_json(data / "latest.json") or {}
    doc = {
        "generated": core.now_utc().isoformat(timespec="seconds"), "date": day.isoformat(), "games": views,
        "calibration": {k: cal.get(k) for k in ("validated", "source", "params", "summary", "generated")} if cal else None,
        "sources": dict(prev.get("sources") or {}, **(extra or {}).get("sources", {})),
        "research_only": True,
        "label": label_of(cal),
    }
    if extra:
        doc.update({k: v for k, v in extra.items() if k != "sources"})
    core.write_json(data / "latest.json", doc)
    return doc


def pregame_views(day: dt.date, data: Path = core.DATA, n_sims: int = 4000) -> list[dict]:
    ctx = context(day, data)
    preds = core.read_json(core.PRED_LATEST)
    news = build.news_outs(day.isoformat())
    params = mcs.Params.load(data)
    views = []
    for g in [g for d in page_days(day, data) for g in slate(d, data)]:
        rec = core.read_json(store.game_path(g["gid"], data))
        try:
            v = build.game_view(ctx, g, preds=preds, news=news, n_sims=n_sims, params=params)
        except Exception as e:  # one broken game must not blank the page
            log("view", g["gid"], repr(e))
            traceback.print_exc()
            continue
        if rec:
            v["final"] = {"home": rec["team"][g["home"]]["pts"], "away": rec["team"][g["away"]]["pts"]}
            v["status"] = 3
        views.append(v)
    return views


def cmd_daily(data: Path = core.DATA) -> int:
    """Exit 1 when the NBA data could not be reached, so the ops supervisor (ops/launchd/momento_job.py) retries."""
    day = slate_date()
    src = {}
    try:
        refresh_schedule(data)
        src["nba_liveData"] = {"ok": True, "via": "S3 mirror", "at": core.now_utc().isoformat(timespec="seconds")}
    except core.HttpError as e:
        src["nba_liveData"] = {"ok": False, "error": str(e)[:300]}
        log("liveData unreachable:", str(e)[:200])
        return 1
    n = store_finished(data)
    log("stored", n, "finished games")
    try:
        vw.write_all(data, log=log)
        src["store"] = {"coverage": db.coverage(data), "views_at": core.now_utc().isoformat(timespec="seconds")}
    except Exception as e:  # the views must never block the pregame page
        log("views", repr(e))
    src["stats_nba"] = stats_nba_probe(data)
    views = pregame_views(day, data)
    write_latest(views, day, data, {"sources": src, "mode": "pregame"})
    log("latest.json", len(views), "games")
    return 0


# ---------------------------------------------------------------- live

def live_record(gid: str, box: dict, actions: list) -> dict:
    rec = parse.build(gid, actions, box)
    p = box.get("period") or 1
    rec["_period"] = p
    rec["_clock"] = box.get("gameClock")
    rec["_now_el"] = parse.elapsed(p, box.get("gameClock")) if p else 0.0
    return rec


def gap_since(p: Path, now: dt.datetime, limit: float = 90.0) -> float | None:
    """Seconds since the last live snapshot of this game when more than `limit` (a missed stretch), else None."""
    try:
        with p.open("rb") as f:
            f.seek(max(0, p.stat().st_size - 4096))
            last = f.read().decode("utf-8", "replace").strip().splitlines()[-1]
        t = dt.datetime.fromisoformat(json.loads(last)["at"])
    except (OSError, ValueError, KeyError, IndexError):
        return None
    s = (now - t).total_seconds()
    return round(s) if s > limit else None


def live_tick(day: dt.date, data: Path = core.DATA, n_sims: int = 3000) -> tuple[bool, bool]:
    """One poll. Returns (any_live, any_soon)."""
    sl = [g for d in page_days(day, data) for g in slate(d, data)]
    try:
        sb = {g["gameId"]: g for g in core.scoreboard().get("games", [])}
    except core.HttpError:
        raise                     # offline: cmd_live logs it once and exits; launchd retries in 30 s
    ctx = context(day, data)
    preds = core.read_json(core.PRED_LATEST)
    news = build.news_outs(day.isoformat())
    params = mcs.Params.load(data)
    views, any_live, any_soon = [], False, False
    now = core.now_utc()
    for g in sl:
        s = sb.get(g["gid"])
        status = s["gameStatus"] if s else g["status"]
        g = dict(g, status=status)
        tip = dt.datetime.fromisoformat(g["tip"].replace("Z", "+00:00"))
        if status == 1 and tip - now < dt.timedelta(hours=2):
            any_soon = True
        box = rec = kal = None
        if status == 2:
            any_live = True
            try:
                box = core.boxscore(g["gid"])
                actions = core.playbyplay(g["gid"])
                rec = live_record(g["gid"], box, actions)
                if box.get("gameStatus") == 3:
                    status = g["status"] = 3
            except (core.HttpError, KeyError, ValueError) as e:
                log("live", g["gid"], e)
        if status == 3 and not store.game_path(g["gid"], data).exists():
            try:
                fr = store.fetch_game(g["gid"], data)
                vw.write_all(data, pids={p for p in fr["players"]}, tris={g["home"], g["away"]}, log=log)
            except (core.HttpError, KeyError, ValueError) as e:
                log("store", g["gid"], e)
        if status in (1, 2):
            kal = core.kalshi_home_mid(dt.date.fromisoformat(g["date"]), g["away"], g["home"])
        try:
            v = build.game_view(ctx, g, live_rec=rec, box=box, kalshi=kal, preds=preds, news=news, n_sims=n_sims, params=params)
        except Exception as e:
            log("view", g["gid"], repr(e))
            traceback.print_exc()
            continue
        if status == 3:
            fr = core.read_json(store.game_path(g["gid"], data))
            if fr:
                v["final"] = {"home": fr["team"][g["home"]]["pts"], "away": fr["team"][g["away"]]["pts"]}
        views.append(v)
        if status == 2 and v.get("mcs"):
            p = data / "live" / g["date"] / f"{g['gid']}.jsonl"
            gap = gap_since(p, now)
            if gap:   # polls were missed (sleep / offline): the state above was rebuilt from the full play-by-play
                v["state"]["reconstructed_after_gap_s"] = gap
            snap = {"at": now.isoformat(timespec="seconds"), "state": v["state"], "p_home": v["mcs"]["p_home"],
                    "gap_s": gap,
                    "margin_q": v["mcs"]["margin_q"], "total_q": v["mcs"]["total_q"], "kalshi": kal,
                    "alerts": {t: v["teams"][t].get("live", {}).get("alerts") for t in v["teams"]},
                    "oncourt": {t: v["teams"][t].get("live", {}).get("oncourt") for t in v["teams"]}}
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a") as f:
                f.write(json.dumps(snap) + "\n")
    write_latest(views, day, data, {"mode": "live" if any_live else "pregame",
                                    "sources": {"nba_liveData": {"ok": bool(sb), "via": "S3 mirror",
                                                                 "at": now.isoformat(timespec="seconds")}}})
    return any_live, any_soon


OFFLINE = ".offline"


def online_now(data: Path = core.DATA) -> bool:
    """One cheap probe of the liveData mirror. Offline: log only the first poll of an outage, then stay quiet
    (launchd starts this every 30 s); the next poll that gets through logs how long the outage lasted."""
    flag = data / OFFLINE
    try:
        core.http_get(f"{core.S3}/liveData/scoreboard/todaysScoreboard_00.json", timeout=6)
    except core.HttpError as e:
        if not flag.exists():
            flag.write_text(core.now_utc().isoformat(timespec="seconds"))
            log("offline: liveData unreachable; polls stay quiet until it is back", str(e)[:120])
        return False
    if flag.exists():
        since = flag.read_text().strip()
        flag.unlink(missing_ok=True)
        log(f"back online (offline since {since}); every game is rebuilt from its full play-by-play")
    return True


def cmd_live(data: Path = core.DATA, once: bool = False) -> None:
    data.mkdir(parents=True, exist_ok=True)
    lock = open(data / ".live.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    day = slate_date()
    sl = slate(day, data)
    now = core.now_utc()
    # cheap exit: nothing on the slate tips within 20 min or is in progress (by schedule time + 4 h)
    def window(g):
        tip = dt.datetime.fromisoformat(g["tip"].replace("Z", "+00:00"))
        return tip - dt.timedelta(hours=2) <= now <= tip + dt.timedelta(hours=4) and not \
            store.game_path(g["gid"], data).exists()
    if not any(window(g) for g in sl) and not once:
        return
    if not online_now(data):
        return
    log("live poller start", day, len(sl), "games")
    while True:
        t0 = time.monotonic()
        try:
            any_live, any_soon = live_tick(day, data)
        except core.HttpError:
            online_now(data)          # logs the outage once; launchd restarts the poller in 30 s
            return
        except Exception as e:
            log("tick", repr(e))
            traceback.print_exc()
            any_live, any_soon = True, False
        if once or not (any_live or any_soon):
            log("live poller exit (no game live)")
            return
        time.sleep(max(1.0, LIVE_GAP - (time.monotonic() - t0)))


# ---------------------------------------------------------------- replay (verification on a finished game)

def cmd_replay(gid: str, data: Path = core.DATA, step_min: float = 3.0, n_sims: int = 2000, write: bool = True) -> list[dict]:
    """Feed a finished game's play-by-play to the live pipeline as it stood every `step_min` minutes."""
    box = core.boxscore(gid)
    actions = core.playbyplay(gid)
    day = dt.date.fromisoformat(box["gameEt"][:10])
    ctx = context(day, data)
    preds = core.read_json(core.PRED_LATEST)
    g = {"gid": gid, "date": day.isoformat(), "tip": box.get("gameTimeUTC"), "home": box["homeTeam"]["teamTricode"],
         "away": box["awayTeam"]["teamTricode"], "stype": core.stype_of(gid)}
    end = max(parse.elapsed(a["period"], a.get("clock")) for a in actions if a.get("period"))
    frames = []
    t = step_min * 60
    while True:
        tt = min(t, end - 1)
        acts = [a for a in actions if a.get("period") and parse.elapsed(a["period"], a.get("clock")) <= tt]
        last = acts[-1]
        b = copy.deepcopy(box)
        b["gameStatus"] = 2
        b["period"] = last["period"]
        b["gameClock"] = last["clock"]
        b["homeTeam"]["score"] = int(last.get("scoreHome") or 0)
        b["awayTeam"]["score"] = int(last.get("scoreAway") or 0)
        for side in ("homeTeam", "awayTeam"):
            for p in b[side]["players"]:
                p["status"] = "ACTIVE" if p.get("status") == "ACTIVE" else p.get("status")
        rec = live_record(gid, b, acts)
        v = build.game_view(ctx, dict(g, status=2), live_rec=rec, box=b, preds=preds, n_sims=n_sims, windows=())
        frames.append({"elapsed_min": round(tt / 60, 1), "period": last["period"], "clock": last["clock"],
                       "score": [b["awayTeam"]["score"], b["homeTeam"]["score"]], "p_home": v["mcs"]["p_home"],
                       "margin_q": v["mcs"]["margin_q"],
                       "oncourt": {k: [r["name"] for r in v["teams"][k]["live"]["rows"] if r["on"]] for k in v["teams"]},
                       "alerts": {k: v["teams"][k]["live"]["alerts"] for k in v["teams"]}, "view": v})
        if tt >= end - 1:
            break
        t += step_min * 60
    final = (box["awayTeam"]["score"], box["homeTeam"]["score"])
    if write:
        out = {"gid": gid, "final": final, "generated": core.now_utc().isoformat(timespec="seconds"),
               "frames": [{k: v for k, v in f.items() if k != "view"} for f in frames], "last_view": frames[-1]["view"]}
        core.write_json(data / "replay" / f"{gid}.json", out)
    return frames


def cmd_refresh(data: Path = core.DATA, hours: float = 48) -> int:
    """Every 30 min (ops supervisor job rotations-refresh): store new finals and re-ingest any game of the last
    `hours` whose boxscore changed (stat corrections), then rewrite the affected player / team views and the page.
    Exit 1 when offline so the supervisor retries."""
    if not online_now(data):
        return 1
    now = core.now_utc()
    changed, n_seen = {}, 0
    for g in load_schedule(data)["games"]:
        if g["gid"][2] not in "12456":
            continue
        tip = dt.datetime.fromisoformat(g["tip"].replace("Z", "+00:00"))
        if not (now - dt.timedelta(hours=hours) <= tip <= now - dt.timedelta(hours=2)):
            continue
        n_seen += 1
        try:
            r = store.refresh_game(g["gid"], data)
        except core.HttpError as e:
            log("refresh", g["gid"], str(e)[:120])
            continue
        if r in ("new", "corrected"):
            changed[g["gid"]] = r
            time.sleep(0.2)
    if changed:
        pids, tris = set(), set()
        for gid in changed:
            rec = core.read_json(store.game_path(gid, data)) or {}
            pids |= set(rec.get("players", {}))
            tris |= {rec.get("home"), rec.get("away")}
        vw.write_all(data, pids=pids, tris={t for t in tris if t}, log=log)
    log(f"refresh: {n_seen} recent games checked, {len(changed)} new / corrected", changed or "")
    lock = open(data / ".live.lock", "w")
    try:  # the live poller rewrites the page every 30 s during games; otherwise do it here
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        day = slate_date()
        write_latest(pregame_views(day, data), day, data, {"mode": "pregame"})
    except BlockingIOError:
        pass
    return 0


def cmd_build(data: Path = core.DATA) -> None:
    day = slate_date()
    write_latest(pregame_views(day, data), day, data, {"mode": "pregame"})


def main(argv=None):
    ap = argparse.ArgumentParser(prog="nba_rotations.run")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("daily")
    lv = sub.add_parser("live")
    lv.add_argument("--once", action="store_true")
    sub.add_parser("build")
    sub.add_parser("refresh")
    rp = sub.add_parser("replay")
    rp.add_argument("gid")
    rp.add_argument("--step", type=float, default=3.0)
    bf = sub.add_parser("backfill")
    bf.add_argument("season")
    bf.add_argument("--box-only", action="store_true")
    bf.add_argument("--pbp-dir")
    a = ap.parse_args(argv)
    if a.cmd == "daily":
        return cmd_daily()
    elif a.cmd == "live":
        cmd_live(once=a.once)
    elif a.cmd == "build":
        cmd_build()
    elif a.cmd == "refresh":
        return cmd_refresh()
    elif a.cmd == "replay":
        fr = cmd_replay(a.gid, step_min=a.step)
        for f in fr:
            print(f["elapsed_min"], f["score"], f["p_home"], [x["text"] for t in f["alerts"].values() for x in t][:4])
    elif a.cmd == "backfill":
        y = int(a.season[:4])
        pre = f"{y % 100:02d}"
        if a.pbp_dir:
            gids = sorted(p.stem for p in Path(a.pbp_dir).glob("*.json"))
        else:
            gids = [f"002{pre}{i:05d}" for i in range(1, 1231)]
        print(store.backfill(gids, pbp_dir=Path(a.pbp_dir) if a.pbp_dir else None, box_only=a.box_only))


if __name__ == "__main__":
    sys.exit(main())
