"""ESPN capture: raw scoreboard/summary polling onto the ESPN tape, plus deterministic rebuild.

What is stored on the tape (stream ``espn``, ``HTTP_RESP`` records, response-receive timestamps
as the record time, request-start timestamps in the meta):

* every scoreboard poll. A body identical to the previous poll of the same URL is stored with an
  empty body and ``deduped_sha256``/``deduped_len`` in the meta (poll times are kept, bytes not).
* every summary poll, in one of two body kinds (meta ``body_kind``):
  ``FULL``  the verbatim response, kept on the first poll of a game in this process, every
            ``espn_raw_summary_snapshot_s`` (300 s), on a period change, and at final (plus one
            re-snapshot ``espn_final_resnapshot_s`` after the first final);
  ``PLAYS_DELTA`` the plays not yet seen (verbatim play objects) plus ``header``/``meta``, with
            ``source_sha256``/``source_len`` of the full body it was cut from. This is a derived,
            not a raw, body and is labelled as such; the periodic FULL snapshots are the raw record.
* every failed attempt (``status`` 0 and ``error`` for transport faults, with the HTTP status
  otherwise), so outages are visible in the tape.

Normalized rows (state per scoreboard poll, plays deduped by play id keeping the first sighting)
are produced by one decoder, ``TapeDecoder``, used both live and by ``state_rows_from_tape``,
so normalized tables are always regenerable from the tape and identical either way.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import logging
import os
import re
import threading
import time
import traceback
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable, Sequence

from . import tape as T
from .config import ArchiveConfig
from .espn import (S_CANCELLED, S_FINAL, S_LIVE, S_POSTPONED, EspnClient, PlayRow, StateRow, normalize_plays,
                   normalize_scoreboard, normalize_summary_state, registry_state, trim_summary_for_delta)
from .http_common import HttpResult, SharedTape
from .time_common import UTC, et_date, parse_utc

log = logging.getLogger("momento_archive.espn_capture")

LIVE, PREGAME, IDLE, DONE = "LIVE", "PREGAME", "IDLE", "DONE"
_URL = re.compile(r"/basketball/(nba|mens-college-basketball)/(scoreboard|summary)(?:\?(.*))?$")
_SPORT_OF = {"nba": "NBA", "mens-college-basketball": "NCAAB"}


# ================================================================== pure cadence logic


def _utc(dt_s: str | None) -> datetime | None:
    return parse_utc(dt_s)


def game_phase(game: dict, now: datetime, cfg: ArchiveConfig, latest: StateRow | None = None) -> str:
    """LIVE | PREGAME | IDLE | DONE for one registry game.

    LIVE = ESPN says in progress, or inside ``[start - 15 min, start + 4 h]``; PREGAME = inside the
    registry subscribe window before the live window; DONE = final/cancelled; a postponed game is IDLE.
    """
    state = game.get("state")
    if latest is not None:
        state = latest.registry_state
    if state in (S_FINAL, S_CANCELLED):
        return DONE
    if state == S_POSTPONED:
        return IDLE
    if state == S_LIVE:
        return LIVE
    start = _utc(game.get("scheduled_start_utc"))
    if start is None:
        return IDLE
    live_from = start - timedelta(minutes=cfg.espn_live_window_before_min)
    live_to = start + timedelta(hours=cfg.espn_live_window_after_hours)
    if live_from <= now <= live_to:
        return LIVE
    frm = _utc(game.get("subscribe_from_utc"))
    if frm is not None and frm <= now < live_from:
        return PREGAME
    return IDLE


def cadence_s(mode: str, sport: str, cfg: ArchiveConfig) -> float:
    if mode == LIVE:
        return cfg.espn_ncaab_live_scoreboard_s if sport == "NCAAB" else cfg.espn_live_scoreboard_s
    if mode == PREGAME:
        return cfg.espn_pregame_scoreboard_s
    return cfg.espn_idle_scoreboard_s


def select_cadence(games: Iterable[tuple[str, dict]], now: datetime, cfg: ArchiveConfig,
                   latest: Callable[[str], StateRow | None] = lambda gid: None) -> dict[tuple[str, str], tuple[str, float]]:
    """Per (sport, ET date) scoreboard target -> (mode, interval_s). The best mode among the
    games on that date wins; today's date is always polled at the idle cadence."""
    rank = {LIVE: 3, PREGAME: 2, IDLE: 1, DONE: 0}
    best: dict[tuple[str, str], str] = {}
    for sched, g in games:
        sport = g.get("sport")
        if sport not in ("NBA", "NCAAB"):
            continue
        mode = game_phase(g, now, cfg, latest(g.get("espn_game_id")) if g.get("espn_game_id") else None)
        key = (sport, sched)
        if rank[mode] > rank.get(best.get(key, DONE), 0) or key not in best:
            best[key] = mode
    out = {k: (m, cadence_s(m, k[0], cfg)) for k, m in best.items() if m != DONE}
    today = et_date(now).isoformat()
    for sport in cfg.sports:
        out.setdefault((sport, today), (IDLE, cadence_s(IDLE, sport, cfg)))
    return out


