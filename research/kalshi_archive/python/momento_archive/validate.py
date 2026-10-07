"""Per-game validation. See schemas/validation_v1.md for the check catalogue.

``validate_game`` returns a ``ValidationReport`` of checks with stable ids and PASS / FAIL / NA each.
Severity decides what a FAIL means for the manifest:

* ``integrity``: the archive cannot be trusted (corrupt tape, hash mismatch, replay not
  reproducible, impossible book...). Any FAIL -> manifest class FAILED.
* ``coverage``: the data is sound but incomplete or stale (settlement missing, a market without a
  book, compaction out of date...). Any FAIL -> at best PARTIAL.
* ``warning``: reported, never changes the class (e.g. a crossed book).

``report.passed`` is True only when no integrity and no coverage check FAILed.
"""

from __future__ import annotations

import heapq
import re
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa

from momento_archive import compact as C
from momento_archive import derive as D
from momento_archive import tables as TB
from momento_archive import tape as T
from momento_archive.parquet_io import atomic_write_json, content_hash, read_parquet, sha256_file, verify_parquet
from momento_archive.replay import REPLAY_ALGO_VERSION

VALIDATION_VERSION = "validation-v1.0.0"
HOLE_EXPLAINERS = frozenset({"TORN_TAIL_TRUNCATED", "UNSEALED_RECOVERED", "DROPPED_BACKPRESSURE",
                             "PROCESS_RESTART", "ENOSPC"})
HOLE_EXPLAIN_WINDOW = 8
END_EXPLAINERS = frozenset({
    "SEQ_GAP", "SEQ_REORDER", "NEGATIVE_QTY", "MALFORMED_FRAME", "BOOK_CORRUPTION", "MARKET_QUARANTINE",
    "WS_DISCONNECT", "CONN_GEN_CHANGE", "INCARNATION_CHANGE", "REC_IDX_HOLE", "PROCESS_RESTART",
    "UNSEALED_RECOVERED", "TORN_TAIL_TRUNCATED", "WS_UNSUBSCRIBED", "SEGMENT_CORRUPT", "COLLECTOR_START",
    "WRITER_RECOVERED"})
SETTLED_EVENT_TYPES = frozenset({"determined", "settled", "finalized"})
SETTLED_STATUSES = frozenset({"determined", "settled", "finalized"})
SERIES_FOR_SPORT = {"NBA": "KXNBAGAME", "NCAAB": "KXNCAAMBGAME"}
_TICKER_RE = re.compile(r"^(KX[A-Z0-9]+)-(\d{2}[A-Z]{3}\d{2})([A-Z0-9]+)-([A-Z0-9]+)$")
SAMPLE = 10


@dataclass
class Check:
    id: str
    title: str
    severity: str                  # integrity | coverage | warning
    status: str = "NA"             # PASS | FAIL | NA
    count: int = 0
    detail: str = ""
    items: list = field(default_factory=list)

    def to_json(self) -> dict:
        return {"id": self.id, "title": self.title, "severity": self.severity, "status": self.status,
                "count": self.count, "detail": self.detail, "items": self.items[:SAMPLE]}


@dataclass
class ValidationReport:
    game_key: str
    checks: list[Check]
    generated_at: str = ""
    version: str = VALIDATION_VERSION

    def get(self, check_id: str) -> Check:
        for c in self.checks:
            if c.id == check_id:
                return c
        raise KeyError(check_id)

    def failed(self, severity: str | None = None) -> list[Check]:
        return [c for c in self.checks if c.status == "FAIL" and (severity is None or c.severity == severity)]

    @property
    def integrity_passed(self) -> bool:
        return not self.failed("integrity")

    @property
    def passed(self) -> bool:
        return not self.failed("integrity") and not self.failed("coverage")

    @property
    def warnings(self) -> list[Check]:
        return self.failed("warning")

    def to_json(self) -> dict:
        return {"validation_version": self.version, "game_key": self.game_key, "generated_at": self.generated_at,
                "passed": self.passed, "integrity_passed": self.integrity_passed,
                "failed_checks": [c.id for c in self.failed() if c.severity != "warning"],
                "warning_checks": [c.id for c in self.warnings], "checks": [c.to_json() for c in self.checks]}


