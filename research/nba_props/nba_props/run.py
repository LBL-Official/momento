"""The props poller: every board / book / exchange / article source for the window's NBA games, then box scores,
grading and the page files. launchd runs it as a daemon (--loop): each source on its own cadence (EVERY: 30 s
for the boards, books and exchanges, 5 min for the expert feed, 30 min for articles), all in parallel, and the
page files are rebuilt within seconds of any change, so a board's move reaches the desk inside ~30 s.

    python3 -m nba_props.run --loop              # the daemon (what launchd runs)
    python3 -m nba_props.run                     # one pass over the due sources
    python3 -m nba_props.run --only prizepicks   # one source, ignoring its gap
    python3 -m nba_props.run --rebuild           # no polling: regrade and rewrite the page files

Data: $NBA_PROPS_DATA (default ~/MomentoArchive/props/data), outside ~/Desktop so launchd can run it.
    series/<gameId>.jsonl   append-only line changes per (player, stat, site, variant): open / move / price / pulled
    state/current.json      the current board, with each line's open value
    picks.jsonl             prop predictions (articles, models, public splits), appended when they change
    box/<gameId>.json       final box scores (cdn.nba.com), the grading truth
    players.json            canonical players (NBA personId) and every site's id / name mapping
    runs.jsonl              per-run, per-source status
    raw/<ET date>/<source>/ fetched bodies, gzipped, stored only when they change (kept RAW_KEEP_DAYS days)
    latest.json             the page's summary; view/<gameId>.json one game's players, boards, movement, picks
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import resource
import shutil
import socket
import sys
import threading
import time
import traceback
import urllib.error
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from . import core, games as G, grade, players, store
from .sources import load

DAYS_BACK = 3          # graded games kept on the page
DAYS_AHEAD = 9         # boards post opening-week lines early; keep every game they post inside this window
RAW_KEEP_DAYS = 21
BOX_AFTER_H = 2.5      # look for a final box score this long after tip
MIN_REBUILD = 3        # seconds between two page rebuilds while lines are moving
REBUILD_MAX = 60       # rebuild at least this often (last-seen times, the sources tab); also while offline
GAP_MIN_S = 120        # a source unpolled this long (sleep / power-off / offline) gets an explicit gap marker
OFFLINE_RECHECK = 15   # seconds between network probes while offline


def _today() -> dt.date:
    return dt.datetime.now(core.PT).date()


def _read_jsonl(p):
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def _append(p, rows):
    if not rows:
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as fh:
        for r in rows:
            fh.write(json.dumps(r, separators=(",", ":")) + "\n")


def _write(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":")))
    tmp.replace(p)


def _pick_sig(p):
    return [p["side"], p["line"], p["prob"], p["proj"]]


def new_picks(picks: list[dict]) -> list[dict]:
    """Only picks whose (side, line, prob, proj) changed since that key's last capture are appended."""
    path = core.DATA / "state" / "picks_last.json"
    last = json.loads(path.read_text()) if path.exists() else {}
    out = []
    for p in picks:
        k = "|".join([p["game_id"], p["source"], p["author"], p["pkey"], p["stat"]])
        sig = _pick_sig(p)
        prev = last.get(k)
        # a changed pick, or the first capture after tip of a pick only seen pre-tip, is recorded
        if prev is None or prev["sig"] != sig:
            out.append(p)
            last[k] = {"sig": sig, "capture": p["capture"]}
    _write(path, last)
    return out


