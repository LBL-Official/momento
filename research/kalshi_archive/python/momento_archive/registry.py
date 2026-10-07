"""Registry writer/reader: the only interface between the Python agent and the Rust collector.

Contract: ``schemas/registry_v1.md``. ``registry/games/YYYY-MM-DD.json`` is written atomically
(temp file in the same directory, fsync, rename, directory fsync) and its ``generation`` bumps
only when the ``games`` content changes. ``registry/mappings.jsonl`` is an append-only audit of
mapping decisions (``event`` field: MAPPING_NEW / MAPPING_UPGRADE / MAPPING_CHANGED /
MAPPING_CONFLICT_KEPT_PRIOR / WINDOW_MOVED). Nothing is ever deleted: a game that moves to
another schedule date is removed from the old day file (history lives in mappings.jsonl); an
unreadable day file is renamed aside to ``*.corrupt-N`` before a fresh one is written.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from .espn import S_CANCELLED, S_FINAL, S_LIVE, S_POSTPONED, S_SCHEDULED
from .mapping import CONF_RANK
from .time_common import UTC, et_date, fmt_utc, parse_utc

REGISTRY_VERSION = 1

GAME_FIELDS = (
    "game_key", "sport", "season", "season_phase", "kalshi_event", "kalshi_series", "tickers",
    "exchange_index", "away_code", "home_code", "espn_game_id", "espn_status", "scheduled_start_utc",
    "subscribe_from_utc", "subscribe_until_utc", "state", "mapping_authority", "mapping_confidence",
    "p5_vs_p5",
)
# Fields owned by the ESPN mapping; kept together when a prior mapping is preserved.
ESPN_DRIVEN = ("espn_game_id", "espn_status", "mapping_authority", "mapping_confidence", "season_phase",
               "scheduled_start_utc", "subscribe_from_utc", "subscribe_until_utc", "state",
               "away_code", "home_code")
WINDOW_FIELDS = ("scheduled_start_utc", "subscribe_from_utc", "subscribe_until_utc")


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


def _canon_games(games: list[dict]) -> str:
    return json.dumps(sorted(games, key=lambda g: g["game_key"]), sort_keys=True, separators=(",", ":"))


def normalize_game(game: dict) -> dict:
    """Project a game dict onto the contract's fields (missing -> None), in contract order."""
    out = {k: game.get(k) for k in GAME_FIELDS}
    out["tickers"] = list(out["tickers"] or [])
    return out


@dataclass
class RegistryDay:
    schedule_date: str
    generation: int
    generated_at: str | None
    games: list[dict]
    path: Path | None = None


@dataclass
class WriteResult:
    schedule_date: str
    changed: bool
    generation: int
    path: Path
    n_games: int


@dataclass
class MergeInfo:
    kind: str                       # NEW | UNCHANGED | UPDATED | UPGRADE | CHANGED_ID | KEPT_PRIOR | CONFLICT_KEPT_PRIOR
    window_moved: bool = False
    state_changed: bool = False
    prev_confidence: str | None = None
    new_confidence: str | None = None
    changed: bool = True


@dataclass
class GameUpdate:
    schedule_date: date
    game: dict
    evidence: dict = field(default_factory=dict)


@dataclass
class ReconcileResult:
    written: list[WriteResult] = field(default_factory=list)
    new_games: list[str] = field(default_factory=list)
    upgraded: list[str] = field(default_factory=list)
    changed_id: list[str] = field(default_factory=list)
    kept_prior: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    moved: list[dict] = field(default_factory=list)
    window_moved: list[str] = field(default_factory=list)
    unchanged: int = 0

    @property
    def changed_days(self) -> list[str]:
        return [w.schedule_date for w in self.written if w.changed]


