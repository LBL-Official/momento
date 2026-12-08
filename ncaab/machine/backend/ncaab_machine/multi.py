"""Multi-model / multi-live runtime on top of the supervisor (registry.py interface).

  - `record_forecast`  every pregame forecast (M1 included) is stored per (gid, model) with its cutoff and RECEIPT time
                       (table `forecasts` in supervisor.sqlite + a gzip JSON of the Forecast); the newest pre-tip forecast of a
                       model supersedes its older ones, the older stay readable.
  - `run_models`       called by the supervisor for every trigger: runs every registered model other than M1 (M1 keeps its own
                       publisher-contract path `Supervisor._run`). `initial` triggers run all models; `lineup_change` triggers
                       (an availability fingerprint change) rerun only models with `reads_availability=True` — the others are
                       recorded as `skipped: availability not read`. NotEligible -> status `blocked` (retried next cycle, trigger
                       attempts untouched); Unavailable -> `unavailable` (final for that trigger, nothing imputed); any other
                       error -> `error` (logged, never stops the other models; one model at a time = RAM rule).
  - `LiveRunner`       after tip, feeds receipt-ordered observations to each ACTIVE pairing (M_i x L_j declared by the adapter),
                       stores each LiveForecast append-only under <data>/live/<gid>.<M>x<L>.jsonl stamped with the observation's
                       receipt time. State is rebuilt by replaying the stored observations (deterministic), so a restart resumes.
Observation source = `provider.observations(gid, since_ns)`. STRYKE-NCAAB polls ESPN once per day, so today that is a
RECONSTRUCTION from stored plays (`source: stryke_plays_reconstructed`); a genuine live poller is a blocker (docs/V1_RUNTIME.md).
Research only; submits nothing.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import gzip
import hashlib
import json
import os
import sys
import time
import traceback
from collections import OrderedDict, deque
from pathlib import Path

from . import registry as REG
from .registry import Forecast, GameInputs, LiveForecast, NotEligible, Observation, Unavailable

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS forecasts (
        forecast_id TEXT PRIMARY KEY, gid TEXT, model_id TEXT, model_version TEXT, trigger_id TEXT, kind TEXT, tip TEXT, cutoff TEXT,
        received_at TEXT, classification TEXT, availability_fp TEXT, p_home REAL, margin_mean REAL, total_mean REAL, path TEXT,
        superseded_by TEXT, seq INTEGER)""",
    """CREATE TABLE IF NOT EXISTS model_status (
        trigger_id TEXT, model_id TEXT, status TEXT, detail TEXT, updated_at TEXT, PRIMARY KEY (trigger_id, model_id))""",
]


def seed_for(gid: str, model_id: str, cutoff: str) -> int:
    return int(hashlib.sha256(f"{gid}|{model_id}|{cutoff}".encode()).hexdigest()[:8], 16)


def ensure_schema(db) -> None:
    for s in SCHEMA:
        db.execute(s)
    db.commit()


def _set_status(sup, tid, mid, status, detail, now):
    sup.db.execute("INSERT OR REPLACE INTO model_status VALUES (?,?,?,?,?)", [tid, mid, status, str(detail)[:400], now.isoformat(timespec="seconds")])
    sup.db.commit()


def record_forecast(sup, *, tr, fc: Forecast, tip: dt.datetime, cutoff: dt.datetime, stored_at: dt.datetime, fp: str, classification: str = "experimental") -> str:
    """Store one pregame forecast. Raises if it would be stored after tip (never a pre-tip forecast)."""
    if stored_at >= tip:
        raise RuntimeError("forecast stored after tip; discarded")
    fid = f"{stored_at.strftime('%Y%m%dT%H%M%SZ')}-{fc.model_id}-{hashlib.sha1((tr['gid'] + str(cutoff) + fc.model_version).encode()).hexdigest()[:8]}"
    d = dataclasses.asdict(fc)
    d["received_at"] = stored_at.isoformat(timespec="seconds")
    d["cutoff"] = cutoff.isoformat(timespec="seconds")
    p = sup.dir / "forecasts" / f"{fid}.json.gz"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(gzip.compress(json.dumps(d, default=float).encode()))
    seq = sup.db.execute("SELECT coalesce(max(seq),0)+1 FROM forecasts WHERE gid=? AND model_id=?", [tr["gid"], fc.model_id]).fetchone()[0]
    sup.db.execute("UPDATE forecasts SET superseded_by=? WHERE gid=? AND model_id=? AND superseded_by IS NULL", [fid, tr["gid"], fc.model_id])
    sup.db.execute("INSERT INTO forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,?)",
                   [fid, tr["gid"], fc.model_id, fc.model_version, tr["trigger_id"], tr["kind"], tip.isoformat(timespec="seconds"), cutoff.isoformat(timespec="seconds"),
                    stored_at.isoformat(timespec="seconds"), classification, fp, fc.p_home, (fc.margin or {}).get("mean"), (fc.total or {}).get("mean"), str(p), seq])
    sup.db.commit()
    return fid