def write_report(archive_root, game: dict, report: ValidationReport) -> Path:
    path = C.game_dir(archive_root, game) / "validation.json"
    atomic_write_json(path, report.to_json())
    return path


def settlement_by_ticker(status: pa.Table, tickers: list[str]) -> dict[str, bool]:
    """A ticker is settled when a status row carries a result, or a determined/settled/finalized
    event or status. Empty-string results (open markets) do not count."""
    out = {t: False for t in tickers}
    for r in status.to_pylist():
        t = r["ticker"]
        if t not in out:
            continue
        res = (r["result"] or "").strip()
        if res or (r["event_type"] or "").lower() in SETTLED_EVENT_TYPES or (r["status"] or "").lower() in SETTLED_STATUSES:
            out[t] = True
    return out


# ------------------------------------------------------------------ the checks


class _Ctx:
    def __init__(self, root: Path, game: dict):
        self.root, self.game = root, game
        self.tickers = C.game_tickers(game)
        self.cj = C.read_compact_json(root, game)
        self.kdir = C.kalshi_dir(root, game)
        self.tabs: dict[str, pa.Table] = {}
        self.unreadable: dict[str, str] = {}
        self.pq_results: dict | None = None
        if self.cj is not None:
            for n in TB.REPLAY_TABLE_NAMES:
                p = self.kdir / f"{n}.parquet"
                try:
                    self.tabs[n] = read_parquet(p) if p.exists() else TB.empty_table(n)
                except Exception as exc:  # noqa: BLE001 - an unreadable file is a finding, not a crash
                    self.tabs[n] = TB.empty_table(n)
                    self.unreadable[n] = str(exc)

    @property
    def has_data(self) -> bool:
        return self.cj is not None and not self.cj.get("no_data", False)

    @property
    def content_ok(self) -> bool:
        """Content-level checks only make sense when every table could be read."""
        return self.has_data and not self.unreadable


def _na(c: Check, why: str) -> Check:
    c.status, c.detail = "NA", why
    return c


def _set(c: Check, bad: list, ok_detail: str = "", fail_detail: str = "") -> Check:
    c.count = len(bad)
    c.items = bad[:SAMPLE]
    if bad:
        c.status, c.detail = "FAIL", fail_detail or f"{len(bad)} problem(s)"
    else:
        c.status, c.detail = "PASS", ok_detail
    return c


def _v01(x: _Ctx) -> Check:
    c = Check("V01_COMPACTION_PRESENT", "game has been compacted", "coverage")
    if x.cj is None:
        c.status, c.detail = "FAIL", "no _compact.json: run compaction first"
    else:
        c.status, c.detail = "PASS", "no_data" if x.cj.get("no_data") else f"{len(x.cj['tables'])} tables"
    return c


def _v02(x: _Ctx) -> Check:
    c = Check("V02_TAPE_CHAIN_VERIFIED", "source segments verify (crc, chain, seal, rec_idx continuity)", "integrity")
    if not x.has_data:
        return _na(c, "no source segments")
    bad: list = list(x.cj.get("errors", []))
    prev_chain, prev_last, checked = None, None, 0
    for s in x.cj["source_segments"]:
        path = x.root / s["path"]
        if not path.exists():
            if s["sealed"]:
                bad.append(f"{s['path']}: missing")
            prev_chain = None          # chain continuity cannot be proven across a vanished open segment
            continue
        rep = T.verify_segment(path, prev_chain)
        errs = [e for e in rep.errors if not (not s["sealed"] and e == "torn tail")]
        bad.extend(f"{s['path']}: {e}" for e in errs)
        checked += 1
        prev_chain = bytes.fromhex(rep.chain_end_hex) if rep.chain_end_hex else None
        if prev_last is not None and s["first_rec_idx"] != prev_last + 1:
            bad.append(f"{s['path']}: rec_idx discontinuity (first {s['first_rec_idx']} after {prev_last})")
        prev_last = s["last_rec_idx"]
    return _set(c, sorted(set(bad), key=bad.index), f"{checked} segment(s) verified")