class Poller:
    """Shared state for one process: the slate, the player registry and the current board."""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.lock = threading.Lock()
        self.f0 = core.Fetcher("nba", run_id)
        self.reg = players.Registry(self.f0)
        self.st = store.Store()
        self.last_ok_p = core.DATA / "state" / "last_ok.json"
        self.last_ok: dict[str, float] = json.loads(self.last_ok_p.read_text()) if self.last_ok_p.exists() else {}
        self.slate_at = 0.0
        self.refresh_slate()

    def refresh_slate(self):
        today = _today()
        self.games = G.slate(self.f0, today - dt.timedelta(days=DAYS_BACK), today + dt.timedelta(days=DAYS_AHEAD))
        self.gids = {g["game_id"] for g in self.games}
        self.slate_at = time.time()

    def run_source(self, m) -> dict:
        t0 = time.monotonic()
        s = {"source": m.SOURCE, "name": getattr(m, "NAME", m.SOURCE), "kind": getattr(m, "KIND", "")}
        f = core.Fetcher(m.SOURCE, self.run_id)
        try:
            ctx = core.Ctx(self.games, self.reg, self.run_id, f)
            res = m.fetch(ctx)
            lines = [r for r in res.get("lines", []) if r["game_id"] in self.gids]
            picks = [p for p in res.get("picks", []) if p["game_id"] in self.gids]
            now = time.time()
            prev = self.last_ok.get(m.SOURCE)
            gap_from = None
            if prev and getattr(m, "KIND", "") != "picks" and now - prev > gap_after(m):
                gap_from = core.iso(dt.datetime.fromtimestamp(prev, dt.timezone.utc))
            with self.lock:
                t = core.iso(core.now_utc())
                n = self.st.apply(m.SOURCE, lines, t, self.gids, gap_from=gap_from)
                gap_rows = [dict(self.st.cur[k]) for k in self.st.gap_keys] if gap_from else []
                fresh = new_picks(picks)
                _append(core.DATA / "picks.jsonl", [{**p, "run_id": self.run_id} for p in fresh])
                self.last_ok[m.SOURCE] = now
            if gap_from:
                s["gap"] = {"from": gap_from, "to": t, "lines": len(gap_rows)}
                if hasattr(m, "backfill") and gap_rows:   # a source that keeps history fills the hole
                    try:
                        bf = m.backfill(ctx, gap_rows, prev, now)
                        with self.lock:
                            store.Store.add_rows(bf)
                        s["gap"]["backfilled"] = sum(len(v) for v in bf.values())
                    except Exception as e:  # noqa: BLE001
                        s["gap"]["backfill_error"] = f"{type(e).__name__}: {e}"[:200]
            s.update(ok=True, lines=len(lines), picks=len(picks), players=len({r["pkey"] for r in lines}),
                     games=len({r["game_id"] for r in lines} | {p["game_id"] for p in picks}),
                     sites=sorted({r["site"] for r in lines}), changes=n, new_picks=len(fresh),
                     unmatched=sum(r["pkey"].startswith("name:") for r in lines))
            if res.get("note"):
                s["note"] = res["note"]
        except Exception as e:  # noqa: BLE001 - one broken site must not stop the others
            s.update(ok=False, lines=0, picks=0, changes={}, new_picks=0, error=f"{type(e).__name__}: {e}"[:300],
                     trace=traceback.format_exc(limit=3)[-800:], network=is_network_error(e))
            if isinstance(e, urllib.error.HTTPError) and e.code in (429, 503):   # the site asks us to slow down
                ra = (e.headers or {}).get("Retry-After") if e.headers else None
                s["throttled"] = int(ra) if ra and str(ra).isdigit() else 0
        s["requests"] = len(f.log)
        s["ms"] = int((time.monotonic() - t0) * 1000)
        s["at"] = core.iso(core.now_utc())
        return s

    def boxes(self):
        now = core.now_utc()
        for g in self.games:
            tip = core.parse_ts(g["tip"])
            if tip and now - tip > dt.timedelta(hours=BOX_AFTER_H) and not grade.load_box(g["game_id"]):
                b = grade.fetch_box(self.f0, g["game_id"])
                if b:
                    with self.reg.lock:     # the source threads resolve names against these maps
                        for pid, p in b["players"].items():
                            self.reg.add_person(pid, p["name"], p["team"])

    def save(self):
        with self.lock:
            self.st.save()
            self.reg.save()
            _write(self.last_ok_p, self.last_ok)


