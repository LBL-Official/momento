"""ESPN per-game compaction: ESPN tape(s) -> ``espn/state.parquet`` + ``espn/plays.parquet``.

Rows are rebuilt deterministically from the raw ESPN HTTP responses on the ``espn`` tape (live
polling) and the ``backfill`` tape (one-off fetches for games that finished before capture
started), then filtered by the game's explicit ``espn_game_id`` (no fuzzy joins at replay time).
Clocks are stored as integer milliseconds, scores as integers: nothing is a float, so the content
hash is independent of the Python/pyarrow build.

``state_coverage`` is the fraction of the observed in-game interval that has an ESPN state sample
no older than ``STATE_FRESH_MS``; it is None when the game was never seen in progress (for example a
backfilled game with only a final summary). ``pbp`` coverage is reported separately.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from . import compact as C
from . import tables as TB
from . import tape as T
from .espn_capture import state_rows_from_tape
from .parquet_io import atomic_write_json, canonical_json, fsync_dir, sha256_file, write_parquet

ESPN_ALGO_VERSION = "espn-merge-v1.0.0"
STATE_FRESH_MS = 30_000
ESPN_STREAMS = ("espn", "backfill")

ESPN_STATE = TB.TableDef(
    "espn_state",
    TB._cols("espn_game_id:s source:s stream:s status_name:s? status_state:s? completed:b period:i4? "
             "clock_display:s? clock_ms:i8? home_team_id:s? home_code:s? home_score:i4? away_team_id:s? "
             "away_code:s? away_score:i4? start_time_utc:s? neutral_site:b? season_type:i4? "
             "recv_wall_ns:i8 recv_mono_ns:i8 rec_idx:i8 kalshi_event:s mapping_authority:s? "
             "mapping_confidence:s?"),
    ("recv_wall_ns", "stream", "rec_idx", "source", "espn_game_id"),
)
ESPN_PLAYS = TB.TableDef(
    "espn_plays",
    TB._cols("espn_game_id:s play_id:s sequence_number:i8? sequence_raw:s? period:i4? period_display:s? "
             "clock_display:s? clock_ms:i8? text:s? type_id:s? type_text:s? home_score:i4? away_score:i4? "
             "scoring_play:b? score_value:i4? team_id:s? wallclock_utc:s? wallclock_ns:i8? shooting_play:b? "
             "recv_wall_ns:i8 recv_mono_ns:i8 rec_idx:i8 stream:s kalshi_event:s"),
    ("recv_wall_ns", "stream", "rec_idx", "play_id"),
)
TB.TABLES[ESPN_STATE.name] = ESPN_STATE
TB.TABLES[ESPN_PLAYS.name] = ESPN_PLAYS


def espn_dir(archive_root, game: dict) -> Path:
    return C.game_dir(archive_root, game) / "espn"


def _ms(clock_s) -> int | None:
    return None if clock_s is None else int(round(float(clock_s) * 1000))


def _state_row(s, stream: str, game: dict) -> dict:
    return {
        "espn_game_id": s.espn_game_id, "source": s.source or "scoreboard", "stream": stream,
        "status_name": s.status_name, "status_state": s.status_state, "completed": bool(s.completed),
        "period": s.period, "clock_display": s.clock_display, "clock_ms": _ms(s.clock_s),
        "home_team_id": s.home_team_id, "home_code": s.home_code, "home_score": s.home_score,
        "away_team_id": s.away_team_id, "away_code": s.away_code, "away_score": s.away_score,
        "start_time_utc": s.start_time_utc, "neutral_site": s.neutral_site, "season_type": s.season_type,
        "recv_wall_ns": int(s.recv_wall_ns or 0), "recv_mono_ns": int(s.recv_mono_ns or 0),
        "rec_idx": int(s.rec_idx if s.rec_idx is not None else -1),
        "kalshi_event": str(game.get("kalshi_event") or game["game_key"]),
        "mapping_authority": game.get("mapping_authority"), "mapping_confidence": game.get("mapping_confidence"),
    }


def _play_row(p, stream: str, game: dict) -> dict:
    return {
        "espn_game_id": p.espn_game_id, "play_id": p.play_id, "sequence_number": p.sequence_number,
        "sequence_raw": p.sequence_raw, "period": p.period, "period_display": p.period_display,
        "clock_display": p.clock_display, "clock_ms": _ms(p.clock_s), "text": p.text, "type_id": p.type_id,
        "type_text": p.type_text, "home_score": p.home_score, "away_score": p.away_score,
        "scoring_play": p.scoring_play, "score_value": p.score_value, "team_id": p.team_id,
        "wallclock_utc": p.wallclock_utc, "wallclock_ns": p.wallclock_ns, "shooting_play": p.shooting_play,
        "recv_wall_ns": int(p.recv_wall_ns or 0), "recv_mono_ns": int(p.recv_mono_ns or 0),
        "rec_idx": int(p.rec_idx if p.rec_idx is not None else -1), "stream": stream,
        "kalshi_event": str(game.get("kalshi_event") or game["game_key"]),
    }


def _table(tdef: TB.TableDef, rows: list[dict]) -> pa.Table:
    b = TB.Builder(tdef)
    for r in rows:
        b.add(*[r[n] for n in tdef.names])
    return TB.sort_table(tdef.name, b.to_arrow())


def coverage(states: list[dict]) -> dict:
    """Poll-based coverage of the observed in-game interval (integers only)."""
    rows = sorted((r for r in states if r["recv_wall_ns"]), key=lambda r: (r["recv_wall_ns"], r["rec_idx"]))
    in_rows = [r for r in rows if r["status_state"] == "in"]
    out = {"in_game_seen": bool(in_rows), "state_coverage_permille": None, "max_state_gap_s": None,
           "first_in_game_wall_ns": None, "last_state_wall_ns": rows[-1]["recv_wall_ns"] if rows else None,
           "final_seen": any(r["status_state"] == "post" or r["completed"] for r in rows)}
    if not in_rows:
        return out
    start = in_rows[0]["recv_wall_ns"]
    end_row = next((r for r in rows if r["recv_wall_ns"] > start and (r["status_state"] == "post" or r["completed"])), None)
    end = end_row["recv_wall_ns"] if end_row else rows[-1]["recv_wall_ns"]
    window = [r for r in rows if start <= r["recv_wall_ns"] <= end]
    total = max(1, end - start)
    fresh_ns = STATE_FRESH_MS * 1_000_000
    covered, max_gap = 0, 0
    for a, b in zip(window, window[1:]):
        gap = b["recv_wall_ns"] - a["recv_wall_ns"]
        covered += min(gap, fresh_ns)
        max_gap = max(max_gap, gap)
    out.update(first_in_game_wall_ns=start, state_coverage_permille=min(1000, covered * 1000 // total),
               max_state_gap_s=max_gap // 1_000_000_000, in_game_duration_s=total // 1_000_000_000)
    return out


LIVE_WINDOW_BEFORE_H = 3.0
LIVE_WINDOW_AFTER_H = 6.0


def _mentions(path: Path, needle: bytes) -> bool:
    try:
        for rec in T.read_segment(path).records:
            if rec.kind == T.KIND_HTTP_RESP and needle in rec.payload:
                return True
    except (T.TapeError, OSError):
        return True            # cannot rule it out
    return False


def _sources(root: Path, tmp: Path, game: dict | None = None) -> list[tuple[str, Path, str]]:
    """(stream, readable path, relative path) of the ESPN-bearing segments that can hold THIS game's data.

    The live ``espn`` stream is shared by every game, so a game only depends on the segments whose
    creation window overlaps ``[tip - 3 h, tip + 6 h]``; segments created later never change the
    game's inputs. The ``backfill`` stream holds one-off fetches made days later, so a segment counts
    only when it mentions this game's ESPN event id. Open segments are copied before use."""
    gid = str((game or {}).get("espn_game_id") or "")
    tip = None
    if game is not None:
        s = game.get("scheduled_start_utc")
        if s:
            tip = int(datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp() * 1e9)
    out = []
    for stream in ESPN_STREAMS:
        d = root / "tape" / stream
        if not d.exists():
            continue
        paths = T.list_segments(d, include_open=True)
        created = []
        for p in paths:
            try:
                created.append(T.parse_header(p.read_bytes()[:T.HEADER_LEN]).created_wall_ns)
            except (OSError, T.TapeError):
                created.append(None)
        for i, p in enumerate(paths):
            if stream == "espn" and tip is not None and created[i] is not None:
                lo, hi = tip - int(LIVE_WINDOW_BEFORE_H * 3600e9), tip + int(LIVE_WINDOW_AFTER_H * 3600e9)
                nxt = next((c for c in created[i + 1:] if c is not None), None)
                if created[i] > hi or (nxt is not None and nxt < lo):
                    continue
            if stream == "backfill" and gid and not _mentions(p, f"event={gid}".encode()):
                continue
            rel = p.relative_to(root).as_posix()
            if p.name.endswith(".mkt.open"):
                dst = tmp / f"{stream}_{p.name}"
                try:
                    shutil.copyfile(p, dst)
                except OSError:
                    continue
                out.append((stream, dst, rel))
            else:
                out.append((stream, p, rel))
    return out