def _v03(x: _Ctx) -> Check:
    c = Check("V03_REC_IDX_CONTIGUOUS", "no unexplained rec_idx hole or corrupt segment", "integrity")
    if not x.has_data:
        return _na(c, "no source segments")
    q = x.tabs["quality_events"].to_pylist()
    explainers = [r["rec_idx"] for r in q if r["source"] == "collector" and r["ev"] in HOLE_EXPLAINERS]
    bad = []
    explained = 0
    for r in q:
        if r["source"] != "replay":
            continue
        if r["ev"] == "SEGMENT_CORRUPT":
            bad.append({"rec_idx": r["rec_idx"], "ev": "SEGMENT_CORRUPT", "detail": r["detail_json"]})
        elif r["ev"] in ("REC_IDX_HOLE", "REC_IDX_ORDER"):
            if r["ev"] == "REC_IDX_HOLE" and any(r["rec_idx"] <= e <= r["rec_idx"] + HOLE_EXPLAIN_WINDOW for e in explainers):
                explained += 1
            else:
                bad.append({"rec_idx": r["rec_idx"], "ev": r["ev"], "detail": r["detail_json"]})
    return _set(c, bad, f"{explained} explained hole(s)" if explained else "")


def _v04(x: _Ctx) -> Check:
    c = Check("V04_SOURCE_SEGMENTS_IMMUTABLE", "sealed source segments still match their recorded sha256", "integrity")
    if not x.has_data:
        return _na(c, "no source segments")
    bad = []
    n = 0
    for s in x.cj["source_segments"]:
        if not s["sealed"]:
            continue
        p = x.root / s["path"]
        n += 1
        if not p.exists():
            bad.append(f"{s['path']}: missing")
        elif sha256_file(p) != s["sha256"]:
            bad.append(f"{s['path']}: sha256 changed")
    return _set(c, bad, f"{n} sealed segment(s)")


def _v05(x: _Ctx) -> Check:
    c = Check("V05_COMPACTION_CURRENT", "compaction inputs unchanged since compaction ran", "coverage")
    if x.cj is None:
        return _na(c, "not compacted")
    with tempfile.TemporaryDirectory(prefix="momento_validate_") as tmp:
        segs, included = C._select(x.root, x.tickers, x.cj.get("tail_s", C.DEFAULT_TAIL_S),
                                   x.cj.get("head_s", C.DEFAULT_HEAD_S), Path(tmp))
        fp = C._fingerprint(x.tickers, included, segs)
    if fp == x.cj.get("inputs_fingerprint"):
        c.status, c.detail = "PASS", ""
    else:
        c.status, c.detail = "FAIL", "tape inputs changed since compaction (new/sealed segments): re-run compaction"
    return c


def _verify_tables(x: _Ctx) -> dict:
    if x.pq_results is None:
        res = {}
        for name, info in x.cj["tables"].items():
            res[name] = verify_parquet(x.kdir / info["file"], name, expected_content_hash=info["content_hash"],
                                       expected_sha256=info["sha256"])
        x.pq_results = res
    return x.pq_results


def _v06(x: _Ctx) -> Check:
    c = Check("V06_PARQUET_CONTENT_STABLE", "re-read parquet: schema, sort order, content_hash and REPLAY_HASH", "integrity")
    if not x.has_data:
        return _na(c, "no tables")
    bad = []
    hashes = {}
    for name, v in _verify_tables(x).items():
        hashes[name] = v.content_hash
        for e in v.errors:
            if e.startswith("file sha256"):
                continue                          # reported by V07
            bad.append(f"{name}: {e}")
        if v.rows != x.cj["tables"][name]["rows"]:
            bad.append(f"{name}: row count {v.rows} != recorded {x.cj['tables'][name]['rows']}")
    import hashlib
    h = hashlib.sha256(x.cj["algo_version"].encode("ascii"))
    for name in ("topbook", "book_generations", "quality_events"):
        h.update(bytes.fromhex(hashes[name] if name in hashes else hashlib.sha256(b"").hexdigest()))
    if h.hexdigest() != x.cj["replay_hash"]:
        bad.append("REPLAY_HASH recomputed from the tables differs from _compact.json")
    return _set(c, bad, f"{len(hashes)} table(s) re-read")


