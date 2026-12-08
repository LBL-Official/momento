"""MACHINE-NCAAB runtime supervisor (V1): pregame Monte Carlo per slate game, T-12 h, lineup reruns until T-5 min.

Recorded transposition of machine/backend/machine/supervisor.py (NBA MACHINE V1, branch machine-stryke-v1-impl). Same
contract, college inputs:
  1. discover   every game of the next `horizon_days` -> ONE `initial` trigger due `pregame_offsets_min` (default 720 = T-12 h)
                before tip. A trigger that came due while the Mac slept runs at the next cycle with cutoff = min(now, tip).
                Never a run after tip: such a trigger is `skipped`.
  2. watch      for games with a published run and tip more than `lineup_freeze_min` away, every `lineup_poll_min`: the
                availability fingerprint (STRYKE-NCAAB availability_signals, receipt-time filtered, see `StrykeDbProvider`)
                is compared with the one the published run used; a change makes a `lineup_change` trigger due now.
  3. dispatch   due triggers -> `runner.simulate_game`, ONE AT A TIME (RAM rule), at most `max_per_cycle` per cycle.
  4. publish    the newest pre-tip run of a game replaces the older ones (`superseded_by`); nothing is ever deleted, the
                first run stays readable (`first_forecast`).
Point in time (enforced here and again by runner / estimation):
  - cutoff = min(now, tip); a run is only created while now < tip, so created_at <= tip and cutoff <= tip always;
  - the availability fingerprint of a run counts only signals with `receive_ts_ns <= cutoff` (receipt time, never the
    source's publish time);
  - the coefficient set must satisfy train_through < min(game ET date, cutoff ET date) (EST.check_eligible); a set that
    does not is NOT used (trigger stays `blocked_model`, retried next cycle, attempts not consumed);
  - every run row stores received_at (host clock at storage), cutoff, the fingerprint and the model release id.
Classification: live-time runs are `experimental` (NCAAB live readiness does not exist); no run is ever `original_forecast`.
The v0 team-level model does not READ availability (not_modelled); the fingerprint decides when to re-run and is recorded for
audit, so a lineup_change run on a v0 model differs from the previous one only in its seed-free provenance — stated, not hidden.
Research only. Submits nothing; no order code; never reads machine/ (NBA) or any live service.
CLI:  python -m ncaab_machine.supervisor once|run|status   (see docs/V1_RUNTIME.md)
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import gzip
import hashlib
import json
import os
import sqlite3
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Callable, Protocol
from zoneinfo import ZoneInfo

from . import config
from . import estimation as EST
from . import runner
from .rules import RulesEngine, active_rules

ET = ZoneInfo("America/New_York")
DEFAULT = {"interval_s": 60, "horizon_days": 1, "pregame_offsets_min": [720], "lineup_watch": True, "lineup_poll_min": 5,
           "lineup_freeze_min": 5, "max_retries": 3, "retry_backoff_min": [5, 15, 45], "max_per_cycle": 2, "n_sims": 10_000,
           "epistemic": True, "season": "2026-27", "release": "ncaab-machine-mcs1/1.4.0"}   # 1.4.0 = 1.1.0 + trailing league scoring level (adopted 2026-12-04); 1.1.0 / 1.0.0 stay selectable via supervisor_config.json
SCHEMA = [
    """CREATE TABLE IF NOT EXISTS triggers (
        trigger_id TEXT PRIMARY KEY, dedup_key TEXT UNIQUE, gid TEXT, home TEXT, away TEXT, tip TEXT, game_date_et TEXT,
        kind TEXT, due_at TEXT, status TEXT, attempts INTEGER DEFAULT 0, run_id TEXT, fingerprint TEXT, last_error TEXT,
        retry_at TEXT, detail TEXT, created_at TEXT, updated_at TEXT, neutral INTEGER DEFAULT 0, venue_state TEXT)""",
    """CREATE TABLE IF NOT EXISTS runs (
        run_id TEXT PRIMARY KEY, gid TEXT, trigger_id TEXT, kind TEXT, tip TEXT, cutoff TEXT, received_at TEXT,
        classification TEXT, availability_fp TEXT, release_id TEXT, coef_fingerprint TEXT, train_through TEXT,
        p_home REAL, mean_margin REAL, mean_total REAL, path TEXT, superseded_by TEXT, seq INTEGER, season TEXT, home_mean REAL, away_mean REAL,
        margin_q10 REAL, margin_q90 REAL, total_q10 REAL, total_q90 REAL, coef_status TEXT)""",
    """CREATE TABLE IF NOT EXISTS cycles (
        cycle_id TEXT PRIMARY KEY, started_at TEXT, finished_at TEXT, actions TEXT, error TEXT)""",
]
OPEN = ("planned", "blocked_model", "retry")


def iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def parse(ts: str) -> dt.datetime:
    d = dt.datetime.fromisoformat(ts)
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def et_date(t: dt.datetime) -> str:
    return t.astimezone(ET).date().isoformat()


@dataclasses.dataclass(frozen=True)
class Game:
    gid: str
    home: str                   # team key as used by the coefficient set (STRYKE-NCAAB ESPN team_id by default)
    away: str
    tip: dt.datetime            # UTC
    neutral: bool = False
    date_et: str = ""
    venue_state: str | None = None


class InputsProvider(Protocol):
    """Where the slate and the lineup/availability state come from. The production implementation reads STRYKE-NCAAB
    (`StrykeDbProvider`); tests inject fakes."""
    def slate(self, now: dt.datetime, horizon_days: int) -> list[Game]: ...
    def availability(self, game: Game, as_of: dt.datetime) -> tuple[str, dict]:
        """(fingerprint, detail) of the availability state KNOWN AT `as_of` (receipt time <= as_of)."""
    def final(self, gid: str) -> dict | None:
        """{'home_score','away_score','completed_at_ns'} when final, else None."""
    def observations(self, gid: str, since_ns: int) -> list:
        """registry.Observation list in receipt order (live adapters; optional for pregame-only use)."""


# --------------------------------------------------------------------------- STRYKE-NCAAB provider (read-only DuckDB)
def stryke_db_path() -> Path:
    env = os.environ.get("NCAAB_STRYKE_DATA")
    root = Path(env) if env else (Path.home() / "MomentoArchive" / "ncaab" / "stryke" if sys.platform == "darwin"
                                  else Path("/var/lib/momento/ncaab/stryke"))
    return root / "db" / "ncaab_stryke.duckdb"          # same layout as ncaab/stryke/config.db_path


class StrykeDbProvider:
    """Reads ncaab/stryke's DuckDB with read_only=True (readers never take the writer lock; each call opens and closes).
    Schema: ncaab/stryke/store/schema.py (games, availability_signals). No import from ncaab.stryke: only the table contract."""
    def __init__(self, db: Path | None = None, season: str = "2026-27"):
        self.db, self.season = Path(db) if db else stryke_db_path(), season

    def _q(self, sql: str, params: list) -> list[tuple]:
        import duckdb
        if not self.db.exists():
            raise RuntimeError(f"STRYKE-NCAAB store not found: {self.db}")
        con = duckdb.connect(str(self.db), read_only=True)
        try:
            return con.execute(sql, params).fetchall()
        finally:
            con.close()

    def slate(self, now, horizon_days):
        lo, hi = now, now + dt.timedelta(days=horizon_days, hours=6)
        rows = self._q("""SELECT game_id, home_team_id, away_team_id, date_utc, neutral_site, venue_state FROM games
                          WHERE season = ? AND NOT coalesce(completed, false) AND date_utc >= ? AND date_utc <= ?
                          AND home_team_id IS NOT NULL AND away_team_id IS NOT NULL ORDER BY date_utc""",
                       [self.season, lo.replace(tzinfo=None), hi.replace(tzinfo=None)])
        out = []
        for gid, h, a, du, neu, vs in rows:
            tip = du if du.tzinfo else du.replace(tzinfo=dt.timezone.utc)
            out.append(Game(str(gid), str(h), str(a), tip, bool(neu), et_date(tip), vs))
        return out

    def availability(self, game, as_of):
        ns = int(as_of.timestamp() * 1e9)
        rows = self._q("""SELECT athlete_id, player_name, team_id, status, confirmation, receive_ts_ns FROM availability_signals
                          WHERE season = ? AND team_id IN (?, ?) AND receive_ts_ns <= ?
                          AND (game_id IS NULL OR game_id = ?) ORDER BY receive_ts_ns""",
                       [self.season, game.home, game.away, ns, game.gid])
        latest: dict[tuple, tuple] = {}
        for ath, name, team, status, conf, rts in rows:      # last signal per player wins; receipt time only
            latest[(team, ath or name)] = (str(status).lower(), str(conf), int(rts))
        state = sorted((k[0], str(k[1]), v[0], v[1]) for k, v in latest.items())
        fp = hashlib.sha256(json.dumps(state).encode()).hexdigest()[:16]
        return fp, {"n_signals": len(rows), "players": [{"team": s[0], "player": s[1], "status": s[2], "confirmation": s[3]} for s in state[:24]],
                    "known_through_ns": ns}

    def games(self, season: str | None = None) -> list[dict]:
        """All stored games of the season for the run index / publisher (names from the teams table)."""
        season = season or self.season
        rows = self._q("""SELECT g.game_id, g.date_et, g.date_utc, g.home_team_id, g.away_team_id, g.status, g.completed, g.home_score, g.away_score, g.neutral_site,
                                 th.display_name, ta.display_name, th.short_name, ta.short_name
                          FROM games g LEFT JOIN teams th ON th.season = g.season AND th.team_id = g.home_team_id
                          LEFT JOIN teams ta ON ta.season = g.season AND ta.team_id = g.away_team_id WHERE g.season = ? ORDER BY g.date_utc""", [season])
        out = []
        for gid, d, du, h, a, st, comp, hs, as_, neu, hn, an, hsn, asn in rows:
            tip = du if du is None or du.tzinfo else du.replace(tzinfo=dt.timezone.utc)
            out.append({"gid": str(gid), "season": season, "date_et": str(d), "tip_utc": iso(tip) if tip else None, "status_text": st, "neutral": bool(neu),
                        "home": {"id": str(h), "name": hn or str(h), "short": hsn}, "away": {"id": str(a), "name": an or str(a), "short": asn},
                        "final_score": {"home": int(hs), "away": int(as_)} if comp and hs is not None else None})
        return out

    def observations(self, gid: str, since_ns: int):
        """Live-state observations in receipt order. RECONSTRUCTED from stored `plays` (STRYKE-NCAAB polls ESPN once a day, so
        wallclock_ns is coarse/batched for most games): flagged `source: stryke_plays_reconstructed`. A real live poller replaces this."""
        from .registry import Observation
        lo = os.environ.get("NCAAB_LIVE_OBS")
        if lo and (Path(lo) / f"{gid}.jsonl").exists():             # true-live poller store: receipt times RECORDED (live_poller/poller.py); preferred over reconstruction
            try:
                import live_poller.poller as LP
                return [o for o in LP.observations(Path(lo) / f"{gid}.jsonl") if o.received_ns > since_ns]
            except ImportError:
                pass
        rows = self._q("SELECT wallclock_ns, period, clock_seconds, home_score, away_score, type_text, text, team_id, seq, play_id, athlete_id_1, scoring, score_value FROM plays "
                       "WHERE game_id = ? AND wallclock_ns IS NOT NULL AND wallclock_ns > ? ORDER BY wallclock_ns, seq", [gid, since_ns])
        out = []
        for w, per, clk, hs, as_, tt, tx, tm, sq, pid, a1, sc, sv in rows:
            kind = "timeout" if "timeout" in str(tt).lower() else ("final" if str(tt).lower() in ("end game", "end of game") else "score_state")
            out.append(Observation(gid, int(w), per, clk, int(hs or 0), int(as_ or 0), None, kind, {"type": tt, "text": tx, "team_id": tm, "seq": sq, "play_id": pid, "athlete_id_1": a1, "scoring": sc, "score_value": sv,
                                                                                                   "source": "stryke_plays_reconstructed"}))
        return out

    def final(self, gid):
        rows = self._q("SELECT home_score, away_score, last_play_wallclock_ns, completed FROM games WHERE game_id = ?", [gid])
        if not rows or not rows[0][3] or rows[0][0] is None:
            return None
        return {"home_score": int(rows[0][0]), "away_score": int(rows[0][1]), "completed_at_ns": rows[0][2]}


# --------------------------------------------------------------------------- model loading
@dataclasses.dataclass
class Bundle:
    cs: EST.CoefficientSet
    rules: RulesEngine
    release_id: str
    source: str
    n_sims: int | None = None


def load_model(data_dir: Path | None = None) -> Bundle | None:
    """Active release first, else the newest v0 coefficient set under <data>/coefficients (what api.load_coefficients reads).
    Hook for the release sibling: `ncaab_machine.releases.load_active()` returning an object with `.coefficients`
    (EST.CoefficientSet), `.release_id`, optional `.n_sims`. Absent module / no active release -> v0 fallback. Never
    synthetic: no fitted set -> None (the supervisor waits, it does not simulate placeholder numbers)."""
    rules = active_rules()
    try:
        from . import releases as R                      # written by the model-fit sibling session
        rel = R.load_active() if hasattr(R, "load_active") else None
        if rel is not None:
            return Bundle(rel.coefficients, rules, str(rel.release_id), "release", getattr(rel, "n_sims", None))
    except ImportError:
        pass
    cdir = (data_dir or config.data_dir()) / "coefficients"
    files = sorted(cdir.glob("*.json")) if cdir.exists() else []
    if not files:
        return None
    d = json.loads(files[-1].read_text())
    cs = EST.CoefficientSet(**d)
    return Bundle(cs, rules, f"v0:{cs.version}:{cs.fingerprint}", "v0-coefficients")


def game_of(tr, tip: dt.datetime) -> Game:
    k = tr.keys()
    return Game(tr["gid"], tr["home"], tr["away"], tip, bool(tr["neutral"]) if "neutral" in k else False, tr["game_date_et"],
                tr["venue_state"] if "venue_state" in k else None)


_FIT_CACHE: dict = {}


def simulate_m1(sup, game: Game, bundle: Bundle | None, cutoff: dt.datetime, now: dt.datetime, cfg: dict, lines: dict | None,
                n_sims: int | None = None, seed: int | None = None):
    """One M1 pregame run. With a named release (cfg['release']) and a STRYKE-NCAAB store (provider.db): coefficients are refit from the
    completed 2026-27 games strictly before min(game ET date, cutoff ET date) (releases.fit_from_store; PIT), the schedule context is built
    from those rows for the actual venue, and the run goes through releases.run_game with the game's real neutral flag. Otherwise the v0
    path (a loaded coefficient set). Returns (results doc, CoefficientSet used, release id)."""
    from . import releases as RL, context as CX
    sl = [lines["spread_home"]] if lines and lines.get("spread_home") is not None else None
    tl = [lines["total"]] if lines and lines.get("total") is not None else None
    date_et = game.date_et or et_date(game.tip)
    n = int(n_sims or (bundle.n_sims if bundle else None) or cfg["n_sims"])
    rid = cfg.get("release")
    db = getattr(sup.provider, "db", None)
    if rid and rid != "none" and db is not None and Path(db).exists():
        spec = RL.load(rid)
        before = min(date_et, et_date(cutoff))
        key = (rid, str(db), before)
        if key not in _FIT_CACHE:
            _FIT_CACHE.clear()                                          # one date at a time (RAM)
            _FIT_CACHE[key] = RL.fit_from_store(spec, db, before, cache=(sup.dir / "rowcache.jsonl"))
        cs, rows, _st = _FIT_CACHE[key]
        ctx = CX.game_context(CX.History(rows), game.home, game.away, date_et, game.venue_state, game.neutral) if spec["settings"].get("requires_context") else None
        out = RL.run_game(spec, cs, (bundle.rules if bundle else active_rules()), game.home, game.away, neutral=game.neutral, cutoff=cutoff.isoformat(),
                          game_date_et=date_et, gid=game.gid, n_sims=n, seed=seed, spread_lines=sl, total_lines=tl, now=now, context=ctx)
        return out, cs, rid
    if bundle is None:
        raise EST.EstimationError("no fitted 2026-27 coefficient set / active release (AWAITING_DATA)")
    out = runner.simulate_game(bundle.cs, bundle.rules, game.home, game.away, gid=game.gid, n_sims=n, seed=seed, cutoff=cutoff.isoformat(), game_date_et=date_et,
                               epistemic=bool(cfg["epistemic"]), spread_lines=sl, total_lines=tl, now=now, neutral=game.neutral)
    return out, bundle.cs, bundle.release_id


# --------------------------------------------------------------------------- supervisor
class Supervisor:
    def __init__(self, provider: InputsProvider, data_dir: Path | None = None, clock: Callable[[], dt.datetime] | None = None,
                 model_loader: Callable[[], Bundle | None] | None = None, line_fn: Callable[[str, dt.datetime], dict | None] | None = None,
                 settings: dict | None = None, registry=None, market_fn: Callable[[str, dt.datetime], dict | None] | None = None):
        self.provider = provider
        self.dir = Path(data_dir) if data_dir else config.data_dir()
        (self.dir / "runs").mkdir(parents=True, exist_ok=True)
        self.clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self.model_loader = model_loader or (lambda: load_model(self.dir))
        self.registry = registry                    # registry.Registry (None -> registry.get() lazily); M2..M8 run via multi.run_models
        self.market_fn = market_fn                  # (gid, as_of) -> {'sportsbook':..,'kalshi':..} known at as_of
        self.line_fn = line_fn                      # (gid, as_of) -> {"spread_home","total"} from the shadow market log (known at cutoff)
        self._settings = {**DEFAULT, **(settings or {})}
        self.db = sqlite3.connect(self.dir / "supervisor.sqlite", check_same_thread=False, timeout=60)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.last_poll: dict[str, float] = {}
        for s in SCHEMA:
            self.db.execute(s)
        self.db.commit()
        from . import multi
        multi.ensure_schema(self.db)
        for col in ("neutral INTEGER DEFAULT 0", "venue_state TEXT"):       # migrate stores created before 2026-12-03
            try:
                self.db.execute(f"ALTER TABLE triggers ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass
        self.db.commit()
        self._stop = threading.Event()

    def config(self) -> dict:
        p = self.dir / "supervisor_config.json"
        extra = json.loads(p.read_text()) if p.exists() else {}
        return {**self._settings, **extra}

    # ------------------------------------------------------------------ cycle
    def cycle(self) -> dict:
        with self.lock:
            t0 = self.clock()
            cid = f"cyc-{t0.strftime('%Y%m%d-%H%M%S')}"
            acts = {"discovered": 0, "lineup_triggers": 0, "dispatched": 0, "done": 0, "failed": 0, "skipped": 0, "blocked": 0}
            err = None
            try:
                games = {g.gid: g for g in self.provider.slate(t0, self.config()["horizon_days"])}
                self.discover(t0, games, acts)
                if self.config()["lineup_watch"]:
                    self.watch(t0, games, acts)
                self.dispatch(t0, acts)
            except Exception as e:  # noqa: BLE001 — the loop survives, the cycle row carries the error
                err = f"{type(e).__name__}: {e} | {traceback.format_exc()[-600:]}"
            self.db.execute("INSERT OR REPLACE INTO cycles VALUES (?,?,?,?,?)", [cid, iso(t0), iso(self.clock()), json.dumps(acts), err])
            self.db.commit()
            return {"cycle_id": cid, "actions": acts, "error": err}

    def _add_trigger(self, g: Game, kind: str, due: dt.datetime, dedup: str, detail: dict, now: dt.datetime) -> bool:
        tid = "trg-" + hashlib.sha1(dedup.encode()).hexdigest()[:12]
        try:
            self.db.execute("INSERT INTO triggers (trigger_id, dedup_key, gid, home, away, tip, game_date_et, kind, due_at, status, attempts, detail, created_at, updated_at, neutral, venue_state)"
                            " VALUES (?,?,?,?,?,?,?,?,?,'planned',0,?,?,?,?,?)",
                            [tid, dedup, g.gid, g.home, g.away, iso(g.tip), g.date_et or et_date(g.tip), kind, iso(due), json.dumps(detail), iso(now), iso(now),
                             int(g.neutral), g.venue_state])
            self.db.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def discover(self, now, games, acts):
        for g in games.values():
            if g.tip <= now:
                continue
            for off in self.config()["pregame_offsets_min"]:
                if self._add_trigger(g, "initial", g.tip - dt.timedelta(minutes=off), f"init:{g.gid}:{off}", {"offset_min": off}, now):
                    acts["discovered"] += 1

    def published(self, gid: str, as_of: dt.datetime | None = None) -> sqlite3.Row | None:
        q = "SELECT * FROM runs WHERE gid = ? AND superseded_by IS NULL"
        r = self.db.execute(q, [gid]).fetchone()
        if as_of is not None:        # PIT view: newest run received at or before `as_of`
            r = self.db.execute("SELECT * FROM runs WHERE gid = ? AND received_at <= ? ORDER BY seq DESC LIMIT 1", [gid, iso(as_of)]).fetchone()
        return r

    def watch(self, now, games, acts):
        cfg = self.config()
        for g in games.values():
            if g.tip - now <= dt.timedelta(minutes=cfg["lineup_freeze_min"]):
                continue                                              # frozen: no reruns inside the last 5 minutes
            pub = self.published(g.gid)
            if pub is None:
                continue
            if time.monotonic() - self.last_poll.get(g.gid, -1e9) < cfg["lineup_poll_min"] * 60 and not os.environ.get("NCAAB_WATCH_EVERY_CYCLE"):
                continue
            self.last_poll[g.gid] = time.monotonic()
            fp, detail = self.provider.availability(g, now)
            if fp != pub["availability_fp"]:
                if self._add_trigger(g, "lineup_change", now, f"lineup:{g.gid}:{fp}", {"from": pub["availability_fp"], "to": fp, "state": detail}, now):
                    acts["lineup_triggers"] += 1

    # ------------------------------------------------------------------ dispatch
    def dispatch(self, now, acts):
        cfg = self.config()
        rows = self.db.execute("SELECT * FROM triggers WHERE status IN ('planned','blocked_model','retry') AND due_at <= ? ORDER BY due_at", [iso(now)]).fetchall()
        bundle = None
        n = 0
        for tr in rows:
            tip = parse(tr["tip"])
            if now >= tip:                                              # never after tip
                self._set(tr["trigger_id"], "skipped", now, last_error="tip reached before the trigger could run")
                acts["skipped"] += 1
                continue
            if tr["retry_at"] and parse(tr["retry_at"]) > now:
                continue
            if n >= cfg["max_per_cycle"]:
                break
            bundle = bundle or self.model_loader()
            if bundle is None and self._release_ready(cfg):
                bundle = Bundle(None, active_rules(), cfg["release"], "release-store")      # coefficients are refit per game from the store
            if bundle is None:
                self._set(tr["trigger_id"], "blocked_model", now, last_error="no fitted 2026-27 coefficient set / active release (AWAITING_DATA)")
                acts["blocked"] += 1
                self._extras(tr, now, cfg, acts)                       # M2..M8 do not depend on M1's coefficients
                continue
            n += 1
            try:
                self._run(tr, bundle, now, cfg)
                self._extras(tr, now, cfg, acts)
                acts["dispatched"] += 1
                acts["done"] += 1
            except EST.EstimationError as e:                            # PIT guard: model not yet eligible -> wait, never bypass
                self._set(tr["trigger_id"], "blocked_model", now, last_error=str(e)[:300])
                acts["blocked"] += 1
                self._extras(tr, now, cfg, acts)
            except Exception as e:  # noqa: BLE001
                att = tr["attempts"] + 1
                back = cfg["retry_backoff_min"]
                if att > cfg["max_retries"]:
                    self._set(tr["trigger_id"], "failed", now, attempts=att, last_error=f"{type(e).__name__}: {e}"[:300])
                    acts["failed"] += 1
                else:
                    self._set(tr["trigger_id"], "retry", now, attempts=att, last_error=f"{type(e).__name__}: {e}"[:300],
                              retry_at=iso(now + dt.timedelta(minutes=back[min(att - 1, len(back) - 1)])))

        # finished triggers whose extra models were blocked (NotEligible) are retried until tip
        from . import multi
        for tr in self.db.execute("SELECT t.* FROM triggers t WHERE t.status='done' AND t.tip > ? AND EXISTS "
                                  "(SELECT 1 FROM model_status m WHERE m.trigger_id=t.trigger_id AND m.status='blocked')", [iso(now)]).fetchall():
            self._extras(tr, now, cfg, acts)

    def _release_ready(self, cfg) -> bool:
        db = getattr(self.provider, "db", None)
        return bool(cfg.get("release")) and cfg["release"] != "none" and db is not None and Path(db).exists()

    def _extras(self, tr, now, cfg, acts):
        """M2..M8 for this trigger (multi.run_models); never raises into the M1 path."""
        from . import multi
        try:
            tip = parse(tr["tip"])
            game = game_of(tr, tip)
            cutoff = min(now, tip)
            fp, detail = self.provider.availability(game, cutoff)
            res = multi.run_models(self, tr, game, cutoff, now, fp, detail, cfg)
            acts["models"] = {**acts.get("models", {}), **{f"{tr['gid']}:{k}": v for k, v in res.items()}}
        except Exception as e:  # noqa: BLE001
            acts["extras_error"] = f"{type(e).__name__}: {e}"[:200]

    def _set(self, tid: str, status: str, now: dt.datetime, **kw):
        cols = {"status": status, "updated_at": iso(now), **kw}
        self.db.execute(f"UPDATE triggers SET {', '.join(k + '=?' for k in cols)} WHERE trigger_id=?", [*cols.values(), tid])
        self.db.commit()

    def _run(self, tr, bundle: Bundle, now: dt.datetime, cfg: dict) -> str:
        tip = parse(tr["tip"])
        cutoff = min(now, tip)                                           # catch-up after sleep: cutoff = min(now, tip)
        game = game_of(tr, tip)
        fp, detail = self.provider.availability(game, cutoff)            # inputs known at the cutoff only
        lines = self.line_fn(game.gid, cutoff) if self.line_fn else None
        from . import multi as _mu
        out, cs_used, release_id = simulate_m1(self, game, bundle, cutoff, now, cfg, lines, seed=_mu.seed_for(game.gid, "M1", cutoff.isoformat()))
        stored_at = self.clock()
        if stored_at >= tip:                                             # finished after tip: the run is not a pre-tip forecast
            raise RuntimeError("run finished after tip; discarded (never published)")
        run_id = f"{stored_at.strftime('%Y%m%dT%H%M%SZ')}-{out['provenance']['run_identity']}"
        out["supervisor"] = {"run_id": run_id, "trigger_id": tr["trigger_id"], "kind": tr["kind"], "tip": iso(tip), "cutoff": iso(cutoff),
                             "received_at": iso(stored_at), "availability_fp": fp, "availability": detail,
                             "release_id": release_id, "model_source": bundle.source, "market_lines_at_cutoff": lines,
                             "availability_modelled": False}
        path = self.dir / "runs" / f"{run_id}.json.gz"
        path.write_bytes(gzip.compress(json.dumps(out, default=float).encode()))
        seq = (self.db.execute("SELECT coalesce(max(seq),0)+1 FROM runs WHERE gid=?", [game.gid]).fetchone()[0])
        # newest pre-tip run replaces the earlier ones
        self.db.execute("UPDATE runs SET superseded_by=? WHERE gid=? AND superseded_by IS NULL", [run_id, game.gid])
        pts = out["points"]
        self.db.execute("INSERT INTO runs (run_id, gid, trigger_id, kind, tip, cutoff, received_at, classification, availability_fp, release_id, coef_fingerprint,"
                        " train_through, p_home, mean_margin, mean_total, path, superseded_by, seq, season, home_mean, away_mean, margin_q10, margin_q90,"
                        " total_q10, total_q90, coef_status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,?,?,?,?,?,?,?,?)",
                        [run_id, game.gid, tr["trigger_id"], tr["kind"], iso(tip), iso(cutoff), iso(stored_at), out["provenance"]["classification"], fp,
                         release_id, cs_used.fingerprint, cs_used.train_through, out["win"]["p_home"], pts["margin"]["mean"],
                         pts["total"]["mean"], str(path), seq, out["season"], pts["home"]["mean"], pts["away"]["mean"], pts["margin"]["q10"],
                         pts["margin"]["q90"], pts["total"]["q10"], pts["total"]["q90"], cs_used.status])
        from . import multi, registry as REG
        multi.ensure_schema(self.db)
        multi.record_forecast(self, tr=tr, fc=REG.Forecast("M1", release_id, out["win"]["p_home"], margin=pts["margin"], total=pts["total"], p_ot=out["p_ot"],
                                                           extras={"run_id": run_id}, provenance={"run_identity": out["provenance"]["run_identity"]}, document=out),
                              tip=tip, cutoff=cutoff, stored_at=stored_at, fp=fp, classification=out["provenance"]["classification"])
        self._set(tr["trigger_id"], "done", now, run_id=run_id, fingerprint=fp)
        return run_id

    # ------------------------------------------------------------------ reads
    def load_run(self, run_id: str) -> dict:
        r = self.db.execute("SELECT path FROM runs WHERE run_id=?", [run_id]).fetchone()
        if r is None:
            raise KeyError(run_id)
        return json.loads(gzip.decompress(Path(r["path"]).read_bytes()))

    def status(self) -> dict:
        c = lambda sql: [dict(r) for r in self.db.execute(sql).fetchall()]  # noqa: E731
        return {"triggers_by_status": c("SELECT status, count(*) n FROM triggers GROUP BY status"),
                "runs": c("SELECT count(*) n, count(DISTINCT gid) games FROM runs"),
                "last_cycle": c("SELECT * FROM cycles ORDER BY started_at DESC LIMIT 1"),
                "model": ({"release_id": b.release_id, "source": b.source, "train_through": b.cs.train_through, "status": b.cs.status}
                          if (b := self.model_loader()) else
                          ({"release_id": self.config()["release"], "source": "release-store", "status": "PER_GAME_REFIT"} if self._release_ready(self.config())
                           else {"status": "AWAITING_DATA"})),
                "classification": "experimental (NCAAB live readiness missing)"}

    def triggers(self, limit: int = 200) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM triggers ORDER BY due_at DESC LIMIT ?", [limit]).fetchall()]

    def runs(self, gid: str | None = None, limit: int = 200) -> list[dict]:
        if gid:
            return [dict(r) for r in self.db.execute("SELECT * FROM runs WHERE gid=? ORDER BY seq", [gid]).fetchall()]
        return [dict(r) for r in self.db.execute("SELECT * FROM runs ORDER BY received_at DESC LIMIT ?", [limit]).fetchall()]

    def stop(self):
        self._stop.set()


# --------------------------------------------------------------------------- CLI / long-running loop
def build(provider: InputsProvider | None = None, data_dir: Path | None = None):
    """Supervisor + ShadowCollector sharing one data dir and one provider (the process the plist / systemd unit runs)."""
    from .shadow import ShadowCollector
    if provider is None:
        if os.environ.get("NCAAB_SCHEDULE_FROM_REGISTRY") == "1":     # schedule from the archive registry (hz-1): true T-12 h runs, see schedule_registry.py
            from .schedule_registry import RegistryScheduleProvider
            provider = RegistryScheduleProvider()
        else:
            provider = StrykeDbProvider()
    if os.environ.get("NCAAB_LIVE_OBS"):                                 # real receipt-stamped live observations (live_poller) instead of the reconstructed daily plays
        from live_poller.poller import LiveObsProvider
        provider = LiveObsProvider(Path(os.environ["NCAAB_LIVE_OBS"]), provider)
    shadow = ShadowCollector(provider, data_dir)
    sup = Supervisor(provider, data_dir, line_fn=shadow.line_at, market_fn=shadow.market_at)
    return sup, shadow.attach(sup)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ncaab_machine.supervisor", description="MACHINE-NCAAB V1 runtime (research/shadow only)")
    ap.add_argument("cmd", choices=["once", "run", "status"])
    ap.add_argument("--data", default=None)
    a = ap.parse_args(argv)
    sup, shadow = build(data_dir=Path(a.data) if a.data else None)
    if a.cmd == "status":
        print(json.dumps({"supervisor": sup.status(), "shadow": shadow.status()}, indent=1, default=str))
        return 0
    from .multi import LiveRunner
    live = LiveRunner(sup, runtime=True)          # runtime=True: heartbeat file (/api/health), systemd watchdog, one log line per live cycle (docs/live/RUNTIME_STALL_FIX.md)
    try:    # additive: live checkpoint forecasts (halftime / first 2H media timeout), lcommon/live_checkpoints.py; NCAAB_CHECKPOINTS=0 disables
        from lcommon.live_checkpoints import install as _install_checkpoints
        _install_checkpoints(live, thread=False if a.cmd == "once" else None)       # `once`: wrap the cycle; `run`: own thread (a long cycle cannot delay a checkpoint)
    except Exception as e:  # noqa: BLE001  (never stops the runtime)
        print("checkpoint hook not installed:", repr(e), file=sys.stderr, flush=True)

    def once():
        print(json.dumps({"supervisor": sup.cycle(), "live": live.cycle(), "shadow": shadow.cycle()}, default=str), flush=True)
    if a.cmd == "once":
        once()
        return 0
    live_every = float(os.environ.get("NCAAB_LIVE_EVERY_S", "10"))        # live pairings are re-evaluated this often (cheap: a game whose feed is unchanged is skipped); the full cycle keeps interval_s
    last_full = 0.0
    while True:                                                           # `run`: launchd KeepAlive / systemd Restart=always
        if time.time() - last_full >= max(5, int(sup.config()["interval_s"])):
            once()
            last_full = time.time()
        else:
            n = live.cycle()
            if n.get("live_forecasts"):
                print(json.dumps({"live": n}, default=str), flush=True)
        time.sleep(max(2.0, live_every))


if __name__ == "__main__":
    raise SystemExit(main())