def gap_after(m) -> float:
    """Seconds without a good poll after which the hole is recorded: four missed polls, at least 2 minutes."""
    return max(GAP_MIN_S, 4 * getattr(m, "EVERY", 30))


def is_network_error(e: BaseException) -> bool:
    """No route / DNS / timeout / reset, as opposed to a site answering with an error."""
    if isinstance(e, urllib.error.HTTPError):
        return False
    return isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError, socket.timeout, socket.gaierror))


def net_up(timeout: float = 4.0) -> bool:
    """Can we resolve and reach the outside at all (two independent hosts)?"""
    for host in ("partner-api.prizepicks.com", "api.sleeper.app"):
        try:
            socket.create_connection((host, 443), timeout=timeout).close()
            return True
        except OSError:
            continue
    return False


NET = {"online": True, "since": None, "checked": None}


def heartbeat(running, due):
    _write(core.DATA / "heartbeat.json", {"at": core.iso(core.now_utc()), "pid": os.getpid(), **NET,
                                          "running": sorted(running), "next_due_s": {
                                              k: round(v - time.time()) for k, v in sorted(due.items())}})


def raise_nofile(target: int = 4096):
    """launchd jobs start with 256 open files; that killed the BetOnline collector. Ask for more."""
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        want = target if hard == resource.RLIM_INFINITY else min(target, hard)
        if soft < want:
            resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))
    except (ValueError, OSError):
        pass


def poll(only: set[str] | None, run_id: str, force: bool) -> dict:
    """One pass over the due sources (or `only`), sequentially; used by the CLI."""
    gate_p = core.DATA / "state" / "last_poll.json"
    gate = json.loads(gate_p.read_text()) if gate_p.exists() else {}
    P = Poller(run_id)
    report = {"run_id": run_id, "started": core.iso(core.now_utc()), "games": len(P.games), "sources": []}
    for m in load():
        if only and m.SOURCE not in only:
            continue
        if not force and not only and time.time() - gate.get(m.SOURCE, 0) < getattr(m, "EVERY", 30):
            continue
        gate[m.SOURCE] = time.time()
        s = P.run_source(m)
        report["sources"].append(s)
        print(f"  {m.SOURCE:12s} {'ok ' if s['ok'] else 'ERR'} {s['lines']:5d} lines {s['picks']:4d} picks"
              f"{'' if s['ok'] else '  ' + s['error']}", flush=True)
    P.boxes()
    P.save()
    _write(gate_p, gate)
    report["finished"] = core.iso(core.now_utc())
    _append(core.DATA / "runs.jsonl", [report])
    return report