def _v07(x: _Ctx) -> Check:
    c = Check("V07_FILE_CHECKSUMS_MATCH", "table files match _compact.json sha256 and nothing else lingers", "integrity")
    if not x.has_data:
        return _na(c, "no tables")
    bad = [f"{n}: file sha256 differs or file missing" for n, v in _verify_tables(x).items()
           if not v.sha256 or any(e.startswith("file sha256") or e.startswith("missing") for e in v.errors)]
    known = {i["file"] for i in x.cj["tables"].values()}
    bad += [f"unexpected file {p.name}" for p in sorted(x.kdir.glob("*.parquet")) if p.name not in known]
    return _set(c, bad)


def _v08(x: _Ctx) -> Check:
    c = Check("V08_SNAPSHOTS_LEGAL_BOOK", "snapshot levels are legal (price 1..9999 e4, qty > 0, side, no duplicate level)", "integrity")
    if not x.has_data:
        return _na(c, "no tables")
    if x.unreadable:
        return _na(c, "tables unreadable (see V06)")
    seen = set()
    bad = []
    for r in x.tabs["snapshots"].select(["rec_idx", "ticker", "side", "price_e4", "qty_h"]).to_pylist():
        key = (r["rec_idx"], r["ticker"], r["side"], r["price_e4"])
        if r["side"] not in ("yes", "no") or not 1 <= r["price_e4"] <= 9999 or r["qty_h"] <= 0 or key in seen:
            bad.append({k: r[k] for k in ("rec_idx", "ticker", "side", "price_e4", "qty_h")})
        seen.add(key)
    return _set(c, bad, f"{x.tabs['snapshots'].num_rows} level row(s)")


def _v09(x: _Ctx) -> Check:
    c = Check("V09_NO_CROSSED_BOOK", "no trusted topbook row with best bid >= best ask", "warning")
    if not x.has_data:
        return _na(c, "no tables")
    if x.unreadable:
        return _na(c, "tables unreadable (see V06)")
    bad = [{"rec_idx": r["rec_idx"], "ticker": r["ticker"], "bid": r["best_bid_e4"], "ask": r["best_ask_e4"]}
           for r in x.tabs["topbook"].to_pylist()
           if r["trust"] == "TRUSTED" and r["best_bid_e4"] is not None and r["best_ask_e4"] is not None
           and r["best_bid_e4"] >= r["best_ask_e4"]]
    return _set(c, bad, "", f"{len(bad)} crossed trusted row(s)")


def _naive_top(book: dict) -> tuple:
    yes, no = book["yes"], book["no"]
    bb = max(yes) if yes else None
    na = max(no) if no else None
    ba = 10000 - na if na is not None else None
    d = lambda side: tuple(sum(side[p] for p in heapq.nlargest(n, side)) for n in (3, 5))  # noqa: E731
    d3b, d5b = d(yes)
    d3a, d5a = d(no)
    return (bb, yes[bb] if yes else None, ba, no[na] if no else None, d3b, d5b, d3a, d5a)