def load_forecast(sup, forecast_id: str) -> Forecast:
    r = sup.db.execute("SELECT path FROM forecasts WHERE forecast_id=?", [forecast_id]).fetchone()
    d = json.loads(gzip.decompress(Path(r["path"]).read_bytes()))
    d.pop("received_at", None)
    d.pop("cutoff", None)
    return Forecast(**d)


def published(sup, gid: str, model_id: str, as_of: dt.datetime | None = None):
    if as_of is None:
        return sup.db.execute("SELECT * FROM forecasts WHERE gid=? AND model_id=? AND superseded_by IS NULL", [gid, model_id]).fetchone()
    return sup.db.execute("SELECT * FROM forecasts WHERE gid=? AND model_id=? AND received_at<=? ORDER BY seq DESC LIMIT 1",
                          [gid, model_id, as_of.isoformat(timespec="seconds")]).fetchone()


PROGRESS = None          # optional zero-argument callable set by the runtime's LiveRunner: called at every progress point of a long pregame trigger (watchdog heartbeat)


def _progress() -> None:
    if PROGRESS is not None:
        try:
            PROGRESS()
        except Exception:       # noqa: BLE001
            pass


def run_models(sup, tr, game, cutoff: dt.datetime, now: dt.datetime, fp: str, detail: dict, cfg: dict, registry=None) -> dict:
    """Run every registered model except M1 for this trigger. Returns {model_id: status}."""
    reg = registry or sup.registry or REG.get()
    ensure_schema(sup.db)
    market = sup.market_fn(game.gid, cutoff) if sup.market_fn else None
    out = {}
    for mid, model in sorted(reg.models.items()):
        if mid == "M1":
            continue
        _progress()
        done = sup.db.execute("SELECT status FROM model_status WHERE trigger_id=? AND model_id=?", [tr["trigger_id"], mid]).fetchone()
        if done and done["status"] in ("done", "unavailable", "skipped"):
            continue
        if tr["kind"] == "lineup_change" and not model.reads_availability:
            _set_status(sup, tr["trigger_id"], mid, "skipped", "availability not read by this model", now)
            out[mid] = "skipped"
            continue
        inp = GameInputs(gid=game.gid, home=game.home, away=game.away, tip=game.tip, date_et=game.date_et, neutral=game.neutral, cutoff=cutoff, now=now,
                         seed=seed_for(game.gid, mid, cutoff.isoformat()), availability_fp=fp, availability=detail,
                         market=market if model.uses_market else None, n_sims=int(cfg["n_sims"]), provider=sup.provider)
        try:
            fc = model.predict(inp)
            if fc.model_id != mid:
                raise ValueError(f"model {mid} returned a forecast labelled {fc.model_id}")
            if not (0.0 < fc.p_home < 1.0):
                raise ValueError(f"p_home {fc.p_home} outside (0,1)")
            record_forecast(sup, tr=tr, fc=fc, tip=game.tip, cutoff=cutoff, stored_at=sup.clock(), fp=fp)
            _set_status(sup, tr["trigger_id"], mid, "done", fc.model_version, now)
            out[mid] = "done"
        except NotEligible as e:
            _set_status(sup, tr["trigger_id"], mid, "blocked", e, now)
            out[mid] = "blocked"
        except Unavailable as e:
            _set_status(sup, tr["trigger_id"], mid, "unavailable", e, now)
            out[mid] = "unavailable"
        except Exception as e:  # noqa: BLE001
            _set_status(sup, tr["trigger_id"], mid, "error", f"{type(e).__name__}: {e} | {traceback.format_exc()[-300:]}", now)
            out[mid] = "error"
    return out


