"""Canonical deterministic replay of Kalshi tapes. See schemas/replay_v1.md (+ Clarifications).

``replay(records, tickers)`` consumes tape records in ``rec_idx`` order and produces the
normalized tables (snapshots, deltas, trades, ticker_updates, status, quality_events,
book_generations, topbook, rest_books) plus counters and ``REPLAY_HASH``.

Rules worth knowing before reading the code:

* No floating point anywhere: prices are integer ``price_e4`` (USD x 10 000), quantities are
  integer ``qty_h`` (hundredths). A decimal string that would lose precision is refused, never
  rounded.
* Sequence numbers are per ``(conn_gen, sid)`` and span *every* market on that sid, so the
  replay must see every frame of the sid even when only a few tickers are materialized. Pass the
  full record stream; ``tickers`` only filters what is written to the tables. Only
  ``orderbook_snapshot`` / ``orderbook_delta`` frames (and other typed frames that carry a seq on an
  orderbook sid, including ``ok`` replies to ``update_subscription``, which consume a seq) are sequenced;
  ``subscribed`` / ``unsubscribed`` / ``error`` replies never are.
* A market is only ever affected by faults on its own sid or its own data. Corruption of one market
  ends that market's generation only.
* A delta is applied only while the market's generation is TRUSTED. Any fault ends the generation
  (GAP / REORDER / CORRUPTION / DISCONNECT); later deltas are rejected (QUARANTINED) until the
  market's next snapshot starts a new generation.
"""

from __future__ import annotations

import hashlib
import json
import re
from bisect import bisect_left, insort
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Iterable
from urllib.parse import urlsplit

import pyarrow as pa

from momento_archive import tables as TB
from momento_archive import tape as T
from momento_archive.parquet_io import canonical_json, content_hash

REPLAY_ALGO_VERSION = "replay-v1.2.0"
ONE_DOLLAR_E4 = 10_000
CLOCK_STEP_THRESHOLD_NS = 1_000_000_000

TRUSTED = "TRUSTED"
UNCERTAIN = "UNCERTAIN"
FAULT_END_REASONS = ("GAP", "REORDER", "CORRUPTION")

DROP_EXPLAIN_WINDOW = 64     # records either side of a SEQ_GAP within which a DROPPED_BACKPRESSURE explains it
_DISCONNECT_EVS = frozenset({"WS_DISCONNECT", "PROCESS_RESTART", "UNSEALED_RECOVERED", "TORN_TAIL_TRUNCATED"})
_CTL_DISCONNECT = frozenset({"disconnect", "close_socket", "closed", "close"})
_CTL_RESTART = {"collector_start": "COLLECTOR_START", "writer_recovered": "WRITER_RECOVERED"}
_CORRUPTION_EVS = frozenset({"BOOK_CORRUPTION", "MARKET_QUARANTINE"})
_DATA_KINDS = frozenset({T.KIND_WS_FRAME, T.KIND_WS_CTL, T.KIND_HTTP_RESP})

_DEC = json.JSONDecoder(parse_float=Decimal)
_raw_decode = _DEC.raw_decode


def _decode_json(text: str):
    """Strict whole-text JSON decode (floats as Decimal). Frames start with ``{`` and have no padding on
    the wire, so ``raw_decode`` is used directly; anything with leading/trailing junk falls back."""
    try:
        obj, end = _raw_decode(text)
    except ValueError:
        return _DEC.decode(text)          # tolerates leading whitespace; still strict about everything else
    if end != len(text) and text[end:].strip():
        raise ValueError("trailing data")
    return obj

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- number parsing


def parse_fp(raw: str, scale: int) -> int:
    """Exact fixed-point parse into integer units of ``10**-scale``; ValueError if precision would be lost.

    Strict, as in the collector: more than ``scale`` decimals is refused **even when the extra digits
    are zeros** (``"0.600000"`` is malformed at scale 4), fewer decimals are fine. No float math, no
    rounding. A fast path handles the overwhelmingly common ``[-]digits.digits`` with exactly ``scale``
    decimals; everything else takes the general path (``_parse_fp_general``), and the two are
    property-tested to agree.
    """
    s = raw[1:] if raw[:1] == "-" else raw
    ip, dot, fp = s.partition(".")
    if dot and len(fp) == scale and ip.isdigit() and fp.isdigit() and s.isascii():
        v = int(ip + fp)
        if v >= 1 << 63:
            raise ValueError(f"out of range: {raw!r}")
        return -v if raw[:1] == "-" else v
    return _parse_fp_general(raw, scale)


def _parse_fp_general(raw: str, scale: int) -> int:
    s = raw.strip()
    neg = s.startswith("-")
    body = s[1:] if neg else s
    if not body:
        raise ValueError("empty number")
    ip, _, fp = body.partition(".")
    if not ip and not fp:
        raise ValueError("empty number")
    if (ip and not (ip.isascii() and ip.isdigit())) or (fp and not (fp.isascii() and fp.isdigit())):
        raise ValueError(f"not a decimal: {raw!r}")
    if len(fp) > scale:
        raise ValueError(f"more than {scale} decimals: {raw!r}")
    v = int((ip or "0") + fp.ljust(scale, "0"))
    if v >= 1 << 63:
        raise ValueError(f"out of range: {raw!r}")
    return -v if neg else v


def parse_price(raw: str) -> int:
    p = parse_fp(raw, 4)
    if not 1 <= p <= ONE_DOLLAR_E4 - 1:
        raise ValueError(f"price out of range 1..9999 e4: {raw!r}")
    return p


def parse_qty(raw: str) -> int:
    return parse_fp(raw, 2)


def _num_str(v) -> str | None:
    """JSON scalar (str / int / Decimal) as an exact decimal string; None for anything else."""
    t = type(v)
    if t is str:
        return v
    if t is int:
        return str(v)
    if t is Decimal:
        return format(v, "f") if v.is_finite() else None
    return None


def _to_int(v) -> int | None:
    t = type(v)
    if t is int:
        return v
    if t is Decimal and v.is_finite() and v == v.to_integral_value():
        return int(v)
    if t is str:
        try:
            return int(v)
        except ValueError:
            return None
    return None


def _canon(o) -> str:
    """Canonical JSON text of a decoded frame (floats were decoded as Decimal: lossless)."""
    if o is None:
        return "null"
    if o is True:
        return "true"
    if o is False:
        return "false"
    t = type(o)
    if t is str:
        return json.dumps(o, ensure_ascii=False)
    if t is int:
        return str(o)
    if t is Decimal:
        return format(o, "f") if o.is_finite() else "null"
    if t is float:
        return json.dumps(o) if o == o and o not in (float("inf"), float("-inf")) else "null"
    if t is list:
        return "[" + ",".join(map(_canon, o)) + "]"
    if t is dict:
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + _canon(v) for k, v in sorted(o.items())) + "}"
    return "null"