def _v10(x: _Ctx) -> Check:
    c = Check("V10_TABLES_REPLAY_CONSISTENT",
              "topbook equals an independent re-application of snapshots + applied deltas", "integrity")
    if not x.has_data:
        return _na(c, "no tables")
    if x.unreadable:
        return _na(c, "tables unreadable (see V06)")
    snaps: dict[tuple, dict] = {}
    for r in x.tabs["snapshots"].select(["rec_idx", "ticker", "side", "price_e4", "qty_h"]).to_pylist():
        snaps.setdefault((r["rec_idx"], r["ticker"]), {"yes": {}, "no": {}})[r["side"]][r["price_e4"]] = r["qty_h"]
    events: list[tuple] = []     # (rec_idx, ticker, gen, kind, payload)
    for g in x.tabs["book_generations"].to_pylist():
        events.append((g["start_rec_idx"], g["ticker"], g["gen"], "S", snaps.get((g["start_rec_idx"], g["ticker"]), {"yes": {}, "no": {}})))
    applied_by_gen: dict[tuple, int] = {}
    for d in x.tabs["deltas"].to_pylist():
        if d["applied"]:
            events.append((d["rec_idx"], d["ticker"], d["gen"], "D", d))
            applied_by_gen[(d["ticker"], d["gen"])] = applied_by_gen.get((d["ticker"], d["gen"]), 0) + 1
    events.sort(key=lambda e: (e[0], 0 if e[3] == "S" else 1))
    trusted_rows: dict[tuple, list] = {}
    all_trusted = 0
    for r in x.tabs["topbook"].to_pylist():
        if r["trust"] == "TRUSTED":
            all_trusted += 1
            trusted_rows.setdefault((r["rec_idx"], r["ticker"]), []).append(r)
    bad: list = []
    books: dict[str, dict] = {}
    cur: dict[str, tuple | None] = {}
    seen_rows = set()
    for rec, ticker, gen, kind, payload in events:
        if kind == "S":
            books[ticker] = {"yes": dict(payload["yes"]), "no": dict(payload["no"])}
        else:
            b = books.get(ticker)
            if b is None:
                bad.append({"rec_idx": rec, "ticker": ticker, "why": "applied delta without a snapshot"})
                continue
            side = b[payload["side"]]
            v = side.get(payload["price_e4"], 0) + payload["delta_h"]
            if v < 0:
                bad.append({"rec_idx": rec, "ticker": ticker, "why": "applied delta drives a level negative"})
                continue
            if v == 0:
                side.pop(payload["price_e4"], None)
            else:
                side[payload["price_e4"]] = v
        n = _naive_top(books[ticker])
        rows = [r for r in trusted_rows.get((rec, ticker), []) if r["gen"] == gen]
        if rows:
            r = rows[-1]
            seen_rows.add(id(r))
            tup = (r["best_bid_e4"], r["bid_qty_h"], r["best_ask_e4"], r["ask_qty_h"], r["depth_bid_3_qty_h"],
                   r["depth_bid_5_qty_h"], r["depth_ask_3_qty_h"], r["depth_ask_5_qty_h"])
            if tup != n:
                bad.append({"rec_idx": rec, "ticker": ticker, "why": "topbook row differs from re-applied book",
                            "row": list(tup), "expected": list(n)})
            cur[ticker] = tup
        elif cur.get(ticker) != n:
            bad.append({"rec_idx": rec, "ticker": ticker, "why": "book changed but no topbook row was emitted"})
    n_matched = sum(1 for rows in trusted_rows.values() for r in rows if id(r) in seen_rows)
    if n_matched != all_trusted:
        bad.append({"why": f"{all_trusted - n_matched} trusted topbook row(s) have no snapshot/delta event"})
    for g in x.tabs["book_generations"].to_pylist():
        if g["n_deltas_applied"] != applied_by_gen.get((g["ticker"], g["gen"]), 0):
            bad.append({"ticker": g["ticker"], "gen": g["gen"], "why": "n_deltas_applied differs from the deltas table"})
    return _set(c, bad, f"{len(events)} event(s) re-applied")


def _v11(x: _Ctx, replay: bool, deep: bool) -> Check:
    c = Check("V11_REPLAY_DETERMINISTIC", "replaying the source tapes again gives identical table hashes and REPLAY_HASH", "integrity")
    if not x.has_data:
        return _na(c, "no source segments")
    if not replay:
        return _na(c, "skipped (replay=False)")
    if x.cj["algo_version"] != REPLAY_ALGO_VERSION:
        return _na(c, f"compacted with {x.cj['algo_version']}, current {REPLAY_ALGO_VERSION}: re-run compaction")
    res, why = C.recompute_replay(x.root, x.game, x.cj)
    if res is None:
        return _na(c, why)
    bad = []
    runs = [res] + ([C.recompute_replay(x.root, x.game, x.cj)[0]] if deep else [])
    for i, r in enumerate(runs):
        if r.replay_hash != x.cj["replay_hash"]:
            bad.append(f"run {i}: REPLAY_HASH {r.replay_hash} != recorded {x.cj['replay_hash']}")
        for name, h in r.table_hashes().items():
            rec = x.cj["table_hashes"].get(name)
            if rec != h:
                bad.append(f"run {i}: table {name} content_hash differs")
    return _set(c, bad, f"{len(runs)} fresh replay(s) equal the recorded hashes")