def loop(run_id: str):
    """The daemon (launchd KeepAlive): every source on its own cadence (EVERY, 30 s for the boards), all in
    parallel so a slow site never delays a fast one; the page files are rebuilt as soon as a poll changes
    something (and at least every REBUILD_MAX s), so a board's move reaches the desk within ~30 s."""
    raise_nofile()
    while True:      # the slate / player index need the network: wait for it instead of crash-looping
        try:
            P = Poller(run_id)
            break
        except Exception as e:  # noqa: BLE001
            print(f"start: {type(e).__name__}: {e}; retrying in {OFFLINE_RECHECK}s", file=sys.stderr, flush=True)
            NET.update(online=False, since=NET["since"] or core.iso(core.now_utc()), checked=core.iso(core.now_utc()))
            heartbeat([], {})
            time.sleep(OFFLINE_RECHECK)
    NET.update(online=True, since=None)
    mods = load()
    pool = ThreadPoolExecutor(max_workers=len(mods))
    running: dict[str, object] = {}
    due = {m.SOURCE: 0.0 for m in mods}
    pending: list[dict] = []
    dirty, last_build, last_box, last_prune, last_report = True, 0.0, 0.0, 0.0, time.time()
    last_hb, last_probe, last_tick = 0.0, 0.0, time.time()
    backoff: dict[str, float] = {}
    print(f"loop {run_id} -> {core.DATA}: {len(mods)} sources", flush=True)
    while True:
        now = time.time()
        if now - last_tick > 60:     # the Mac slept (or the process was stopped): everything is due now
            print(f"resumed after {now - last_tick:.0f}s pause", flush=True)
            due = {k: now for k in due}
            P.slate_at = 0
        last_tick = now
        if not NET["online"]:
            if now - last_probe >= OFFLINE_RECHECK:
                last_probe = now
                NET["checked"] = core.iso(core.now_utc())
                if net_up():
                    print(f"network back (offline since {NET['since']})", flush=True)
                    NET.update(online=True, since=None)
                    due = {k: now for k in due}
                    P.slate_at = 0
            if not NET["online"]:
                if now - last_hb >= 5:
                    heartbeat(running, due)
                    last_hb = now
                if now - last_build >= REBUILD_MAX:   # keep latest.json fresh (it says offline)
                    try:
                        rebuild(st=P.st, reg=P.reg, lock=P.lock)
                    except Exception:  # noqa: BLE001
                        traceback.print_exc()
                    last_build = now
                time.sleep(1)
                continue
        if now - P.slate_at > 600:
            try:
                P.refresh_slate()
            except Exception as e:  # noqa: BLE001
                print(f"slate: {e}", file=sys.stderr, flush=True)
        for m in mods:
            if m.SOURCE not in running and now >= due[m.SOURCE]:
                due[m.SOURCE] = now + getattr(m, "EVERY", 30)
                running[m.SOURCE] = pool.submit(P.run_source, m)
        for sid, fut in list(running.items()):
            if fut.done():
                del running[sid]
                s = fut.result()
                pending.append(s)
                if not s["ok"] or s.get("new_picks") or any((s.get("changes") or {}).values()):
                    dirty = True
                if s["ok"]:
                    backoff.pop(sid, None)
                elif "throttled" in s:    # 429 / 503: back off this source only, doubling up to 15 min
                    backoff[sid] = min(900, max(2 * backoff.get(sid, 30), s["throttled"]))
                    due[sid] = time.time() + backoff[sid]
                    s["backoff_s"] = backoff[sid]
                if not s["ok"]:
                    print(f"  {sid}: {s['error']}{f' (backing off {backoff[sid]}s)' if sid in backoff else ''}", flush=True)
                    if s.get("network") and NET["online"] and not net_up():
                        NET.update(online=False, since=core.iso(core.now_utc()), checked=core.iso(core.now_utc()))
                        last_probe = time.time()
                        print("network down: pausing polls, re-checking every "
                              f"{OFFLINE_RECHECK}s", flush=True)
                if s.get("gap"):
                    print(f"  {sid}: gap {s['gap']}", flush=True)
        if now - last_box > 300:
            last_box = now
            try:
                P.boxes()
            except Exception as e:  # noqa: BLE001
                print(f"boxes: {e}", file=sys.stderr, flush=True)
            dirty = True
        if (dirty and now - last_build >= MIN_REBUILD) or now - last_build >= REBUILD_MAX:
            P.save()
            if pending and (now - last_report >= 60 or not any(p["ok"] for p in pending)):
                _append(core.DATA / "runs.jsonl", [{"run_id": run_id, "started": pending[0]["at"],
                                                    "finished": core.iso(core.now_utc()), "games": len(P.games),
                                                    "sources": pending}])
                pending, last_report = [], now
            try:
                rebuild(st=P.st, reg=P.reg, lock=P.lock)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            dirty, last_build = False, time.time()
        if now - last_prune > 3600:
            last_prune = now
            prune_raw()
        if now - last_hb >= 5:
            heartbeat(running, due)
            last_hb = now
        time.sleep(1)


# ---------------------------------------------------------------- page files