def _iso_to_ms(s: str) -> int | None:
    try:
        dt = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    d = dt - _EPOCH
    return (d.days * 86400 + d.seconds) * 1000 + d.microseconds // 1000


def _money_e4(msg: dict, dollar_key: str, cents_key: str) -> int | None:
    """Price from a dollar string/number, else from integer cents; ValueError if present but unparseable."""
    v = msg.get(dollar_key)
    if v is not None:
        s = _num_str(v)
        if s is None:
            raise ValueError(f"{dollar_key}: bad type")
        return parse_fp(s, 4)
    v = msg.get(cents_key)
    if v is not None:
        s = _num_str(v)
        if s is None:
            raise ValueError(f"{cents_key}: bad type")
        return parse_fp(s, 2)
    return None


def _qty_h(msg: dict, fp_key: str, int_key: str) -> int | None:
    v = msg.get(fp_key)
    if v is None:
        v = msg.get(int_key)
    if v is None:
        return None
    s = _num_str(v)
    if s is None:
        raise ValueError(f"{fp_key}: bad type")
    return parse_fp(s, 2)


def _parse_levels(arr, mode: str) -> list[tuple[int, int, str, str]]:
    """Snapshot/REST side -> [(price_e4, qty_h, price_raw, qty_raw)] with qty > 0, ValueError on defects."""
    if arr is None:
        return []
    if type(arr) is not list:
        raise ValueError("levels not an array")
    out: list[tuple[int, int, str, str]] = []
    seen: set[int] = set()
    for lv in arr:
        if type(lv) is not list or len(lv) != 2:
            raise ValueError("level not a [price, qty] pair")
        pr, qr = _num_str(lv[0]), _num_str(lv[1])
        if pr is None or qr is None:
            raise ValueError("level price/qty type")
        p = parse_price(pr) if mode == "dollars" else _cents_price(pr)
        q = parse_qty(qr)
        if q < 0:
            raise ValueError("negative level quantity")
        if p in seen:
            raise ValueError("duplicate price level")
        seen.add(p)
        if q > 0:
            out.append((p, q, pr, qr))
    return out


def _cents_price(raw: str) -> int:
    p = parse_fp(raw, 2)
    if not 1 <= p <= ONE_DOLLAR_E4 - 1:
        raise ValueError(f"price out of range: {raw!r}")
    return p


def _side_levels(msg: dict, fp_key: str, dollars_key: str, cents_key: str):
    for key, mode in ((fp_key, "dollars"), (dollars_key, "dollars"), (cents_key, "cents")):
        if key in msg:
            return _parse_levels(msg[key], mode)
    return []


# --------------------------------------------------------------------------- book state


class _Side:
    __slots__ = ("q", "p")

    def __init__(self):
        self.q: dict[int, int] = {}
        self.p: list[int] = []   # ascending prices with qty > 0

    def load(self, levels) -> None:
        self.q = {p: q for p, q, _, _ in levels}
        self.p = sorted(self.q)

    def apply(self, price: int, delta: int) -> bool:
        q = self.q
        cur = q.get(price, 0)
        nxt = cur + delta
        if nxt < 0:
            return False
        if nxt == 0:
            if cur:
                del q[price]
                del self.p[bisect_left(self.p, price)]
        else:
            if not cur:
                insort(self.p, price)
            q[price] = nxt
        return True

    def top(self):
        """(best_price, best_qty, depth3, depth5) with depth = total qty in the top N levels."""
        p, q = self.p, self.q
        n = len(p)
        if not n:
            return None, None, 0, 0
        best = p[-1]
        d3 = d5 = 0
        for i in range(1, (n if n < 5 else 5) + 1):
            v = q[p[-i]]
            if i <= 3:
                d3 += v
            d5 += v
        return best, q[best], d3, d5


class _Gen:
    __slots__ = ("ticker", "gen", "start_rec", "start_wall", "start_reason", "conn", "sid", "applied",
                 "rejected", "ver_rec", "ver_wall", "end_rec", "end_wall", "end_reason", "comp", "seq_gap",
                 "explained")

    def __init__(self, ticker, gen, rec, wall, reason, conn, sid):
        self.ticker, self.gen, self.start_rec, self.start_wall = ticker, gen, rec, wall
        self.start_reason, self.conn, self.sid = reason, conn, sid
        self.applied = self.rejected = 0
        self.ver_rec, self.ver_wall = rec, wall
        self.end_rec = self.end_wall = -1
        self.end_reason = self.comp = ""
        self.seq_gap = False          # ended by a sequence gap detected on its sid
        self.explained = None         # e.g. "DROPPED_BACKPRESSURE"


class _Market:
    __slots__ = ("ticker", "gen", "active", "gobj", "yes", "no", "snap_conn", "sid", "conn", "last_tuple",
                 "dbs_conn", "n_gens", "last_change_wall", "first_wall", "last_wall", "first_rec",
                 "last_rec", "n_frames")

    def __init__(self, ticker: str):
        self.ticker = ticker
        self.gen = 0
        self.active = False
        self.gobj: _Gen | None = None
        self.yes, self.no = _Side(), _Side()
        self.snap_conn = None
        self.sid = None
        self.conn = None
        self.last_tuple = None
        self.dbs_conn = None
        self.n_gens = 0
        self.last_change_wall = -1
        self.first_wall = self.last_wall = self.first_rec = self.last_rec = -1
        self.n_frames = 0


class _Sid:
    __slots__ = ("last", "markets", "ok_rec", "ok_wall")

    def __init__(self):
        self.last = -1
        self.markets: set[str] = set()
        self.ok_rec = -1
        self.ok_wall = -1


# --------------------------------------------------------------------------- result


@dataclass
class ReplayResult:
    tables: dict[str, pa.Table]
    counters: dict[str, int]
    algo_version: str
    first_rec_idx: int | None
    last_rec_idx: int | None
    per_ticker: dict[str, dict]
    last_checkpoint: dict | None = None      # {"rec_idx", "chain", "wall_ns"} of the last CHECKPOINT record seen
    _hashes: dict[str, str] = field(default_factory=dict)
    _replay_hash: str = ""

    def table_hash(self, name: str) -> str:
        if name not in self._hashes:
            self._hashes[name] = content_hash(self.tables[name])
        return self._hashes[name]

    @property
    def replay_hash(self) -> str:
        if not self._replay_hash:
            h = hashlib.sha256()
            h.update(self.algo_version.encode("ascii"))
            for name in ("topbook", "book_generations", "quality_events"):
                h.update(bytes.fromhex(self.table_hash(name)))
            self._replay_hash = h.hexdigest()
        return self._replay_hash

    def table_hashes(self) -> dict[str, str]:
        return {n: self.table_hash(n) for n in TB.REPLAY_TABLE_NAMES}


