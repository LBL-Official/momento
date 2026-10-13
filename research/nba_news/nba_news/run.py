"""The news daemon: poll every enabled source on its cadence, enrich, dedupe, rank, publish latest.json.

    python -m nba_news.run            run forever (launchd KeepAlive)
    python -m nba_news.run --once     poll every source once, write latest.json, exit
    python -m nba_news.run --status   print source health from latest.json

Data (NBA_NEWS_DATA, default ~/MomentoArchive/news/data):
    items/YYYY-MM-DD.jsonl   every enriched item, append-only (UTC date of first_seen)
    raw/YYYY-MM-DD/<source>/ raw bodies, kept when they change (gzip)
    state/<source>.json      each source's memory (seen ids, last snapshot)
    ref/players.json         player index cache
    latest.json              what the desk NEWS page reads (written atomically)
    state/heartbeat.json     rewritten every loop cycle: alive / online / last resume / catch-up pending

Offline, sleep and power-off: a net.Connectivity watchdog stops polling while the network is down (logged once,
re-probed every 15 s) and notices a loop clock jump (sleep). On the way back every source is polled at once in
catch-up mode: Bluesky pages back with its cursor to the last successful poll, the injury report walks every
missed 15-min slot in order, ESPN news reads 100 deep, RSS / injury tables / lineups diff against their saved
state. Items found that way get extra.catchup = True; first_seen is when we saw them and published_at is the
source's own time, so the latency stats list them separately instead of mixing them into the live median.
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import fcntl
import gzip
import json
import os
import re
import statistics
import sys
import threading
import time
import traceback

from . import classify, core, net, players, rank
from .sources import REGISTRY, Ctx
from .sources.social import keep_social

ESPN_SB = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={d:%Y%m%d}"
WRITE_EVERY_S = 10


def log(*a) -> None:
    print(dt.datetime.now().strftime("%H:%M:%S"), *a, flush=True)


class Store:
    def __init__(self, root=core.DATA):
        self.root = root
        self._lock = threading.Lock()

    def raw(self, sid: str, name: str, body: bytes) -> None:
        t = core.now_utc()
        p = self.root / "raw" / f"{t:%Y-%m-%d}" / sid / f"{t:%H%M%S}_{name}.gz"
        if name.endswith(".jsonl"):                 # social posts: one appendable file per account per day
            p = self.root / "raw" / f"{t:%Y-%m-%d}" / sid / f"{name}.gz"
            with self._lock:
                p.parent.mkdir(parents=True, exist_ok=True)
                with gzip.open(p, "ab") as f:
                    f.write(body)
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(gzip.compress(body))

    def append(self, items: list[dict]) -> None:
        if not items:
            return
        with self._lock:
            by_day: dict[str, list[str]] = {}
            for it in items:
                by_day.setdefault(it["first_seen"][:10], []).append(core.json_dumps(it))
            for day, lines in by_day.items():
                p = self.root / "items" / f"{day}.jsonl"
                p.parent.mkdir(parents=True, exist_ok=True)
                with open(p, "a") as f:
                    f.write("\n".join(lines) + "\n")

    def recent(self, days: int = 2) -> list[dict]:
        out = []
        today = core.now_utc().date()
        for i in range(days, -1, -1):
            p = self.root / "items" / f"{today - dt.timedelta(days=i)}.jsonl"
            if p.exists():
                for line in p.read_text().splitlines():
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
        return out

    def load_state(self, sid: str) -> dict:
        p = self.root / "state" / f"{sid}.json"
        try:
            return json.loads(p.read_text())
        except (OSError, ValueError):
            return {}

    def save_state(self, sid: str, st: dict) -> None:
        core.write_atomic(self.root / "state" / f"{sid}.json", core.json_dumps(st))


class Slate:
    """Yesterday (before 6 am ET), today and tomorrow ET from the ESPN scoreboard; refreshed every 5 minutes."""

    def __init__(self, http: core.Http):
        self.http = http
        self.games_by_id: dict[str, dict] = {}
        self.t = 0.0

    def refresh(self) -> None:
        now = core.now_utc().astimezone(core.ET)
        days = [now.date() + dt.timedelta(days=i) for i in ((-1, 0, 1) if now.hour < 6 else (0, 1))]
        out = {}
        for d in days:
            js = self.http.json(ESPN_SB.format(d=d), timeout=20)
            for e in js.get("events", []):
                c = e["competitions"][0]
                side = {x["homeAway"]: x for x in c["competitors"]}
                st = c["status"]["type"]
                out[e["id"]] = {"event_id": e["id"], "date": d.isoformat(), "tip": e["date"],
                                "away": side["away"]["team"]["abbreviation"], "home": side["home"]["team"]["abbreviation"],
                                "state": st.get("state"), "detail": st.get("shortDetail"),
                                "away_score": side["away"].get("score"), "home_score": side["home"].get("score"),
                                "season_type": {1: "preseason", 2: "regular", 3: "postseason", 5: "play-in"}.get(
                                    e.get("season", {}).get("type"), "other")}
        self.games_by_id = out
        self.t = time.time()

    def games(self) -> list[dict]:
        return sorted(self.games_by_id.values(), key=lambda g: g["tip"])

    def game_for(self, teams_: list[str], now: dt.datetime) -> dict | None:
        """The next not-finished game (or one that ended < 3 h ago) for the first team that has one."""
        for t in teams_:
            for g in self.games():
                if t in (g["away"], g["home"]):
                    tip = core.parse_time(g["tip"])
                    if g["state"] == "post" and now - tip > dt.timedelta(hours=6):
                        continue
                    return g
        return None


class Runner:
    def __init__(self):
        self.store = Store()
        self.http = core.Http(min_gap=1.0)
        self.cfg = core.load_config()
        self.cfg_mtime = core.CONFIG.stat().st_mtime
        self.http_gaps()
        self.index = players.load(self.http)
        self.slate = Slate(self.http)
        self.clusters = rank.Clusters()
        self.health: dict[str, dict] = {}
        self.sources: dict = {}
        self.ctx = Ctx(http=self.http, players=self.index, games=self.slate.games, raw=self.store.raw,
                       reporters=self.cfg.get("reporters", []))
        self.build_sources()
        for it in self.store.recent(2):
            self.clusters.add(it)
        self.dirty = True
        self.lock = threading.Lock()
        self.conn = net.Connectivity()
        self.slate_running = False
        self.cycle = 0
        self.last_item_at: str | None = None
        self.last_resume: dict | None = None

    def http_gaps(self) -> None:
        gaps = self.cfg.get("host_min_gap_s", {})
        base_space = self.http._space

        def space(host: str) -> None:
            g = gaps.get(host)
            if g is None:
                return base_space(host)
            with self.http._lock:
                t = max(time.monotonic(), self.http._host_next.get(host, 0.0))
                self.http._host_next[host] = t + float(g)
            d = t - time.monotonic()
            if d > 0:
                time.sleep(d)
        self.http._space = space

    def build_sources(self) -> None:
        old = self.sources
        self.sources = {}
        for sid, sc in self.cfg.get("sources", {}).items():
            if not sc.get("enabled", True):
                self.health.setdefault(sid, {})["disabled"] = "disabled in sources.json"
                continue
            cls = REGISTRY.get(sc.get("type", ""))
            if not cls:
                self.health.setdefault(sid, {})["disabled"] = f"unknown type {sc.get('type')}"
                continue
            st = old[sid].state if sid in old else self.store.load_state(sid)
            s = cls(sid, sc, self.ctx, st)
            s.next_at = old[sid].next_at if sid in old else 0.0
            s.running = False
            s.catchup = old[sid].catchup if sid in old else False
            self.sources[sid] = s
            h = self.health.setdefault(sid, {"polls": 0, "errors": 0, "items": 0})
            h.update(type=s.TYPE, cadence_s=s.cadence_s, tier=s.tier, disabled=s.disabled_reason)

    def reload_config(self) -> None:
        try:
            m = core.CONFIG.stat().st_mtime
            if m == self.cfg_mtime:
                return
            self.cfg = core.load_config()
            self.cfg_mtime = m
            self.ctx.reporters = self.cfg.get("reporters", [])
            self.build_sources()
            log("config reloaded")
        except (OSError, ValueError) as e:
            log("config reload failed:", e)

    # ------------------------------------------------------------------ enrich
    def starters(self) -> set[str]:
        out = set()
        for s in self.sources.values():
            for k, v in s.state.items():
                if (k == "snap" or k.startswith("snap_")) and isinstance(v, dict) and not k.endswith("_sha"):
                    for c in v.values():
                        if isinstance(c, dict):
                            out |= {core.norm_name(n) for n in c.get("starters", [])}
        return out

    def enrich(self, it: dict, starters: set[str], now: dt.datetime) -> dict | None:
        it["first_seen"] = core.iso(now)
        text = it.pop("text_for_match", None) or f"{it.get('headline', '')} {it.get('excerpt', '')}"
        team_hint = [t for t in it.pop("team_hint", []) or [] if t]
        ps: list = []
        ph = it.pop("player_hint", None)
        if ph:
            p = self.index.by_espn.get(str(ph.get("espn_id"))) if ph.get("espn_id") else None
            p = p or self.index.get(ph.get("name", ""), ph.get("team") or (team_hint[0] if team_hint else None))
            ps = [p] if p else []
            if not p and ph.get("name"):
                ps = [players.Player(name=ph["name"], team=ph.get("team"))]
        for eid in it.pop("espn_ids", []) or []:
            p = self.index.by_espn.get(str(eid))
            if p and p not in ps:
                ps.append(p)
        for n in it.pop("players_named", []) or []:
            p = self.index.get(n, team_hint[0] if team_hint else None)
            if p and p not in ps:
                ps.append(p)
        text_teams = players.teams_in(text)
        if not ps:
            ps = self.index.find(text, text_teams or team_hint)
        ps = ps[:4]
        teams_ = []
        for t in [p.team for p in ps] + text_teams + team_hint:
            if t and t not in teams_:
                teams_.append(t)
        it["players"] = [p.ref() | {"starter": core.norm_name(p.name) in starters} for p in ps]
        it["teams"] = teams_[:4]
        lead = ps[0] if ps else None
        starter = bool(lead and core.norm_name(lead.name) in starters)
        high = bool(lead and lead.imp >= 0.5)
        if not it.get("category"):
            if it.get("status"):
                st = it["status"]
                reason = f"{(it.get('extra') or {}).get('reason', '')} {it.get('excerpt', '')}"
                if st in ("OUT", "QUESTIONABLE", "DOUBTFUL") and classify._REST.search(reason) and not classify._INJ_WORD.search(reason):
                    it["category"] = "rest"
                elif st == "OUT" and (starter or high):
                    it["category"] = "starter_out"
                elif st == "AVAILABLE" and starter:
                    it["category"] = "starter_in"
                else:
                    it["category"] = "injury_status"
                if classify._RESTRICT.search(text):
                    it["category"] = "minutes_restriction"
            else:
                it["category"], st = classify.classify(text, starter=starter, high_minutes=high)
                it["status"] = it.get("status") or st
        g = self.slate.game_for(it["teams"], now)
        it["event_id"] = g["event_id"] if g else None
        if it.pop("keep_rule", None) == "social" and not keep_social(it):
            return None
        return it

    # ------------------------------------------------------------------ polling
    def poll_one(self, s) -> None:
        h = self.health[s.id]
        t0 = time.monotonic()
        try:
            backfill = not any(k for k in s.state if k != "last_poll")   # a source's first poll ever
            got = s.poll()
            now = core.now_utc()
            skip = s.cfg.get("skip_title_regex")
            if skip:
                got = [it for it in got if not re.search(skip, it.get("headline", ""), re.I)]
            for it in got:
                if backfill:
                    it.setdefault("extra", {})["backfill"] = True
                elif s.catchup:
                    it.setdefault("extra", {})["catchup"] = True
            s.catchup = False
            starters = self.starters()
            items = [e for e in (self.enrich(it, starters, now) for it in got) if e]
            self.store.append(items)
            with self.lock:
                for it in items:
                    it["cid"] = self.clusters.add(it)
                if items:
                    self.dirty = True
            self.store.save_state(s.id, s.state)
            h.update(last_ok=core.iso(now), polls=h.get("polls", 0) + 1, items=h.get("items", 0) + len(items),
                     last_ms=int((time.monotonic() - t0) * 1000), last_new=len(items))
            if s.TYPE == "bluesky":
                h["account_errors"] = s.state.get("errors", {})
                h["accounts"] = s.state.get("accounts")
            if s.TYPE == "nba_injury_report":
                h["last_report"] = s.state.get("last_url")
            if items:
                self.last_item_at = core.iso(now)
                log(f"{s.id}: {len(items)} new", "|", items[0]["headline"][:90])
        except Exception as e:  # noqa: BLE001 - a failing source is reported, never fatal
            h.update(errors=h.get("errors", 0) + 1, last_error=f"{type(e).__name__}: {e}"[:300],
                     last_error_at=core.iso(core.now_utc()))
            if net.is_network_error(e):
                self.conn.suspect()             # the loop probes the network before polling anything else
                if not self.conn.online:
                    return                      # offline: already logged once by the loop
            log(f"{s.id} error:", h["last_error"])
            if not isinstance(e, (OSError, ValueError, core.Blocked)):
                traceback.print_exc()
        finally:
            s.running = False

    # ------------------------------------------------------------------ output
    def latency_summary(self, days: int = 7) -> dict:
        lat: dict[str, list[float]] = {}
        lag: dict[str, list[float]] = {}
        first: dict[str, list[int]] = {}
        catch: dict[str, list[int]] = {}
        for c in self.clusters.items.values():
            ms = c["members"]
            t0 = core.parse_time(ms[0]["first_seen"])
            for i, m in enumerate(ms):
                ex = m.get("extra") or {}
                if ex.get("catchup"):
                    catch.setdefault(m["source"], []).append(1)
                if m.get("published_at") and not ex.get("backfill") and not ex.get("catchup"):
                    lat.setdefault(m["source"], []).append(
                        (core.parse_time(m["first_seen"]) - core.parse_time(m["published_at"])).total_seconds())
                if len(ms) > 1:
                    first.setdefault(m["source"], []).append(1 if i == 0 else 0)
                    if i:
                        lag.setdefault(m["source"], []).append((core.parse_time(m["first_seen"]) - t0).total_seconds())
        out = {}
        for s in set(lat) | set(lag) | set(first) | set(catch):
            v = lat.get(s, [])
            out[s] = {"n": len(v), "n_catchup": len(catch.get(s, [])), "median_latency_s": round(statistics.median(v)) if v else None,
                      "p90_latency_s": round(sorted(v)[int(0.9 * (len(v) - 1))]) if v else None,
                      "shared_clusters": len(first.get(s, [])), "first_share": round(sum(first[s]) / len(first[s]), 2) if first.get(s) else None,
                      "median_lag_when_late_s": round(statistics.median(lag[s])) if lag.get(s) else None}
        return out

    def write_latest(self) -> None:
        now = core.now_utc()
        with self.lock:
            self.clusters.prune(now)
            games = self.slate.games_by_id
            views = [rank.view(c, games, now) for c in self.clusters.items.values()]
            self.dirty = False
        views = rank.order(views, now)[: int(self.cfg.get("max_items", 600))]
        out = {"generated_at": core.iso(now), "slate": self.slate.games(), "items": views,
               "sources": self.health, "latency": self.latency_summary(),
               "reporters": [{k: r.get(k) for k in ("name", "handle", "platform", "tier", "teams", "kind", "enabled")}
                             for r in self.cfg.get("reporters", [])],
               "players_indexed": len(self.index.players)}
        core.write_atomic(core.DATA / "latest.json", core.json_dumps(out))

    def heartbeat(self, state: str) -> None:
        c = self.conn
        core.write_atomic(core.DATA / "state" / "heartbeat.json", core.json_dumps({
            "pid": os.getpid(), "at": core.iso(core.now_utc()), "cycle": self.cycle, "state": state,
            "online": c.online, "offline_since": core.iso(dt.datetime.fromtimestamp(c.offline_since, dt.timezone.utc)) if c.offline_since else None,
            "last_outage_s": round(c.last_outage_s) if c.last_outage_s is not None else None,
            "last_resume": self.last_resume, "last_item_at": self.last_item_at,
            "catchup_pending": sorted(sid for sid, s in self.sources.items() if s.catchup),
            "polling": sorted(sid for sid, s in self.sources.items() if s.running)}))

    def start_catchup(self, reason: str, gap_s: float | None) -> None:
        """Back from sleep / an outage: poll every source now, in catch-up mode, and refresh the slate."""
        self.last_resume = {"at": core.iso(core.now_utc()), "reason": reason, "gap_s": round(gap_s) if gap_s else None}
        log(f"{reason}" + (f" after {gap_s:.0f}s" if gap_s else "") + ": catching up every source")
        for s in self.sources.values():
            if s.disabled_reason:
                continue
            s.catchup = True
            s.next_at = 0.0
        self.slate.t = 0.0

    def refresh_slate(self) -> None:
        try:
            self.slate.refresh()
        except Exception as e:  # noqa: BLE001
            if net.is_network_error(e):
                self.conn.suspect()
            log("slate error:", e)
            self.slate.t = time.time() - 240
        finally:
            self.slate_running = False

    def tick(self, ex, futs: list, now: float) -> str:
        ev = self.conn.tick(now)
        if ev == "went_offline":
            log("network down: polling paused, re-checking every", f"{self.conn.recheck_s:.0f}s")
        if ev in ("went_offline", "offline"):
            return "offline"
        if ev == "back_online":
            self.start_catchup("network back", self.conn.last_outage_s)
        elif ev == "resumed":
            self.start_catchup("resumed from sleep", self.conn.last_gap_s)
        if now - self.slate.t > 300 and not self.slate_running:
            self.slate_running = True
            self.slate.t = now           # a failure retries in 60 s (refresh_slate rewinds it)
            futs.append(ex.submit(self.refresh_slate))
        self.reload_config()
        for s in self.sources.values():
            if s.disabled_reason or s.running or now < s.next_at:
                continue
            s.running = True
            s.next_at = now + s.cadence_s
            futs.append(ex.submit(self.poll_one, s))
        return "online"

    def loop(self, once: bool = False) -> None:
        ex = cf.ThreadPoolExecutor(int(self.cfg.get("workers", 6)))
        last_write = 0.0
        last_players = time.time()
        futs: list = []
        while True:
            now = time.time()
            self.cycle += 1
            state = self.tick(ex, futs, now)
            if state == "online" and now - last_players > 6 * 3600:
                last_players = now
                ex.submit(self.refresh_players)
            if once:
                cf.wait(futs)
                self.write_latest()
                self.heartbeat("once")
                return
            if self.dirty or now - last_write > WRITE_EVERY_S:
                self.write_latest()
                last_write = now
            self.heartbeat(state)
            futs[:] = [f for f in futs if not f.done()]
            time.sleep(1.0)

    def refresh_players(self) -> None:
        idx = players.load(self.http)
        if len(idx.players) >= len(self.index.players) * 0.8:
            for p in self.index.players:           # keep NBA ids learned from the lineups feed
                if p.nba_id:
                    q = idx.get(p.name, p.team)
                    if q and not q.nba_id:
                        q.nba_id = p.nba_id
            self.index = idx
            self.ctx.players = idx


def main(argv: list[str]) -> int:
    if "--status" in argv:
        d = json.loads((core.DATA / "latest.json").read_text())
        for sid, h in d["sources"].items():
            print(f"{sid:22} ok={h.get('last_ok')} polls={h.get('polls')} items={h.get('items')} err={h.get('errors')} "
                  f"{h.get('disabled') or h.get('last_error') or ''}")
        for sid, l in d["latency"].items():
            print(f"  latency {sid:20} {l}")
        return 0
    core.DATA.mkdir(parents=True, exist_ok=True)
    lock = open(core.DATA / "run.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("another nba_news runner holds", core.DATA / "run.lock")
        return 1
    r = Runner()
    r.refresh_slate()
    log(f"nba_news: {len(r.sources)} sources, {len(r.index.players)} players indexed, data {core.DATA}")
    r.loop(once="--once" in argv)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
