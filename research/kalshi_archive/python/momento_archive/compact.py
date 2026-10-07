"""Per-game compaction: kalshi tapes -> deterministic Parquet tables + ``_compact.json``.

``compact_game(archive_root, game)`` finds the ``kalshi`` stream segments relevant to the game's
tickers, replays them (``replay.py``), and writes::

    <root>/games/<sport>/<schedule_date>/<game_key>/kalshi/<table>.parquet   (non-empty tables)
    <root>/games/<sport>/<schedule_date>/<game_key>/kalshi/_compact.json

Segment selection
-----------------
* Sealed segments carry a SEAL ``market_index`` (WS frames only). A segment whose index names one
  of the game's tickers is a *candidate*. Open (``.mkt.open``) segments and sealed segments whose
  index is missing or empty are scanned (substring match of the tickers over WS frames and REST
  responses) to decide.
* Sequence numbers are per ``(conn_gen, sid)`` and span every market on the sid, so **every**
  segment between the first and last candidate is replayed, candidate or not (a skipped segment
  would look like a sequence gap). Segments before the first candidate are not needed (the first
  frame of a sid sets its baseline).
* REST responses (final sweeps, status polls) are not in the SEAL index. To pick them up the window
  is extended ``head_s`` before the first candidate and ``tail_s`` after the last candidate (by
  segment creation time). REST responses recorded later than that are NOT included (known limit).

Idempotency
-----------
The inputs fingerprint is SHA-256 over (algo version, tables version, tickers, and for every included
segment: relative path, file sha256, sealed flag). If it equals the fingerprint in the existing
``_compact.json`` and every listed table file still has the recorded sha256, the status is
``UNCHANGED`` and nothing is rewritten. Otherwise tables are rewritten through temp file + atomic
rename and ``_compact.json`` is written last. Tapes are only ever read.
"""

from __future__ import annotations

import dataclasses
import fcntl
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pyarrow as pa
from compression import zstd

from momento_archive import __version__ as PKG_VERSION
from momento_archive import tables as TB
from momento_archive import tape as T
from momento_archive.parquet_io import (
    atomic_write_json, canonical_json, fsync_dir, read_parquet, sha256_file, write_parquet,
)
from momento_archive.replay import REPLAY_ALGO_VERSION, ReplayResult, Replayer

COMPACT_FORMAT_VERSION = "compact-v1"
STREAMS = ("kalshi", "rest", "backfill")     # tape streams compacted per game, each into its own subdir
DEFAULT_TAIL_S = 3 * 3600
DEFAULT_HEAD_S = 1800
ALWAYS_KEEP_EVS = frozenset({"SEGMENT_CORRUPT", "TORN_TAIL_UNRECOVERED"})


# ------------------------------------------------------------------ small shared helpers


def utc_iso_ns(ns: int | None) -> str | None:
    """ISO-8601 UTC with microseconds from integer ns (integer arithmetic only)."""
    if ns is None:
        return None
    sec, rem = divmod(int(ns), 1_000_000_000)
    dt = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=sec)
    return f"{dt:%Y-%m-%dT%H:%M:%S}.{rem // 1000:06d}Z"


def parse_iso_ns(s: str | None) -> int | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    d = dt - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return ((d.days * 86400 + d.seconds) * 1_000_000 + d.microseconds) * 1000


_MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], start=1)}


