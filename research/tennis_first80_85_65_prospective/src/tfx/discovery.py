"""Discovery: Kalshi tennis match-winner events -> registry v1 (the ONLY interface to the Rust collector) + append-only
match metadata.

* Registry contract (``research/kalshi_archive/schemas/registry_v1.md``): ``<root>/registry/games/YYYY-MM-DD.json``
  written atomically (temp file, fsync, rename, directory fsync); ``generation`` bumps only when the games change;
  the collector re-reads the directory every 30 s and subscribes ``tickers`` while ``subscribe_from_utc <= now <=
  subscribe_until_utc`` and ``state != cancelled``. A malformed file never clears the desired set (collector side).
* Every event is registered the moment it is discovered; nothing is filtered by tier, liquidity or price (the primary
  universe is ALL supported match-winner markets; ITF is not excluded for being thin).
* Window policy (frozen): subscribe from discovery; keep extending ``subscribe_until`` by ``SUBSCRIBE_EXTEND_H`` while the
  event is open and the live feed has not said FINISHED / CANCELLED; after that stop ``SUBSCRIBE_AFTER_FINISH_MIN`` later
  (captures the final lifecycle / settlement frames); hard cap ``SUBSCRIBE_MAX_H`` from the first subscription.
  Kalshi's ``occurrence_datetime`` is recorded but NEVER used as a start time (see ``phase.py``).
* Metadata is append-only JSONL: ``metadata/matches.jsonl`` (one record per observation), ``metadata/series_fees.jsonl``
  (one per fee snapshot), ``metadata/discovery.jsonl`` (refusals, anomalies). Nothing is rewritten.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config as C
from .kalshi_pub import PublicClient, PublicHttpError
from .spec import MatchSpec, in_universe, spec_from_event

REGISTRY_VERSION = 1
GAME_FIELDS = (
    "game_key", "sport", "season", "season_phase", "kalshi_event", "kalshi_series", "tickers", "exchange_index",
    "away_code", "home_code", "espn_game_id", "espn_status", "scheduled_start_utc", "subscribe_from_utc",
    "subscribe_until_utc", "state", "mapping_authority", "mapping_confidence", "p5_vs_p5",
)
SEASON = "2026-27"
FEE_REFRESH_S = 6 * 3600
MILESTONE_LOOKUPS_PER_PASS = 60            # bounded per discovery pass; cold start catches up over a few passes


def fmt_utc(ns_or_dt) -> str:
    dt = ns_or_dt if isinstance(ns_or_dt, datetime) else datetime.fromtimestamp(ns_or_dt / 1e9, timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _append_jsonl(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, sort_keys=True, default=str) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def _canon(games: list[dict]) -> str:
    return json.dumps(sorted(games, key=lambda g: g["game_key"]), sort_keys=True, separators=(",", ":"))


class RegistryWriter:
    """Atomic per-day registry files in the v1 contract (a faithful minimal re-implementation of the archive agent's
    writer for this study: ``schedule_date`` is the UTC date of the first subscription)."""

    def __init__(self, root: str | Path):
        self.dir = Path(root) / "registry" / "games"

    def _path(self, day: str) -> Path:
        return self.dir / f"{day}.json"

    def read(self, day: str) -> dict | None:
        p = self._path(day)
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text())
        except (OSError, ValueError):
            os.replace(p, p.with_name(p.name + f".corrupt-{int(datetime.now().timestamp())}"))
            return None

    def write_day(self, day: str, games: list[dict], now_ns: int) -> bool:
        games = [{k: g.get(k) for k in GAME_FIELDS} for g in games]
        for g in games:
            g["tickers"] = list(g["tickers"] or [])
        prev = self.read(day)
        if prev is not None and _canon(prev.get("games") or []) == _canon(games):
            return False
        gen = (prev.get("generation", 0) + 1) if prev else 1
        doc = {"registry_version": REGISTRY_VERSION, "generated_at": fmt_utc(now_ns), "generation": gen,
               "schedule_date": day, "games": sorted(games, key=lambda g: g["game_key"])}
        _atomic_write(self._path(day), (json.dumps(doc, indent=1, sort_keys=False) + "\n").encode())
        return True


@dataclass
class Tracked:
    spec: MatchSpec
    first_seen_ns: int
    subscribe_from_ns: int
    subscribe_until_ns: int
    schedule_date: str
    state: str = "scheduled"                  # scheduled | live | final | cancelled
    finished_at_ns: int | None = None
    last_open_seen_ns: int = 0
    milestone_checked_ns: int = 0
    nonstandard: bool = False

    def to_json(self) -> dict:
        d = {k: getattr(self, k) for k in ("first_seen_ns", "subscribe_from_ns", "subscribe_until_ns", "schedule_date",
                                           "state", "finished_at_ns", "last_open_seen_ns", "milestone_checked_ns",
                                           "nonstandard")}
        d["spec"] = self.spec.to_json()
        return d

    @staticmethod
    def from_json(d: dict) -> "Tracked":
        return Tracked(spec=MatchSpec.from_json(d["spec"]), first_seen_ns=d["first_seen_ns"],
                       subscribe_from_ns=d["subscribe_from_ns"], subscribe_until_ns=d["subscribe_until_ns"],
                       schedule_date=d["schedule_date"], state=d.get("state", "scheduled"),
                       finished_at_ns=d.get("finished_at_ns"), last_open_seen_ns=d.get("last_open_seen_ns", 0),
                       milestone_checked_ns=d.get("milestone_checked_ns", 0), nonstandard=d.get("nonstandard", False))


class TennisDiscovery:
    def __init__(self, root: str | Path, client: PublicClient, now_ns_fn, *, series=None):
        self.root = Path(root)
        self.client = client
        self.now_ns = now_ns_fn
        self.series = list(series or C.SERIES)
        self.registry = RegistryWriter(root)
        self.meta_dir = self.root / "metadata"
        self.tracked: dict[str, Tracked] = {}
        self.series_fee: dict[str, dict] = {}
        self.series_fee_ns: dict[str, int] = {}
        self.errors: dict[str, str] = {}
        self._load()

    # ------------------------------------------------------------------ persistence (restart tolerant)
    def _state_path(self) -> Path:
        return self.meta_dir / "tracked_state.json"

    def _load(self) -> None:
        p = self._state_path()
        if p.exists():
            try:
                raw = json.loads(p.read_text())
                self.tracked = {k: Tracked.from_json(v) for k, v in raw.get("tracked", {}).items()}
                self.series_fee = raw.get("series_fee", {})
                self.series_fee_ns = {k: int(v) for k, v in raw.get("series_fee_ns", {}).items()}
            except (OSError, ValueError, KeyError):
                pass

    def save(self) -> None:
        raw = {"tracked": {k: v.to_json() for k, v in self.tracked.items()}, "series_fee": self.series_fee,
               "series_fee_ns": self.series_fee_ns}
        _atomic_write(self._state_path(), json.dumps(raw, sort_keys=True).encode())

    # ------------------------------------------------------------------ discovery pass
    def _fee_for(self, series: str, now: int) -> dict:
        if series in self.series_fee and now - self.series_fee_ns.get(series, 0) < FEE_REFRESH_S * C.NS_PER_S:
            return self.series_fee[series]
        try:
            info = self.client.series(series)
        except (PublicHttpError, ValueError) as exc:
            self.errors[f"series:{series}"] = str(exc)
            return self.series_fee.get(series, {})
        slim = {"fee_type": info.get("fee_type"), "fee_multiplier": info.get("fee_multiplier"),
                "title": info.get("title"), "frequency": info.get("frequency")}
        if slim != {k: self.series_fee.get(series, {}).get(k) for k in slim}:
            _append_jsonl(self.meta_dir / "series_fees.jsonl", {"recorded_at_ns": now, "recorded_at": fmt_utc(now),
                                                                  "series": series, **slim})
        self.series_fee[series] = slim
        self.series_fee_ns[series] = now
        return slim

    def run_once(self) -> dict:
        now = self.now_ns()
        summary = {"new": 0, "extended": 0, "nonstandard": 0, "series_errors": 0, "open_events": 0, "changed_days": []}
        seen_open: set[str] = set()
        for series in self.series:
            try:
                events = self.client.open_events(series)
            except (PublicHttpError, ValueError) as exc:
                self.errors[f"events:{series}"] = str(exc)
                summary["series_errors"] += 1
                continue
            self.errors.pop(f"events:{series}", None)
            fee = self._fee_for(series, now)
            for ev in events:
                et = ev.get("event_ticker")
                if not isinstance(et, str) or not in_universe(ev.get("series_ticker") or et.split("-", 1)[0]):
                    continue
                summary["open_events"] += 1
                seen_open.add(et)
                tr = self.tracked.get(et)
                if tr is None:
                    spec = spec_from_event(ev, series_info=fee, first_seen_utc=fmt_utc(now))
                    if spec is None:
                        continue
                    if not spec.market_pair_ok:
                        _append_jsonl(self.meta_dir / "discovery.jsonl", {
                            "at": fmt_utc(now), "ev": "NONSTANDARD_EVENT", "event_ticker": et,
                            "tickers": spec.tickers})
                        summary["nonstandard"] += 1
                    from_ns = now
                    tr = Tracked(spec=spec, first_seen_ns=now, subscribe_from_ns=from_ns,
                                 subscribe_until_ns=from_ns + int(C.SUBSCRIBE_EXTEND_H * 3600 * C.NS_PER_S),
                                 schedule_date=fmt_utc(from_ns)[:10], nonstandard=not spec.market_pair_ok)
                    self.tracked[et] = tr
                    _append_jsonl(self.meta_dir / "matches.jsonl", {"recorded_at_ns": now, "recorded_at": fmt_utc(now),
                                                                    "reason": "NEW", "spec": tr.spec.to_json()})
                    summary["new"] += 1
                tr.last_open_seen_ns = now
                if tr.state in ("scheduled", "live"):
                    # extend only when under an hour remains (one registry rewrite per match per hour, not per pass)
                    if tr.subscribe_until_ns - now < 3600 * C.NS_PER_S:
                        cap = tr.subscribe_from_ns + int(C.SUBSCRIBE_MAX_H * 3600 * C.NS_PER_S)
                        want = min(cap, now + int(C.SUBSCRIBE_EXTEND_H * 3600 * C.NS_PER_S))
                        if want > tr.subscribe_until_ns:
                            tr.subscribe_until_ns = want
                            summary["extended"] += 1
        # events that disappeared from the open list: closed / settled -> stop soon after the final frames
        for et, tr in self.tracked.items():
            if et not in seen_open and tr.state in ("scheduled", "live") and tr.last_open_seen_ns and \
                    now - tr.last_open_seen_ns > 2 * C.DISCOVERY_INTERVAL_S * C.NS_PER_S:
                tr.state = "final"
                tr.finished_at_ns = tr.finished_at_ns or now
                tr.subscribe_until_ns = min(tr.subscribe_until_ns, now + int(C.SUBSCRIBE_AFTER_FINISH_MIN * 60 * C.NS_PER_S))
        # publish FIRST: collection of new events must never wait for milestone lookups (cold start has hundreds)
        summary["changed_days"] = self.publish_registry(now)
        self.save()
        todo = sorted((t for t in self.tracked.values() if t.spec.milestone_id is None and not t.nonstandard
                       and t.state in ("scheduled", "live") and now - t.milestone_checked_ns > 300 * C.NS_PER_S),
                      key=lambda t: (t.milestone_checked_ns, t.first_seen_ns))
        for tr in todo[:MILESTONE_LOOKUPS_PER_PASS]:
            self._lookup_milestone(tr, self.now_ns())
        summary["milestone_lookups"] = min(len(todo), MILESTONE_LOOKUPS_PER_PASS)
        summary["milestones_pending"] = max(0, len(todo) - MILESTONE_LOOKUPS_PER_PASS)
        self.save()
        return summary

    def _lookup_milestone(self, tr: Tracked, now: int) -> None:
        tr.milestone_checked_ns = now
        try:
            m = self.client.milestone_for_event(tr.spec.event_ticker)
        except (PublicHttpError, ValueError) as exc:
            self.errors[f"milestone:{tr.spec.event_ticker}"] = str(exc)
            return
        if not m:
            return
        md = m.get("details") or {}
        tr.spec.milestone_id = m.get("id")
        tr.spec.tour = tr.spec.tour or md.get("tour")
        tr.spec.tournament_name = md.get("tournament_name") or tr.spec.tournament_name
        tr.spec.round = md.get("round") or tr.spec.round
        tr.spec.gender = md.get("gender") or tr.spec.gender
        try:
            tr.spec.best_of = int(md["best_of"]) if md.get("best_of") is not None else tr.spec.best_of
        except (TypeError, ValueError):
            pass
        tr.spec.raw["milestone_details"] = md
        _append_jsonl(self.meta_dir / "matches.jsonl", {"recorded_at_ns": now, "recorded_at": fmt_utc(now),
                                                        "reason": "MILESTONE", "spec": tr.spec.to_json()})

    # ------------------------------------------------------------------ live feed feedback
    def mark_phase(self, event_ticker: str, state: str, now: int) -> None:
        """Called by the poller. ``state`` is a normalised phase (see ``phase.py``)."""
        tr = self.tracked.get(event_ticker)
        if tr is None:
            return
        if state in ("LIVE", "INTERRUPT") and tr.state == "scheduled":
            tr.state = "live"
        elif state in ("FINISHED", "CANCELLED") and tr.state in ("scheduled", "live"):
            tr.state = "final" if state == "FINISHED" else "cancelled"
            tr.finished_at_ns = now
            tr.subscribe_until_ns = min(tr.subscribe_until_ns, now + int(C.SUBSCRIBE_AFTER_FINISH_MIN * 60 * C.NS_PER_S))
            if state == "CANCELLED":
                tr.state = "final"                  # keep recording the cancellation lifecycle; not 'cancelled' (the
                                                   # collector would drop the tickers immediately)

    # ------------------------------------------------------------------ registry
    def _game(self, tr: Tracked) -> dict:
        s = tr.spec
        return {"game_key": s.event_ticker, "sport": "TENNIS", "season": SEASON, "season_phase": None,
                "kalshi_event": s.event_ticker, "kalshi_series": s.series, "tickers": s.tickers, "exchange_index": 3,
                "away_code": None, "home_code": None, "espn_game_id": None, "espn_status": None,
                "scheduled_start_utc": s.occurrence_datetime, "subscribe_from_utc": fmt_utc(tr.subscribe_from_ns),
                "subscribe_until_utc": fmt_utc(tr.subscribe_until_ns), "state": tr.state,
                "mapping_authority": "KALSHI_EVENT_MILESTONE", "mapping_confidence": "EXACT", "p5_vs_p5": None}

    def publish_registry(self, now: int) -> list[str]:
        by_day: dict[str, list[dict]] = {}
        for tr in self.tracked.values():
            if tr.nonstandard:
                continue
            by_day.setdefault(tr.schedule_date, []).append(self._game(tr))
        changed = []
        for day, games in by_day.items():
            if self.registry.write_day(day, games, now):
                changed.append(day)
        return changed

    def active(self, now: int) -> list[Tracked]:
        return [t for t in self.tracked.values()
                if not t.nonstandard and t.state in ("scheduled", "live", "final") and t.subscribe_from_ns <= now <= t.subscribe_until_ns]