def _game_view(g: dict, st: store.Store, reg: players.Registry, picks: list[dict], box: dict | None) -> dict:
    cur = [c for c in st.for_game(g["game_id"])]
    series = store.read_series(g["game_id"])
    hist: dict[tuple, list] = defaultdict(list)
    for r in sorted(series, key=lambda r: r["t"]):   # backfill rows land in the file after the gap they fill
        if r["variant"] == "main":
            # pulled and gap rows are holes: the chart breaks there instead of drawing through
            hole = r["ev"] in ("pulled", "gap")
            hist[(r["pkey"], r["stat"], r["site"])].append([r["t"], None if hole else r["line"],
                                                            None if hole else r.get("p_over")])
    by: dict[tuple, dict] = defaultdict(lambda: {"boards": {}, "alts": []})
    names: dict[str, dict] = {}
    for c in cur:
        k = (c["pkey"], c["stat"])
        names.setdefault(c["pkey"], {"name": c.get("name"), "team": c.get("team")})
        if not names[c["pkey"]].get("team") and c.get("team"):
            names[c["pkey"]]["team"] = c["team"]
        row = {"line": c["line"], "over": c["over"], "under": c["under"], "p_over": c["p_over"], "kind": c["kind"],
               "open": c["open_line"], "open_p_over": c.get("open_p_over"), "moves": c["n_moves"],
               "first_seen": c["first_seen"], "last_change": c["last_change"], "last_seen": c["last_seen"],
               "pulled": c.get("pulled_at"), "note": c.get("note")}
        if c["variant"] == "main":
            by[k]["boards"][c["site"]] = row
        else:
            by[k]["alts"].append({"site": c["site"], "variant": c["variant"], **row})
    gp = defaultdict(list)
    for p in picks:
        gp[(p["pkey"], p["stat"])].append(p)
        names.setdefault(p["pkey"], {"name": p.get("name"), "team": None})
    rows = []
    for k in set(by) | set(gp):
        pkey, stat = k
        b = by[k]
        live = [{"site": s, **r} for s, r in b["boards"].items() if not r["pulled"]]
        cons = store.consensus(live) if live else store.consensus(
            [{"site": s, **r} for s, r in b["boards"].items()])
        v, vst = grade.actual(box, pkey, stat, names.get(pkey, {}).get("name")) if box else (None, None)
        rows.append({"pkey": pkey, "stat": stat, **cons, "boards": b["boards"],
                     "alts": sorted(b["alts"], key=lambda a: (a["site"], a["line"] or 0)),
                     "history": {s: hist.get((pkey, stat, s), []) for s in b["boards"]},
                     "picks": sorted(gp.get(k, []), key=lambda p: (p["kind"], p["source"], p["author"])),
                     "actual": v, "actual_status": vst})
    pl = defaultdict(list)
    for r in rows:
        pl[r["pkey"]].append(r)
    out_players = []
    for pkey, rs in pl.items():
        d = reg.display(pkey)
        nm = d["name"] or names.get(pkey, {}).get("name") or pkey
        team = names.get(pkey, {}).get("team") or d["team"]
        rs.sort(key=lambda r: core.STAT_ORDER.index(r["stat"]) if r["stat"] in core.STAT_ORDER else 99)
        pts = next((r["consensus"] for r in rs if r["stat"] == "pts" and r["consensus"] is not None), None)
        out_players.append({"pkey": pkey, "name": nm, "team": team, "person_id": d["person_id"],
                            "matched": pkey.startswith("nba:"), "pts_line": pts, "stats": rs})
    out_players.sort(key=lambda p: (-(p["pts_line"] or 0), p["name"]))
    return {**g, "generated": core.iso(core.now_utc()), "final": bool(box), "players": out_players,
            "sites": sorted({s for r in rows for s in r["boards"]})}


def _tail_jsonl(p, max_bytes=2_000_000):
    if not p.exists():
        return []
    with p.open("rb") as fh:
        fh.seek(max(0, p.stat().st_size - max_bytes))
        raw = fh.read().decode("utf-8", "replace").splitlines()
    out = []
    for x in raw[1:] if p.stat().st_size > max_bytes else raw:
        try:
            out.append(json.loads(x))
        except ValueError:
            continue
    return out