def _v12(x: _Ctx) -> Check:
    c = Check("V12_SEQUENCE_ANOMALIES_EXPLAINED", "every gap/duplicate/reorder/fault-ended generation has a quality row", "integrity")
    if not x.has_data:
        return _na(c, "no tables")
    if x.unreadable:
        return _na(c, "tables unreadable (see V06)")
    q: dict[int, list] = {}
    for r in x.tabs["quality_events"].to_pylist():
        q.setdefault(r["rec_idx"], []).append(r)
    bad = []
    want = {"DUPLICATE": "DUPLICATE_FRAME", "REORDER": "SEQ_REORDER"}
    for d in x.tabs["deltas"].select(["rec_idx", "ticker", "reject_reason"]).to_pylist():
        ev = want.get(d["reject_reason"])
        if ev and not any(r["ev"] == ev and r["ticker"] == d["ticker"] for r in q.get(d["rec_idx"], [])):
            bad.append({"rec_idx": d["rec_idx"], "ticker": d["ticker"], "why": f"{d['reject_reason']} delta without {ev} row"})
    for g in x.tabs["book_generations"].to_pylist():
        er = g["end_reason"]
        rows = q.get(g["end_rec_idx"], [])
        if er in ("GAP", "REORDER", "CORRUPTION", "DISCONNECT"):
            if not any(r["ev"] in END_EXPLAINERS and r["ticker"] in (None, g["ticker"]) for r in rows):
                bad.append({"ticker": g["ticker"], "gen": g["gen"], "why": f"generation ended by {er} without a quality row at rec {g['end_rec_idx']}"})
        elif er == "NEW_SNAPSHOT" and g["completeness"] == "GAP_CONTAINING":
            if not any(r["ev"] == "SNAPSHOT_MISMATCH" and r["ticker"] == g["ticker"] for r in rows):
                bad.append({"ticker": g["ticker"], "gen": g["gen"], "why": "snapshot mismatch without SNAPSHOT_MISMATCH row"})
    return _set(c, bad)


def _v13(x: _Ctx) -> Check:
    c = Check("V13_TIMESTAMPS_VALID", "mono_ns non-decreasing within an incarnation; wall clock steps are recorded", "integrity")
    if not x.has_data:
        return _na(c, "no tables")
    if x.unreadable:
        return _na(c, "tables unreadable (see V06)")
    rows: dict[int, tuple] = {}
    for name in ("deltas", "topbook", "ticker_updates"):
        for r in x.tabs[name].select(["rec_idx", "incarnation", "mono_ns", "wall_ns"]).to_pylist():
            rows[r["rec_idx"]] = (r["incarnation"], r["mono_ns"], r["wall_ns"])
    for r in x.tabs["trades"].select(["rec_idx", "source", "incarnation", "mono_ns", "wall_ns"]).to_pylist():
        if r["source"] == "ws":
            rows[r["rec_idx"]] = (r["incarnation"], r["mono_ns"], r["wall_ns"])
    # the replay's own detection is authoritative (collector-side CLOCK_STEP rows use their own fields)
    steps = sorted(r["rec_idx"] for r in x.tabs["quality_events"].to_pylist()
                   if r["ev"] == "CLOCK_STEP" and r["source"] == "replay" and '"WALL_BACKWARD"' in r["detail_json"])
    bad = []
    prev = None
    for rec in sorted(rows):
        inc, mono, wall = rows[rec]
        if prev is not None and prev[1] == inc:
            if mono < prev[2]:
                bad.append({"rec_idx": rec, "why": "mono_ns went backwards within an incarnation"})
            if wall < prev[3] and not any(prev[0] < s <= rec for s in steps):
                bad.append({"rec_idx": rec, "why": "wall clock stepped back without a CLOCK_STEP row"})
        prev = (rec, inc, mono, wall)
    return _set(c, bad, f"{len(rows)} timestamped record(s)")


def _v14(x: _Ctx) -> Check:
    c = Check("V14_MAPPING_VALID", "two distinct tickers of the same Kalshi event", "integrity")
    g = x.game
    bad = []
    tickers = [str(t) for t in g.get("tickers", [])]
    if len(tickers) != 2 or len(set(tickers)) != 2:
        bad.append(f"expected exactly two distinct tickers, got {tickers}")
    parsed = [_TICKER_RE.match(t) for t in tickers]
    if not all(parsed):
        bad.append(f"ticker format not <series>-<date><teams>-<code>: {tickers}")
    else:
        events = {t.rsplit("-", 1)[0] for t in tickers}
        if len(events) != 1:
            bad.append(f"tickers belong to different events: {sorted(events)}")
        else:
            ev = events.pop()
            if g.get("game_key") not in (None, ev):
                bad.append(f"game_key {g.get('game_key')} != event {ev}")
            if g.get("kalshi_event") not in (None, ev):
                bad.append(f"kalshi_event {g.get('kalshi_event')} != event {ev}")
            want = SERIES_FOR_SPORT.get(str(g.get("sport")))
            if want and parsed[0].group(1) != want:
                bad.append(f"series {parsed[0].group(1)} is not {want} for sport {g.get('sport')}")
    return _set(c, bad)