# ================================================================== decoding (live and from tape)


def sha_hex(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@dataclass
class DecodeResult:
    states: list[StateRow] = field(default_factory=list)
    summary_states: list[StateRow] = field(default_factory=list)
    plays: list[PlayRow] = field(default_factory=list)
    issue: str | None = None


class TapeDecoder:
    """HTTP_RESP record -> normalized rows. Deterministic; one instance per replay."""

    def __init__(self):
        self._base: dict[str, tuple[str, list[StateRow]]] = {}     # url -> (sha, rows) of last full body
        self.seen_plays: dict[str, set[str]] = {}

    @staticmethod
    def classify(url: str) -> tuple[str | None, str | None, str | None]:
        m = _URL.search(url or "")
        if not m:
            return None, None, None
        sport, kind, query = _SPORT_OF[m.group(1)], m.group(2), m.group(3) or ""
        ev = re.search(r"(?:^|&)event=(\d+)", query)
        return sport, kind, (ev.group(1) if ev else None)

    def feed(self, meta: dict, body: bytes, rec_idx: int | None, wall_ns: int, mono_ns: int) -> DecodeResult:
        res = DecodeResult()
        url = meta.get("url", "")
        sport, kind, event_id = self.classify(url)
        if kind is None or meta.get("status") != 200 or meta.get("error"):
            return res
        stamp = dict(recv_wall_ns=meta.get("resp_recv_wall_ns", wall_ns), recv_mono_ns=meta.get("resp_recv_mono_ns", mono_ns),
                     rec_idx=rec_idx)
        if kind == "scoreboard":
            sha = meta.get("deduped_sha256")
            if sha is not None:
                base = self._base.get(url)
                if base is None or base[0] != sha:
                    res.issue = "DEDUPE_BASE_MISSING"
                    return res
                rows = [replace(r) for r in base[1]]
            else:
                try:
                    obj = json.loads(body.decode("utf-8")) if body else None
                except (ValueError, UnicodeDecodeError):
                    res.issue = "BODY_NOT_JSON"
                    return res
                rows = normalize_scoreboard(obj, sport=sport)
                self._base[url] = (sha_hex(body), [replace(r) for r in rows])
            for r in rows:
                r.source, r.recv_wall_ns, r.recv_mono_ns, r.rec_idx = "scoreboard", stamp["recv_wall_ns"], stamp["recv_mono_ns"], rec_idx
            res.states = rows
            return res
        # summary (FULL or PLAYS_DELTA)
        try:
            obj = json.loads(body.decode("utf-8")) if body else None
        except (ValueError, UnicodeDecodeError):
            res.issue = "BODY_NOT_JSON"
            return res
        if not isinstance(obj, dict):
            return res
        st = normalize_summary_state(obj, sport=sport)
        gid = event_id or (st.espn_game_id if st else None)
        if st is not None:
            st.recv_wall_ns, st.recv_mono_ns, st.rec_idx = stamp["recv_wall_ns"], stamp["recv_mono_ns"], rec_idx
            res.summary_states.append(st)
        seen = self.seen_plays.setdefault(gid or "", set())
        for p in normalize_plays(obj, espn_game_id=gid):
            if p.play_id in seen:
                continue
            seen.add(p.play_id)
            p.recv_wall_ns, p.recv_mono_ns, p.rec_idx = stamp["recv_wall_ns"], stamp["recv_mono_ns"], rec_idx
            res.plays.append(p)
        return res


@dataclass
class EspnRebuild:
    states: list[StateRow] = field(default_factory=list)            # one per game per scoreboard poll
    summary_states: list[StateRow] = field(default_factory=list)
    plays: list[PlayRow] = field(default_factory=list)              # deduped by (game, play id), first sighting
    n_http: int = 0
    n_ok: int = 0
    n_errors: int = 0
    n_deduped: int = 0
    n_full_summaries: int = 0
    n_delta_summaries: int = 0
    issues: list[str] = field(default_factory=list)

    def states_for(self, game_id: str) -> list[StateRow]:
        return [s for s in self.states if s.espn_game_id == game_id]


def _resolve_paths(paths) -> list[Path]:
    if isinstance(paths, (str, os.PathLike)):
        p = Path(paths)
        if p.is_dir():
            sd = p / "tape" / "espn" if (p / "tape" / "espn").is_dir() else p
            return T.list_segments(sd)
        return [p]
    return [Path(x) for x in paths]


def state_rows_from_tape(paths, *, include_open: bool = False) -> EspnRebuild:
    """Rebuild every state/play row from ESPN tape segments, deterministically (tape order).

    ``paths``: segment files, a stream directory (``.../tape/espn``) or an archive root.
    """
    out = EspnRebuild()
    dec = TapeDecoder()
    resolved = _resolve_paths(paths)
    if include_open and not isinstance(paths, (list, tuple)):
        base = Path(paths)
        sd = base / "tape" / "espn" if (base / "tape" / "espn").is_dir() else base
        resolved = T.list_segments(sd, include_open=True)
    for seg_path in resolved:
        seg = T.read_segment(seg_path)
        for rec in seg.records:
            if rec.kind != T.KIND_HTTP_RESP:
                continue
            meta, body = T.parse_http_resp(rec.payload)
            out.n_http += 1
            if meta.get("status") != 200 or meta.get("error"):
                out.n_errors += 1
                continue
            out.n_ok += 1
            if meta.get("deduped_sha256"):
                out.n_deduped += 1
            kind = meta.get("body_kind")
            if kind == "FULL":
                out.n_full_summaries += 1
            elif kind == "PLAYS_DELTA":
                out.n_delta_summaries += 1
            r = dec.feed(meta, body, rec.rec_idx, rec.wall_ns, rec.mono_ns)
            out.states.extend(r.states)
            out.summary_states.extend(r.summary_states)
            out.plays.extend(r.plays)
            if r.issue:
                out.issues.append(f"{seg_path.name}#{rec.rec_idx}: {r.issue}")
    return out


# ================================================================== in-memory store + as_of


def as_of(rows: Sequence[StateRow], wall_ns: int) -> tuple[StateRow | None, int | None]:
    """Last state row received at or before ``wall_ns`` (rows sorted by ``recv_wall_ns``) and its
    age in ns. No interpolation: if nothing was received yet, ``(None, None)``."""
    keys = [r.recv_wall_ns for r in rows]
    i = bisect.bisect_right(keys, wall_ns)
    if i == 0:
        return None, None
    row = rows[i - 1]
    return row, wall_ns - row.recv_wall_ns


class StateStore:
    """Append-only (per game, ordered by receive time) in-memory rows with bounded history."""

    def __init__(self):
        self._lock = threading.RLock()
        self._states: dict[str, list[StateRow]] = {}
        self._summary_states: dict[str, list[StateRow]] = {}
        self._plays: dict[str, list[PlayRow]] = {}

    def add_states(self, rows: Iterable[StateRow]) -> None:
        with self._lock:
            for r in rows:
                lst = self._states.setdefault(r.espn_game_id, [])
                if not lst or lst[-1].recv_wall_ns <= r.recv_wall_ns:
                    lst.append(r)
                else:
                    keys = [x.recv_wall_ns for x in lst]
                    lst.insert(bisect.bisect_right(keys, r.recv_wall_ns), r)

    def add_summary_states(self, rows: Iterable[StateRow]) -> None:
        with self._lock:
            for r in rows:
                self._summary_states.setdefault(r.espn_game_id, []).append(r)

    def add_plays(self, rows: Iterable[PlayRow]) -> int:
        n = 0
        with self._lock:
            for r in rows:
                self._plays.setdefault(r.espn_game_id or "", []).append(r)
                n += 1
        return n

    def latest(self, game_id: str) -> StateRow | None:
        with self._lock:
            lst = self._states.get(game_id)
            return lst[-1] if lst else None

    def states(self, game_id: str) -> list[StateRow]:
        with self._lock:
            return list(self._states.get(game_id, ()))

    def plays(self, game_id: str) -> list[PlayRow]:
        with self._lock:
            return list(self._plays.get(game_id, ()))

    def as_of(self, game_id: str, wall_ns: int) -> tuple[StateRow | None, int | None]:
        with self._lock:
            return as_of(self._states.get(game_id, ()), wall_ns)

    def prune(self, before_wall_ns: int, keep_games: set[str] = frozenset()) -> int:
        """Drop state rows received before the cutoff for games not in ``keep_games``."""
        dropped = 0
        with self._lock:
            for gid in list(self._states):
                if gid in keep_games:
                    continue
                lst = self._states[gid]
                if lst and lst[-1].recv_wall_ns < before_wall_ns:
                    dropped += len(lst)
                    del self._states[gid]
                    self._summary_states.pop(gid, None)
        return dropped

    def game_ids(self) -> list[str]:
        with self._lock:
            return sorted(self._states)


# ================================================================== the capture loop


RegistryLoader = Callable[[], list[tuple[str, dict]]]


@dataclass
class _Target:
    next_due: float = 0.0
    errors: int = 0


@dataclass
class _GameSum:
    next_due: float = 0.0
    errors: int = 0
    last_full_at: float | None = None
    last_full_period: int | None = None
    first_final_at: float | None = None
    final_resnap_done: bool = False
    finals_seen: bool = False


class EspnCapture:
    """Polls ESPN for registered games and records everything on the ESPN tape.

    ``step()`` performs whatever is due and never raises. ``run(stop_event)`` loops it.
    """

    def __init__(self, config: ArchiveConfig, client: EspnClient, registry: RegistryLoader, *,
                 tape: SharedTape | None = None, clock: Callable[[], float] | None = None,
                 sleep: Callable[[float], None] = time.sleep, disk_ok: Callable[[], bool] = lambda: True):
        self.cfg = config
        self.client = client
        self.registry = registry
        self.tape = tape if tape is not None else client.fetcher.tape
        self._clock = clock or ((lambda: self.tape.now()[0] / 1e9) if self.tape else time.time)
        self._sleep = sleep
        self.disk_ok = disk_ok
        self.store = StateStore()
        self.decoder = TapeDecoder()
        self._targets: dict[tuple[str, str], _Target] = {}
        self._gsum: dict[str, _GameSum] = {}
        self._reg_cache: list[tuple[str, dict]] = []
        self._reg_at = -1e18
        self.registry_refresh_s = 15.0
        self.counters: dict[str, int] = {k: 0 for k in (
            "scoreboard_ok", "scoreboard_err", "summary_ok", "summary_err", "summary_full", "summary_delta",
            "scoreboard_deduped", "loop_exceptions", "states_rows", "plays_rows", "decode_issues",
            "summary_skipped_disk")}
        self.last_ok: dict[str, float | None] = {"scoreboard_live": None, "scoreboard_pregame": None,
                                                 "scoreboard_idle": None, "summary": None}
        self.consecutive_errors = 0
        self.last_error: str | None = None
        self.mode = IDLE
        self.live_games: list[str] = []
        self._lock = threading.RLock()

    # ---------------------------------------------------------------- public
    def as_of(self, espn_game_id: str, wall_ns: int) -> tuple[StateRow | None, int | None]:
        return self.store.as_of(espn_game_id, wall_ns)

    def health(self) -> dict:
        with self._lock:
            return {"mode": self.mode, "live_games": list(self.live_games), "counters": dict(self.counters),
                    "last_ok": dict(self.last_ok), "consecutive_errors": self.consecutive_errors,
                    "last_error": self.last_error, "games_tracked": len(self.store.game_ids())}

    def step(self, now: float | None = None) -> dict:
        """One scheduling pass. Returns ``{'scoreboards': n, 'summaries': n, 'mode': ...}``."""
        now = self._clock() if now is None else now
        did = {"scoreboards": 0, "summaries": 0}
        try:
            did = self._step(now)
        except Exception as exc:   # noqa: BLE001 - the capture loop must outlive any bug or fault
            self.counters["loop_exceptions"] += 1
            self.last_error = f"{type(exc).__name__}: {exc}"[:300]
            log.error("espn capture step failed: %s\n%s", exc, traceback.format_exc())
        finally:
            try:
                if self.tape is not None:
                    self.tape.tick()
            except Exception:   # noqa: BLE001
                self.counters["loop_exceptions"] += 1
        did["mode"] = self.mode
        return did

    def run(self, stop, *, idle_s: float = 0.5) -> None:
        """Loop ``step`` until ``stop`` (a threading.Event) is set."""
        while not stop.is_set():
            self.step()
            stop.wait(idle_s)

    def invalidate_registry(self) -> None:
        """Re-read the registry on the next step (called after discovery writes it)."""
        self._reg_at = -1e18

    # ---------------------------------------------------------------- internals
    def _games(self, now: float) -> list[tuple[str, dict]]:
        if now - self._reg_at >= self.registry_refresh_s:
            try:
                self._reg_cache = list(self.registry())
            except Exception as exc:   # noqa: BLE001
                self.last_error = f"registry: {type(exc).__name__}: {exc}"[:300]
            self._reg_at = now
        return self._reg_cache

    def _step(self, now: float) -> dict:
        now_dt = datetime.fromtimestamp(now, UTC)
        games = self._games(now)
        targets = select_cadence(games, now_dt, self.cfg, self.store.latest)
        order = {LIVE: 0, PREGAME: 1, IDLE: 2}
        best = min((m for m, _ in targets.values()), key=lambda m: order[m], default=IDLE)
        self.mode = best
        n_sb = n_sum = 0
        for key, (mode, interval) in sorted(targets.items(), key=lambda kv: order[kv[1][0]]):
            tgt = self._targets.setdefault(key, _Target())
            if now < tgt.next_due:
                continue
            ok = self._poll_scoreboard(key[0], key[1], mode, now)
            n_sb += 1
            if ok:
                tgt.errors = 0
                tgt.next_due = now + interval
            else:
                tgt.errors += 1
                tgt.next_due = now + min(self.cfg.espn_backoff_cap_s, max(interval, 2.0 ** min(tgt.errors, 8)))
        for sched, g in games:
            gid = g.get("espn_game_id")
            if gid and g.get("sport") in ("NBA", "NCAAB"):
                n_sum += self._maybe_summary(g, gid, now, now_dt)
        self.live_games = sorted(g["espn_game_id"] for _, g in games
                                 if g.get("espn_game_id") and game_phase(g, now_dt, self.cfg,
                                                                         self.store.latest(g["espn_game_id"])) == LIVE)
        cutoff = int((now - self.cfg.espn_state_history_hours * 3600) * 1e9)
        self.store.prune(cutoff, keep_games=set(self.live_games))
        return {"scoreboards": n_sb, "summaries": n_sum}

    # -- scoreboard
    def _poll_scoreboard(self, sport: str, sched: str, mode: str, now: float) -> bool:
        d = date.fromisoformat(sched)
        res = self.client.scoreboard(sport, d, dedupe=True, max_attempts=1, record=True)
        bucket = {LIVE: "scoreboard_live", PREGAME: "scoreboard_pregame"}.get(mode, "scoreboard_idle")
        if not res.ok:
            self.counters["scoreboard_err"] += 1
            self.consecutive_errors += 1
            self.last_error = f"scoreboard {sport} {sched}: HTTP {res.status} {res.error or ''}"[:300]
            return False
        self.counters["scoreboard_ok"] += 1
        self.counters["scoreboard_deduped"] += 1 if res.deduped else 0
        self.consecutive_errors = 0
        self.last_ok[bucket] = now
        stored = b"" if res.deduped else res.body
        dec = self.decoder.feed(res.meta, stored, res.rec_idx, res.meta["resp_recv_wall_ns"], res.meta["resp_recv_mono_ns"])
        if dec.issue:
            self.counters["decode_issues"] += 1
        self.store.add_states(dec.states)
        self.counters["states_rows"] += len(dec.states)
        for row in dec.states:
            self._observe_state(row, now)
        return True

    def _observe_state(self, row: StateRow, now: float) -> None:
        gs = self._gsum.setdefault(row.espn_game_id, _GameSum())
        if row.registry_state == S_FINAL:
            if gs.first_final_at is None:
                gs.first_final_at = now
                gs.next_due = 0.0       # take the final summary now
        elif row.registry_state == S_LIVE:
            gs.first_final_at, gs.final_resnap_done = None, False

    # -- summary
    def _summary_interval(self, sport: str) -> float:
        return self.cfg.espn_ncaab_summary_plays_s if sport == "NCAAB" else self.cfg.espn_summary_plays_s

    def _maybe_summary(self, g: dict, gid: str, now: float, now_dt: datetime) -> int:
        latest = self.store.latest(gid)
        mode = game_phase(g, now_dt, self.cfg, latest)
        gs = self._gsum.setdefault(gid, _GameSum())
        start = _utc(g.get("scheduled_start_utc"))
        recent = start is None or now_dt - start < timedelta(hours=12)   # no final fetches for old games on restart
        final_pending = recent and gs.first_final_at is not None and (
            gs.last_full_at is None or gs.last_full_at < gs.first_final_at)
        resnap_due = (recent and gs.first_final_at is not None and not gs.final_resnap_done
                      and now - gs.first_final_at >= self.cfg.espn_final_resnapshot_s)
        live = mode == LIVE and latest is not None and latest.registry_state == S_LIVE
        if not (live or final_pending or resnap_due):
            return 0
        if now < gs.next_due and not final_pending:
            return 0
        if not self.disk_ok():
            self.counters["summary_skipped_disk"] += 1
            return 0
        sport = g["sport"]
        res = self.client.summary(sport, gid, max_attempts=1)
        interval = self._summary_interval(sport)
        if not res.ok:
            self.counters["summary_err"] += 1
            self.consecutive_errors += 1
            self.last_error = f"summary {gid}: HTTP {res.status} {res.error or ''}"[:300]
            self.client.fetcher.record_custom(res, b"", {"body_kind": "ERROR"})
            gs.errors += 1
            gs.next_due = now + min(self.cfg.espn_backoff_cap_s, max(interval, 2.0 ** min(gs.errors, 8)))
            return 1
        gs.errors = 0
        gs.next_due = now + interval
        obj = res.json()
        period = latest.period if latest is not None else None
        reason = None
        if gs.last_full_at is None:
            reason = "FIRST"
        elif final_pending:
            reason = "FINAL"
        elif resnap_due:
            reason = "FINAL_RESNAPSHOT"
        elif period is not None and gs.last_full_period is not None and period != gs.last_full_period:
            reason = "PERIOD_CHANGE"
        elif now - gs.last_full_at >= self.cfg.espn_raw_summary_snapshot_s:
            reason = "INTERVAL"
        if not isinstance(obj, dict):
            reason = reason or "UNPARSEABLE"
        if reason is not None:
            self.client.fetcher.record_custom(res, res.body, {"body_kind": "FULL", "snapshot_reason": reason})
            stored = res.body
            self.counters["summary_full"] += 1
            gs.last_full_at, gs.last_full_period = now, period
            if reason == "FINAL_RESNAPSHOT":
                gs.final_resnap_done = True
        else:
            seen = self.decoder.seen_plays.get(gid, set())
            body = json.dumps(trim_summary_for_delta(obj, seen), separators=(",", ":")).encode("utf-8")
            self.client.fetcher.record_custom(res, body, {
                "body_kind": "PLAYS_DELTA", "source_sha256": sha_hex(res.body), "source_len": len(res.body)})
            stored = body
            self.counters["summary_delta"] += 1
        self.counters["summary_ok"] += 1
        self.last_ok["summary"] = now
        dec = self.decoder.feed(res.meta, stored, res.rec_idx, res.meta["resp_recv_wall_ns"], res.meta["resp_recv_mono_ns"])
        if dec.issue:
            self.counters["decode_issues"] += 1
        self.store.add_summary_states(dec.summary_states)
        self.counters["plays_rows"] += self.store.add_plays(dec.plays)
        return 1