def rebuild(today: dt.date | None = None, st: store.Store | None = None, reg: players.Registry | None = None,
            lock=None) -> dict:
    today = today or _today()
    st = st or store.Store()
    reg = reg or players.Registry()
    if lock is not None:   # a consistent copy of the board while the pollers keep writing
        with lock:
            snap = store.Store.__new__(store.Store)
            snap.path, snap.cur = st.path, {k: dict(v) for k, v in st.cur.items()}
        st = snap
    sched = json.loads((core.DATA / "ref" / "schedule.json").read_text())
    games = [G.game_row(x) for day in sched["leagueSchedule"]["gameDates"] for x in day["games"]]
    lo = (today - dt.timedelta(days=DAYS_BACK)).isoformat()
    hi = (today + dt.timedelta(days=DAYS_AHEAD)).isoformat()
    with_data = {c["game_id"] for c in st.cur.values()}
    all_picks = _read_jsonl(core.DATA / "picks.jsonl")
    with_data |= {p["game_id"] for p in all_picks}
    boxes = {}
    for p in (core.DATA / "box").glob("*.json") if (core.DATA / "box").exists() else []:
        boxes[p.stem] = json.loads(p.read_text())
    rows = grade.graded(all_picks, boxes)
    authors = grade.author_records(rows)
    skill = {(b["source"], b["author"], b["market"]): b for b in authors}
    by_game = defaultdict(list)
    for r in rows:
        b = skill.get((r["source"], r["author"], r["stat"]))
        r["record"] = None if not b else {k: b[k] for k in ("w", "l", "p", "n", "hit", "ci_lo", "ci_hi", "skill")}
        by_game[r["game_id"]].append(r)
    in_win = [g for g in games if lo <= g["game_date"] <= hi and g["game_id"] in with_data]
    summary, flags = [], []
    now = core.now_utc()
    for g in sorted(in_win, key=lambda g: g["tip"]):
        v = _game_view(g, st, reg, by_game.get(g["game_id"], []), boxes.get(g["game_id"]))
        _write(core.DATA / "view" / f'{g["game_id"]}.json', v)
        started = core.parse_ts(g["tip"]) <= now
        nf = 0
        for p in v["players"]:
            for r in p["stats"]:
                for fl in r["flags"]:
                    nf += 1
                    if not started:
                        flags.append({"game_id": g["game_id"], "away": g["away"], "home": g["home"], "tip": g["tip"],
                                      "pkey": p["pkey"], "name": p["name"], "team": p["team"], "stat": r["stat"],
                                      "consensus": r["consensus"], "book_median": r["book_median"],
                                      "book_p_over": r["book_p_over"], **fl})
        summary.append({k: g[k] for k in ("game_id", "game_date", "tip", "away", "home", "away_name", "home_name",
                                          "season_type", "status_text")}
                       | {"final": v["final"], "started": started, "n_players": len(v["players"]),
                          "n_lines": sum(len(r["boards"]) for p in v["players"] for r in p["stats"]),
                          "sites": v["sites"], "n_flags": nf,
                          "n_picks": sum(len(r["picks"]) for p in v["players"] for r in p["stats"])})
    flags.sort(key=lambda x: -abs(x["diff"]) / max(1.0, x["ref"]))
    boards = grade.board_accuracy([g for g in games if g["game_id"] in boxes], boxes)
    runs = _tail_jsonl(core.DATA / "runs.jsonl")
    last = {}
    for r in runs:
        for s in r.get("sources", []):
            last[s["source"]] = {**s, "at": r.get("finished"), "run": r["run_id"]}
    from .sources import load as _load
    known = {m.SOURCE: m for m in _load()}
    sources = []
    for sid, m in known.items():
        s = last.get(sid, {"source": sid, "name": getattr(m, "NAME", sid), "kind": getattr(m, "KIND", ""),
                           "ok": None})
        s["doc"] = (m.__doc__ or "").strip().split("\n\n")[0]
        sources.append(s)
    unmatched = sorted(reg.unmatched.values(), key=lambda u: -u["n"])[:60]
    latest = {"generated": core.iso(now), "today": today.isoformat(), "games": summary, "flags": flags[:150],
              "authors": authors, "boards": boards, "sources": sources, "unavailable": UNAVAILABLE,
              "unmatched": unmatched, "n_lines_live": sum(not c.get("pulled_at") for c in st.cur.values()),
              "n_picks": len(all_picks), "n_graded": sum(r["result"] in ("W", "L", "P") for r in rows),
              "last_run": runs[-1]["finished"] if runs else None, "prior": 20.0, "net": dict(NET),
              "gaps": [{"source": r_s["source"], **r_s["gap"]} for r_ in runs[-200:] for r_s in r_.get("sources", [])
                       if r_s.get("gap")][-20:],
              "stats": {k: v[0] for k, v in core.STATS.items()}}
    _write(core.DATA / "latest.json", latest)
    return latest