def merge_game(prev: dict | None, new: dict) -> tuple[dict, MergeInfo]:
    """Merge a freshly discovered entry into the registry's prior entry.

    A prior mapping is preserved unless the new one is strictly better (EXACT beats UNMAPPED,
    an id change needs a strictly higher rank). A postponed game keeps the window last set.
    """
    new = normalize_game(new)
    if prev is None:
        return new, MergeInfo("NEW", new_confidence=new["mapping_confidence"])
    prev = normalize_game(prev)
    p_rank, n_rank = CONF_RANK.get(prev["mapping_confidence"], 0), CONF_RANK.get(new["mapping_confidence"], 0)
    same_game = prev["espn_game_id"] is not None and prev["espn_game_id"] == new["espn_game_id"]
    out = dict(new)
    kind = "UPDATED"
    if same_game:
        if n_rank < p_rank:                        # never weaken a mapping on the same game
            out["mapping_authority"], out["mapping_confidence"] = prev["mapping_authority"], prev["mapping_confidence"]
    elif n_rank > p_rank:
        kind = "CHANGED_ID" if prev["espn_game_id"] is not None else "UPGRADE"
    else:
        for k in ESPN_DRIVEN:
            out[k] = prev[k]
        kind = "CONFLICT_KEPT_PRIOR" if new["espn_game_id"] is not None else "KEPT_PRIOR"
        if new["state"] == S_FINAL and out["state"] not in (S_FINAL, S_CANCELLED):
            out["state"] = S_FINAL                 # Kalshi settlement is authoritative for the market life
    if out["state"] == S_POSTPONED:                # postponed keeps the window last set
        for k in WINDOW_FIELDS:
            if prev[k] is not None:
                out[k] = prev[k]
    window_moved = any(prev[k] != out[k] for k in WINDOW_FIELDS) and prev["subscribe_from_utc"] is not None
    changed = out != prev
    if not changed and kind == "UPDATED":
        kind = "UNCHANGED"
    return out, MergeInfo(kind, window_moved, prev["state"] != out["state"], prev["mapping_confidence"],
                          out["mapping_confidence"], changed)


def schedule_date_of(game: dict) -> date | None:
    """ET date of the scheduled start (the file a game lives in)."""
    start = parse_utc(game.get("scheduled_start_utc"))
    return et_date(start) if start else None


