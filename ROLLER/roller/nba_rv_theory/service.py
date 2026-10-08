"""Live service: feeds -> single event queue -> Engine. SHADOW ONLY.

Tasks: discovery (Kalshi public REST + ESPN scoreboard, every ``kalshi_discovery_interval_s``),
ESPN state poller, BetOnline poller (existing scraper, in a thread), Kalshi WebSocket, 250 ms
ticks, status writer (``status.json`` + systemd watchdog). The engine runs on the event-loop
thread only; feed threads never touch engine state.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import os
import socket
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from roller.nba_rv_theory import BOT_ID, ENGINE_VERSION, LIVE_EXECUTION, MODE, SERVICE_NAME, STRATEGY_FAMILY
from roller.nba_rv_theory.model import active_model_version
from roller.nba_rv_theory.config import Config
from roller.nba_rv_theory.contracts import parse_event_ticker
from roller.nba_rv_theory.engine import Engine
from roller.nba_rv_theory.espn_feed import EspnClient, normalize
from roller.nba_rv_theory.kalshi_auth import Credentials, SecretError
from roller.nba_rv_theory.kalshi_rest import KalshiPublic
from roller.nba_rv_theory.kalshi_ws import KalshiWs, parse_frame
from roller.nba_rv_theory.mapping import match_betonline, match_espn
from roller.nba_rv_theory.safety import self_test
from roller.nba_rv_theory.schemas import (EV_BETONLINE, EV_GAME_STATE, EV_KALSHI_CONN, EV_KALSHI_DELTA, EV_KALSHI_LIFECYCLE,
                                          EV_KALSHI_SNAPSHOT, EV_KALSHI_TICKER, EV_KALSHI_TRADE, EV_MARKETS, EV_PRIOR_RESTORE, EV_TICK, Event)
from roller.nba_rv_theory.store import EventStore

FRAME_KIND = {"orderbook_snapshot": EV_KALSHI_SNAPSHOT, "orderbook_delta": EV_KALSHI_DELTA, "trade": EV_KALSHI_TRADE,
              "ticker": EV_KALSHI_TICKER, "market_lifecycle_v2": EV_KALSHI_LIFECYCLE}


def _pct(xs: list) -> dict:
    if not xs:
        return {"n": 0}
    s = sorted(xs)
    return {"n": len(s), "median": s[len(s) // 2], "p99": s[int(0.99 * (len(s) - 1))], "max": s[-1]}


def log(msg: str) -> None:
    print(f"{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3]}Z {SERVICE_NAME} {msg}", flush=True)


def sd_notify(state: str) -> None:
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    try:
        if addr.startswith("@"):
            addr = "\0" + addr[1:]
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(addr)
            s.sendall(state.encode())
    except OSError:
        pass


class GameRegistry:
    """What we know about a game across venues."""

    def __init__(self) -> None:
        self.games: dict[str, dict] = {}

    def upsert(self, game_key: str, **kw) -> dict:
        g = self.games.setdefault(game_key, {"game_key": game_key, "tickers": set(), "events": {}, "espn_id": None,
                                             "betonline_id": None, "start_utc": None, "status": "pre", "final_wall_ns": None,
                                             "mapping": {}})
        for k, v in kw.items():
            if v is not None:
                g[k] = v
        return g

    def all_tickers(self) -> set[str]:
        out = set()
        for g in self.games.values():
            if g.get("active", True):
                out |= g["tickers"]
        return out


class Service:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.state_dir = Path(cfg.state_dir)
        self.store = EventStore(cfg.store_root)
        self.engine = Engine(cfg, self.store, resync_request=self._resync_request)
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=200_000)
        self.registry = GameRegistry()
        self.rest = KalshiPublic(cfg.feeds.kalshi_rest_url, cfg.feeds.kalshi_rest_min_interval_s)
        self.espn = EspnClient()
        self.creds: Optional[Credentials] = None
        self.ws: Optional[KalshiWs] = None
        self.seq_id = 0
        self.started_wall_ns = time.time_ns()
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.health = {"discovery": {}, "espn": {}, "betonline": {}, "kalshi_ws": {}, "queue": {}, "store": {}}
        self.betonline = None
        self._bo_last_hash = None
        self._espn_games: list = []
        self._stop = asyncio.Event()
        self.engine_lat_us: list[int] = []
        self.refit_lat_us: list[int] = []
        self._espn_live = False

    # ---------------------------------------------------------------------------- plumbing
    def _emit(self, kind: str, payload: dict, game_key: Optional[str], wall_ns: Optional[int] = None, mono_ns: Optional[int] = None) -> None:
        self.seq_id += 1
        ev = Event(kind, wall_ns or time.time_ns(), mono_ns or time.monotonic_ns(), game_key, payload, self.seq_id)
        try:
            self.queue.put_nowait(ev)
        except asyncio.QueueFull:
            log("QUEUE_FULL dropping event kind=%s" % kind)

    def _emit_threadsafe(self, *args, **kwargs) -> None:
        if self.loop is None:          # startup banner runs before the loop exists: queue directly
            self._emit(*args, **kwargs)
            return
        self.loop.call_soon_threadsafe(functools.partial(self._emit, *args, **kwargs))

    def _resync_request(self, ticker: str) -> None:
        if self.ws is not None and self.loop is not None:
            self.loop.create_task(self.ws.request_snapshot([ticker]))

    async def _consumer(self) -> None:
        while not self._stop.is_set():
            ev = await self.queue.get()
            t0 = time.perf_counter_ns()
            try:
                self.engine.on_event(ev)
            except Exception as exc:  # noqa: BLE001 - one bad event must not kill capture
                log(f"ENGINE_ERROR kind={ev.kind} game={ev.game_key} err={type(exc).__name__}: {exc}")
                self.store.append("health", {"engine_error": repr(exc)[:500], "kind": ev.kind, "game_key": ev.game_key}, ev.wall_ns, None)
            lat = (time.perf_counter_ns() - t0) // 1000
            if ev.kind in (EV_KALSHI_DELTA, EV_KALSHI_SNAPSHOT):
                bucket = self.refit_lat_us if self.engine.last_event_refit else self.engine_lat_us
                bucket.append(lat)
                if len(bucket) > 5000:
                    del bucket[:2500]
            self.store.maybe_flush()

    async def _ticker_task(self) -> None:
        period = self.cfg.tick_interval_ms / 1000.0
        while not self._stop.is_set():
            age = None if self.ws is None or not self.ws.last_rx_mono else round((time.monotonic() - self.ws.last_rx_mono) * 1000.0, 1)
            self._emit(EV_TICK, {"ws_rx_age_ms": age, "ws_conn_gen": None if self.ws is None else self.ws.conn_gen}, None)
            await asyncio.sleep(period)

    # --------------------------------------------------------------------------- discovery
    def _dates(self) -> list[str]:
        now = datetime.now(timezone.utc)
        return [(now + timedelta(days=d)).strftime("%Y%m%d") for d in (-1, 0, 1)]

    async def _discovery_task(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.to_thread(self._discover_once)
            except Exception as exc:  # noqa: BLE001
                self.health["discovery"]["last_error"] = f"{type(exc).__name__}: {exc}"[:300]
                log(f"DISCOVERY_ERROR {type(exc).__name__}: {exc}")
            await asyncio.sleep(self.cfg.feeds.kalshi_discovery_interval_s)

    def _fee_metadata_once(self) -> dict:
        from roller.nba_rv_theory.fees import check_series_metadata
        out = {}
        for series in self.cfg.feeds.kalshi_series:
            try:
                meta = (self.rest._get(f"/series/{series}") or {}).get("series") or {}
                out[series] = check_series_metadata(series, meta.get("fee_type"), meta.get("fee_multiplier"))
            except Exception as exc:  # noqa: BLE001
                out[series] = {"series": series, "error": f"{type(exc).__name__}", "ok": False, "verified_by_fills": False}
        self.health["fees"] = out
        self._emit_threadsafe("fee_metadata", {"series": out}, None) if self.loop else self._emit("fee_metadata", {"series": out}, None)
        return out

    def _discover_once(self) -> None:
        t0 = time.time_ns()
        now = datetime.now(timezone.utc)
        if self.rest.calls % 50 == 0 or not self.health.get("fees"):
            self._fee_metadata_once()
        espn_games = []
        for d in self._dates():
            try:
                payload, _, _ = self.espn.scoreboard(d)
                espn_games.extend(normalize(payload))
            except Exception as exc:  # noqa: BLE001
                self.health["espn"]["last_error"] = f"{type(exc).__name__}"
        self._espn_games = espn_games
        found = 0
        for series in self.cfg.feeds.kalshi_series:
            events = self.rest.open_events(series)
            for e in events:
                ek = parse_event_ticker(str(e.get("event_ticker") or ""))
                if ek is None:
                    continue
                markets = e.get("markets") or []
                exp = None
                for m in markets:
                    exp = exp or m.get("expected_expiration_time") or m.get("close_time")
                # keep games inside the lookahead window (expiration is ~3 h after tip)
                exp_dt = None
                if exp:
                    try:
                        exp_dt = datetime.fromisoformat(str(exp).replace("Z", "+00:00"))
                    except ValueError:
                        exp_dt = None
                if exp_dt is not None and exp_dt - now > timedelta(hours=self.cfg.feeds.game_lookahead_hours + 3):
                    continue
                new_game = ek.game_key not in self.registry.games
                g = self.registry.upsert(ek.game_key, home=ek.home, away=ek.away)
                g["events"][ek.event_ticker] = ek.family
                g["tickers"] |= {str(m.get("ticker")) for m in markets if m.get("ticker")}
                espn, reason = match_espn(ek, espn_games, self.cfg.feeds.game_lookahead_hours)
                g["mapping"]["espn"] = reason
                if espn is not None:
                    g["espn_id"] = espn.espn_id
                    g["start_utc"] = espn.start_utc
                    g["status"] = espn.status_state
                self._emit_threadsafe(EV_MARKETS, {"event_ticker": ek.event_ticker, "family": ek.family, "espn_id": g.get("espn_id"),
                                                   "betonline_id": g.get("betonline_id"), "mapping_error": reason == "AMBIGUOUS",
                                                   "markets": [{k: m.get(k) for k in ("ticker", "status", "floor_strike", "strike_type", "title",
                                                                                      "expected_expiration_time", "yes_sub_title")} for m in markets]},
                                      ek.game_key)
                if new_game and espn is not None and espn.status_state != "pre":
                    restored = self._restore_frozen_prior(ek.game_key)
                    if restored is not None:
                        self._emit_threadsafe(EV_PRIOR_RESTORE, restored, ek.game_key)   # after the markets event: the actor exists
                found += 1
        # retire games well after their final
        for gk, g in list(self.registry.games.items()):
            a = self.engine.actors.get(gk)
            if a is not None and a.settled:
                if g.get("final_wall_ns") is None:
                    g["final_wall_ns"] = time.time_ns()
                elif time.time_ns() - g["final_wall_ns"] > self.cfg.feeds.game_retention_hours_after_final * 3.6e12:
                    g["active"] = False
        if self.ws is not None:
            self.ws.set_tickers(self.registry.all_tickers())
        self.health["discovery"] = {"last_ok_wall_ns": time.time_ns(), "events": found, "games": len(self.registry.games),
                                    "tickers": len(self.registry.all_tickers()), "espn_games": len(espn_games),
                                    "latency_ms": (time.time_ns() - t0) / 1e6, "rest_calls": self.rest.calls, "rest_errors": self.rest.errors,
                                    "mappings": {gk: g["mapping"] for gk, g in self.registry.games.items()}}

    def _restore_frozen_prior(self, game_key: str) -> Optional[dict]:
        """The EARLIEST informative frozen prior this service wrote for the game (today or yesterday): the first
        FROZEN_AT_TIP is the one taken at the real tip-off; later ones come from restarts and carry no information."""
        best = None
        for d in sorted(self.store.days())[-2:]:
            for r in self.store.iter_stream(d, game_key, "prior"):
                if r.get("event") not in ("FROZEN_AT_TIP", "RESTORED_FROZEN"):
                    continue
                if r.get("source_margin") in ("NONE", "MIDGAME_START_NO_PRIOR") and r.get("source_total") in ("NONE", "MIDGAME_START_NO_PRIOR"):
                    continue
                if best is None or r["wall_ns"] < best["wall_ns"]:
                    best = r
        if best is None:
            return None
        return {k: v for k, v in best.items() if k not in ("rec_idx", "wall_ns", "event")}

    # -------------------------------------------------------------------------------- ESPN
    async def _espn_task(self) -> None:
        while not self._stop.is_set():
            live = False
            try:
                live = await asyncio.to_thread(self._espn_once)
            except Exception as exc:  # noqa: BLE001
                self.health["espn"]["last_error"] = f"{type(exc).__name__}: {exc}"[:200]
            self._espn_live = live
            await asyncio.sleep(self.cfg.feeds.espn_live_interval_s if live else self.cfg.feeds.espn_pregame_interval_s)

    def _espn_once(self) -> bool:
        by_id = {g["espn_id"]: gk for gk, g in self.registry.games.items() if g.get("espn_id") and g.get("active", True)}
        if not by_id:
            return False
        live = False
        dates = self._dates()
        for d in dates:
            payload, t_req, t_resp = self.espn.scoreboard(d)
            games = normalize(payload)
            for g in games:
                gk = by_id.get(g.espn_id)
                if gk is None:
                    continue
                if g.status_state == "in":
                    live = True
                self._emit_threadsafe(EV_GAME_STATE, {"status": g.status_state, "period": g.period, "clock_s": g.clock_s,
                                                      "clock_display": g.clock_display, "home_score": g.home_score, "away_score": g.away_score,
                                                      "final": g.completed, "status_name": g.status_name, "source_ts": None,
                                                      "request_start_ns": t_req, "response_end_ns": t_resp, "espn_id": g.espn_id,
                                                      "season_type": g.season_type}, gk, wall_ns=t_resp)
        self.health["espn"] = {"last_ok_wall_ns": time.time_ns(), "calls": self.espn.calls, "errors": self.espn.errors, "live": live,
                               "mapped": len(by_id)}
        return live

    # ---------------------------------------------------------------------------- BetOnline
    def _betonline_interval(self) -> float:
        from roller.nba_rv_theory.betonline_feed import cadence_for_seconds_to_tip
        now = datetime.now(timezone.utc)
        best = self.cfg.feeds.betonline_cadence["far"]
        for g in self.registry.games.values():
            if not g.get("active", True):
                continue
            st = g.get("start_utc")
            try:
                tip = datetime.fromisoformat(str(st).replace("Z", "+00:00")) if st else None
            except ValueError:
                tip = None
            a = self.engine.actors.get(g["game_key"])
            if a is not None and a.settled:
                continue
            secs = None if tip is None else (tip - now).total_seconds()
            if a is not None and a.state.status == "in" and (secs is None or secs > 0):
                secs = -1.0
            best = min(best, cadence_for_seconds_to_tip(secs, self.cfg.feeds.betonline_cadence))
        return max(self.cfg.feeds.betonline_min_interval_s, best)

    async def _betonline_task(self) -> None:
        if not self.cfg.feeds.betonline_enabled:
            return
        from roller.nba_rv_theory.betonline_feed import BetOnlineFeed
        if self.betonline is None:
            self.betonline = BetOnlineFeed(league_keys=self.cfg.feeds.betonline_league_keys, stale_after_s=self.cfg.feeds.betonline_stale_after_s,
                                           event_refresh_s=self.cfg.feeds.betonline_event_refresh_s)
        while not self._stop.is_set():
            try:
                await asyncio.to_thread(self._betonline_once)
            except Exception as exc:  # noqa: BLE001
                self.health["betonline"]["last_error"] = f"{type(exc).__name__}: {exc}"[:200]
                log(f"BETONLINE_ERROR {type(exc).__name__}: {exc}")
            interval = self._betonline_interval()
            self.betonline.health.current_interval_s = interval
            await asyncio.sleep(interval)

    def _betonline_once(self) -> None:
        tipped = {g["betonline_id"] for g in self.registry.games.values()
                  if g.get("betonline_id") and (a := self.engine.actors.get(g["game_key"])) is not None and a.state.status != "pre"}
        wanted = {g["betonline_id"] for g in self.registry.games.values() if g.get("betonline_id")}
        res = self.betonline.poll(tipped_ids=tipped, event_ids=wanted)
        self.health["betonline"] = {**self.betonline.health.as_dict(), "wanted": len(wanted), "tipped": len(tipped)}
        now_ns = time.time_ns()
        if res.get("skipped"):
            self.store.append("betonline_polls", {"skipped": True, **{k: v for k, v in res.items() if k != "skipped"}}, now_ns, None)
            return
        self.store.append("betonline_polls", {"skipped": False, "games": len(res["games"]), "request_start_ns": res["request_start_ns"],
                                              "league_end_ns": res["league_end_ns"], "response_end_ns": res["response_end_ns"],
                                              "changed_leagues": sorted(res["changed_payloads"]), "interval_s": self.betonline.health.current_interval_s},
                          now_ns, None)
        for key, blob in res["changed_payloads"].items():
            self.store.append("raw_betonline_league", {"league_key": key, **blob}, now_ns, None)
        for gid, ev_payload in res["events"].items():
            self.store.append("raw_betonline_event", {"provider_event_id": gid, "payload": ev_payload}, now_ns, None)
        for gk, g in self.registry.games.items():
            ek = None
            for et in g["events"]:
                ek = parse_event_ticker(et)
                if ek:
                    break
            if ek is None:
                continue
            bo, reason = match_betonline(ek, res["games"], self.cfg.feeds.game_lookahead_hours)
            g["mapping"]["betonline"] = reason
            a = self.engine.actors.get(gk)
            post_tip = a is not None and a.state.status != "pre"
            if bo is None:
                tr = self.betonline.track(g["betonline_id"]) if g.get("betonline_id") else None
                state = "BETONLINE_POSTTIP_FROZEN" if (tr and post_tip) else ("BETONLINE_MISSING" if not tr else tr.state)
                self._emit_threadsafe(EV_BETONLINE, {"provider_event_id": g.get("betonline_id"), "status": "UNAVAILABLE", "reason": reason, "state": state,
                                                     "request_start_ns": res["request_start_ns"], "response_end_ns": res["response_end_ns"],
                                                     "consecutive_failures": 0 if not tr else tr.consecutive_failures}, gk, wall_ns=now_ns)
                continue
            gid = str(bo.get("GameId"))
            g["betonline_id"] = gid
            board = res["boards"].get(gid)
            tr = self.betonline.track(gid)
            if board is None or tr is None:
                continue
            payload = {**board.canonical(), "rows": res["rows"].get(gid, []), "request_start_ns": res["request_start_ns"],
                       "response_end_ns": res["response_end_ns"], "event_fetched": gid in res["events"], "state": tr.state,
                       "first_seen_wall_ns": tr.first_seen_wall_ns, "last_change_wall_ns": tr.last_change_wall_ns,
                       "identical_since_wall_ns": tr.identical_since_wall_ns, "change_count": tr.change_count, "poll_count": tr.poll_count,
                       "consecutive_failures": tr.consecutive_failures, "post_tip_changes": tr.post_tip_changes}
            self._emit_threadsafe(EV_BETONLINE, payload, gk, wall_ns=now_ns)

    # ---------------------------------------------------------------------------- Kalshi WS
    async def _on_ws_raw(self, text: str, wall_ns: int, mono_ns: int) -> None:
        self.store.append("ws_frames", {"mono_ns": mono_ns, "conn_gen": self.ws.conn_gen, "frame": text}, wall_ns, None)
        if text.startswith(">"):
            return
        try:
            fr = parse_frame(text)
        except Exception as exc:  # noqa: BLE001
            self.store.append("health", {"ws_parse_error": repr(exc)[:200], "frame": text[:500]}, wall_ns, None)
            return
        kind = FRAME_KIND.get(fr.get("type"))
        if kind is None:
            return
        ticker = fr.get("ticker")
        if not ticker:
            return
        ev_ticker = ticker.rsplit("-", 1)[0]
        ek = parse_event_ticker(ev_ticker)
        if ek is None:
            return
        self._emit(kind, fr, ek.game_key, wall_ns=wall_ns, mono_ns=mono_ns)

    async def _on_ws_conn(self, state: str, info: dict) -> None:
        self.health["kalshi_ws"] = {**info, "state": state, "wall_ns": time.time_ns(), "frames": self.ws.frames, "gaps": self.ws.gaps,
                                    "reconnects": self.ws.reconnects, "subscribed": len(self.ws._subscribed)}
        log(f"KALSHI_WS {state} {info}")
        self._emit(EV_KALSHI_CONN, {"state": state, **info}, None)

    # -------------------------------------------------------------------------------- status
    def status(self) -> dict:
        now_ns = time.time_ns()
        lat = sorted(self.engine_lat_us)
        ws = self.ws
        return {
            "service": SERVICE_NAME, "bot_id": BOT_ID, "strategy_family": STRATEGY_FAMILY, "mode": MODE, "live_execution": LIVE_EXECUTION,
            "engine_version": ENGINE_VERSION, "model_version": active_model_version(self.cfg.model), "calibration_version": self.cfg.model.calibration_version,
            "calibration_hash": self.cfg.model.calibration_hash, "code_commit": self.engine.code_commit, "config_fingerprint": self.cfg.engine_fingerprint(),
            "heartbeat_at": datetime.now(timezone.utc).isoformat(), "uptime_s": round((now_ns - self.started_wall_ns) / 1e9),
            "pid": os.getpid(), "submits": False, "armed": False, "live_submission_calls": self.engine.router.live_submission_calls,
            "feeds": {"kalshi_ws": {**self.health.get("kalshi_ws", {}), "frames": None if ws is None else ws.frames, "gaps": None if ws is None else ws.gaps, "consumer_errors": None if ws is None else ws.consumer_errors,
                                    "reconnects": None if ws is None else ws.reconnects, "subscribed": None if ws is None else len(ws._subscribed),
                                    "last_rx_age_ms": None if ws is None or not ws.last_rx_mono else round((time.monotonic() - ws.last_rx_mono) * 1000)},
                      "discovery": {k: v for k, v in self.health.get("discovery", {}).items() if k != "mappings"},
                      "mappings": self.health.get("discovery", {}).get("mappings", {}),
                      "espn": self.health.get("espn", {}), "betonline": self.health.get("betonline", {}), "fees": self.health.get("fees", {})},
            "queue_depth": self.queue.qsize(), "store": {"root": str(self.store.root), "records": self.store.written, "bytes": self.store.bytes, "errors": self.store.errors,
                                                        "open_streams": len(self.store._streams)}, "process": self.health.get("process", {}),
            "engine_latency_us": {"fast_path": _pct(self.engine_lat_us), "with_refit": _pct(self.refit_lat_us)},
            "engine": self.engine.summary(now_ns),
        }

    async def _status_task(self) -> None:
        path = self.state_dir / "status.json"
        n = 0
        while not self._stop.is_set():
            try:
                st = self.status()
                tmp = path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(st, indent=1, default=str))
                os.replace(tmp, path)
                sd_notify("WATCHDOG=1")
                n += 1
                if n % 12 == 1:
                    e = st["engine"]
                    log(f"heartbeat games={e['games_monitored']} events={e['events_seen']} signals={e['global']['signals']} episodes={e['global']['episodes']} "
                        f"entries={e['global']['entries']} exits={e['global']['exits']} locks={e['global']['locks']} ws_frames={st['feeds']['kalshi_ws'].get('frames')} "
                        f"queue={st['queue_depth']} store_recs={st['store']['records']} mode={MODE} live_execution={LIVE_EXECUTION}")
                self.store.close_idle()
                import resource
                st_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                self.health["process"] = {"max_rss_mb": round(st_rss / 1024 / 1024 if st_rss > 1e7 else st_rss / 1024), "open_streams": len(self.store._streams)}
            except Exception as exc:  # noqa: BLE001
                log(f"STATUS_ERROR {type(exc).__name__}: {exc}")
            await asyncio.sleep(self.cfg.status_interval_s)

    # --------------------------------------------------------------------------------- run
    def banner(self) -> dict:
        checks = {}
        print(f"==== {SERVICE_NAME} ({BOT_ID}) ====", flush=True)
        print(f"MODE={MODE}", flush=True)
        print(f"LIVE_EXECUTION={str(LIVE_EXECUTION).lower()}", flush=True)
        checks["safety"] = self_test()
        print(f"safety: {checks['safety']}", flush=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        probe = self.state_dir / ".write_probe"
        probe.write_text(str(time.time_ns()))
        probe.unlink()
        checks["storage"] = {"state_dir": str(self.state_dir), "store_root": str(self.store.root), "writable": True}
        print(f"storage: {checks['storage']}", flush=True)
        if self.cfg.secret_file:
            try:
                self.creds = Credentials.from_secret_file(self.cfg.secret_file)
                checks["kalshi_credential"] = self.creds.redacted()
            except SecretError as exc:
                checks["kalshi_credential"] = {"error": str(exc)}
        else:
            checks["kalshi_credential"] = {"error": "no secret file configured; WS disabled"}
        print(f"kalshi credential: {checks['kalshi_credential']}", flush=True)
        try:
            self._discover_once()
            d = self.health["discovery"]
            checks["mapping"] = {"games": d["games"], "tickers": d["tickers"], "espn_games": d["espn_games"], "mappings": d["mappings"]}
        except Exception as exc:  # noqa: BLE001
            checks["mapping"] = {"error": f"{type(exc).__name__}: {exc}"}
        print(f"mapping: games={checks['mapping'].get('games')} tickers={checks['mapping'].get('tickers')} espn={checks['mapping'].get('espn_games')}", flush=True)
        for gk, m in (checks["mapping"].get("mappings") or {}).items():
            print(f"  {gk}: {m}", flush=True)
        if self.cfg.feeds.betonline_enabled:
            try:
                from roller.nba_rv_theory.betonline_feed import BetOnlineFeed
                self.betonline = BetOnlineFeed(league_keys=self.cfg.feeds.betonline_league_keys, stale_after_s=self.cfg.feeds.betonline_stale_after_s,
                                               event_refresh_s=self.cfg.feeds.betonline_event_refresh_s)
                res = self.betonline.poll()
                checks["betonline"] = {"skipped": res.get("skipped"), "reason": res.get("reason"), "games_listed": len(res.get("games") or []),
                                       "league_keys": list(self.cfg.feeds.betonline_league_keys),
                                       "boards": {gid: (b.away_team, b.home_team, b.spread_home_line, b.total_line, b.ml_home_american) for gid, b in (res.get("boards") or {}).items()}}
            except Exception as exc:  # noqa: BLE001
                checks["betonline"] = {"error": f"{type(exc).__name__}: {exc}"}
        else:
            checks["betonline"] = {"disabled": True}
        print(f"betonline: {checks['betonline']}", flush=True)
        checks["kalshi_rest"] = {"calls": self.rest.calls, "errors": self.rest.errors}
        print(f"kalshi rest: {checks['kalshi_rest']}", flush=True)
        checks["fees"] = self.health.get("fees") or {}
        for series, chk in checks["fees"].items():
            print(f"fee metadata {series}: published={chk.get('published')} modelled={chk.get('modelled')} ok={chk.get('ok')} verified_by_fills={chk.get('verified_by_fills')}", flush=True)
        print("live order authorization path: NONE (ShadowExecutionRouter is the only sink; no order endpoint symbols in package)", flush=True)
        print(f"model: {active_model_version(self.cfg.model)} calibration={self.cfg.model.calibration_version} hash={self.cfg.model.calibration_hash or '-'} code={self.engine.code_commit}", flush=True)
        self.store.append("health", {"startup": checks, "mode": MODE, "live_execution": LIVE_EXECUTION, "engine_version": ENGINE_VERSION,
                                     "model_version": active_model_version(self.cfg.model), "calibration_version": self.cfg.model.calibration_version,
                                     "calibration_hash": self.cfg.model.calibration_hash, "code_commit": self.engine.code_commit,
                                     "config": self.cfg.to_dict()}, time.time_ns(), None)
        self.store.maybe_flush(force=True)
        return checks

    async def run(self) -> None:
        self.loop = asyncio.get_running_loop()
        tasks = [asyncio.create_task(self._consumer(), name="consumer"), asyncio.create_task(self._ticker_task(), name="ticks"),
                 asyncio.create_task(self._discovery_task(), name="discovery"), asyncio.create_task(self._espn_task(), name="espn"),
                 asyncio.create_task(self._betonline_task(), name="betonline"), asyncio.create_task(self._status_task(), name="status")]
        if self.creds is not None:
            self.ws = KalshiWs(self.cfg.feeds.kalshi_ws_url, self.creds, self._on_ws_raw, self._on_ws_conn, log=log)
            self.ws.set_tickers(self.registry.all_tickers())
            tasks.append(asyncio.create_task(self.ws.run(), name="kalshi_ws"))
        else:
            log("KALSHI_WS disabled (no credential): capture limited to REST discovery, ESPN and BetOnline")
        sd_notify("READY=1")
        log("capture started; producing prospective RV state")
        try:
            await self._stop.wait()
        finally:
            if self.ws:
                self.ws.stop()
            for t in tasks:
                t.cancel()
            self.store.maybe_flush(force=True)
            self.store.close()

    def request_stop(self) -> None:
        self._stop.set()


def main_run(cfg: Config, max_seconds: Optional[float] = None) -> int:
    svc = Service(cfg)
    svc.banner()

    async def _runner():
        import signal
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, svc.request_stop)
            except NotImplementedError:
                pass
        if max_seconds:
            loop.call_later(max_seconds, svc.request_stop)
        await svc.run()

    asyncio.run(_runner())
    log("stopped")
    return 0