# --------------------------------------------------------------------------- replayer

_ROUTE_ORDERBOOK = re.compile(r"/markets/([^/]+)/orderbook/?$")
_ROUTE_TRADES = re.compile(r"/markets/trades/?$")
_ROUTE_MARKET = re.compile(r"/markets/([^/]+)/?$")
_ROUTE_MARKETS = re.compile(r"/markets/?$")


class Replayer:
    """Incremental replay. ``feed`` records in rec_idx order, then ``finish``."""

    def __init__(self, tickers: Iterable[str] | None = None):
        self.tickers = None if tickers is None else frozenset(tickers)
        self.b = {n: TB.Builder(TB.TABLES[n]) for n in TB.REPLAY_TABLE_NAMES if n != "book_generations"}
        self.gens: list[_Gen] = []
        self.markets: dict[str, _Market] = {}
        self.sids: dict[tuple[int, int], _Sid] = {}
        self.cur_conn: int | None = None
        self.cnt: dict[str, int] = defaultdict(int)
        self.first_idx: int | None = None
        self.last_idx: int | None = None
        self._hdr = None
        self._inc = ""
        self._seg = 0
        self.prev_inc: str | None = None
        self.pd_inc: str | None = None
        self.pd_wall = self.pd_mono = 0
        self.rest_seen: set[tuple[str, str]] = set()
        self._gap_rows: list[int] = []          # quality_events row indexes of SEQ_GAP rows
        self._drops: list[tuple[int, int | None]] = []   # (rec_idx, dropped) of collector DROPPED_BACKPRESSURE
        self.last_checkpoint: dict | None = None
        # current-record context
        self.c_idx = self.c_wall = self.c_mono = self.c_conn = 0
        self._item = 0

    # ------------------------------------------------------------------ helpers
    def _tracked(self, ticker) -> bool:
        return self.tickers is None or ticker in self.tickers

    def _market(self, ticker: str) -> _Market:
        m = self.markets.get(ticker)
        if m is None:
            m = self.markets[ticker] = _Market(ticker)
        return m

    def _touch(self, m: _Market) -> None:
        if m.first_rec < 0:
            m.first_rec, m.first_wall = self.c_idx, self.c_wall
        m.last_rec, m.last_wall = self.c_idx, self.c_wall
        m.n_frames += 1

    def _q(self, ev: str, ticker, detail=None, source: str = "replay") -> None:
        self._qt(ev, ticker, canonical_json(detail or {}), source)

    def _qt(self, ev: str, ticker, detail_json: str, source: str = "replay") -> None:
        self.b["quality_events"].add(
            self.c_idx, self._item, self.c_wall, self.c_mono, self.c_conn, self._inc, self._seg, ticker,
            source, ev, detail_json)
        self._item += 1
        self.cnt["q_" + ev] += 1

    def note(self, ev: str, detail: dict | None = None, ticker: str | None = None) -> None:
        """Record an external observation (e.g. unreadable segment) at the current stream position."""
        if self.last_idx is None:
            self.c_idx, self.c_wall, self.c_mono, self.c_conn = -1, 0, 0, 0
        self._q(ev, ticker, detail)

    # ------------------------------------------------------------------ generations
    def _emit_top(self, m: _Market, trust: str) -> None:
        bb, bq, d3b, d5b = m.yes.top()
        na, aq, d3a, d5a = m.no.top()
        ba = ONE_DOLLAR_E4 - na if na is not None else None
        tup = (bb, bq, ba, aq, d3b, d5b, d3a, d5a, trust, m.gen)
        if tup == m.last_tuple:
            return
        m.last_tuple = tup
        both = bb is not None and ba is not None
        self.b["topbook"].add(
            self.c_idx, m.ticker, m.gen, m.conn if m.conn is not None else self.c_conn, self.c_wall,
            self.c_mono, self._inc, self._seg, bb, bq, ba, aq, bb + ba if both else None,
            ba - bb if both else None, trust, d3b, d5b, d3a, d5a)

    def _end_gen(self, m: _Market, reason: str, verified: tuple[int, int] | None = None,
                 mismatch: bool = False) -> None:
        if not m.active:
            return
        g = m.gobj
        ss = self.sids.get((g.conn, g.sid))
        if verified is not None:
            g.ver_rec, g.ver_wall = verified
        elif ss is not None and ss.ok_rec >= g.start_rec:
            g.ver_rec, g.ver_wall = ss.ok_rec, ss.ok_wall
        g.end_rec, g.end_wall, g.end_reason = self.c_idx, self.c_wall, reason
        if reason in FAULT_END_REASONS or mismatch:
            g.comp = "GAP_CONTAINING"
        elif g.start_reason == "SUBSCRIBE":
            g.comp = "EXACT_COMPLETE"
        else:
            g.comp = "REPAIRED_RESYNC"
        m.active = False
        if reason in FAULT_END_REASONS or reason == "DISCONNECT":
            self._emit_top(m, UNCERTAIN)

    def _end_all(self, reason: str) -> None:
        for t in sorted(self.markets):
            m = self.markets[t]
            if m.active:
                self._end_gen(m, reason)

    def _sid_fault(self, conn: int, sid: int, ss: _Sid, reason: str, ev: str, detail: dict,
                   frame_ticker) -> None:
        affected = set(ss.markets)
        if frame_ticker is not None and self._tracked(frame_ticker):
            affected.add(frame_ticker)
        for t in sorted(affected):
            if ev == "SEQ_GAP":
                self._gap_rows.append(len(self.b["quality_events"]))
            self._q(ev, t, detail)
            m = self.markets.get(t)
            if m is not None and m.active and m.sid == sid and m.conn == conn:
                self._end_gen(m, reason)
                m.gobj.seq_gap = ev == "SEQ_GAP"

    def _check_seq(self, conn: int, sid: int, seq: int):
        key = (conn, sid)
        ss = self.sids.get(key)
        if ss is None:
            ss = self.sids[key] = _Sid()
            ss.last = seq
            return "OK", ss, 0
        last = ss.last
        if seq == last + 1:
            ss.last = seq
            return "OK", ss, 0
        if seq == last:
            self.cnt["seq_duplicate"] += 1
            return "DUP", ss, last + 1
        if seq < last:
            self.cnt["seq_reorder"] += 1
            return "REORDER", ss, last + 1
        self.cnt["seq_gap"] += 1
        ss.last = seq
        return "GAP", ss, last + 1

    def _seq_anomaly(self, st: str, ss: _Sid, sid: int, seq: int, expected: int, ftype: str,
                     ticker) -> None:
        detail = {"sid": sid, "seq": seq, "expected": expected, "frame_type": ftype}
        if st == "GAP":
            detail["missing"] = seq - expected
        conn = self.c_conn
        if st == "DUP":
            if ticker is not None and self._tracked(ticker):
                self._q("DUPLICATE_FRAME", ticker, detail)
        elif st == "REORDER":
            self._sid_fault(conn, sid, ss, "REORDER", "SEQ_REORDER", detail, ticker)
        elif st == "GAP":
            self._sid_fault(conn, sid, ss, "GAP", "SEQ_GAP", detail, ticker)

    def _ok(self, ss: _Sid) -> None:
        ss.ok_rec, ss.ok_wall = self.c_idx, self.c_wall

    # ------------------------------------------------------------------ feed
    def feed(self, header, rec: T.Record) -> None:
        idx = rec.rec_idx
        last = self.last_idx
        if last is not None and idx != last + 1:
            if idx <= last:
                self.cnt["rec_idx_overlap"] += 1
                self.c_idx, self.c_wall, self.c_mono, self.c_conn = idx, rec.wall_ns, rec.mono_ns, rec.conn_gen
                self._item = 0
                self._q("REC_IDX_ORDER", None, {"last": last, "got": idx, "action": "record skipped"})
                return
        if header is not self._hdr:
            self._hdr = header
            if header is not None:
                self._inc, self._seg = header.incarnation_id.hex(), header.segment_seq
            else:
                self._inc, self._seg = "", 0
        self.c_idx, self.c_wall, self.c_mono, self.c_conn = idx, rec.wall_ns, rec.mono_ns, rec.conn_gen
        self._item = 0
        if self.first_idx is None:
            self.first_idx = idx
        if last is not None and idx > last + 1:
            self.cnt["rec_idx_hole"] += 1
            self._q("REC_IDX_HOLE", None, {"expected": last + 1, "got": idx})
            self._end_all("GAP")
        self.last_idx = idx
        self.cnt["records"] += 1
        inc = self._inc
        if self.prev_inc is not None and inc != self.prev_inc:
            self._q("INCARNATION_CHANGE", None, {})
            self._end_all("DISCONNECT")
        self.prev_inc = inc
        kind = rec.kind
        if kind in _DATA_KINDS:
            self._clock(inc, rec)
        if kind == T.KIND_WS_FRAME:
            self._ws_frame(rec)
        elif kind == T.KIND_WS_CTL:
            self._ws_ctl(rec)
        elif kind == T.KIND_HTTP_RESP:
            self._http(rec)
        elif kind == T.KIND_QUALITY:
            self._collector_quality(rec)
        elif kind == T.KIND_CHECKPOINT:
            self._checkpoint(rec)
        else:
            self.cnt["kind_" + rec.kind_name] += 1

    def _clock(self, inc: str, rec: T.Record) -> None:
        if inc == self.pd_inc:
            dm = rec.mono_ns - self.pd_mono
            dw = rec.wall_ns - self.pd_wall
            if dm < 0:
                self._q("CLOCK_STEP", None, {"kind": "MONO_BACKWARD", "delta_ns": dm})
            if dw < 0:
                self._q("CLOCK_STEP", None, {"kind": "WALL_BACKWARD", "delta_ns": dw})
            elif dm >= 0 and abs(dw - dm) > CLOCK_STEP_THRESHOLD_NS:
                self._q("CLOCK_STEP", None, {"kind": "WALL_JUMP", "delta_ns": dw - dm})
        self.pd_inc, self.pd_wall, self.pd_mono = inc, rec.wall_ns, rec.mono_ns

    def _new_connection(self, conn: int) -> None:
        if self.cur_conn is not None and conn != self.cur_conn:
            self.cnt["conn_changes"] += 1
            self._q("CONN_GEN_CHANGE", None, {"from": self.cur_conn, "to": conn})
            self._end_all("DISCONNECT")
        self.cur_conn = conn

    # ------------------------------------------------------------------ WS control / collector quality
    def _checkpoint(self, rec: T.Record) -> None:
        """CHECKPOINT records (written every few seconds even when idle) create no table rows; the last
        chain value is kept for validation (``ReplayResult.last_checkpoint``)."""
        self.cnt["kind_CHECKPOINT"] += 1
        try:
            d = json.loads(rec.payload.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self.cnt["checkpoint_unparsed"] += 1
            return
        if isinstance(d, dict) and isinstance(d.get("chain"), str):
            self.last_checkpoint = {"rec_idx": rec.rec_idx, "chain": d["chain"], "wall_ns": rec.wall_ns}

    def _ws_ctl(self, rec: T.Record) -> None:
        """Control records: connect / disconnect / close_socket mark connection boundaries; collector_start
        and writer_recovered mean a new process (no socket continuity); sid_inferred is carried as a row;
        read_error and other ``*error`` names are rows; sent / ack / ping / pong / caffeinate are counted.
        Binary WebSocket frames are never WS_FRAME records, only WS_CTL metadata."""
        self.cnt["ws_ctl"] += 1
        try:
            d = _decode_json(rec.payload.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self.cnt["ws_ctl_unparsed"] += 1
            return
        name = ""
        if isinstance(d, dict):
            for k in ("ev", "event", "type"):
                if isinstance(d.get(k), str):
                    name = d[k]
                    break
        low = name.lower()
        self.cnt["ctl_" + low[:40]] += 1
        rest = {k: v for k, v in d.items() if k not in ("ev", "event", "type")} if isinstance(d, dict) else {}
        detail = _canon({"ctl": name, **rest})
        if low in _CTL_DISCONNECT or "disconnect" in low:
            self._qt("WS_DISCONNECT", None, detail)
            self._end_all("DISCONNECT")
        elif low in _CTL_RESTART:
            self._qt(_CTL_RESTART[low], None, detail)
            self._end_all("DISCONNECT")
        elif low == "sid_inferred":
            self._qt("WS_SID_INFERRED", None, detail)
        elif "connect" in low:
            self._new_connection(rec.conn_gen)
            self._qt("WS_CONNECT", None, detail)
        elif "error" in low:
            self._qt("WS_CTL_ERROR", None, detail)

    def _collector_quality(self, rec: T.Record) -> None:
        """Every QUALITY record is carried to ``quality_events`` whatever its name (unknown names, extra
        fields and even unparseable payloads included); only rows that name tickers of other games are
        left out of a game replay. Trust effects are limited to the explicit sets above."""
        try:
            d = _decode_json(rec.payload.decode("utf-8"))        # floats stay exact (Decimal)
        except (ValueError, UnicodeDecodeError):
            d = None
        if not isinstance(d, dict) or not isinstance(d.get("ev"), str):
            self.cnt["quality_unparsed"] += 1
            self._qt("UNPARSEABLE_QUALITY", None, canonical_json(
                {"bytes": len(rec.payload), "text": rec.payload.decode("utf-8", "replace")[:500]}), "collector")
            return
        ev = d["ev"]
        named = [d[k] for k in ("ticker", "market_ticker", "market") if isinstance(d.get(k), str)]
        listed = [t for k in ("tickers", "markets") if isinstance(d.get(k), list) for t in d[k] if isinstance(t, str)]
        mine = [t for t in named + listed if self._tracked(t)]
        if (named or listed) and not mine:
            self.cnt["quality_other_ticker"] += 1
            return
        ticker = next((t for t in named if self._tracked(t)), None)
        detail = {k: v for k, v in d.items() if k != "ev"}
        self._qt(ev, ticker, _canon(detail), "collector")
        self.cnt["q_collector"] += 1
        if ev == "DROPPED_BACKPRESSURE":
            self._drops.append((self.c_idx, _to_int(d.get("dropped"))))
        if ev in _DISCONNECT_EVS:
            self._end_all("DISCONNECT")
        elif ev in _CORRUPTION_EVS:
            targets = mine if mine else sorted(self.markets)
            for t in targets:
                m = self.markets.get(t)
                if m is not None:
                    self._end_gen(m, "CORRUPTION")

    # ------------------------------------------------------------------ WS frames
    def _ws_frame(self, rec: T.Record) -> None:
        conn = rec.conn_gen
        if conn != self.cur_conn:
            self._new_connection(conn)
        self.cnt["ws_frames"] += 1
        try:
            d = _decode_json(rec.payload.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            d = None
        if type(d) is not dict:
            self.cnt["frames_malformed"] += 1
            self._q("MALFORMED_FRAME", None, {"why": "frame is not a JSON object", "bytes": len(rec.payload)})
            return
        typ = d.get("type")
        if typ == "orderbook_delta":
            self._on_delta(d)
        elif typ == "orderbook_snapshot":
            self._on_snapshot(d)
        elif typ == "trade":
            self._on_trade(d)
        elif typ == "ticker":
            self._on_ticker(d)
        elif typ == "market_lifecycle_v2":
            self._on_lifecycle(d)
        elif typ == "ok":
            # an update_subscription reply consumes a sequence number on its sid (verified on the demo
            # exchange); it is sequenced like any frame on a known orderbook sid but creates no rows
            self.cnt["ws_ok"] += 1
            self._frame_seq(d, "ok", None)
        elif typ == "subscribed":
            self.cnt["ws_subscribed"] += 1
        elif typ == "error":
            self.cnt["ws_error"] += 1
            self._q("WS_ERROR", None, {"msg": json.loads(_canon(d.get("msg")))})
        elif typ == "unsubscribed":
            self.cnt["ws_unsubscribed"] += 1
            sid = d.get("sid")
            if type(sid) is not int and isinstance(d.get("msg"), dict):
                sid = d["msg"].get("sid")
            self._q("WS_UNSUBSCRIBED", None, {"sid": sid if type(sid) is int else None})
            if type(sid) is int:
                for t in sorted(self.markets):
                    m = self.markets[t]
                    if m.active and m.sid == sid and m.conn == conn:
                        self._end_gen(m, "DISCONNECT")
        else:
            self.cnt["unclassified_" + (typ if isinstance(typ, str) else "none")] += 1

    def _delta_row(self, m: _Market, sid: int, seq: int, msg: dict, side, price, dh, p_raw, d_raw,
                   applied: bool, reason, trust: str) -> None:
        g = m.gobj
        if g is not None:
            if applied:
                g.applied += 1
            else:
                g.rejected += 1
        self.b["deltas"].add(
            self.c_idx, m.ticker, m.gen, self.c_conn, sid, seq, self.c_wall, self.c_mono, self._inc,
            self._seg, _to_int(msg.get("ts_ms")), side, price, dh, p_raw, d_raw, applied, reason, trust)
        self.cnt["delta_applied" if applied else "delta_rejected"] += 1

    def _on_delta(self, d: dict) -> None:
        msg, sid, seq = d.get("msg"), d.get("sid"), d.get("seq")
        ticker = msg.get("market_ticker") if type(msg) is dict else None
        if type(msg) is not dict or type(sid) is not int or type(seq) is not int or type(ticker) is not str:
            self._malformed_book("orderbook_delta", d, msg, ticker)
            return
        conn = self.c_conn
        st, ss, expected = self._check_seq(conn, sid, seq)
        tracked = self._tracked(ticker)
        if st != "OK":
            self._seq_anomaly(st, ss, sid, seq, expected, "orderbook_delta", ticker)
        if not tracked:
            if st == "OK":
                self._ok(ss)
            return
        m = self._market(ticker)
        self._touch(m)
        ss.markets.add(ticker)
        side = msg.get("side") if type(msg.get("side")) is str else None
        p_raw, d_raw = _num_str(msg.get("price_dollars")), _num_str(msg.get("delta_fp"))
        if st == "DUP":
            self._delta_row(m, sid, seq, msg, side, None, None, p_raw, d_raw, False, "DUPLICATE",
                            TRUSTED if m.active else UNCERTAIN)
            return
        if st == "REORDER":
            self._delta_row(m, sid, seq, msg, side, None, None, p_raw, d_raw, False, "REORDER", UNCERTAIN)
            return
        if not m.active:
            if m.snap_conn != conn:
                reason = "DELTA_BEFORE_SNAPSHOT"
                if m.dbs_conn != conn:
                    m.dbs_conn = conn
                    self._q("DELTA_BEFORE_SNAPSHOT", ticker, {"sid": sid, "seq": seq})
            else:
                reason = "QUARANTINED"
            self._delta_row(m, sid, seq, msg, side, None, None, p_raw, d_raw, False, reason, UNCERTAIN)
            if st == "OK":
                self._ok(ss)
            return
        try:
            if side not in ("yes", "no") or p_raw is None or d_raw is None:
                raise ValueError("missing or invalid side/price/delta")
            price = parse_price(p_raw)
            dh = parse_qty(d_raw)
        except ValueError as exc:
            self._delta_row(m, sid, seq, msg, side, None, None, p_raw, d_raw, False, "MALFORMED", UNCERTAIN)
            self.cnt["frames_malformed"] += 1
            self._q("MALFORMED_FRAME", ticker, {"why": str(exc), "frame_type": "orderbook_delta", "seq": seq})
            self._end_gen(m, "CORRUPTION")
            return
        if not (m.yes if side == "yes" else m.no).apply(price, dh):
            self._delta_row(m, sid, seq, msg, side, price, dh, p_raw, d_raw, False, "NEGATIVE_QTY", UNCERTAIN)
            self._q("NEGATIVE_QTY", ticker, {"sid": sid, "seq": seq, "side": side, "price_e4": price,
                                              "delta_h": dh})
            self._end_gen(m, "CORRUPTION")
            return
        self._delta_row(m, sid, seq, msg, side, price, dh, p_raw, d_raw, True, None, TRUSTED)
        m.last_change_wall = self.c_wall
        self._emit_top(m, TRUSTED)
        self._ok(ss)

    def _malformed_book(self, ftype: str, d: dict, msg, ticker) -> None:
        self.cnt["frames_malformed"] += 1
        tk = ticker if type(ticker) is str else None
        if tk is not None and self._tracked(tk):
            m = self._market(tk)
            self._touch(m)
            if ftype == "orderbook_delta":
                sid = d.get("sid") if type(d.get("sid")) is int else -1
                seq = d.get("seq") if type(d.get("seq")) is int else -1
                m_ = msg if type(msg) is dict else {}
                self._delta_row(m, sid, seq, m_, m_.get("side") if type(m_.get("side")) is str else None,
                                None, None, _num_str(m_.get("price_dollars")), _num_str(m_.get("delta_fp")),
                                False, "MALFORMED", UNCERTAIN)
            self._q("MALFORMED_FRAME", tk, {"why": "missing sid/seq/msg fields", "frame_type": ftype})
            self._end_gen(m, "CORRUPTION")
        else:
            self._q("MALFORMED_FRAME", None, {"why": "missing sid/seq/msg/market_ticker", "frame_type": ftype})

    def _on_snapshot(self, d: dict) -> None:
        msg, sid, seq = d.get("msg"), d.get("sid"), d.get("seq")
        ticker = msg.get("market_ticker") if type(msg) is dict else None
        if type(msg) is not dict or type(sid) is not int or type(seq) is not int or type(ticker) is not str:
            self._malformed_book("orderbook_snapshot", d, msg, ticker)
            return
        conn = self.c_conn
        st, ss, expected = self._check_seq(conn, sid, seq)
        tracked = self._tracked(ticker)
        if st != "OK":
            self._seq_anomaly(st, ss, sid, seq, expected, "orderbook_snapshot", ticker)
        if not tracked:
            if st == "OK":
                self._ok(ss)
            return
        m = self._market(ticker)
        self._touch(m)
        ss.markets.add(ticker)
        if st in ("DUP", "REORDER"):
            return          # a repeated or late snapshot is never applied
        try:
            yes = _side_levels(msg, "yes_dollars_fp", "yes_dollars", "yes")
            no = _side_levels(msg, "no_dollars_fp", "no_dollars", "no")
        except ValueError as exc:
            self.cnt["frames_malformed"] += 1
            self._q("MALFORMED_FRAME", ticker, {"why": str(exc), "frame_type": "orderbook_snapshot", "seq": seq})
            self._end_gen(m, "CORRUPTION")
            return
        mismatch = False
        if m.active:
            new_yes = {p: q for p, q, _, _ in yes}
            new_no = {p: q for p, q, _, _ in no}
            mismatch = m.yes.q != new_yes or m.no.q != new_no
            if mismatch:
                self.cnt["snapshot_mismatch"] += 1
                self._q("SNAPSHOT_MISMATCH", ticker, {
                    "sid": sid, "seq": seq, "replay_levels": [len(m.yes.q), len(m.no.q)],
                    "snapshot_levels": [len(new_yes), len(new_no)]})
            self._end_gen(m, "NEW_SNAPSHOT", None if mismatch else (self.c_idx, self.c_wall), mismatch)
        if m.sid is not None and m.sid != sid:
            old = self.sids.get((m.conn, m.sid))
            if old is not None:
                old.markets.discard(ticker)
        reason = "SUBSCRIBE" if m.n_gens == 0 else "RESYNC"
        m.gen += 1
        m.n_gens += 1
        m.active = True
        m.sid, m.conn, m.snap_conn = sid, conn, conn
        m.yes.load(yes)
        m.no.load(no)
        m.last_change_wall = self.c_wall
        g = m.gobj = _Gen(ticker, m.gen, self.c_idx, self.c_wall, reason, conn, sid)
        self.gens.append(g)
        src_ts = _to_int(d.get("sending_ts_ms"))
        if src_ts is None:
            src_ts = _to_int(msg.get("sending_ts_ms"))
        if src_ts is None:
            src_ts = _to_int(msg.get("ts_ms"))
        snap = self.b["snapshots"]
        for side, levels in (("yes", yes), ("no", no)):
            for p, q, pr, qr in levels:
                snap.add(self.c_idx, ticker, m.gen, conn, sid, seq, self.c_wall, self.c_mono, self._inc,
                         self._seg, src_ts, side, p, q, pr, qr, reason)
        self.cnt["snapshots"] += 1
        self._emit_top(m, TRUSTED)
        self._ok(ss)

    # ------------------------------------------------------------------ trade / ticker / lifecycle
    def _frame_seq(self, d: dict, ftype: str, ticker):
        """Sequence rules for a non-orderbook frame (trade / ticker / lifecycle). Only a frame that carries
        sid+seq **on an orderbook sid** (one already established by orderbook_snapshot/delta frames of this
        connection) is sequenced; frames on their own channel sids are not. Returns (status, sid, seq)."""
        sid, seq = d.get("sid"), d.get("seq")
        if type(sid) is int and type(seq) is int and (self.c_conn, sid) in self.sids:
            st, ss, expected = self._check_seq(self.c_conn, sid, seq)
            if st != "OK":
                self._seq_anomaly(st, ss, sid, seq, expected, ftype, ticker)
            if type(ticker) is str and self._tracked(ticker):
                ss.markets.add(ticker)
            return st, sid, seq
        return "OK", sid if type(sid) is int else None, seq if type(seq) is int else None

    def _on_trade(self, d: dict) -> None:
        msg = d.get("msg")
        if type(msg) is not dict:
            self.cnt["frames_malformed"] += 1
            self._q("MALFORMED_FRAME", None, {"why": "trade without msg"})
            return
        ticker = msg.get("market_ticker")
        st, sid, seq = self._frame_seq(d, "trade", ticker)
        if type(ticker) is not str or not self._tracked(ticker):
            return
        m = self._market(ticker)
        self._touch(m)
        if st == "DUP":
            return
        row = self._trade_fields(msg, ticker)
        self.b["trades"].add(
            self.c_idx, 0, "ws", ticker, self.c_conn, sid, seq, self.c_wall, self.c_mono, self._inc,
            self._seg, *row)
        self.cnt["trades_ws"] += 1

    def _trade_fields(self, msg: dict, ticker: str):
        errs: list[str] = []

        def attempt(fn, *a):
            try:
                return fn(*a)
            except ValueError as exc:
                errs.append(str(exc))
                return None

        yes_p = attempt(_money_e4, msg, "yes_price_dollars", "yes_price")
        no_p = attempt(_money_e4, msg, "no_price_dollars", "no_price")
        cnt = attempt(_qty_h, msg, "count_fp", "count")
        ts = _to_int(msg.get("ts_ms"))
        if ts is None:
            s = _to_int(msg.get("ts"))
            ts = s * 1000 if s is not None else None
        if ts is None and isinstance(msg.get("created_time"), str):
            ts = _iso_to_ms(msg["created_time"])
        tid = msg.get("trade_id") if type(msg.get("trade_id")) is str else None
        taker = msg.get("taker_side") if type(msg.get("taker_side")) is str else None
        side = msg.get("side") if type(msg.get("side")) is str else None
        blk = msg.get("is_block_trade") if type(msg.get("is_block_trade")) is bool else None
        if errs:
            self.cnt["frames_malformed"] += 1
            self._q("MALFORMED_FRAME", ticker, {"why": "; ".join(errs), "frame_type": "trade",
                                                "action": "row kept with null fields"})
        return ts, tid, yes_p, no_p, cnt, taker, side, blk, _canon(msg)

    def _on_ticker(self, d: dict) -> None:
        msg = d.get("msg")
        if type(msg) is not dict:
            self.cnt["frames_malformed"] += 1
            self._q("MALFORMED_FRAME", None, {"why": "ticker without msg"})
            return
        ticker = msg.get("market_ticker")
        st, sid, seq = self._frame_seq(d, "ticker", ticker)
        if type(ticker) is not str or not self._tracked(ticker):
            return
        m = self._market(ticker)
        self._touch(m)
        if st == "DUP":
            return
        errs: list[str] = []

        def attempt(fn, *a):
            try:
                return fn(*a)
            except ValueError as exc:
                errs.append(str(exc))
                return None

        ts = _to_int(msg.get("ts_ms"))
        if ts is None:
            s = _to_int(msg.get("ts"))
            ts = s * 1000 if s is not None else None
        row = (attempt(_money_e4, msg, "price_dollars", "price"),
               attempt(_money_e4, msg, "yes_bid_dollars", "yes_bid"),
               attempt(_money_e4, msg, "yes_ask_dollars", "yes_ask"),
               attempt(_qty_h, msg, "volume_fp", "volume"),
               attempt(_qty_h, msg, "open_interest_fp", "open_interest"))
        if errs:
            self.cnt["frames_malformed"] += 1
            self._q("MALFORMED_FRAME", ticker, {"why": "; ".join(errs), "frame_type": "ticker",
                                                "action": "row kept with null fields"})
        self.b["ticker_updates"].add(
            self.c_idx, ticker, self.c_conn, sid, self.c_wall, self.c_mono, self._inc, self._seg, ts, *row,
            _canon(msg))
        self.cnt["ticker_updates"] += 1

    def _on_lifecycle(self, d: dict) -> None:
        msg = d.get("msg")
        if type(msg) is not dict:
            self.cnt["frames_malformed"] += 1
            self._q("MALFORMED_FRAME", None, {"why": "lifecycle without msg"})
            return
        ticker = msg.get("market_ticker")
        st, _, _ = self._frame_seq(d, "market_lifecycle_v2", ticker)
        if type(ticker) is not str or not self._tracked(ticker):
            return
        m = self._market(ticker)
        self._touch(m)
        if st == "DUP":
            return
        et = msg.get("event_type")
        if type(et) is not str:
            et = msg.get("type") if type(msg.get("type")) is str else ""
        st = msg.get("status") if type(msg.get("status")) is str else None
        res = msg.get("result") if type(msg.get("result")) is str else None
        self.b["status"].add(self.c_idx, 0, ticker, "ws_lifecycle", self.c_conn, self.c_wall, self.c_mono,
                             self._inc, self._seg, et, st, res, _canon(msg))
        self.cnt["status_ws"] += 1

    # ------------------------------------------------------------------ REST
    def _http(self, rec: T.Record) -> None:
        self.cnt["http_resp"] += 1
        try:
            meta, body = T.parse_http_resp(rec.payload)
        except Exception:  # noqa: BLE001 - any decode failure is a malformed record
            self.cnt["http_malformed"] += 1
            self._q("MALFORMED_FRAME", None, {"why": "unparseable HTTP_RESP payload"})
            return
        if not isinstance(meta, dict):
            self.cnt["http_malformed"] += 1
            return
        url = meta.get("url") if isinstance(meta.get("url"), str) else ""
        status = meta.get("status") if type(meta.get("status")) is int else 0
        sp = urlsplit(url)
        path = sp.path
        recv = _to_int(meta.get("resp_recv_wall_ns"))
        recv = self.c_wall if recv is None else recv
        start = _to_int(meta.get("req_start_wall_ns"))
        m1 = _ROUTE_ORDERBOOK.search(path)
        if m1:
            self._rest_orderbook(m1.group(1), status, start, recv, body)
            return
        if status != 200:
            self.cnt["http_non200"] += 1
            return
        if _ROUTE_TRADES.search(path):
            self._rest_trades(body)
        elif _ROUTE_MARKETS.search(path):
            self._rest_markets(body)
        else:
            m2 = _ROUTE_MARKET.search(path)
            if m2 and m2.group(1) != "trades":
                self._rest_markets(body)
            else:
                self.cnt["http_other"] += 1

    @staticmethod
    def _decode(body: bytes):
        try:
            return _DEC.decode(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None

    def _rest_orderbook(self, ticker: str, status: int, start, recv: int, body: bytes) -> None:
        if not self._tracked(ticker):
            return
        m = self._market(ticker)
        self._touch(m)
        sha = hashlib.sha256(body).hexdigest()
        self.cnt["rest_books"] += 1
        parsed = None
        if status == 200:
            d = self._decode(body)
            if isinstance(d, dict):
                try:
                    parsed = self._rest_levels(d)
                except ValueError as exc:
                    self._q("MALFORMED_FRAME", ticker, {"why": str(exc), "frame_type": "rest_orderbook"})
        if parsed is None:
            self.b["rest_books"].add(self.c_idx, ticker, start, recv, status, False, None, None, None, None,
                                     None, None, sha, None)
            return
        yes, no = parsed
        yq = {p: q for p, q, _, _ in yes}
        nq = {p: q for p, q, _, _ in no}
        bb = max(yq) if yq else None
        bq = yq[bb] if yq else None
        nb = max(nq) if nq else None
        ba = ONE_DOLLAR_E4 - nb if nb is not None else None
        aq = nq[nb] if nq else None
        matches = None
        if m.active:
            rb, rbq, _, _ = m.yes.top()
            rn, raq, _, _ = m.no.top()
            ra = ONE_DOLLAR_E4 - rn if rn is not None else None
            matches = (rb, rbq, ra, raq) == (bb, bq, ba, aq)
            if not matches:
                changed = start is not None and m.last_change_wall >= start
                self._q("REST_RECONCILE_MISMATCH", ticker, {
                    "replay": {"best_bid_e4": rb, "bid_qty_h": rbq, "best_ask_e4": ra, "ask_qty_h": raq},
                    "rest": {"best_bid_e4": bb, "bid_qty_h": bq, "best_ask_e4": ba, "ask_qty_h": aq},
                    "req_start_wall_ns": start, "resp_recv_wall_ns": recv,
                    "replayed_book_changed_during_request": changed,
                    "explanation": ("replayed book changed while the request was in flight; the "
                                    "difference is not a defect" if changed else
                                    "replayed book did not change during the request: possible defect "
                                    "(or WS delivery lag beyond the request window)")})
        self.b["rest_books"].add(self.c_idx, ticker, start, recv, status, True, bb, bq, ba, aq, len(yes),
                                 len(no), sha, matches)

    @staticmethod
    def _rest_levels(d: dict):
        ofp = d.get("orderbook_fp")
        if isinstance(ofp, dict) and ("yes_dollars" in ofp or "no_dollars" in ofp):
            return _parse_levels(ofp.get("yes_dollars"), "dollars"), _parse_levels(ofp.get("no_dollars"), "dollars")
        ob = d.get("orderbook")
        if isinstance(ob, dict):
            if "yes_dollars" in ob or "no_dollars" in ob:
                return _parse_levels(ob.get("yes_dollars"), "dollars"), _parse_levels(ob.get("no_dollars"), "dollars")
            if "yes" in ob or "no" in ob:
                return _parse_levels(ob.get("yes"), "cents"), _parse_levels(ob.get("no"), "cents")
        return None

    def _rest_trades(self, body: bytes) -> None:
        d = self._decode(body)
        trades = d.get("trades") if isinstance(d, dict) else None
        if not isinstance(trades, list):
            self.cnt["http_other"] += 1
            return
        for i, t in enumerate(trades):
            if not isinstance(t, dict):
                continue
            ticker = t.get("ticker") if type(t.get("ticker")) is str else t.get("market_ticker")
            if type(ticker) is not str or not self._tracked(ticker):
                continue
            tid = t.get("trade_id") if type(t.get("trade_id")) is str else None
            if tid is not None:
                if (ticker, tid) in self.rest_seen:
                    self.cnt["rest_trades_deduped"] += 1
                    continue
                self.rest_seen.add((ticker, tid))
            m = self._market(ticker)
            self._touch(m)
            row = self._trade_fields(t, ticker)
            self.b["trades"].add(self.c_idx, i, "rest", ticker, self.c_conn, None, None, self.c_wall,
                                 self.c_mono, self._inc, self._seg, *row)
            self.cnt["trades_rest"] += 1

    def _rest_markets(self, body: bytes) -> None:
        d = self._decode(body)
        if not isinstance(d, dict):
            self.cnt["http_other"] += 1
            return
        items = d.get("markets") if isinstance(d.get("markets"), list) else [d.get("market")]
        n = 0
        for i, mk in enumerate(items):
            if not isinstance(mk, dict) or type(mk.get("ticker")) is not str:
                continue
            ticker = mk["ticker"]
            if not self._tracked(ticker):
                continue
            m = self._market(ticker)
            self._touch(m)
            st = mk.get("status") if type(mk.get("status")) is str else None
            res = mk.get("result") if type(mk.get("result")) is str else None
            self.b["status"].add(self.c_idx, n, ticker, "rest_market", self.c_conn, self.c_wall, self.c_mono,
                                 self._inc, self._seg, "rest_poll", st, res,
                                 _canon({k: mk.get(k) for k in ("ticker", "status", "result", "close_time",
                                                                 "expiration_time", "settlement_ts")
                                         if k in mk}))
            n += 1
            self.cnt["status_rest"] += 1

    # ------------------------------------------------------------------ finish
    def _explain_gaps(self) -> None:
        """Label each SEQ_GAP row that has a collector DROPPED_BACKPRESSURE record within
        ``DROP_EXPLAIN_WINDOW`` records (before or after: the collector may write the drop record on
        either side of the next frame) with ``explained_by``; the generation it ended keeps
        ``GAP_CONTAINING`` and gets ``end_explained_by``. A drop is an explanation, not a repair."""
        if not self._gap_rows or not self._drops:
            return
        qb = self.b["quality_events"]
        det = qb.cols[qb.tdef.names.index("detail_json")]
        explained_recs: set[int] = set()
        for ri in self._gap_rows:
            rec = qb.cols[0][ri]
            best = min(self._drops, key=lambda x: (abs(x[0] - rec), x[0]))
            if abs(best[0] - rec) > DROP_EXPLAIN_WINDOW:
                continue
            d = json.loads(det[ri])
            d.update({"explained_by": "DROPPED_BACKPRESSURE", "drop_rec_idx": best[0], "dropped": best[1]})
            det[ri] = canonical_json(d)
            explained_recs.add(rec)
            self.cnt["seq_gap_explained_by_drop"] += 1
        for g in self.gens:
            if g.seq_gap and g.end_reason == "GAP" and g.end_rec in explained_recs:
                g.explained = "DROPPED_BACKPRESSURE"

    def finish(self) -> ReplayResult:
        for t in sorted(self.markets):
            m = self.markets[t]
            if m.active:
                self._end_gen(m, "END_OF_DATA")
        self._explain_gaps()
        gb = TB.Builder(TB.BOOK_GENERATIONS)
        for g in self.gens:
            gb.add(g.ticker, g.gen, g.start_rec, g.end_rec, g.start_reason, g.end_reason, g.comp, g.applied,
                   g.rejected, g.start_wall, g.end_wall, g.conn, g.sid, g.ver_rec, g.ver_wall, g.explained)
        tables: dict[str, pa.Table] = {}
        for name in TB.REPLAY_TABLE_NAMES:
            b = gb if name == "book_generations" else self.b[name]
            tables[name] = TB.sort_table(name, b.to_arrow())
        per_ticker = {
            t: {"first_rec_idx": m.first_rec, "last_rec_idx": m.last_rec, "first_wall_ns": m.first_wall,
                "last_wall_ns": m.last_wall, "n_frames": m.n_frames, "n_generations": m.n_gens}
            for t, m in sorted(self.markets.items())
        }
        return ReplayResult(tables, dict(self.cnt), REPLAY_ALGO_VERSION, self.first_idx, self.last_idx,
                            per_ticker, self.last_checkpoint)


def replay(records: Iterable, tickers: Iterable[str] | None = None) -> ReplayResult:
    """Replay ``records`` (``(Header, Record)`` pairs as yielded by ``tape.iter_records``, or bare
    ``Record`` objects) for ``tickers`` (None = every market). See the module docstring about sids."""
    r = Replayer(tickers)
    for item in records:
        if isinstance(item, tuple):
            hdr, rec = item
        else:
            hdr, rec = None, item
        r.feed(hdr, rec)
    return r.finish()