class RegistryStore:
    def __init__(self, root: str | os.PathLike, *, clock=time.time):
        self.root = Path(root)
        self.games_dir = self.root / "registry" / "games"
        self.mappings_path = self.root / "registry" / "mappings.jsonl"
        self._clock = clock
        self._lock = threading.RLock()
        self.unreadable: dict[str, str] = {}          # path -> error, for alerting
        self._conflict_sig: dict[str, str] = {}
        self._load_conflict_sigs()

    # ---------------------------------------------------------------- reading
    def day_path(self, d: date | str) -> Path:
        return self.games_dir / f"{d if isinstance(d, str) else d.isoformat()}.json"

    def read_day(self, d: date | str) -> RegistryDay | None:
        """Tolerant read: missing/unreadable/malformed -> None (unreadable ones are remembered)."""
        p = self.day_path(d)
        try:
            raw = p.read_bytes()
        except FileNotFoundError:
            return None
        except OSError as exc:
            self.unreadable[str(p)] = f"{type(exc).__name__}: {exc}"
            return None
        try:
            obj = json.loads(raw)
            if not isinstance(obj, dict) or not isinstance(obj.get("games"), list):
                raise ValueError("not a registry object")
            games = [g for g in obj["games"] if isinstance(g, dict) and g.get("game_key")]
            day = RegistryDay(str(obj.get("schedule_date") or p.stem), int(obj.get("generation") or 0),
                              obj.get("generated_at"), games, p)
        except (ValueError, TypeError) as exc:
            self.unreadable[str(p)] = f"{type(exc).__name__}: {exc}"
            return None
        self.unreadable.pop(str(p), None)
        return day

    def list_days(self) -> list[str]:
        try:
            return sorted(p.stem for p in self.games_dir.glob("*.json"))
        except OSError:
            return []

    def read_window(self, center: date, days: int = 2) -> list[RegistryDay]:
        out = []
        for d in (center + timedelta(days=i) for i in range(-days, days + 1)):
            day = self.read_day(d)
            if day is not None:
                out.append(day)
        return out

    def all_games(self, center: date | None = None, days: int = 3650) -> list[tuple[str, dict]]:
        out = []
        for ds in self.list_days():
            if center is not None:
                try:
                    if abs((date.fromisoformat(ds) - center).days) > days:
                        continue
                except ValueError:
                    continue
            day = self.read_day(ds)
            if day:
                out.extend((day.schedule_date, g) for g in day.games)
        return out

    # ---------------------------------------------------------------- writing
    def write_day(self, d: date | str, games: list[dict], *, now: float | None = None) -> WriteResult:
        """Write one day file. No-op (no bump, no I/O) when the games are unchanged."""
        ds = d if isinstance(d, str) else d.isoformat()
        games = [normalize_game(g) for g in games]
        with self._lock:
            path = self.day_path(ds)
            prev = self.read_day(ds)
            if prev is None and path.exists():                      # unreadable: keep it, start fresh
                n = 1
                while path.with_name(f"{path.name}.corrupt-{n}").exists():
                    n += 1
                os.replace(path, path.with_name(f"{path.name}.corrupt-{n}"))
                self.unreadable.pop(str(path), None)
            if prev is not None and _canon_games(prev.games) == _canon_games(games):
                return WriteResult(ds, False, prev.generation, path, len(games))
            if prev is None and not games:
                return WriteResult(ds, False, 0, path, 0)
            gen = (prev.generation if prev else 0) + 1
            ts = self._clock() if now is None else now
            body = {"registry_version": REGISTRY_VERSION,
                    "generated_at": fmt_utc(datetime.fromtimestamp(ts, UTC)),
                    "generation": gen, "schedule_date": ds,
                    "games": sorted(games, key=lambda g: (g["scheduled_start_utc"] or "", g["game_key"]))}
            _atomic_write(path, (json.dumps(body, indent=2) + "\n").encode())
            return WriteResult(ds, True, gen, path, len(games))

    # ---------------------------------------------------------------- mappings.jsonl
    def _load_conflict_sigs(self) -> None:
        try:
            with open(self.mappings_path, "rb") as fh:
                for line in fh:
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if rec.get("event") == "MAPPING_CONFLICT_KEPT_PRIOR" and rec.get("game_key"):
                        self._conflict_sig[rec["game_key"]] = rec.get("sig", "")
        except OSError:
            pass

    def append_mapping(self, record: dict) -> None:
        """Append one JSON line (single write, fsync). Never rewrites existing lines."""
        rec = dict(record)
        rec.setdefault("ts", fmt_utc(datetime.fromtimestamp(self._clock(), UTC)))
        line = (json.dumps(rec, sort_keys=True, separators=(",", ":")) + "\n").encode()
        with self._lock:
            self.mappings_path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.mappings_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
            try:
                os.write(fd, line)
                os.fsync(fd)
            finally:
                os.close(fd)

    def read_mappings(self) -> list[dict]:
        out = []
        try:
            with open(self.mappings_path, "rb") as fh:
                for line in fh:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            pass
        return out

    # ---------------------------------------------------------------- reconcile
    def reconcile(self, updates: list[GameUpdate], *, now: float | None = None,
                  neighbor_days: int = 4) -> ReconcileResult:
        """Merge discovered games into the registry and write every changed day file."""
        res = ReconcileResult()
        if not updates:
            return res
        with self._lock:
            lo = min(u.schedule_date for u in updates) - timedelta(days=neighbor_days)
            hi = max(u.schedule_date for u in updates) + timedelta(days=neighbor_days)
            days: dict[str, list[dict]] = {}
            where: dict[str, str] = {}                    # game_key -> day it currently lives in
            for ds in self.list_days():
                try:
                    dd = date.fromisoformat(ds)
                except ValueError:
                    continue
                if not (lo <= dd <= hi):
                    continue
                day = self.read_day(ds)
                if day is None:
                    continue
                days[ds] = [dict(g) for g in day.games]
                for g in day.games:
                    where[g["game_key"]] = ds
            touched: set[str] = set()
            for u in updates:
                key = u.game["game_key"]
                old_ds = where.get(key)
                prev = None
                if old_ds is not None:
                    prev = next((g for g in days[old_ds] if g["game_key"] == key), None)
                merged, info = merge_game(prev, u.game)
                keep_file = old_ds is not None and (
                    info.kind in ("KEPT_PRIOR", "CONFLICT_KEPT_PRIOR") or merged["state"] == S_POSTPONED)
                new_ds_s = old_ds if keep_file else u.schedule_date.isoformat()
                # a game keeps the file of its (possibly preserved) window; moves are explicit
                if old_ds is not None and old_ds != new_ds_s:
                    days[old_ds] = [g for g in days[old_ds] if g["game_key"] != key]
                    touched.add(old_ds)
                    res.moved.append({"game_key": key, "from": old_ds, "to": new_ds_s})
                bucket = days.setdefault(new_ds_s, [])
                if prev is not None and old_ds == new_ds_s:
                    bucket[:] = [merged if g["game_key"] == key else g for g in bucket]
                else:
                    bucket.append(merged)
                where[key] = new_ds_s
                if not info.changed and old_ds == new_ds_s:
                    res.unchanged += 1
                else:
                    touched.add(new_ds_s)
                self._audit(key, prev, merged, info, u.evidence, res)
            for ds in sorted(touched):
                wr = self.write_day(ds, days.get(ds, []), now=now)
                res.written.append(wr)
            return res

    def _audit(self, key: str, prev: dict | None, merged: dict, info: MergeInfo, evidence: dict,
               res: ReconcileResult) -> None:
        base = {"game_key": key, "espn_game_id": merged["espn_game_id"],
                "mapping_authority": merged["mapping_authority"], "mapping_confidence": merged["mapping_confidence"],
                "evidence": evidence}
        if info.kind == "NEW":
            res.new_games.append(key)
            self.append_mapping({**base, "event": "MAPPING_NEW"})
        elif info.kind in ("UPGRADE", "CHANGED_ID"):
            (res.changed_id if info.kind == "CHANGED_ID" else res.upgraded).append(key)
            self.append_mapping({**base, "event": "MAPPING_UPGRADE" if info.kind == "UPGRADE" else "MAPPING_CHANGED",
                                 "prev_confidence": info.prev_confidence,
                                 "prev_espn_game_id": prev["espn_game_id"] if prev else None})
        elif info.kind in ("KEPT_PRIOR", "CONFLICT_KEPT_PRIOR"):
            res.kept_prior.append(key)
            if info.kind == "CONFLICT_KEPT_PRIOR":
                res.conflicts.append(key)
                sig = f"{evidence.get('candidate_espn_game_id')}|{evidence.get('candidate_confidence')}"
                if self._conflict_sig.get(key) != sig:
                    self._conflict_sig[key] = sig
                    self.append_mapping({**base, "event": "MAPPING_CONFLICT_KEPT_PRIOR", "sig": sig})
        if info.window_moved:
            res.window_moved.append(key)
            self.append_mapping({"game_key": key, "event": "WINDOW_MOVED",
                                 "prev": {k: prev[k] for k in WINDOW_FIELDS} if prev else None,
                                 "new": {k: merged[k] for k in WINDOW_FIELDS}, "state": merged["state"]})


# ================================================================== collector mirror


def _as_dt(now) -> datetime:
    if isinstance(now, datetime):
        return now.astimezone(UTC)
    return datetime.fromtimestamp(float(now), UTC)


def game_desired(game: dict, now: datetime) -> bool:
    """The collector's rule: subscribe_from <= now <= subscribe_until and state != cancelled."""
    if game.get("state") == S_CANCELLED:
        return False
    frm, until = parse_utc(game.get("subscribe_from_utc")), parse_utc(game.get("subscribe_until_utc"))
    return frm is not None and until is not None and frm <= now <= until


def desired_tickers(root: str | os.PathLike, now, *, days: int = 2) -> list[str]:
    """Mirror of the collector: union of tickers over registry files within +/- ``days`` of now."""
    now_dt = _as_dt(now)
    store = RegistryStore(root)
    out: set[str] = set()
    for day in store.read_window(now_dt.date(), days):
        for g in day.games:
            if game_desired(g, now_dt):
                out.update(g.get("tickers") or [])
    return sorted(out)