def _v15(x: _Ctx) -> Check:
    c = Check("V15_SIDES_IDENTIFIED", "both sides identified (distinct team codes embedded in the event)", "integrity")
    g = x.game
    if _v14(x).status != "PASS":
        return _na(c, "mapping invalid (see V14)")
    tickers = [str(t) for t in g.get("tickers", [])]
    parsed = [_TICKER_RE.match(t) for t in tickers]
    codes = [p.group(4) for p in parsed]
    teams = parsed[0].group(3)
    bad = []
    if codes[0] == codes[1]:
        bad.append(f"both tickers carry code {codes[0]}")
    for code in codes:
        if code not in teams:
            bad.append(f"code {code} is not part of the event team token {teams}")
    away, home = g.get("away_code"), g.get("home_code")
    if away and home and sorted([str(away), str(home)]) != sorted(codes):
        bad.append(f"ticker codes {codes} differ from away/home {away}/{home}")
    return _set(c, bad, f"{codes[0]} / {codes[1]}")


def _v16(x: _Ctx) -> Check:
    c = Check("V16_MARKETS_HAVE_BOOK", "both markets have at least one book generation", "coverage")
    if x.cj is None:
        return _na(c, "not compacted")
    have = {g["ticker"] for g in x.tabs["book_generations"].to_pylist()}
    return _set(c, [t for t in x.tickers if t not in have], "both markets have a book")


def _v17(x: _Ctx) -> Check:
    c = Check("V17_SETTLEMENT_PRESENT", "both markets have a recorded settlement / determined result", "coverage")
    if x.cj is None:
        return _na(c, "not compacted")
    s = settlement_by_ticker(x.tabs["status"], x.tickers)
    return _set(c, [t for t, ok in s.items() if not ok], "both markets settled")


def _v18(x: _Ctx) -> Check:
    c = Check("V18_DERIVED_CANDLES_RECONCILE", "derived candles equal a fresh derivation from the compacted tables", "coverage")
    if not x.has_data:
        return _na(c, "no tables")
    info = D.read_derive_json(x.root, x.game)
    if info is None:
        return _na(c, "no derived data")
    bad = []
    if info.get("replay_hash") != x.cj["replay_hash"]:
        bad.append("derived data was built from a different replay (stale): re-run derive")
    else:
        fresh = D.candles_1m(x.tabs["topbook"], x.tabs["trades"])
        rec = info.get("files", {}).get("candles_1m")
        path = D.derived_dir(x.root, x.game) / "candles_1m.parquet"
        if fresh.num_rows == 0:
            if rec is not None or path.exists():
                bad.append("derived candles exist but a fresh derivation is empty")
        elif rec is None or not path.exists():
            bad.append("derived candles file missing")
        else:
            v = verify_parquet(path, "candles_1m", expected_content_hash=rec["content_hash"], expected_sha256=rec["sha256"])
            bad.extend(f"candles_1m: {e}" for e in v.errors)
            if content_hash(fresh) != rec["content_hash"]:
                bad.append("derived candles differ from a fresh derivation")
    return _set(c, bad, "derived candles reconcile")


def validate_game(archive_root: str | Path, game: dict, *, replay: bool = True, deep: bool = False) -> ValidationReport:
    """Run every check. ``replay=True`` re-replays the source tapes (determinism check, V11);
    ``deep=True`` replays twice. Reads only; writes nothing (see ``write_report``)."""
    x = _Ctx(Path(archive_root), game)
    checks = [_v01(x), _v02(x), _v03(x), _v04(x), _v05(x), _v06(x), _v07(x), _v08(x), _v09(x), _v10(x),
              _v11(x, replay, deep), _v12(x), _v13(x), _v14(x), _v15(x), _v16(x), _v17(x), _v18(x)]
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return ValidationReport(str(game.get("game_key")), checks, now)