# probed 2026-10-12; shown on the Sources tab so a missing board is explained, not silently absent
UNAVAILABLE = [
    {"site": "PrizePicks main API (api.prizepicks.com)", "why": "DataDome captcha; the public partner API is used instead"},
    {"site": "Betr Picks", "why": "login required (GraphQL 401); no public board"},
    {"site": "ParlayPlay", "why": "Cloudflare bot wall"},
    {"site": "Chalkboard", "why": "app-only, no public API"},
    {"site": "Boom Fantasy", "why": "login required (JWT)"},
    {"site": "Thrive / HotStreak", "why": "Cloudflare bot wall"},
    {"site": "OwnersBox / Fliff / Vivid Picks", "why": "app / login only"},
    {"site": "DraftKings (direct)", "why": "Akamai bot wall; DraftKings lines come through Action Network"},
    {"site": "BetMGM / Caesars / BetOnline (direct)", "why": "403 bot walls; BetMGM / Caesars come through Action Network"},
    {"site": "BettingPros props API", "why": "per-user API key"},
    {"site": "ESPN propBets", "why": "DraftKings line without prices; NBA returns 404 in preseason"},
    {"site": "Bovada", "why": "public, but no NBA player-prop group posted yet (not polled)"},
]


def prune_raw():
    root = core.DATA / "raw"
    if not root.exists():
        return
    cut = (dt.datetime.now(core.ET).date() - dt.timedelta(days=RAW_KEEP_DAYS)).isoformat()
    for d in root.iterdir():
        if d.is_dir() and d.name < cut:
            shutil.rmtree(d, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="comma-separated source ids (ignores each source's poll gap)")
    ap.add_argument("--force", action="store_true", help="poll every source now, ignoring the gaps")
    ap.add_argument("--rebuild", action="store_true", help="no polling: regrade and rewrite the page files")
    ap.add_argument("--loop", action="store_true", help="run as the daemon: every source on its own cadence")
    a = ap.parse_args(argv)
    core.DATA.mkdir(parents=True, exist_ok=True)
    lock = open(core.DATA / ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another poll is running; skipping", flush=True)
        return
    run_id = dt.datetime.now(core.ET).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
    if a.loop:
        return loop(run_id)
    t0 = time.monotonic()
    if not a.rebuild:
        print(f"run {run_id} -> {core.DATA}", flush=True)
        poll(set(a.only.split(",")) if a.only else None, run_id, a.force)
        prune_raw()
    latest = rebuild()
    print(f"latest.json: {len(latest['games'])} games, {latest['n_lines_live']} live lines, {len(latest['flags'])} "
          f"flags, {latest['n_picks']} picks ({latest['n_graded']} graded) in {time.monotonic() - t0:.1f}s",
          flush=True)


if __name__ == "__main__":
    sys.exit(main())
