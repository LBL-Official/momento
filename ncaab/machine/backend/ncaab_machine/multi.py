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
import traceback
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


def run_models(sup, tr, game, cutoff: dt.datetime, now: dt.datetime, fp: str, detail: dict, cfg: dict, registry=None) -> dict:
    """Run every registered model except M1 for this trigger. Returns {model_id: status}."""
    reg = registry or sup.registry or REG.get()
    ensure_schema(sup.db)
    market = sup.market_fn(game.gid, cutoff) if sup.market_fn else None
    out = {}
    for mid, model in sorted(reg.models.items()):
        if mid == "M1":
            continue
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
class LiveRunner:
    LIVE_WINDOW_H = 4.5                         # observe from tip until tip + 4.5 h (OT + stoppages)

    def __init__(self, sup, registry=None, clock=None):
        self.sup, self.registry = sup, registry or REG.get()
        self.clock = clock or sup.clock
        self.dir = sup.dir / "live"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.done_games: set[str] = set()
        self.errors: dict = {}                       # (gid, 'MxL') -> last error text (an adapter failure never stops the other pairings)
        self.timings: dict = {}                      # 'MxL' -> [seconds per call of _run_pair]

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

    def cycle(self) -> dict:
        now = self.clock()
        pairs = self.registry.active_pairings()
        n = 0
        if not pairs:
            return {"live_forecasts": 0, "pairings": [], "note": "no active pairing (adapter not registered or not declared)"}
        rows = self.sup.db.execute("SELECT DISTINCT gid, tip FROM forecasts").fetchall()
        for r in rows:
            tip = dt.datetime.fromisoformat(r["tip"])
            if not (tip <= now <= tip + dt.timedelta(hours=self.LIVE_WINDOW_H)) or r["gid"] in self.done_games:
                continue
            for m, l in pairs:
                pub = published(self.sup, r["gid"], m, as_of=tip)
                if pub is None:
                    continue
                import time as _t
                t0 = _t.time()
                st = self.run_cell(r["gid"], m, l, now)
                n += st["n_forecasts"]
                self.timings.setdefault(f"{m}x{l}", []).append(_t.time() - t0)
        return {"live_forecasts": n, "pairings": [f"{m}x{l}" for m, l in pairs]}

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

    def records(self, gid: str | None = None) -> list[dict]:
        out = []
        for f in sorted(self.dir.glob(f"{gid or '*'}.*.jsonl")):
            out += [json.loads(x) for x in f.read_text().splitlines() if x.strip()]
        return out