def game_schedule_date(game: dict) -> str:
    """League schedule date (America/New_York). ``schedule_date`` if given, else from the scheduled
    start, else from the Kalshi event ticker date token (``KXNBAGAME-26OCT06...`` -> 2026-10-06)."""
    if game.get("schedule_date"):
        return str(game["schedule_date"])
    ns = parse_iso_ns(game.get("scheduled_start_utc"))
    if ns is not None:
        from zoneinfo import ZoneInfo
        dt = datetime.fromtimestamp(ns // 1_000_000_000, timezone.utc).astimezone(ZoneInfo("America/New_York"))
        return dt.strftime("%Y-%m-%d")
    key = str(game.get("game_key", ""))
    part = key.split("-")[1] if "-" in key else ""
    if len(part) >= 7 and part[:2].isdigit() and part[2:5] in _MONTHS and part[5:7].isdigit():
        return f"20{part[:2]}-{_MONTHS[part[2:5]]:02d}-{part[5:7]}"
    raise ValueError(f"cannot determine schedule_date for game {game!r}")


def game_dir(archive_root: str | Path, game: dict) -> Path:
    return (Path(archive_root) / "games" / str(game["sport"]) / game_schedule_date(game) / str(game["game_key"]))


def kalshi_dir(archive_root: str | Path, game: dict, stream: str = "kalshi") -> Path:
    """Directory of a game's compacted tables for one tape stream (``kalshi`` = WS frames; ``rest`` and
    ``backfill`` hold REST-derived trades/status/rest_books)."""
    return game_dir(archive_root, game) / stream


def game_tickers(game: dict) -> list[str]:
    return sorted(str(t) for t in game["tickers"])


def load_game_tables(archive_root: str | Path, game: dict, names=TB.REPLAY_TABLE_NAMES,
                     stream: str = "kalshi") -> dict[str, pa.Table]:
    """Read the compacted tables of a game (missing/empty tables come back as empty typed tables)."""
    kd = kalshi_dir(archive_root, game, stream)
    out = {}
    for n in names:
        p = kd / f"{n}.parquet"
        out[n] = read_parquet(p) if p.exists() else TB.empty_table(n)
    return out


def read_compact_json(archive_root: str | Path, game: dict, stream: str = "kalshi") -> dict | None:
    import json
    p = kalshi_dir(archive_root, game, stream) / "_compact.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ segment inspection


@dataclass
class _Seg:
    path: Path
    rel: str
    sealed: bool
    header: T.Header | None = None
    seal: dict | None = None
    size: int = 0
    error: str | None = None
    # filled when included
    read_path: Path | None = None
    sha256: str = ""
    mentions: bool | None = None


def _read_header(path: Path) -> T.Header | None:
    try:
        with open(path, "rb") as fh:
            return T.parse_header(fh.read(T.HEADER_LEN))
    except (OSError, T.TapeError):
        return None


def _read_seal_cheap(path: Path) -> dict | None:
    """SEAL record of a sealed segment by walking block headers and decompressing only the last block."""
    try:
        size = path.stat().st_size
        with open(path, "rb") as fh:
            pos, last = T.HEADER_LEN, None
            while True:
                fh.seek(pos)
                b = fh.read(8)
                if len(b) < 8:
                    break
                comp_len, _ = struct.unpack("<II", b)
                if pos + 8 + comp_len > size:
                    break
                last = (pos, comp_len)
                pos += 8 + comp_len
            if last is None:
                return None
            fh.seek(last[0] + 8)
            recs = T.parse_records(zstd.decompress(fh.read(last[1])))
            if recs and recs[-1].kind == T.KIND_SEAL:
                return recs[-1].json()
    except (OSError, T.TapeError, zstd.ZstdError, ValueError):
        return None
    return None


def _inspect(root: Path, path: Path) -> _Seg:
    sealed = path.name.endswith(".mkt")
    seg = _Seg(path, path.relative_to(root).as_posix(), sealed)
    try:
        seg.size = path.stat().st_size
    except OSError as exc:
        seg.error = str(exc)
        return seg
    seg.header = _read_header(path)
    if seg.header is None:
        seg.error = "unreadable segment header"
    elif sealed:
        seg.seal = _read_seal_cheap(path)
    return seg


_TICKER_RE = re.compile(rb"KX[A-Z0-9]{2,20}-[0-9]{2}[A-Z]{3}[0-9]{2}[A-Z0-9]+(?:-[A-Z0-9]+)?")


def _http_tickers(root: Path, stream: str, path: Path) -> set[str] | None:
    """Every Kalshi event/market ticker named in the HTTP_RESP records of a SEALED segment, cached on
    disk (sealed segments are immutable, so the cache entry is keyed by size). ``None`` if unreadable."""
    cache = root / "cache" / "segment_tickers" / f"{stream}_{path.name}.json"
    try:
        size = path.stat().st_size
        c = json.loads(cache.read_text())
        if c.get("size") == size:
            return set(c["tickers"])
    except (OSError, ValueError, KeyError):
        pass
    try:
        sr = T.read_segment(path)
    except (T.TapeError, OSError):
        return None
    found: set[str] = set()
    for rec in sr.records:
        if rec.kind == T.KIND_HTTP_RESP:
            found.update(m.decode() for m in _TICKER_RE.findall(rec.payload))
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_name(cache.name + f".tmp.{os.getpid()}")
        tmp.write_text(json.dumps({"size": path.stat().st_size, "tickers": sorted(found)}))
        os.replace(tmp, cache)
    except OSError:
        pass
    return found


def _scan_mentions(read_path: Path, needles: list[bytes]) -> tuple[bool, bool] | None:
    """(ws_mention, rest_mention): does any WS frame / REST response mention a ticker? None if unreadable."""
    try:
        sr = T.read_segment(read_path)
    except (T.TapeError, OSError):
        return None
    ws = rest = False
    for rec in sr.records:
        k = rec.kind
        if k == T.KIND_WS_FRAME:
            if not ws and any(n in rec.payload for n in needles):
                ws = True
        elif k == T.KIND_HTTP_RESP:
            if not rest and any(n in rec.payload for n in needles):
                rest = True
        if ws and rest:
            break
    return ws, rest


# ------------------------------------------------------------------ result


@dataclass
class CompactResult:
    status: str                      # WRITTEN | REWRITTEN | UNCHANGED | NO_DATA | BUSY
    game_key: str
    game_dir: Path
    kalshi_dir: Path
    tables: dict[str, dict] = field(default_factory=dict)
    replay_hash: str | None = None
    inputs_fingerprint: str | None = None
    source_segments: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    compact: dict | None = None

    @property
    def ok(self) -> bool:
        return self.status in ("WRITTEN", "REWRITTEN", "UNCHANGED", "NO_DATA") and not self.errors


# ------------------------------------------------------------------ main entry


def compact_game(archive_root: str | Path, game: dict, *, force: bool = False,
                 tail_s: float | None = None, head_s: float | None = None,
                 stream: str = "kalshi") -> CompactResult:
    if stream not in STREAMS:
        raise ValueError(f"unknown tape stream {stream!r}; expected one of {STREAMS}")
    # The head/tail windows exist so a WS replay sees every sid frame and nearby REST sweeps. The
    # REST-only streams carry no sequence state: only the segments that mention the game matter, and
    # unrelated later segments must not change this game's input fingerprint.
    if tail_s is None:
        tail_s = DEFAULT_TAIL_S if stream == "kalshi" else 0.0
    if head_s is None:
        head_s = DEFAULT_HEAD_S if stream == "kalshi" else 0.0
    root = Path(archive_root)
    gdir = game_dir(root, game)
    kdir = gdir / stream
    res = CompactResult("NO_DATA", str(game["game_key"]), gdir, kdir)
    tickers = game_tickers(game)
    kdir.mkdir(parents=True, exist_ok=True)
    lock_fh = open(kdir / ".compact.lock", "ab")
    try:
        try:
            fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            res.status = "BUSY"
            return res
        with tempfile.TemporaryDirectory(prefix="momento_compact_") as tmp:
            return _compact_locked(root, game, tickers, res, Path(tmp), force, tail_s, head_s, stream)
    finally:
        fcntl.flock(lock_fh, fcntl.LOCK_UN)
        lock_fh.close()


def _select(root: Path, tickers: list[str], tail_s: float, head_s: float, tmp: Path, stream: str = "kalshi"):
    """Return (all_segments, included_segments). Fills read_path/sha256/mentions for included ones.
    For the REST-only streams (``rest``, ``backfill``) a REST mention is what makes a segment a candidate."""
    stream_dir = root / "tape" / stream
    paths = T.list_segments(stream_dir, include_open=True) if stream_dir.exists() else []
    segs = [_inspect(root, p) for p in paths]
    tset = set(tickers)
    needles = [t.encode() for t in tickers]

    def prep(s: _Seg) -> None:
        if s.read_path is not None:
            return
        if s.sealed:
            s.read_path = s.path
        else:                                  # snapshot an open segment so hash and parse see the same bytes
            dst = tmp / s.path.name
            try:
                shutil.copyfile(s.path, dst)
            except OSError as exc:
                s.error = f"cannot read open segment: {exc}"
                s.read_path = s.path
                return
            s.read_path = dst
        try:
            s.sha256 = sha256_file(s.read_path)
        except OSError as exc:
            s.error = f"cannot hash segment: {exc}"

    cand: list[int] = []
    for i, s in enumerate(segs):
        if s.header is None:
            continue
        idx = s.seal.get("market_index") if (s.sealed and s.seal) else None
        if isinstance(idx, dict) and idx:
            s.mentions = bool(tset & idx.keys())
        elif stream != "kalshi" and s.sealed:
            seen = _http_tickers(root, stream, s.path)      # cached: sealed segments never change
            s.mentions = True if seen is None else bool(tset & seen)
        else:
            prep(s)
            m = _scan_mentions(s.read_path, needles)
            if m is None:                      # unreadable: cannot rule it out, keep it in the window
                s.mentions = True
            else:
                s.mentions = m[0] if stream == "kalshi" else (m[0] or m[1])
        if s.mentions:
            cand.append(i)
    if not cand:
        return segs, []
    lo, hi = cand[0], cand[-1]
    first_created = segs[lo].header.created_wall_ns
    last_created = segs[hi].header.created_wall_ns
    inc: list[int] = list(range(lo, hi + 1))
    j = lo - 1
    while j >= 0 and segs[j].header is not None and first_created - segs[j].header.created_wall_ns <= head_s * 1e9:
        inc.insert(0, j)
        j -= 1
    j = hi + 1
    while j < len(segs) and segs[j].header is not None and segs[j].header.created_wall_ns - last_created <= tail_s * 1e9:
        inc.append(j)
        j += 1
    # REST-only mentions (empty-index segments) count only inside the head/tail window: they never
    # stretch the replay range (a sweep days later must not pull days of tape into this game).
    included = [segs[i] for i in inc]
    for s in included:
        prep(s)
    return segs, included


def _fingerprint(tickers: list[str], included: list[_Seg], segs: list[_Seg]) -> str:
    if included:
        body = {"segments": [[s.rel, s.sha256, s.sealed] for s in included]}
    else:
        # nothing mentions the game: the result is NO_DATA whatever else is on tape, so unrelated
        # segments must not change the fingerprint (a new mention changes `included` instead)
        body = {"no_segments_mention_game": True}
    body.update({"algo": REPLAY_ALGO_VERSION, "tables": TB.TABLES_VERSION, "format": COMPACT_FORMAT_VERSION,
                 "tickers": tickers})
    return hashlib.sha256(canonical_json(body).encode()).hexdigest()


def _outputs_intact(kdir: Path, prev: dict) -> bool:
    for name, info in prev.get("tables", {}).items():
        p = kdir / info["file"]
        if not p.exists() or sha256_file(p) != info["sha256"]:
            return False
    present = {p.name for p in kdir.glob("*.parquet")}
    return present == {info["file"] for info in prev.get("tables", {}).values()}


def _compact_locked(root: Path, game: dict, tickers: list[str], res: CompactResult, tmp: Path, force: bool,
                    tail_s: float, head_s: float, stream: str = "kalshi") -> CompactResult:
    kdir = res.kalshi_dir
    segs, included = _select(root, tickers, tail_s, head_s, tmp, stream)
    fp = _fingerprint(tickers, included, segs)
    res.inputs_fingerprint = fp
    prev = read_compact_json(root, game, stream)
    if prev is not None and not force and prev.get("inputs_fingerprint") == fp and _outputs_intact(kdir, prev):
        res.status = "UNCHANGED"
        res.tables = prev.get("tables", {})
        res.replay_hash = prev.get("replay_hash")
        res.source_segments = prev.get("source_segments", [])
        res.errors, res.warnings = prev.get("errors", []), prev.get("warnings", [])
        res.compact = prev
        return res

    rep = Replayer(tickers)
    sources = _replay_segments(rep, included, res.errors, res.warnings)
    res.source_segments = sources
    result = rep.finish()
    result = _restrict_window(result, tickers)
    return _write_outputs(root, game, tickers, res, result, prev, fp, tail_s, head_s, stream)


def _replay_segments(rep: Replayer, included: list[_Seg], errors: list[str], warnings: list[str]) -> list[dict]:
    """Feed every included segment to ``rep``; returns the per-segment source records."""
    sources: list[dict] = []
    for s in included:
        info = {"path": s.rel, "sha256": s.sha256, "size": s.size, "sealed": s.sealed,
                "segment_seq": s.header.segment_seq if s.header else None,
                "incarnation": s.header.incarnation_id.hex() if s.header else None,
                "created_wall_ns": s.header.created_wall_ns if s.header else None,
                "first_rec_idx": s.header.first_rec_idx if s.header else None,
                "last_rec_idx": None, "n_records": 0, "status": "OK"}
        sources.append(info)
        if s.error or s.header is None:
            info["status"] = "CORRUPT"
            errors.append(f"{s.rel}: {s.error or 'unreadable header'}")
            rep.note("SEGMENT_CORRUPT", {"path": s.rel, "error": s.error or "unreadable header"})
            continue
        try:
            sr = T.read_segment(s.read_path)
        except (T.TapeError, OSError) as exc:
            info["status"] = "CORRUPT"
            errors.append(f"{s.rel}: {exc}")
            rep.note("SEGMENT_CORRUPT", {"path": s.rel, "error": str(exc)})
            continue
        for rec in sr.records:
            rep.feed(sr.header, rec)
        info["n_records"] = len(sr.records)
        info["last_rec_idx"] = sr.records[-1].rec_idx if sr.records else None
        if sr.torn_tail or (s.sealed and not sr.sealed):
            info["status"] = "TORN_TAIL"
            if s.sealed:
                errors.append(f"{s.rel}: sealed segment has an undecodable tail or lacks a SEAL record")
            else:
                warnings.append(f"{s.rel}: open segment ends in a partial block (writer mid-write or crashed)")
            rep.note("TORN_TAIL_UNRECOVERED", {"path": s.rel, "errors": sr.errors})
        elif not s.sealed:
            warnings.append(f"{s.rel}: segment not sealed yet; capture may still be running")
    return sources


def recompute_replay(archive_root: str | Path, game: dict, compact: dict) -> tuple[ReplayResult | None, str]:
    """Re-run the replay of exactly the segments (and window filter) recorded in ``_compact.json``.

    Returns ``(result, "")`` or ``(None, reason)`` when the recorded inputs are no longer all present
    with the recorded sha256 (e.g. an open segment grew or was sealed since). Writes nothing.
    """
    root = Path(archive_root)
    segs: list[_Seg] = []
    for src in compact.get("source_segments", []):
        path = root / src["path"]
        if not path.exists():
            return None, f"source segment {src['path']} is missing"
        try:
            sha = sha256_file(path)
        except OSError as exc:
            return None, f"cannot hash {src['path']}: {exc}"
        if sha != src["sha256"]:
            return None, f"source segment {src['path']} differs from the recorded sha256"
        seg = _Seg(path, src["path"], path.name.endswith(".mkt"), _read_header(path), None, path.stat().st_size)
        seg.read_path, seg.sha256 = path, sha
        segs.append(seg)
    rep = Replayer(compact["tickers"])
    _replay_segments(rep, segs, [], [])
    return _restrict_window(rep.finish(), compact["tickers"]), ""


def _restrict_window(result: ReplayResult, tickers: list[str]) -> ReplayResult:
    """Keep quality rows of the game's tickers, rows inside the game's window (first to last mention of
    a game ticker), and rows at the position where one of the game's generations ended by a fault
    (so every fault end keeps its explaining row even when it lies after the last mention)."""
    pt = result.per_ticker
    if not pt:
        return result
    mentioned = [v for v in pt.values() if v["first_rec_idx"] >= 0]
    q = result.tables["quality_events"]
    if not mentioned or q.num_rows == 0:
        return result
    lo = min(v["first_rec_idx"] for v in mentioned)
    hi = max(v["last_rec_idx"] for v in mentioned)
    fault_ends = {g["end_rec_idx"] for g in result.tables["book_generations"].to_pylist()
                  if g["end_reason"] in ("GAP", "REORDER", "CORRUPTION", "DISCONNECT", "NEW_SNAPSHOT")}
    rows = q.to_pylist()
    tset = set(tickers)
    keep = [i for i, r in enumerate(rows)
            if r["ticker"] in tset or lo <= r["rec_idx"] <= hi or r["rec_idx"] in fault_ends
            or r["ev"] in ALWAYS_KEEP_EVS]
    if len(keep) == len(rows):
        return result
    tables = dict(result.tables)
    tables["quality_events"] = q.take(pa.array(keep, type=pa.int64()))
    return dataclasses.replace(result, tables=tables, _hashes={}, _replay_hash="")


def _write_outputs(root: Path, game: dict, tickers: list[str], res: CompactResult, result: ReplayResult,
                   prev: dict | None, fp: str, tail_s: float, head_s: float, stream: str = "kalshi") -> CompactResult:
    kdir = res.kalshi_dir
    tinfo: dict[str, dict] = {}
    for name in TB.REPLAY_TABLE_NAMES:
        table = result.tables[name]
        if table.num_rows == 0:
            continue
        info = write_parquet(kdir / f"{name}.parquet", table, name, already_sorted=True)
        info["file"] = f"{name}.parquet"
        tinfo[name] = info
        result._hashes[name] = info["content_hash"]      # already computed over the rows as written
    for p in kdir.glob("*.parquet"):          # derived files of tables that are now empty must not linger
        if p.name not in {i["file"] for i in tinfo.values()}:
            p.unlink()
    pt = result.per_ticker
    walls = [v for v in pt.values() if v["first_rec_idx"] >= 0]
    window = {
        "first_rec_idx": min((v["first_rec_idx"] for v in walls), default=None),
        "last_rec_idx": max((v["last_rec_idx"] for v in walls), default=None),
        "first_wall_ns": min((v["first_wall_ns"] for v in walls), default=None),
        "last_wall_ns": max((v["last_wall_ns"] for v in walls), default=None),
    }
    no_data = not res.source_segments
    compact = {
        "format": COMPACT_FORMAT_VERSION, "algo_version": REPLAY_ALGO_VERSION, "tables_version": TB.TABLES_VERSION,
        "code_version": f"momento-archive {PKG_VERSION}", "pyarrow_version": pa.__version__,
        "python_version": sys.version.split()[0],
        "stream": stream,
        "game_key": res.game_key, "sport": game.get("sport"), "schedule_date": game_schedule_date(game),
        "tickers": tickers, "tail_s": tail_s, "head_s": head_s, "no_data": no_data,
        "replay_hash": result.replay_hash, "inputs_fingerprint": fp,
        "tables": tinfo, "table_hashes": result.table_hashes(),
        "source_segments": res.source_segments, "window": window,
        "per_ticker": pt, "counters": result.counters, "last_checkpoint": result.last_checkpoint,
        "errors": res.errors, "warnings": res.warnings,
        "generated_at": utc_iso_ns(int(datetime.now(timezone.utc).timestamp()) * 1_000_000_000),
    }
    atomic_write_json(kdir / "_compact.json", compact)
    fsync_dir(kdir)
    res.tables = tinfo
    res.replay_hash = result.replay_hash
    res.compact = compact
    res.status = "NO_DATA" if no_data else ("REWRITTEN" if prev is not None else "WRITTEN")
    return res