def compact_espn_game(archive_root, game: dict, *, force: bool = False) -> dict:
    """Write ``<game_dir>/espn/{state,plays}.parquet`` for the game's ESPN id. Idempotent."""
    root = Path(archive_root)
    gid = game.get("espn_game_id")
    if not gid:
        return {"status": "NOT_MAPPED", "reason": "no explicit espn_game_id for this game"}
    gid = str(gid)
    edir = espn_dir(root, game)
    edir.mkdir(parents=True, exist_ok=True)
    lock = open(edir / ".espn.lock", "ab")
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"status": "BUSY"}
        with tempfile.TemporaryDirectory(prefix="momento_espn_") as td:
            return _compact_locked(root, game, gid, edir, Path(td), force)
    finally:
        lock.close()


def _compact_locked(root: Path, game: dict, gid: str, edir: Path, tmp: Path, force: bool) -> dict:
    srcs = _sources(root, tmp, game)
    fingerprint_body = {"algo": ESPN_ALGO_VERSION, "tables": TB.TABLES_VERSION, "espn_game_id": gid,
                        "game_key": game["game_key"],
                        "segments": [[rel, sha256_file(p), p.name.endswith(".mkt") and not p.name.endswith(".open")]
                                     for _, p, rel in srcs],
                        "mapping": [game.get("mapping_authority"), game.get("mapping_confidence")]}
    fp = hashlib.sha256(canonical_json(fingerprint_body).encode()).hexdigest()
    meta_path = edir / "_espn.json"
    if meta_path.exists() and not force:
        try:
            prev = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            prev = None
        if prev and prev.get("inputs_fingerprint") == fp and all(
                (edir / i["file"]).exists() and sha256_file(edir / i["file"]) == i["sha256"]
                for i in prev.get("tables", {}).values()):
            prev["status"] = "UNCHANGED"
            return prev
    state_rows: list[dict] = []
    play_rows: list[dict] = []
    issues: list[str] = []
    by_stream: dict[str, list[Path]] = {}
    for stream, p, _rel in srcs:
        by_stream.setdefault(stream, []).append(p)
    for stream, paths in by_stream.items():
        rb = state_rows_from_tape(paths)
        issues += [f"{stream}: {i}" for i in rb.issues]
        state_rows += [_state_row(s, stream, game) for s in list(rb.states) + list(rb.summary_states)
                       if s.espn_game_id == gid]
        play_rows += [_play_row(p, stream, game) for p in rb.plays if p.espn_game_id == gid]
    tinfo: dict[str, dict] = {}
    for tdef, rows in ((ESPN_STATE, state_rows), (ESPN_PLAYS, play_rows)):
        if not rows:
            continue
        info = write_parquet(edir / f"{tdef.name}.parquet", _table(tdef, rows), tdef.name, already_sorted=True)
        info["file"] = f"{tdef.name}.parquet"
        tinfo[tdef.name] = info
    for p in edir.glob("*.parquet"):
        if p.name not in {i["file"] for i in tinfo.values()}:
            p.unlink()
    cov = coverage([r for r in state_rows if r["source"] == "scoreboard"] or state_rows)
    finals = sorted((r for r in state_rows if r["status_state"] == "post" or r["completed"]),
                    key=lambda r: r["recv_wall_ns"])
    meta = {
        "status": "WRITTEN" if state_rows or play_rows else "NO_DATA", "espn_game_id": gid,
        "algo_version": ESPN_ALGO_VERSION, "tables_version": TB.TABLES_VERSION,
        "inputs_fingerprint": fp, "tables": tinfo, "n_state_rows": len(state_rows), "n_play_rows": len(play_rows),
        "coverage": cov, "issues": issues[:50],
        "final_score": ({"home": finals[-1]["home_score"], "away": finals[-1]["away_score"]} if finals else None),
        "source_segments": [rel for _, _, rel in srcs],
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    atomic_write_json(meta_path, meta)
    fsync_dir(edir)
    return meta


def read_state_rows(archive_root, game: dict) -> list[dict]:
    """The game's compacted ESPN state rows (``espn_state`` columns) ordered by receive time, for as-of lookups
    by the shadow research. Empty when the game has no ESPN state."""
    p = espn_dir(archive_root, game) / "espn_state.parquet"
    if not p.exists():
        return []
    rows = pq.read_table(p).to_pylist()
    rows.sort(key=lambda r: (r["recv_wall_ns"], r["rec_idx"]))
    return rows


def read_espn_meta(archive_root, game: dict) -> dict | None:
    try:
        return json.loads((espn_dir(archive_root, game) / "_espn.json").read_text())
    except (OSError, ValueError):
        return None


def merge_into_manifest(archive_root, game: dict, espn_meta: dict | None, *, min_state_permille: int = 900) -> dict | None:
    """Add ESPN completeness to the game's manifest and downgrade COMPLETE* to PARTIAL when the game
    was mapped but its in-game ESPN coverage is insufficient. Returns the new manifest (or None)."""
    from . import manifest as M
    man = M.read_manifest(archive_root, game)
    if man is None:
        return None
    mapped = bool(game.get("espn_game_id"))
    cov = (espn_meta or {}).get("coverage") or {}
    man["espn_play_count"] = (espn_meta or {}).get("n_play_rows") if mapped else None
    man["espn_state_rows"] = (espn_meta or {}).get("n_state_rows") if mapped else None
    man["espn_state_coverage"] = (None if cov.get("state_coverage_permille") is None
                                  else cov["state_coverage_permille"] / 1000.0)
    man["espn_in_game_seen"] = cov.get("in_game_seen") if mapped else None
    man["espn_final_seen"] = cov.get("final_seen") if mapped else None
    man["espn_class"] = (("LIVE_STATE_COVERED" if (cov.get("state_coverage_permille") or 0) >= min_state_permille
                          else "LIVE_STATE_PARTIAL" if cov.get("in_game_seen")
                          else "PBP_ONLY" if (espn_meta or {}).get("n_play_rows") else "NONE") if mapped else "UNMAPPED")
    reasons = list(man.get("classification_reasons", []))
    if man.get("classification") in ("COMPLETE", "COMPLETE_WITH_REPAIRED_GAPS") and mapped \
            and man["espn_class"] != "LIVE_STATE_COVERED":
        man["classification"] = "PARTIAL"
        reasons.append(f"ESPN in-game state coverage insufficient ({man['espn_class']}, "
                       f"coverage={man['espn_state_coverage']})")
    man["classification_reasons"] = reasons
    atomic_write_json(M.manifest_path(archive_root, game), man)
    return man