def pending_models(sup, tid: str, registry=None) -> bool:
    """True when some extra model of this trigger is still `blocked` (so the trigger must be retried)."""
    return sup.db.execute("SELECT count(*) FROM model_status WHERE trigger_id=? AND status='blocked'", [tid]).fetchone()[0] > 0


# --------------------------------------------------------------------------- live
class _Feed:
    """Per-game observation buffer of the live loop: read incrementally (only the new complete lines), kept only while the game is live."""
    __slots__ = ("obs", "offset", "meta", "final_idx", "sig")

    def __init__(self):
        self.obs, self.offset, self.meta, self.final_idx, self.sig = [], 0, None, None, None


class _Pair:
    """Incremental state of one (game, M x L) pairing: the adapter state and how many observations of the game's feed it has consumed."""
    __slots__ = ("state", "idx", "last_ns", "adapter", "fc", "retry_cycle", "fails", "error")

    def __init__(self, state, adapter, fc, last_ns):
        self.state, self.adapter, self.fc, self.last_ns, self.idx, self.retry_cycle, self.fails, self.error = state, adapter, fc, last_ns, 0, 0, 0, None


class LiveRunner:
    """Live pairings, INCREMENTAL and bounded (fix of the 2026-12-07 runtime stall, docs/live/RUNTIME_STALL_FIX.md).

    cycle():  per live game (tip .. tip + 4.5 h, not finished-and-consumed) read only the NEW observations (provider.tail, else the full list once per game per cycle), and
              advance each pairing from where it stopped (its adapter state is kept in memory; nothing is replayed from observation 0 except once after a restart, and then
              WITHOUT recomputing forecasts that are already stored: adapter.fast_forward). A wall-clock budget (NCAAB_LIVE_BUDGET_S, 8 s) ends the pass; games / pairings not reached
              are `deferred` and go FIRST in the next pass (least recently served first: no game starves). A finished game, once consumed, is evicted and marked
              (<data>/live/<gid>.done); its feed buffer, pairing states and signature are dropped. Pairing states are bounded (NCAAB_LIVE_MAX_STATES, LRU; an evicted
              state is rebuilt by fast-forward). One log line per cycle, always (idle: at most one per minute). Heartbeat for /api/health and the systemd watchdog."""
    LIVE_WINDOW_H = 4.5                         # observe from tip until tip + 4.5 h (OT + stoppages)

    def __init__(self, sup, registry=None, clock=None, runtime: bool = False, budget_s: float | None = None, max_states: int | None = None, log=None):
        self.sup, self._registry = sup, registry
        self.clock = clock or sup.clock
        self.dir = sup.dir / "live"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.done_games: set[str] = set()
        self._sig: dict[str, object] = {}            # gid -> feed signature at the last COMPLETE pass (skip an unchanged feed); dropped when the game is done
        self.errors: dict = {}                       # (gid, 'MxL') -> last error text (an adapter failure never stops the other pairings)
        self.timings: dict = {}                      # 'MxL' -> last 200 seconds-per-advance (bounded)
        self.budget_s = float(budget_s if budget_s is not None else os.environ.get("NCAAB_LIVE_BUDGET_S", "8"))
        self.max_states = int(max_states if max_states is not None else os.environ.get("NCAAB_LIVE_MAX_STATES", "3000"))
        self._log = log if log is not None else (lambda line: print(line, flush=True))
        self._feeds: dict[str, _Feed] = {}
        self._pairs: OrderedDict = OrderedDict()     # (gid, m, l) -> _Pair, LRU order
        self._served: dict[str, int] = {}            # gid -> cycle number of its last complete pass
        self._start_fails: dict = {}                 # (gid, m, l) -> consecutive failures of adapter.start (exponential back-off in cycles, max 60)
        self._start_retry: dict = {}
        self.n_cycle = 0
        self.last_cycle: dict = {}
        self._last_idle_log = 0.0
        self.heartbeat = None
        if runtime:                                   # the long-running process (supervisor.main): heartbeat file + systemd watchdog + progress points of the supervisor
            from . import livehealth
            self.heartbeat = livehealth.Heartbeat(sup.dir)
            self.heartbeat.beat()
            globals()["PROGRESS"] = self.heartbeat.beat
            orig = sup.cycle

            def supervised_cycle(*a, **k):
                try:
                    return orig(*a, **k)
                finally:
                    self.heartbeat.beat()
            sup.cycle = supervised_cycle
            self.heartbeat.start_watchdog()

    @property
    def registry(self):
        """Lazy: a records-only user (the API) never imports every model / live-method package."""
        if self._registry is None:
            self._registry = REG.get()
        return self._registry

    @registry.setter
    def registry(self, value):
        self._registry = value

    def _file(self, gid, m, l) -> Path:
        return self.dir / f"{gid}.{m}x{l}.jsonl"

    def _last_ns(self, f: Path) -> int:
        if not f.exists():
            return -1
        last = -1
        for line in f.read_text().splitlines():
            if line.strip():
                last = max(last, json.loads(line)["received_ns"])
        return last

    # ------------------------------------------------------------------ incremental cycle
    def _marker(self, gid: str) -> Path:
        return self.dir / f"{gid}.done"

    def _candidates(self, now) -> list[tuple[str, dt.datetime]]:
        rows = self.sup.db.execute("SELECT gid, min(tip) AS tip FROM forecasts GROUP BY gid").fetchall()
        lo = now - dt.timedelta(hours=self.LIVE_WINDOW_H)
        out, in_window = [], set()
        for r in rows:
            tip = dt.datetime.fromisoformat(r["tip"])
            gid = r["gid"]
            if not (tip <= now and lo <= tip):
                continue
            in_window.add(gid)
            if gid in self.done_games:
                continue
            if self._marker(gid).exists():
                self.done_games.add(gid)
                continue
            out.append((gid, tip))
        self.done_games &= in_window                      # bounded: a finished game that left the 4.5 h window is forgotten (its marker file stays)
        for d in (self._start_retry, self.errors):
            for k in [k for k in d if k[0] not in in_window]:
                del d[k]
        return out

    def _refresh(self, gid: str, feed: _Feed) -> None:
        """New observations into the feed: provider.tail (complete new lines only) when the provider has it, else the whole list (a prefix-stable receipt-ordered list)."""
        prov = self.sup.provider
        tail = getattr(prov, "tail", None)
        if tail is not None:
            got = tail(gid, feed.offset)
            if got is not None:
                new, feed.offset = got
                feed.obs.extend(new)
                feed.sig = None
                for k, o in enumerate(feed.obs[len(feed.obs) - len(new):], start=len(feed.obs) - len(new)):
                    if o.kind == "final" and feed.final_idx is None:
                        feed.final_idx = k
                return
        allobs = prov.observations(gid, 0)
        if len(allobs) >= len(feed.obs):
            feed.obs = allobs
        for k, o in enumerate(feed.obs):
            if o.kind == "final":
                feed.final_idx = k
                break

    def _pair(self, gid, m, l, tip, feed, now) -> _Pair | None:
        key = (gid, m, l)
        ps = self._pairs.get(key)
        if ps is not None:
            self._pairs.move_to_end(key)
            return ps
        pub = published(self.sup, gid, m, as_of=tip)
        if pub is None:
            return None
        adapter = self.registry.live[l]
        fc = load_forecast(self.sup, pub["forecast_id"])
        if feed.meta is None:
            feed.meta = self.sup.db.execute("SELECT home, away, game_date_et, coalesce(neutral, 0) FROM triggers WHERE gid=? LIMIT 1", [gid]).fetchone()
        home, away, date_et, neutral = feed.meta
        inp = GameInputs(gid=gid, home=home, away=away, tip=tip, date_et=date_et or "", neutral=bool(neutral), cutoff=dt.datetime.fromisoformat(pub["cutoff"]), now=now,
                         seed=seed_for(gid, m + l, pub["cutoff"]), availability_fp=pub["availability_fp"] or "", provider=self.sup.provider)
        ps = _Pair(adapter.start(inp, fc), adapter, fc, self._last_ns(self._file(gid, m, l)))
        self._pairs[key] = ps
        while len(self._pairs) > self.max_states:
            self._pairs.popitem(last=False)                                       # LRU out; rebuilt later by fast-forward (stored forecasts are never recomputed)
        return ps

    def _advance(self, gid, m, l, ps: _Pair, feed: _Feed, now_ns: int, hard_deadline: float, tot: dict) -> str:
        """Consume the pairing's new observations. Returns 'ok' | 'partial' (hard deadline reached; resumes next cycle) | 'future' (next observation not yet received)."""
        adapter, f = ps.adapter, self._file(gid, m, l)
        ff = getattr(adapter, "fast_forward", None)
        obs = feed.obs
        while ps.idx < len(obs):
            o = obs[ps.idx]
            if o.received_ns > now_ns:
                return "future"                                                   # never an observation from the future
            ps.idx += 1
            if o.kind not in adapter.needs_kinds and o.kind != "final":
                continue
            tot["obs"] += 1
            if ff is not None and o.received_ns <= ps.last_ns:
                ps.state = ff(ps.state, o)                                        # its forecast is already stored: rebuild the state only
                tot["ff"] += 1
                continue
            ps.state, lf = adapter.update(ps.state, o)
            tot["full"] += 1
            if lf is not None:                                                    # how long after its receipt the forecast of this observation was ready (clock time + this pass)
                tot["lag_max"] = max(tot.get("lag_max", 0.0), (now_ns - o.received_ns) / 1e9 + (time.perf_counter() - tot["t0"]))
            if lf is not None and (lf.received_ns != o.received_ns or not (0.0 < lf.p_home < 1.0)):
                continue                                                          # an adapter may not restamp or emit junk
            if lf is not None and lf.received_ns > ps.last_ns:
                rec = dataclasses.asdict(lf) | {"pairing": f"{m}x{l}", "adapter_version": adapter.version, "model_version": ps.fc.model_version,
                                                "obs_state": {"period": o.period, "clock_s": o.clock_s, "home": o.home_score, "away": o.away_score},
                                                "obs_source": o.payload.get("source")}
                with f.open("a") as fh:
                    fh.write(json.dumps(rec, default=float, sort_keys=True) + "\n")
                ps.last_ns = lf.received_ns
                tot["fc"] += 1
            if time.perf_counter() > hard_deadline:
                return "partial"
        return "ok"

    def _finish(self, gid: str) -> None:
        for key in [k for k in self._pairs if k[0] == gid]:
            del self._pairs[key]
        self._feeds.pop(gid, None)
        self._sig.pop(gid, None)
        self._served.pop(gid, None)
        for d in (self.errors, self._start_retry, self._start_fails):
            for k in [k for k in d if k[0] == gid]:
                del d[k]
        self.done_games.add(gid)
        try:
            self._marker(gid).write_text(str(time.time_ns()))
        except OSError:
            pass

    def _cache_sizes(self) -> dict:
        out = {"feeds": len(self._feeds), "pairs": len(self._pairs), "obs": sum(len(f.obs) for f in self._feeds.values()), "done": len(self.done_games), "sig": len(self._sig),
               "errors": len(self.errors), "fit": len(getattr(sys.modules.get("ncaab_machine.supervisor"), "_FIT_CACHE", {}))}
        try:
            from lcommon import adapter as AD
            out.update({f"ad_{k}": v for k, v in AD.cache_sizes().items()})
        except Exception:       # noqa: BLE001
            pass
        return out

    def cycle(self, budget_s: float | None = None) -> dict:
        t0 = time.perf_counter()
        budget = self.budget_s if budget_s is None else float(budget_s)
        soft, hard = t0 + budget, t0 + budget * 1.5
        self.n_cycle += 1
        now = self.clock()
        now_ns = int(now.timestamp() * 1e9)
        pairs = self.registry.active_pairings()
        tot = {"obs": 0, "ff": 0, "full": 0, "fc": 0, "units": 0, "deferred": 0, "games": 0, "errors": 0, "t0": t0}
        if not pairs:
            out = {"live_forecasts": 0, "pairings": [], "note": "no active pairing (adapter not registered or not declared)"}
            self._finish_cycle(t0, tot, out)
            return out
        cands = self._candidates(now)
        live_ids = {c[0] for c in cands}
        for gid in [g for g in list(self._served) + list(self._feeds) if g not in live_ids and g not in self.done_games]:        # window passed: drop what is left of that game
            self._finish_quiet(gid)
        prov = self.sup.provider
        is_final = getattr(prov, "is_final", None)
        # least recently served first; finished-but-unconsumed games (restart catch-up) after the live ones
        order = sorted(cands, key=lambda c: ((1 if (is_final and is_final(c[0])) else 0), self._served.get(c[0], -1), c[0]))
        tot["games"] = len(order)
        sig_fn = getattr(prov, "signature", None)
        for gi, (gid, tip) in enumerate(order):
            if time.perf_counter() > soft:
                tot["deferred"] += len(order) - gi
                break
            sig = sig_fn(gid) if sig_fn else None
            if sig is not None and self._sig.get(gid) == sig:
                self._served[gid] = self.n_cycle
                continue                                                           # nothing new was received for this game since its last complete pass
            feed = self._feeds.setdefault(gid, _Feed())
            partial = False
            try:
                self._refresh(gid, feed)
            except Exception as e:      # noqa: BLE001
                self.errors[(gid, "feed")] = f"{type(e).__name__}: {str(e)[:200]}"
                tot["errors"] += 1
                continue
            waiting_future = False
            for m, l in pairs:
                if l not in self.registry.live or (m not in self.registry.models and m != "M1"):
                    continue
                if time.perf_counter() > soft:
                    partial = True
                    tot["deferred"] += 1
                    continue
                key = (gid, m, l)
                prior = self._pairs.get(key)
                if (prior is not None and prior.retry_cycle > self.n_cycle) or self._start_retry.get(key, 0) > self.n_cycle:
                    continue                                                       # backing off after an error
                t1 = time.perf_counter()
                try:
                    ps = self._pair(gid, m, l, tip, feed, now)
                    if ps is None:
                        continue
                    r = self._advance(gid, m, l, ps, feed, now_ns, hard, tot)
                    ps.fails, ps.error = 0, None
                    tot["units"] += 1
                    partial = partial or r == "partial"
                    waiting_future = waiting_future or r == "future"
                    if r == "partial":
                        tot["deferred"] += 1
                except Exception as e:  # noqa: BLE001  one pairing's failure never stops the others
                    tot["errors"] += 1
                    self.errors[(gid, f"{m}x{l}")] = f"{type(e).__name__}: {str(e)[:200]}"
                    ps = self._pairs.get(key)
                    if ps is not None:
                        ps.fails += 1
                        ps.retry_cycle = self.n_cycle + min(2 ** ps.fails, 60)
                        ps.error = self.errors[(gid, f"{m}x{l}")]
                    else:                                                          # start() failed: retry with exponential back-off
                        self._fail_start(key)
                self.timings.setdefault(f"{m}x{l}", deque(maxlen=200)).append(round(time.perf_counter() - t1, 4))
            if not partial:
                self._served[gid] = self.n_cycle
                if feed.final_idx is not None and self._all_consumed(gid, feed, pairs):
                    self._finish(gid)
                elif sig is not None and not waiting_future:
                    self._sig[gid] = sig
        out = {"live_forecasts": tot["fc"], "pairings": [f"{m}x{l}" for m, l in pairs], "deferred": tot["deferred"]}
        self._finish_cycle(t0, tot, out)
        return out

    def _fail_start(self, key) -> None:
        n = self._start_fails.get(key, 0) + 1
        self._start_fails[key] = n
        self._start_retry[key] = self.n_cycle + min(2 ** n, 60)

    GIVE_UP_AFTER = 5            # consecutive failures after which a pairing no longer holds its game open (the error stays in the cycle log / `errors` until the game ends)

    def _all_consumed(self, gid, feed, pairs) -> bool:
        """The final observation was consumed by every pairing that has a pregame forecast (a pairing that failed GIVE_UP_AFTER times in a row does not hold the game open)."""
        for m, l in pairs:
            ps = self._pairs.get((gid, m, l))
            if ps is None:
                if l in self.registry.live and published(self.sup, gid, m) is not None and self._start_fails.get((gid, m, l), 0) < self.GIVE_UP_AFTER:
                    return False
                continue
            if ps.idx <= feed.final_idx and ps.fails < self.GIVE_UP_AFTER:
                return False
        return True

    def _finish_quiet(self, gid) -> None:
        for key in [k for k in self._pairs if k[0] == gid]:
            del self._pairs[key]
        self._feeds.pop(gid, None)
        self._sig.pop(gid, None)
        self._served.pop(gid, None)

    def _finish_cycle(self, t0: float, tot: dict, out: dict) -> None:
        secs = time.perf_counter() - t0
        from . import livehealth
        rss = livehealth.rss_mb()
        caches = self._cache_sizes()
        self.last_cycle = {"cycle": self.n_cycle, "rss_mb": rss, "cycle_s": round(secs, 3), "games_live": tot["games"], "pairings_run": tot["units"], "obs": tot["obs"],
                           "obs_fast_forwarded": tot["ff"], "obs_full": tot["full"], "forecasts": tot["fc"], "deferred": tot["deferred"], "errors": tot["errors"], "lag_max_s": round(tot.get("lag_max", 0.0), 1), "caches": caches}
        out.update({"cycle_s": round(secs, 3), "rss_mb": rss, "obs": tot["obs"], "units": tot["units"], "games": tot["games"], "caches": caches})
        if self.heartbeat is not None:
            self.heartbeat.beat(**self.last_cycle)
        idle = tot["games"] == 0 and tot["fc"] == 0
        nowt = time.time()
        if not idle or nowt - self._last_idle_log >= 60:
            self._last_idle_log = nowt
            self._log(f"live cycle={self.n_cycle} rss_mb={rss} s={secs:.2f} games={tot['games']} pairings_run={tot['units']} obs={tot['obs']} (ff={tot['ff']} full={tot['full']}) "
                      f"forecasts={tot['fc']} lag_max_s={tot.get('lag_max', 0.0):.1f} deferred={tot['deferred']} errors={tot['errors']} caches={json.dumps(caches, separators=(',', ':'))}")

    def run_cell(self, gid: str, m: str, l: str, now, write: bool = True) -> dict:
        """One (game, M x L) cell. Never raises. Returns {status, n_forecasts, n_updates, update_s: [seconds per adapter.update], error, n_obs}.
        status: NO_PREGAME (no published forecast of M) | NOT_REGISTERED (adapter/model missing) | ERROR | NO_OBS | SILENT (updates, 0 forecasts) | SERVED."""
        import time as _t
        st = {"gid": gid, "cell": f"{m}x{l}", "status": "SERVED", "n_forecasts": 0, "n_updates": 0, "update_s": [], "n_obs": 0, "error": None, "total_s": 0.0}
        t0 = _t.time()
        try:
            if l not in self.registry.live or m not in self.registry.models and m != "M1":
                st["status"] = "NOT_REGISTERED"
                return st
            row = self.sup.db.execute("SELECT tip FROM forecasts WHERE gid=? LIMIT 1", [gid]).fetchone()
            tip = dt.datetime.fromisoformat(row["tip"]) if row else None
            pub = published(self.sup, gid, m, as_of=tip) if tip else None
            if pub is None:
                st["status"] = "NO_PREGAME"
                return st
            import os as _os, signal as _sg, threading as _th
            lim = float(_os.environ.get("NCAAB_CELL_TIMEOUT_S", "300"))
            use_alarm = lim > 0 and _th.current_thread() is _th.main_thread() and hasattr(_sg, "setitimer")
            if use_alarm:                       # a cell that exceeds the wall limit is an ERROR for that game, never a hung harness
                def _boom(signum, frame):
                    raise TimeoutError(f"cell wall time exceeded {lim:.0f}s")
                old = _sg.signal(_sg.SIGALRM, _boom)
                _sg.setitimer(_sg.ITIMER_REAL, lim)
            try:
                self._run_pair(gid, m, l, pub, tip, now, st)
            finally:
                if use_alarm:
                    _sg.setitimer(_sg.ITIMER_REAL, 0)
                    _sg.signal(_sg.SIGALRM, old)
            st["status"] = "NO_OBS" if st["n_obs"] == 0 else ("SERVED" if st.get("n_emitted", 0) > 0 else "SILENT")
        except Exception as e:  # noqa: BLE001
            st["status"], st["error"] = "ERROR", f"{type(e).__name__}: {str(e)[:200]}"
            self.errors[(gid, f"{m}x{l}")] = st["error"]
        st["total_s"] = round(_t.time() - t0, 3)
        return st

    def _run_pair(self, gid, m, l, pub, tip, now, st=None) -> int:
        import time as _t
        st = st if st is not None else {"n_forecasts": 0, "n_updates": 0, "update_s": [], "n_obs": 0}
        adapter = self.registry.live[l]
        fc = load_forecast(self.sup, pub["forecast_id"])
        home, away, date_et, neutral = self.sup.db.execute("SELECT home, away, game_date_et, coalesce(neutral, 0) FROM triggers WHERE gid=? LIMIT 1", [gid]).fetchone()
        inp = GameInputs(gid=gid, home=home, away=away, tip=tip, date_et=date_et or "", neutral=bool(neutral), cutoff=dt.datetime.fromisoformat(pub["cutoff"]), now=now,
                         seed=seed_for(gid, m + l, pub["cutoff"]), availability_fp=pub["availability_fp"] or "", provider=self.sup.provider)
        state = adapter.start(inp, fc)
        f = self._file(gid, m, l)
        last = self._last_ns(f)
        wrote = 0
        final = False
        for obs in self.sup.provider.observations(gid, 0):               # replay from the start: deterministic state rebuild
            if obs.received_ns > int(now.timestamp() * 1e9):
                break                                                        # never an observation from the future
            if obs.kind not in adapter.needs_kinds and obs.kind != "final":
                continue
            st["n_obs"] += 1
            t1 = _t.time()
            state, lf = adapter.update(state, obs)
            st["update_s"].append(round(_t.time() - t1, 4))
            st["n_updates"] += 1
            final = final or obs.kind == "final"
            if lf is not None and (lf.received_ns != obs.received_ns or not (0.0 < lf.p_home < 1.0)):
                st["n_rejected"] = st.get("n_rejected", 0) + 1               # an adapter may not restamp or emit junk
                continue
            if lf is not None:
                st["n_emitted"] = st.get("n_emitted", 0) + 1
            if lf is not None and lf.received_ns > last:
                rec = dataclasses.asdict(lf) | {"pairing": f"{m}x{l}", "adapter_version": adapter.version, "model_version": fc.model_version,
                                                "obs_state": {"period": obs.period, "clock_s": obs.clock_s, "home": obs.home_score, "away": obs.away_score},
                                                "obs_source": obs.payload.get("source")}
                with f.open("a") as fh:
                    fh.write(json.dumps(rec, default=float, sort_keys=True) + "\n")
                wrote += 1
                st["n_forecasts"] += 1
        if final:
            self.done_games.add(gid)
        return wrote

    def records(self, gid: str | None = None, slim: bool | None = None) -> list[dict]:
        """Stored live forecasts. A single game: complete records. All games (gid None, the evaluation): `slim` by default = without the bulky `provenance` / `extras`
        blocks (the evaluation does not read them), so an API request does not hold every record of every game in memory."""
        slim = (gid is None) if slim is None else slim
        out = []
        for f in sorted(self.dir.glob(f"{gid or '*'}.*.jsonl")):
            with f.open() as fh:
                for x in fh:
                    if x.strip():
                        r = json.loads(x)
                        if slim:
                            r.pop("provenance", None)
                            r.pop("extras", None)
                        out.append(r)
        return out
