"""Shadow FIRST77-83 first-touch detector, virtual-maker fill classifier, latency counterfactuals and wick
support, derived from a compacted game (``compact.load_game_tables``). RESEARCH ONLY.

Nothing here submits, amends or cancels an order and nothing here knows how to: a virtual maker intent is a
RECORD, computed from public data after the fact. Semantics are in ``schemas/shadow_v1.md``; everything is
integer (prices ``*_e4``, quantities ``*_h``, centicents, nanoseconds), nothing is interpolated, and a
result that depends on missing or untrusted data says so (``UNDETERMINED``, ``first_touch_certainty``,
``ordering_ambiguous``) instead of guessing.

Time base. Events are ordered by tape ``rec_idx`` (receive order). Time arithmetic uses an "effective"
wall clock: the receive wall time made monotone with a running maximum over the game's data records, so a
wall-clock step backwards can never reorder history. ESPN rows join on their own receive wall time.
"""

from __future__ import annotations

import hashlib
import json
import time
from array import array
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc

from momento_archive import tables as TB
from momento_archive.compact import game_dir, load_game_tables, parse_iso_ns, read_compact_json
from momento_archive.parquet_io import atomic_write_json, canonical_json, content_hash, sha256_file, write_parquet
from momento_archive.shadow_tables import (
    FIRST_TOUCH_EVENTS, LATENCY_COUNTERFACTUALS, SHADOW_ALGO_VERSION, SHADOW_SUBDIR, SHADOW_TABLE_NAMES,
    VIRTUAL_MAKER, WICK_SUPPORT,
)

THRESHOLDS = (77, 78, 79, 80, 81, 82, 83)
DEF_BID, DEF_MID = "BID_GE_T", "MID_GE_T"
DEFINITIONS = (DEF_BID, DEF_MID)

LANE_NBA_Q2, LANE_NBA_Q3 = "NBA_Q2", "NBA_Q3"
LANE_NCAAB_H1, LANE_NCAAB_H2 = "NCAAB_H1_SECOND_TEN", "NCAAB_H2_FIRST_TEN"
LANE_OUTSIDE, LANE_UNKNOWN_CLOCK, LANE_UNKNOWN_SPORT = "OUTSIDE", "UNKNOWN_CLOCK", "UNKNOWN_SPORT"

ROW_FIRST_TOUCH, ROW_UNVERIFIED = "FIRST_TOUCH", "UNVERIFIED_CANDIDATE"
OBS_BOOK, OBS_STATE = "BOOK_UPDATE", "STATE_UPDATE"

CERTAIN = "CERTAIN"
UNC_GAP = "UNCERTAIN_GAP_BEFORE_TOUCH"
UNC_NO_PREGAME = "UNCERTAIN_NO_PREGAME_BOOK"
UNC_STATE = "UNCERTAIN_STATE_UNVERIFIED"

STATE_FRESH_MS = 60_000                      # an ESPN state older than this at the observation is "stale"
NON_PLAY_STATUS_NAMES = frozenset({"STATUS_HALFTIME"})                 # status 'in' but nobody is playing
PERIOD_END_STATUS_NAMES = frozenset({"STATUS_END_PERIOD", "STATUS_HALFTIME", "STATUS_END_OF_REGULATION"})

CLASS_CERTAIN, CLASS_HIGH, CLASS_POSSIBLE = "CERTAIN_FILL", "HIGH_CONFIDENCE_FILL", "POSSIBLY_FILLED"
CLASS_NOT, CLASS_UNDET, CLASS_CROSS = "DEFINITELY_NOT_FILLED", "UNDETERMINED", "WOULD_CROSS"
FILL_CLASSES = (CLASS_CERTAIN, CLASS_HIGH, CLASS_POSSIBLE, CLASS_NOT, CLASS_UNDET, CLASS_CROSS)

BOUND_OPT, BOUND_CENTRAL, BOUND_CONS = "OPTIMISTIC", "CENTRAL", "CONSERVATIVE"
BOUNDS = (BOUND_OPT, BOUND_CENTRAL, BOUND_CONS)

DEFAULT_LATENCIES_MS = (0, 50, 250, 1000)
COUNTERFACTUAL_LATENCIES_MS = (0, 10, 25, 50, 100, 250, 500, 1000)
AMBIGUITY_MS = 250
MAX_LIFE_MS = 150 * 60 * 1000
EXPIRY_MID2_E4 = 17000                       # best-bid/mid >= 85 cents: mid2 = bid + ask >= 170 cents
RUNAWAY_E4 = 300                             # 3 cents above the order price
ONE_E4 = 10_000
NS_MS = 1_000_000
NS_MIN = 60 * 1_000_000_000
INF = 1 << 62
BIG = 1 << 40

# Quality rows (replay or collector) that mean frames of the trade/book channels may have been lost.
TRADE_LOSS_EVS = frozenset({
    "WS_DISCONNECT", "CONN_GEN_CHANGE", "INCARNATION_CHANGE", "PROCESS_RESTART", "COLLECTOR_START",
    "WRITER_RECOVERED", "UNSEALED_RECOVERED", "TORN_TAIL_TRUNCATED", "TORN_TAIL_UNRECOVERED",
    "SEGMENT_CORRUPT", "REC_IDX_HOLE", "DROPPED_BACKPRESSURE", "HOST_SLEEP_GAP", "STALE_FEED", "WS_ERROR",
    "WS_CTL_ERROR", "SEQ_GAP", "SEQ_REORDER", "WS_UNSUBSCRIBED", "BOOK_CORRUPTION", "MARKET_QUARANTINE",
    "WS_RECONNECT", "RESYNC_REQUESTED", "NOT_JSON",
})
# A malformed frame that names no market may have been a trade frame of this game: also loss evidence.
TRADE_LOSS_IF_TICKERLESS = frozenset({"MALFORMED_FRAME"})
MARKET_END_EVENTS = frozenset({"determined", "settled"})
MARKET_END_STATUSES = frozenset({"closed", "determined", "settled", "finalized"})


# =============================================================================== fees


class FeeError(ValueError):
    """Fee type not modelled / invalid price (mirrors ``FeeError`` in strategies/nba/src/fees.rs)."""


@dataclass(frozen=True)
class FeeModel:
    """KXNBAGAME: ``quadratic_with_maker_fees``, multiplier 1 (verified, research/vital/bots/nba-001/FEES.md).
    NCAAB series fee types / multipliers are NOT verified; the same model is applied and labelled as such."""

    fee_type: str = "quadratic_with_maker_fees"
    multiplier_milli: int = 1000
    precision: str = "CENTICENT"           # CENTICENT ($0.0001, direct member) | CENT ($0.01)


NBA_FEES = FeeModel()


def _coefficient(fee_type: str, liquidity: str) -> tuple[int, int]:
    """(num, den): 0.07 = 7/100, 0.0175 = 7/400, 0 = 0/1. Port of ``FeeModel::coefficient``."""
    if fee_type in ("quadratic", "quadratic_with_maker_fees") and liquidity == "TAKER":
        return 7, 100
    if fee_type == "quadratic_with_maker_fees" and liquidity == "MAKER":
        return 7, 400
    if fee_type == "quadratic" and liquidity == "MAKER":
        return 0, 1
    raise FeeError("unsupported fee type / liquidity")


def order_fee_centicents(liquidity: str, qty: int, price_cents: int, model: FeeModel = NBA_FEES) -> int:
    """Faithful port of ``FeeModel::order_fee_centicents`` (strategies/nba/src/fees.rs:155-181).

    ``centicents = ceil(coef * M * C * p * (100 - p))`` with ``coef`` 7/100 (taker) or 7/400 (maker),
    ``M`` the series multiplier in thousandths, ``C`` whole contracts, ``p`` whole cents in 1..=99; the
    rounding is applied once to the order total; ``CENT`` precision rounds up to whole cents. Integer
    arithmetic only. The float ``maker_fee_cents`` of research/first_touch_shadow is NOT used.
    """
    if not 1 <= price_cents <= 99 or model.multiplier_milli < 0:
        raise FeeError("invalid price")
    num, den = _coefficient(model.fee_type, liquidity)
    numerator = num * model.multiplier_milli * qty * price_cents * (100 - price_cents)
    denominator = den * 1000
    cc = (numerator + denominator - 1) // denominator
    if model.precision == "CENT":
        cc = (cc + 99) // 100 * 100
    return cc


def order_fee_centicents_h(liquidity: str, qty_h: int, price_e4: int, model: FeeModel = NBA_FEES) -> int:
    """The same formula for fractional quantity (hundredths) and a price in e4, exact rational arithmetic:
    ``ceil(num * M * qty_h * price_e4 * (10000 - price_e4) / (den * 1000 * 100 * 10000))``. For whole
    contracts at whole cents it equals ``order_fee_centicents`` (tested). How the venue rounds a
    FRACTIONAL fill is UNVERIFIED; the whole-contract case is the verified one."""
    if not 1 <= price_e4 <= ONE_E4 - 1 or model.multiplier_milli < 0 or qty_h < 0:
        raise FeeError("invalid price or quantity")
    num, den = _coefficient(model.fee_type, liquidity)
    numerator = num * model.multiplier_milli * qty_h * price_e4 * (ONE_E4 - price_e4)
    denominator = den * 1000 * 100 * ONE_E4
    cc = (numerator + denominator - 1) // denominator
    if model.precision == "CENT":
        cc = (cc + 99) // 100 * 100
    return cc


def maker_fee_cc(qty_h: int, price_e4: int, model: FeeModel = NBA_FEES) -> int:
    return order_fee_centicents_h("MAKER", qty_h, price_e4, model)


# =============================================================================== trade prints

PRINT_QUALIFYING = "QUALIFYING"            # taker bought NO = sold YES: hits resting YES bids
PRINT_TAKER_YES = "TAKER_BOUGHT_YES"       # lifts YES asks: never fills a resting YES bid
PRINT_BLOCK = "BLOCK_EXCLUDED"
PRINT_UNKNOWN = "UNKNOWN"


def _side(v) -> str | None:
    if not isinstance(v, str):
        return None
    v = v.strip().lower()
    return v if v in ("yes", "no") else None


def qualifying_side(trade_row) -> bool | None:
    """True when the print is one a resting YES bid can be filled by (the taker bought NO, ie sold YES),
    False when the taker bought YES, None when it cannot be told (not qualifying, and counted).

    ``taker_side`` is authoritative (``'no'`` qualifies). The raw message's ``taker_outcome_side`` (present
    on current Kalshi trades) is used only when ``taker_side`` is absent, and a disagreement between the two
    makes the print unknown. ``side_raw`` (the raw ``side`` field) is carried but never decides: its meaning
    on a trade frame is unverified. A row whose ``yes_price_e4 + no_price_e4`` is not 10000 is unknown. Block
    trades are excluded by ``classify_print``, not here.
    """
    cand = _side(trade_row.get("taker_side"))
    raw = trade_row.get("raw_msg_json")
    outcome = None
    if isinstance(raw, str) and "taker_outcome_side" in raw:
        try:
            outcome = _side(json.loads(raw).get("taker_outcome_side"))
        except (ValueError, AttributeError):
            outcome = None
    if cand is None:
        cand = outcome
    elif outcome is not None and outcome != cand:
        return None
    y, n = trade_row.get("yes_price_e4"), trade_row.get("no_price_e4")
    if y is not None and n is not None and y + n != ONE_E4:
        return None
    return None if cand is None else cand == "no"


def print_yes_price_e4(trade_row) -> int | None:
    y, n = trade_row.get("yes_price_e4"), trade_row.get("no_price_e4")
    if y is not None:
        return y
    return None if n is None else ONE_E4 - n


def classify_print(trade_row) -> str:
    """PRINT_QUALIFYING / PRINT_TAKER_YES / PRINT_BLOCK / PRINT_UNKNOWN for one ``trades`` row."""
    if trade_row.get("is_block_trade") is True:
        return PRINT_BLOCK
    q = qualifying_side(trade_row)
    if q is None:
        return PRINT_UNKNOWN
    if not q:
        return PRINT_TAKER_YES
    cnt = trade_row.get("count_h")
    if print_yes_price_e4(trade_row) is None or cnt is None:
        return PRINT_UNKNOWN
    return PRINT_QUALIFYING if cnt > 0 else PRINT_TAKER_YES


# =============================================================================== lanes


def lane_for(sport: str | None, period: int | None, clock_ms: int | None) -> str:
    """Lane of an in-game observation (apps/nba-001/src/v1 ``LaneWindow::contains`` /
    strategies/nba/src/live_v1.rs:113-121, research/first78_live_v1_backtest/backtest.py ``lane_for``).
    Clock is milliseconds remaining in the period. A touch outside every lane is ``OUTSIDE`` (it still
    consumes the latch); an unknown clock or sport is labelled, never forced into a lane."""
    if sport not in ("NBA", "NCAAB"):
        return LANE_UNKNOWN_SPORT
    if period is None or clock_ms is None:
        return LANE_UNKNOWN_CLOCK
    if sport == "NBA":
        if period == 2 and 0 < clock_ms <= 720_000:
            return LANE_NBA_Q2
        if period == 3 and clock_ms <= 720_000:
            return LANE_NBA_Q3
        return LANE_OUTSIDE
    if period == 1 and 0 < clock_ms <= 600_000:
        return LANE_NCAAB_H1
    if period == 2 and 600_000 <= clock_ms <= 1_200_000:
        return LANE_NCAAB_H2
    return LANE_OUTSIDE


# =============================================================================== small array helpers


def _arr(col, typecode: str = "q", null: int = -1) -> array:
    """Arrow column -> ``array.array`` (zero numpy). Nulls become ``null``."""
    if isinstance(col, pa.ChunkedArray):
        if col.num_chunks == 0:
            return array(typecode)
        col = col.combine_chunks()
    if len(col) == 0:
        return array(typecode)
    target = pa.int64() if typecode == "q" else pa.uint8()
    if col.type != target:
        col = pc.cast(col, target)
    if col.null_count:
        col = pc.fill_null(col, null)
    width = 8 if typecode == "q" else 1
    out = array(typecode)
    out.frombytes(memoryview(col.buffers()[1])[col.offset * width:(col.offset + len(col)) * width])
    return out


def _tbl(tables: dict, name: str) -> pa.Table:
    t = tables.get(name)
    return t if t is not None else TB.empty_table(name)


BLOCK = 256


def _blockmax(a: array) -> list:
    return [max(a[i:i + BLOCK]) for i in range(0, len(a), BLOCK)]


def _first_ge(a: array, bmax: list, start: int, end: int, thr: int) -> int:
    """Smallest index in [start, end) with ``a[i] >= thr`` or -1 (block skipping, pure Python)."""
    i = max(start, 0)
    end = min(end, len(a))
    while i < end and i % BLOCK:
        if a[i] >= thr:
            return i
        i += 1
    while i < end:
        if i + BLOCK <= end and bmax[i // BLOCK] < thr:
            i += BLOCK
            continue
        stop = min(i + BLOCK, end)
        while i < stop:
            if a[i] >= thr:
                return i
            i += 1
    return -1


def _ms(ns: int) -> int:
    return ns // NS_MS


def _clamp(v: int, hi: int) -> int:
    return 0 if v < 0 else (hi if v > hi else v)


def central_credit(unexplained_h: int) -> int:
    """Cancels credited ahead of us by the CENTRAL bound: the midpoint of CONSERVATIVE (0) and OPTIMISTIC (all)."""
    return unexplained_h // 2


# =============================================================================== ESPN state index


@dataclass(frozen=True, slots=True)
class _S:
    wall: int
    state: str | None
    name: str | None
    period: int | None
    clock_ms: int | None
    home: int | None
    away: int | None
    completed: bool


def _norm_state(r) -> _S | None:
    """``StateRow`` (espn.py) or a dict with the ``espn_state`` table columns -> ``_S`` (None if no wall time)."""
    g = r.get if isinstance(r, dict) else (lambda k: getattr(r, k, None))
    wall = g("recv_wall_ns")
    if wall is None:
        return None
    cm = g("clock_ms")
    if cm is None:
        cs = g("clock_s")
        cm = None if cs is None else int(round(float(cs) * 1000))
    st = g("status_state")
    return _S(int(wall), st.lower() if isinstance(st, str) else None, g("status_name"), g("period"), cm,
              g("home_score"), g("away_score"), bool(g("completed")))


def espn_fingerprint(states) -> str:
    rows = [(s.wall, s.state, s.name, s.period, s.clock_ms, s.home, s.away, s.completed)
            for s in sorted((x for x in (_norm_state(r) for r in states) if x), key=lambda s: s.wall)]
    return hashlib.sha256(canonical_json(rows).encode()).hexdigest()


class _Espn:
    def __init__(self, states, sched_ns: int | None):
        self.rows = sorted((x for x in (_norm_state(r) for r in (states or ())) if x), key=lambda s: s.wall)
        self.keys = [s.wall for s in self.rows]
        self.sched = sched_ns

    @staticmethod
    def counts(s: _S) -> bool:
        """In-game observation window: state 'in', not halftime, not completed."""
        return s.state == "in" and s.name not in NON_PLAY_STATUS_NAMES and not s.completed

    def asof(self, t: int):
        i = bisect_right(self.keys, t)
        return (None, None) if i == 0 else (self.rows[i - 1], t - self.keys[i - 1])

    def gate(self, t: int, fresh_ns: int):
        """('VERIFIED' | 'UNVERIFIED' | 'NOT_COUNTED', row, age). Pregame, halftime and post-game never count;
        a missing or stale state cannot verify an in-game observation (reported, never latches)."""
        row, age = self.asof(t)
        if row is None:
            return ("NOT_COUNTED" if self.sched is not None and t < self.sched else "UNVERIFIED"), None, None
        if age <= fresh_ns:
            if self.counts(row):
                return "VERIFIED", row, age
            if row.state in ("pre", "post") or row.name in NON_PLAY_STATUS_NAMES or row.completed:
                return "NOT_COUNTED", row, age
            return "UNVERIFIED", row, age
        if row.state == "post" or row.completed or (self.sched is not None and t < self.sched):
            return "NOT_COUNTED", row, age
        return "UNVERIFIED", row, age

    def ingame_start(self) -> int | None:
        for s in self.rows:
            if self.counts(s):
                return s.wall
        return None

    def period_end_after(self, t: int, period: int | None):
        """First state at or after the one in force at ``t`` that ends the period/half (period change, period-end
        or halftime status) or the game. ``(wall, 'LANE_END' | 'GAME_END')`` or None. ESPN polls every few
        seconds, so the end is detected up to one poll late."""
        i = max(bisect_right(self.keys, t) - 1, 0)
        for s in self.rows[i:]:
            if s.state == "post" or s.completed:
                return max(s.wall, t), "GAME_END"
            if s.name in PERIOD_END_STATUS_NAMES or (period is not None and s.period is not None and s.period != period):
                return max(s.wall, t), "LANE_END"
        return None


# =============================================================================== book generations coverage


class _Cov:
    """Merged proven-coverage intervals of one ticker in rec_idx space: ``[start_rec, frontier_rec, end_rec]``.
    A generation is proven from its snapshot to ``verified_rec_idx`` (to the end of the data for
    ``END_OF_DATA``); consecutive generations join only when the next one starts at or before the previous
    frontier (a matching ``NEW_SNAPSHOT``). ``end_rec`` is the record where the interval's last generation was
    ended (a gap, a disconnect...): events received before it are real even if later than the frontier."""

    def __init__(self, gens: list[tuple[int, int, int, str]]):
        self.merged: list[list[int]] = []
        for start, ver, end_rec, reason in gens:
            end = INF if reason == "END_OF_DATA" else ver
            last = INF if reason == "END_OF_DATA" else end_rec
            if self.merged and start <= self.merged[-1][1]:
                self.merged[-1][1] = max(self.merged[-1][1], end)
                self.merged[-1][2] = last
            else:
                self.merged.append([start, max(end, start), last])

    def containing(self, rec: int):
        for m in self.merged:
            if m[0] <= rec <= m[1]:
                return m
        return None


# =============================================================================== per-ticker book arrays


class _Book:
    """Top-of-book rows of one ticker as arrays, with the keys the scans need."""

    def __init__(self, t: pa.Table, gd: "_GameData"):
        self.t = t
        self.n = t.num_rows
        self.rec = _arr(t["rec_idx"])
        self.eff = gd.eff_of_recs(self.rec)
        ok = pc.equal(t["trust"], "TRUSTED")
        self.ok = _arr(pc.cast(ok, pa.uint8()), "B")
        bid = pc.cast(t["best_bid_e4"], pa.int64())
        mid2 = pc.cast(t["mid2_e4"], pa.int64())
        self.bid = _arr(bid)
        self.ask = _arr(t["best_ask_e4"])
        self.bidq = _arr(t["bid_qty_h"])
        self.mid2 = _arr(mid2)
        has_bid = pc.and_(ok, pc.is_valid(bid))
        self.bidhi = _arr(pc.if_else(has_bid, bid, pa.scalar(-1, pa.int64())))     # bid if trusted else -1
        self.bidlo = _arr(pc.if_else(has_bid, bid, pa.scalar(BIG, pa.int64())))    # bid if trusted else BIG
        twice = pc.multiply(pc.fill_null(bid, -1), 2)
        self.expk = _arr(pc.if_else(ok, pc.max_element_wise(twice, pc.fill_null(mid2, -1)),
                                    pa.scalar(-1, pa.int64())))                    # max(2*bid, mid2), trusted
        self._bm_exp = _blockmax(self.expk)
        self._bm_hi = _blockmax(self.bidhi)
        self._bm_lo = None

    def row_at(self, rec: int) -> int:
        """Index of the last row with rec_idx <= rec, or -1."""
        return bisect_right(self.rec, rec) - 1

    def row_at_wall(self, wall: int) -> int:
        return bisect_right(self.eff, wall) - 1

    def first_expiry(self, start: int, mid2_e4: int) -> int:
        return _first_ge(self.expk, self._bm_exp, start, self.n, mid2_e4)

    def first_bid_ge(self, start: int, end: int, thr: int) -> int:
        """First index in [start, end) of a TRUSTED state whose best bid is >= ``thr``."""
        return _first_ge(self.bidhi, self._bm_hi, start, end, thr)

    def first_stop(self, start: int, end: int, limit: int) -> int:
        """First index in [start, end) whose state is untrusted, bidless (both are BIG in ``bidlo``) or bids
        above ``limit``."""
        if self._bm_lo is None:
            self._bm_lo = _blockmax(self.bidlo)
        return _first_ge(self.bidlo, self._bm_lo, start, end, limit + 1)

    def row(self, i: int) -> dict:
        return self.t.slice(i, 1).to_pylist()[0]


class _Level:
    """Displayed YES-bid quantity at one price over time, rebuilt from snapshots + applied deltas."""

    def __init__(self, ticker: str, price_e4: int, gd: "_GameData"):
        gens = gd.gens_by_ticker.get(ticker, [])
        snap = gd.t["snapshots"]
        dl = gd.t["deltas"]
        ev: list[tuple[int, int, int]] = []              # (rec, kind 0=set 1=add, value)
        self.known = bool(gens)
        sq: dict[int, int] = {}
        if snap.num_rows:
            m = pc.and_(pc.and_(pc.equal(snap["ticker"], ticker), pc.equal(snap["side"], "yes")),
                        pc.equal(snap["price_e4"], price_e4))
            for r in snap.filter(m).select(["rec_idx", "qty_h"]).to_pylist():
                sq[r["rec_idx"]] = r["qty_h"]
        if gens:
            for start_rec, _ver, _end, _er in gens:
                ev.append((start_rec, 0, sq.get(start_rec, 0)))
        else:
            for rec, q in sq.items():
                ev.append((rec, 0, q))
            self.known = bool(sq)
        self.reds: list[tuple[int, int, int, int]] = []      # (wall, rec, item, amount_h) of applied reductions
        if dl.num_rows:
            m = pc.and_(pc.and_(pc.equal(dl["ticker"], ticker), pc.equal(dl["side"], "yes")),
                        pc.and_(pc.equal(dl["price_e4"], price_e4), pc.equal(dl["applied"], True)))
            for r in dl.filter(m).select(["rec_idx", "delta_h"]).to_pylist():
                ev.append((r["rec_idx"], 1, r["delta_h"]))
                if r["delta_h"] < 0:
                    self.reds.append((gd.eff_at_rec(r["rec_idx"]), r["rec_idx"], 0, -r["delta_h"]))
        ev.sort(key=lambda e: (e[0], e[1]))
        self.recs: list[int] = []
        self.qty: list[int] = []
        q = 0
        for rec, kind, v in ev:
            q = v if kind == 0 else q + v
            self.recs.append(rec)
            self.qty.append(q)
        self.reds.sort()

    def qty_at(self, rec: int) -> int:
        i = bisect_right(self.recs, rec) - 1
        return self.qty[i] if i >= 0 else 0


# =============================================================================== game data


class _GameData:
    def __init__(self, tables: dict, game: dict):
        self.game = game
        self.game_key = str(game.get("game_key", ""))
        self.sport = game.get("sport")
        self.tickers = tuple(sorted(str(t) for t in game["tickers"]))
        self.sched_ns = parse_iso_ns(game.get("scheduled_start_utc"))
        self.t = {n: _tbl(tables, n) for n in
                  ("topbook", "trades", "deltas", "snapshots", "book_generations", "quality_events", "status")}
        self._timeline()
        self._books: dict[str, _Book] = {}
        self._levels: dict[tuple[str, int], _Level] = {}
        self._prints: dict[str, list] | None = None
        self.gens_by_ticker: dict[str, list[tuple[int, int, int, str]]] = defaultdict(list)
        bg = self.t["book_generations"]
        if bg.num_rows:
            for r in bg.select(["ticker", "gen", "start_rec_idx", "verified_rec_idx", "end_rec_idx",
                                "end_reason"]).to_pylist():
                self.gens_by_ticker[r["ticker"]].append((r["start_rec_idx"], r["verified_rec_idx"], r["end_rec_idx"],
                                                         r["end_reason"]))
            for v in self.gens_by_ticker.values():
                v.sort()
        self.cov = {t: _Cov(v) for t, v in self.gens_by_ticker.items()}
        self._status: dict[str, list] | None = None
        self._loss: dict[str | None, list] | None = None
        self._tick: dict[str, int | None] = {}

    # ---- time base
    def _timeline(self) -> None:
        recs, walls = [], []
        for name in ("topbook", "deltas", "trades", "snapshots", "status"):
            t = self.t[name]
            if t.num_rows:
                recs.append(pc.cast(t["rec_idx"].combine_chunks(), pa.int64()))
                walls.append(pc.cast(t["wall_ns"].combine_chunks(), pa.int64()))
        if not recs:
            self.g_rec, self.g_eff = array("q"), array("q")
            return
        rec = pa.concat_arrays(recs)
        wall = pa.concat_arrays(walls)
        order = pc.sort_indices(rec)
        rec, wall = pc.take(rec, order), pc.take(wall, order)
        eff = pc.cumulative_max(wall)
        if len(rec) > 1:
            keep = pa.concat_arrays([pa.array([True]), pc.not_equal(rec.slice(1), rec.slice(0, len(rec) - 1))])
            rec, eff = pc.filter(rec, keep), pc.filter(eff, keep)
        self.g_rec, self.g_eff = _arr(rec), _arr(eff)

    def eff_of_recs(self, recs: array) -> array:
        out = array("q")
        g_rec, g_eff = self.g_rec, self.g_eff
        for r in recs:
            out.append(g_eff[bisect_left(g_rec, r)])
        return out

    def eff_at_rec(self, rec: int) -> int:
        """Effective wall time of the last data record at or before ``rec`` (0 before any)."""
        i = bisect_right(self.g_rec, rec) - 1
        return self.g_eff[i] if i >= 0 else 0

    def clamped_wall(self, rec: int, wall: int) -> int:
        """Time of a non-data record (a quality row): its own wall clock, kept between the effective times of the
        data records around it (a recovery record can carry another process's clock)."""
        i = bisect_right(self.g_rec, rec)
        lo = self.g_eff[i - 1] if i > 0 else 0
        hi = self.g_eff[i] if i < len(self.g_eff) else wall
        return min(max(wall, lo), max(hi, lo))

    def rec_at_or_before(self, wall: int) -> int:
        """Last data record with effective wall <= ``wall`` (-1 if none)."""
        i = bisect_right(self.g_eff, wall) - 1
        return self.g_rec[i] if i >= 0 else -1

    def rec_before(self, wall: int) -> int:
        i = bisect_left(self.g_eff, wall) - 1
        return self.g_rec[i] if i >= 0 else -1

    @property
    def data_end(self) -> tuple[int, int]:
        return (self.g_eff[-1], self.g_rec[-1]) if len(self.g_rec) else (0, -1)

    # ---- books
    def book(self, ticker: str) -> _Book | None:
        if ticker not in self._books:
            tb = self.t["topbook"]
            sub = tb.filter(pc.equal(tb["ticker"], ticker)) if tb.num_rows else tb
            self._books[ticker] = _Book(sub, self) if sub.num_rows else None
        return self._books[ticker]

    def level(self, ticker: str, price_e4: int) -> _Level:
        k = (ticker, price_e4)
        if k not in self._levels:
            self._levels[k] = _Level(ticker, price_e4, self)
        return self._levels[k]

    # ---- trades
    def prints(self, ticker: str) -> list[tuple]:
        """Sorted ``(wall, rec, item, price_e4|None, qty_h|None, class, source)`` of the ticker's trades.
        WS trades are deduplicated by trade_id (the replay keeps unsequenced duplicates as evidence); REST
        trades whose id is already a WS trade are dropped and the rest are placed by their exchange time."""
        if self._prints is None:
            by: dict[str, list] = defaultdict(list)
            seen_ws: set[tuple[str, str]] = set()
            tr = self.t["trades"]
            self.n_ws_trades = 0
            self.n_ws_duplicates = 0
            self.n_rest_unplaceable = 0
            if tr.num_rows:
                rows = tr.select(["rec_idx", "item_idx", "source", "ticker", "trade_id", "src_ts_ms", "yes_price_e4",
                                  "no_price_e4", "count_h", "taker_side", "side_raw", "is_block_trade",
                                  "raw_msg_json"]).to_pylist()
                for r in rows:
                    if r["source"] != "ws":
                        continue
                    key = (r["ticker"], r["trade_id"])
                    if r["trade_id"] is not None:
                        if key in seen_ws:
                            self.n_ws_duplicates += 1
                            continue
                        seen_ws.add(key)
                    self.n_ws_trades += 1
                    by[r["ticker"]].append((self.eff_at_rec(r["rec_idx"]), r["rec_idx"], r["item_idx"],
                                            print_yes_price_e4(r), r["count_h"], classify_print(r), "ws"))
                for r in rows:
                    if r["source"] == "ws":
                        continue
                    if r["trade_id"] is not None and (r["ticker"], r["trade_id"]) in seen_ws:
                        continue
                    if r["src_ts_ms"] is None:
                        self.n_rest_unplaceable += 1
                        continue
                    wall = r["src_ts_ms"] * NS_MS
                    by[r["ticker"]].append((wall, self.rec_at_or_before(wall), 1_000_000 + r["item_idx"],
                                            print_yes_price_e4(r), r["count_h"], classify_print(r), "rest"))
            for v in by.values():
                v.sort(key=lambda p: (p[0], p[1], p[2]))
            self._prints = by
        return self._prints.get(ticker, [])

    def ws_trade_count(self) -> int:
        self.prints(self.tickers[0] if self.tickers else "")
        return self.n_ws_trades

    def last_trade_before(self, ticker: str, wall: int):
        """(yes_price_e4, wall) of the last WS trade of the ticker at or before ``wall`` (any side)."""
        ps = [p for p in self.prints(ticker) if p[6] == "ws"]
        walls = [p[0] for p in ps]
        i = bisect_right(walls, wall) - 1
        for k in range(i, -1, -1):
            if ps[k][3] is not None:
                return ps[k][3], ps[k][0]
        return None, None

    # ---- status / settlement
    def status_rows(self, ticker: str) -> list[tuple]:
        if self._status is None:
            self._status = defaultdict(list)
            st = self.t["status"]
            if st.num_rows:
                for r in st.select(["rec_idx", "item_idx", "ticker", "event_type", "status", "result"]).to_pylist():
                    if r["ticker"] is not None:
                        self._status[r["ticker"]].append((self.eff_at_rec(r["rec_idx"]), r["rec_idx"], r["item_idx"],
                                                          (r["event_type"] or "").lower(),
                                                          (r["status"] or "").lower(), (r["result"] or "").lower()))
            for v in self._status.values():
                v.sort()
        return self._status.get(ticker, [])

    def settle_result(self, ticker: str) -> str | None:
        res = None
        for _w, _r, _i, _et, _st, result in self.status_rows(ticker):
            if result in ("yes", "no"):
                res = result
        return res

    def market_end_after(self, ticker: str, rec: int):
        for w, r, _i, et, st, result in self.status_rows(ticker):
            if r > rec and (et in MARKET_END_EVENTS or st in MARKET_END_STATUSES or result in ("yes", "no")):
                return (w, r)
        return None

    # ---- quality (loss evidence), tick
    def loss_events(self, ticker: str) -> list[tuple[int, int, str]]:
        """(rec, eff wall, ev) of quality rows that mean frames may have been lost, for this ticker or
        connection-level; the wall is the row's own, clamped between its neighbouring data records."""
        if self._loss is None:
            self._loss = defaultdict(list)
            q = self.t["quality_events"]
            if q.num_rows:
                for r in q.select(["rec_idx", "wall_ns", "ticker", "ev"]).to_pylist():
                    if r["ev"] in TRADE_LOSS_EVS or (r["ev"] in TRADE_LOSS_IF_TICKERLESS and r["ticker"] is None):
                        self._loss[r["ticker"]].append((r["rec_idx"], self.clamped_wall(r["rec_idx"], r["wall_ns"]),
                                                        r["ev"]))
        return sorted(self._loss.get(None, []) + self._loss.get(ticker, []))

    def tick_e4(self, ticker: str) -> int | None:
        """100 (one cent) when every observed mid-range (10-90 cent) YES/NO level of the ticker is a whole cent;
        None otherwise or when no level was observed (the series' tick structure is not in the archive)."""
        if ticker not in self._tick:
            seen = 0
            whole = True
            for name in ("snapshots", "deltas"):
                t = self.t[name]
                if not t.num_rows:
                    continue
                f = t.filter(pc.and_(pc.equal(t["ticker"], ticker),
                                     pc.and_(pc.greater_equal(t["price_e4"], 1000), pc.less_equal(t["price_e4"], 9000))))
                if not f.num_rows:
                    continue
                p = pc.cast(f["price_e4"], pa.int64())
                rem = pc.subtract(p, pc.multiply(pc.divide(p, 100), 100))
                seen += f.num_rows
                if not pc.all(pc.equal(rem, 0)).as_py():
                    whole = False
            self._tick[ticker] = 100 if (seen and whole) else None
        return self._tick[ticker]


def _empty(tdef) -> pa.Table:
    return tdef.schema.empty_table()


def _to_table(tdef, rows: list[dict]) -> pa.Table:
    if not rows:
        return _empty(tdef)
    t = pa.Table.from_pydict({c.name: [r.get(c.name) for r in rows] for c in tdef.cols}, schema=tdef.schema)
    return TB.sort_table(tdef.name, t)


def _latched(touches: pa.Table) -> list[dict]:
    if touches.num_rows == 0:
        return []
    return [r for r in touches.to_pylist() if r["consumed_latch"] and r["state_verified"]]


def _position(gd: "_GameData", tr: dict, latency_ms: int) -> tuple[int, int]:
    """(placement wall, last tape record applied at the placement). Latency 0 on a book-update touch places at
    the touch record itself; otherwise the position is the last record received at or before touch + latency."""
    t_p = tr["wall_ns"] + latency_ms * NS_MS
    if latency_ms == 0 and tr["obs_kind"] == OBS_BOOK:
        return t_p, tr["touch_rec_idx"]
    return t_p, max(tr["touch_rec_idx"], gd.rec_at_or_before(t_p))


# =============================================================================== first touches


def detect_first_touches(tables: dict, game: dict, espn_states, thresholds=THRESHOLDS, *,
                         fresh_ms: int = STATE_FRESH_MS, _gd: "_GameData | None" = None) -> pa.Table:
    """First in-game top-of-book observation per (threshold, definition), either contract of the game.

    ``BID_GE_T``: ``best_bid_e4 >= T * 100``. ``MID_GE_T``: ``mid2_e4 >= 2 * T * 100`` (both sides present).
    Only TRUSTED book states are observations. An observation counts when the ESPN state in force (last row
    received at or before it, no interpolation) is in progress, not halftime, and at most ``fresh_ms`` old;
    pregame, halftime and post-game observations are ignored. A missing or stale state cannot verify:
    the first such qualifying observation per (threshold, definition) is reported as an
    ``UNVERIFIED_CANDIDATE`` row and does not consume the latch. One latch per (game, threshold, definition);
    a touch outside every lane consumes it (``lane = OUTSIDE``). The book state in force when the gate first
    opens (tip-off, end of halftime, ESPN returning after a stale spell) is observed too
    (``obs_kind = STATE_UPDATE``), so a market already above T at tip-off latches at tip-off.
    """
    gd = _gd or _GameData(tables, game)
    es = _Espn(espn_states, gd.sched_ns)
    fresh_ns = fresh_ms * NS_MS
    ths = sorted({int(t) for t in thresholds})
    tb = gd.t["topbook"]
    out: list[dict] = []
    if tb.num_rows == 0 or not ths:
        return _empty(FIRST_TOUCH_EVENTS)
    rec = _arr(tb["rec_idx"])
    eff = gd.eff_of_recs(rec)
    tid = _arr(pc.index_in(tb["ticker"], value_set=pa.array(list(gd.tickers), pa.string())))
    ok = _arr(pc.cast(pc.equal(tb["trust"], "TRUSTED"), pa.uint8()), "B")
    bid = _arr(tb["best_bid_e4"])
    mid2 = _arr(tb["mid2_e4"])
    ask = _arr(tb["best_ask_e4"])
    gen = _arr(tb["gen"])
    n = tb.num_rows
    open_ = {(t, d) for t in ths for d in DEFINITIONS}
    first_unv: dict[tuple[int, str], bool] = {}
    ingame_start = es.ingame_start()
    pos_start = gd.rec_at_or_before(ingame_start) if ingame_start is not None else -1
    last = [-1] * len(gd.tickers)
    prev = [-1] * len(gd.tickers)
    thr = {"b": INF, "m": INF}
    open_bid: list[int] = []          # still-open thresholds per definition, ascending (kept by refresh)
    open_mid: list[int] = []

    def refresh() -> None:
        open_bid[:] = sorted(t for (t, d) in open_ if d == DEF_BID)
        open_mid[:] = sorted(t for (t, d) in open_ if d == DEF_MID)
        thr["b"] = open_bid[0] * 100 if open_bid else INF
        thr["m"] = open_mid[0] * 200 if open_mid else INF

    refresh()

    def satisfied(i: int) -> list[tuple[int, str]]:
        b, m = bid[i], mid2[i]
        sat = []
        for t in open_bid:
            if b < t * 100:
                break
            sat.append((t, DEF_BID))
        for t in open_mid:
            if m < 2 * t * 100:
                break
            sat.append((t, DEF_MID))
        return sat

    def make_row(i: int, prev_i: int, t_obs: int, kind: str, T: int, d: str, rk: str, verified: bool,
                 srow, age, obs_rec: int, earlier_unv: bool) -> dict:
        brow = tb.slice(i, 1).to_pylist()[0]
        tk = brow["ticker"]
        lane = in_lane = None
        cert_no = cert_gap = False
        if verified:
            lane = lane_for(gd.sport, srow.period, srow.clock_ms)
            in_lane = None if lane in (LANE_UNKNOWN_CLOCK, LANE_UNKNOWN_SPORT) else lane != LANE_OUTSIDE
            for t in gd.tickers:
                cov = gd.cov.get(t)
                if cov is None or not cov.merged:
                    cert_no = True
                    continue
                m = cov.containing(pos_start)
                if m is None:
                    if cov.merged[0][0] > pos_start:
                        cert_no = True
                    else:
                        cert_gap = True
                elif m[1] < obs_rec:
                    cert_gap = True
        certainty = (UNC_NO_PREGAME if cert_no else UNC_GAP if cert_gap else UNC_STATE if (earlier_unv or not verified)
                     else CERTAIN)
        touch_ask = None
        if prev_i >= 0 and ok[prev_i] and gen[prev_i] == gen[i] and bid[prev_i] == bid[i]:
            touch_ask = ask[prev_i] != ask[i]
        elif prev_i >= 0:
            touch_ask = False
        lp, lw = gd.last_trade_before(tk, t_obs)
        return {
            "game_key": gd.game_key, "ticker": tk, "threshold": T, "definition": d, "row_kind": rk,
            "consumed_latch": verified, "state_verified": verified, "obs_kind": kind,
            "touch_rec_idx": brow["rec_idx"], "wall_ns": t_obs, "book_wall_ns": brow["wall_ns"],
            "mono_ns": brow["mono_ns"], "incarnation": brow["incarnation"], "conn_gen": brow["conn_gen"],
            "gen": brow["gen"], "trust": brow["trust"],
            "espn_status_state": srow.state if srow else None, "espn_status_name": srow.name if srow else None,
            "sports_state_age_ms": _ms(age) if age is not None else None,
            "sports_state_recv_wall_ns": srow.wall if srow else None,
            "period": srow.period if srow else None, "clock_ms": srow.clock_ms if srow else None,
            "home_score": srow.home if srow else None, "away_score": srow.away if srow else None,
            "lane": lane, "in_lane": in_lane,
            "best_bid_e4": brow["best_bid_e4"], "bid_qty_h": brow["bid_qty_h"], "best_ask_e4": brow["best_ask_e4"],
            "ask_qty_h": brow["ask_qty_h"], "mid2_e4": brow["mid2_e4"], "spread_e4": brow["spread_e4"],
            "depth_bid_3_qty_h": brow["depth_bid_3_qty_h"], "depth_bid_5_qty_h": brow["depth_bid_5_qty_h"],
            "depth_ask_3_qty_h": brow["depth_ask_3_qty_h"], "depth_ask_5_qty_h": brow["depth_ask_5_qty_h"],
            "touch_on_ask_side": touch_ask, "last_trade_price_e4": lp,
            "last_trade_age_ms": _ms(t_obs - lw) if lw is not None else None,
            "first_touch_certainty": certainty, "cert_no_pregame_book": cert_no, "cert_gap_before_touch": cert_gap,
            "cert_earlier_unverified": earlier_unv, "ingame_start_wall_ns": ingame_start,
        }

    def observe(i: int, prev_i: int, t_obs: int, kind: str, obs_rec: int) -> None:
        sat = satisfied(i)
        if not sat:
            return
        gate, srow, age = es.gate(t_obs, fresh_ns)
        if gate == "NOT_COUNTED":
            return
        if gate == "UNVERIFIED":
            for (T, d) in sat:
                if (T, d) not in first_unv:
                    first_unv[(T, d)] = True
                    out.append(make_row(i, prev_i, t_obs, kind, T, d, ROW_UNVERIFIED, False, srow, age, obs_rec, True))
            return
        for (T, d) in sat:
            out.append(make_row(i, prev_i, t_obs, kind, T, d, ROW_FIRST_TOUCH, True, srow, age, obs_rec,
                                (T, d) in first_unv))
            open_.discard((T, d))
        refresh()

    i = j = 0
    m_states = len(es.rows)
    while open_ and (i < n or j < m_states):
        if i < n and (j >= m_states or eff[i] <= es.keys[j]):
            k = tid[i]
            if k >= 0:
                if ok[i] and (bid[i] >= thr["b"] or mid2[i] >= thr["m"]):
                    observe(i, last[k], eff[i], OBS_BOOK, rec[i])
                prev[k], last[k] = last[k], i
            i += 1
        else:
            t_obs = es.keys[j]
            for k in range(len(gd.tickers)):
                li = last[k]
                if li >= 0 and ok[li]:
                    observe(li, prev[k], t_obs, OBS_STATE, gd.rec_at_or_before(t_obs))
            j += 1
    return _to_table(FIRST_TOUCH_EVENTS, out)


# =============================================================================== virtual maker


@dataclass
class _VMParams:
    size_h: int
    ambiguity_ns: int
    max_life_ns: int
    expiry_mid2_e4: int
    fee: FeeModel
    bounds: tuple


def _fee_or_none(qty_h: int, px: int, fee: FeeModel) -> int:
    return order_fee_centicents_h("MAKER", qty_h, px, fee) if qty_h > 0 else 0


def virtual_maker(tables: dict, touches: pa.Table, espn_states, game: dict, latencies_ms=DEFAULT_LATENCIES_MS,
                  bounds=BOUNDS, *, size_h: int = 100, ambiguity_ms: int = AMBIGUITY_MS,
                  max_life_ms: int = MAX_LIFE_MS, expiry_mid2_e4: int = EXPIRY_MID2_E4,
                  fee_model: FeeModel = NBA_FEES, _gd: "_GameData | None" = None) -> pa.Table:
    """One VIRTUAL buy-YES limit at the threshold per first-touch row and latency. A record, never an order.

    See ``schemas/shadow_v1.md`` for the fill model. In short: a print strictly below the price by a taker
    who bought NO is a CERTAIN_FILL; a print at the price fills once the displayed queue ahead (Q0) is
    exhausted, with the CONSERVATIVE bound crediting no cancels ahead, the OPTIMISTIC bound crediting every
    book reduction at the price that no print explains, and CENTRAL half of that credit. Reductions are never
    counted twice. Gaps, untrusted generations or lost trade frames during the order's life give
    UNDETERMINED unless a fill was already established before the gap.
    """
    bounds = tuple(bounds)
    for b in bounds:
        if b not in BOUNDS:
            raise ValueError(f"unknown bound {b!r}")
    if BOUND_CONS not in bounds or BOUND_OPT not in bounds:
        raise ValueError("classification needs the CONSERVATIVE and OPTIMISTIC bounds")
    if size_h <= 0:
        raise ValueError("size_h must be positive")
    gd = _gd or _GameData(tables, game)
    es = _Espn(espn_states, gd.sched_ns)
    P = _VMParams(size_h, ambiguity_ms * NS_MS, max_life_ms * NS_MS, expiry_mid2_e4, fee_model, bounds)
    rows = []
    for tr in _latched(touches):
        for L in latencies_ms:
            rows.append(_simulate(gd, es, tr, int(L), P))
    return _to_table(VIRTUAL_MAKER, rows)


def _blank_vm(gd: _GameData, tr: dict, L: int, P: _VMParams, t_p: int, pos: int) -> dict:
    return {
        "game_key": gd.game_key, "ticker": tr["ticker"], "threshold": tr["threshold"], "definition": tr["definition"],
        "lane": tr["lane"], "touch_rec_idx": tr["touch_rec_idx"], "touch_wall_ns": tr["wall_ns"], "latency_ms": L,
        "order_price_e4": tr["threshold"] * 100, "order_size_h": P.size_h, "queue_position_exact": False,
        "placed_wall_ns": t_p, "placed_rec_idx": pos, "fill_class": CLASS_UNDET,
        "n_prints_below": 0, "qty_prints_below_h": 0, "n_prints_at": 0, "qty_prints_at_h": 0,
        "reductions_at_t_h": 0, "unexplained_reductions_h": 0, "n_unknown_trades": 0,
        "n_block_trades_excluded": 0, "ordering_ambiguous": False,
    }


def _simulate(gd: _GameData, es: _Espn, tr: dict, L: int, P: _VMParams) -> dict:
    X, T = tr["ticker"], tr["threshold"]
    px, S = T * 100, P.size_h
    t_p, pos = _position(gd, tr, L)
    row = _blank_vm(gd, tr, L, P, t_p, pos)
    bk = gd.book(X)
    i = bk.row_at(pos) if bk is not None else -1
    settle = gd.settle_result(X)
    payout = ONE_E4 if settle == "yes" else 0 if settle == "no" else None
    row["settle_result"] = settle
    row["fee_nominal_cc"] = order_fee_centicents_h("MAKER", S, px, P.fee)
    if payout is not None:
        row["pnl_nominal_cc"] = (payout - px) * S // 100 - row["fee_nominal_cc"]

    def undetermined(reason: str) -> dict:
        row["undetermined_reason"] = reason
        return row

    if i < 0:
        return undetermined("PLACEMENT_STATE_UNAVAILABLE")
    row["state_trust"] = "TRUSTED" if bk.ok[i] else "UNCERTAIN"
    row["state_age_ms"] = _ms(max(0, t_p - bk.eff[i]))
    bid, ask = bk.bid[i], bk.ask[i]
    row["place_best_bid_e4"] = bid if bid >= 0 else None
    row["place_best_ask_e4"] = ask if ask >= 0 else None
    row["place_bid_qty_h"] = bk.bidq[i] if bk.bidq[i] >= 0 else None
    if not bk.ok[i]:
        return undetermined("PLACEMENT_STATE_UNTRUSTED")
    if 0 <= ask <= px:
        row["fill_class"] = CLASS_CROSS
        return row                                  # would take liquidity: not a maker order, nothing simulated
    lvl = gd.level(X, px)
    if lvl.known:
        q0 = lvl.qty_at(pos)
    elif px > bid:
        q0 = 0
    elif px == bid:
        q0 = bk.bidq[i]
    else:
        return undetermined("QUEUE_LEVEL_UNKNOWN")
    row["queue_ahead_h"] = q0

    # ---- end of life
    cands = []
    j = bk.first_expiry(i, P.expiry_mid2_e4)
    if j >= 0:
        cands.append(((bk.eff[j], bk.rec[j]), 0, "PRICE_85"))
    if tr["period"] is not None:
        pe = es.period_end_after(t_p, tr["period"])
        if pe is not None:
            cands.append(((pe[0], -1), 1, pe[1]))
    me = gd.market_end_after(X, pos)
    if me is not None:
        cands.append((me, 2, "GAME_END"))
    cands.append(((t_p + P.max_life_ns, -1), 3, "MAX_LIFE"))
    data_wall, data_rec = gd.data_end
    cands.append(((data_wall, INF), 4, "DATA_END"))
    end_key, _prio, end_reason = min(cands)
    end_key = max(end_key, (t_p, pos))
    row["end_reason"], row["end_wall_ns"] = end_reason, end_key[0]
    row["life_ms"] = _ms(end_key[0] - t_p)
    if end_reason == "PRICE_85":
        rec_e = end_key[1] - 1
    elif end_reason == "DATA_END":
        rec_e = data_rec
    else:
        rec_e = gd.rec_before(end_key[0])

    # ---- gaps: book coverage chain and trade-loss evidence
    gap_excl, gap_reason, gap_wall = INF, None, None
    cov = gd.cov.get(X)
    m = cov.containing(pos) if cov is not None else None
    if m is None:
        gap_excl, gap_reason, gap_wall = pos + 1, "BOOK_GAP", t_p
    elif m[1] < rec_e:
        # proven up to the frontier; anything received before the fault was detected is still a real event
        gap_excl, gap_reason, gap_wall = max(m[2], m[1] + 1), "BOOK_GAP", gd.eff_at_rec(max(m[2], m[1] + 1) - 1)
    if end_reason == "DATA_END" and gap_reason is None:
        gap_reason = "DATA_END"
    for lrec, lwall, ev in gd.loss_events(X):
        if lrec > pos and (lwall, lrec) < end_key:
            if lrec < gap_excl:
                gap_excl, gap_reason, gap_wall = lrec, "TRADE_DATA_GAP:" + ev, lwall
            break

    # ---- events in the order's life
    events: list[tuple] = []             # (wall, rec, item, kind, a, b)  kind 'P' print (price, qty) 'R' reduction
    n_unknown = n_block = 0
    ws_ctx = gd.prints(X)
    for wall, rec, item, price, qty, cls, src in ws_ctx:
        if src == "rest":                       # placed by exchange time: no receive order to compare with
            if wall <= t_p or (wall, -1) >= end_key or (gap_wall is not None and wall > gap_wall):
                continue
        elif rec <= pos or rec >= gap_excl or (wall, rec) >= end_key:
            continue
        if cls == PRINT_QUALIFYING:
            events.append((wall, rec, item, "P", price, qty))
        elif cls == PRINT_UNKNOWN and (price is None or price <= px):
            n_unknown += 1
        elif cls == PRINT_BLOCK and (price is None or price <= px):
            n_block += 1
    for wall, rec, item, amt in lvl.reds:
        if rec > pos and rec < gap_excl and (wall, rec) < end_key:
            events.append((wall, rec, item, "R", 0, amt))
    events.sort()
    cum_p = cum_r = 0
    f = {BOUND_CONS: 0, BOUND_CENTRAL: 0, BOUND_OPT: 0}
    first = {BOUND_CONS: None, BOUND_CENTRAL: None, BOUND_OPT: None}
    t_cert = None
    n_below = q_below = n_at = q_at = 0
    p_walls: list[int] = []
    r_walls: list[int] = []
    for wall, _rec, _item, kind, price, amt in events:
        if kind == "R":
            cum_r += amt
            r_walls.append(wall)
        else:
            if price > px:
                continue
            p_walls.append(wall)
            if price < px:
                n_below += 1
                q_below += amt
                if t_cert is None:
                    t_cert = wall
            else:
                n_at += 1
                q_at += amt
                cum_p += amt
        if t_cert is not None:
            new = {b: S for b in f}
        else:
            unexpl = max(0, cum_r - cum_p)
            new = {BOUND_CONS: _clamp(cum_p - q0, S),
                   BOUND_CENTRAL: _clamp(cum_p - max(0, q0 - central_credit(unexpl)), S),
                   BOUND_OPT: _clamp(cum_p - max(0, q0 - unexpl), S)}
        for b, v in new.items():
            f[b] = max(f[b], v)
            if f[b] > 0 and first[b] is None:
                first[b] = wall
    row["n_prints_below"], row["qty_prints_below_h"], row["n_prints_at"], row["qty_prints_at_h"] = n_below, q_below, n_at, q_at
    row["reductions_at_t_h"], row["unexplained_reductions_h"] = cum_r, max(0, cum_r - cum_p)
    row["n_unknown_trades"], row["n_block_trades_excluded"] = n_unknown, n_block
    row["certain_fill_wall_ns"] = t_cert
    for b, col in ((BOUND_CONS, "conservative"), (BOUND_CENTRAL, "central"), (BOUND_OPT, "optimistic")):
        if b in P.bounds:
            row[f"fill_qty_{col}_h"] = f[b]
            row[f"fill_wall_ns_{col}"] = first[b]
    if first[BOUND_OPT] is not None:
        row["ms_to_possibly_fillable"] = _ms(first[BOUND_OPT] - t_p)
    definite = [w for w in (t_cert, first[BOUND_CONS]) if w is not None]
    if definite:
        row["ms_to_definitely_fillable"] = _ms(min(definite) - t_p)

    # Ordering ambiguity. Trade and book frames come from different sids with no ordering guarantee. The fill
    # quantities depend only on WHICH events fall in the order's life (totals are order-invariant inside it), so
    # a result is ambiguous when a print at/below the price or a reduction at the price lies within the window of
    # a boundary of the life (placement, end, gap start): it may belong on the other side. Labelled, not fixed.
    win = P.ambiguity_ns
    bounds_w = [t_p]
    if end_reason != "DATA_END":
        bounds_w.append(end_key[0])
    if gap_wall is not None:
        bounds_w.append(gap_wall)
    amb = False
    for wall, _rec, _item, price, _qty, cls, _src in ws_ctx:
        if cls == PRINT_QUALIFYING and price <= px and any(abs(wall - w) <= win for w in bounds_w):
            amb = True
            break
    if not amb:
        amb = any(abs(w - bw) <= win for w, _r, _i, _a in lvl.reds for bw in bounds_w)
    row["ordering_ambiguous"] = amb

    # ---- class
    if t_cert is not None:
        cls = CLASS_CERTAIN
    elif f[BOUND_CONS] > 0:
        cls = CLASS_HIGH
    elif f[BOUND_OPT] > 0:
        cls = CLASS_POSSIBLE
    else:
        cls = CLASS_NOT
    if gap_reason is not None and cls in (CLASS_POSSIBLE, CLASS_NOT):
        row["class_before_gap"] = cls
        cls = CLASS_UNDET
        row["undetermined_reason"] = gap_reason
    elif cls == CLASS_NOT and n_unknown:
        cls = CLASS_UNDET
        row["undetermined_reason"] = "UNKNOWN_TRADE"
    elif cls == CLASS_NOT and gd.ws_trade_count() == 0:
        cls = CLASS_UNDET
        row["undetermined_reason"] = "NO_TRADE_DATA"
    row["fill_class"] = cls

    # ---- path: runaway / pullback
    # the row that reaches mid 85 is part of the path (it is the run-away itself); wall-based ends exclude their instant
    b_end = j + 1 if end_reason == "PRICE_85" and j >= 0 else bisect_left(bk.eff, end_key[0])
    b_end = max(b_end, i + 1)
    a_t = max(bk.row_at(tr["touch_rec_idx"]), 0)
    mn = min(bk.bidlo[a_t:b_end])
    row["min_bid_after_touch_e4"] = mn if mn < BIG else None
    mx = max(bk.bidhi[i:b_end])
    row["max_bid_in_life_e4"] = mx if mx >= 0 else None
    k = bk.first_bid_ge(i, b_end, px + RUNAWAY_E4 + 1)
    row["ran_away"] = False if k < 0 else min(bk.bidlo[k:b_end]) > px

    # ---- settlement P&L (held to settlement, net of the maker fee on the filled quantity)
    if payout is not None:
        for b, col in ((BOUND_CONS, "conservative"), (BOUND_CENTRAL, "central"), (BOUND_OPT, "optimistic")):
            if b in P.bounds:
                q = f[b]
                row[f"pnl_{col}_cc"] = ((payout - px) * q // 100 - _fee_or_none(q, px, P.fee)) if q else 0
    return row


# =============================================================================== latency counterfactuals


def _game_for(tables: dict, game: dict | None, touches: pa.Table | None = None) -> dict:
    """A minimal game dict when the caller has none: the tickers of the topbook table, the touches' game key."""
    g = dict(game or {})
    if not g.get("tickers"):
        tb = _tbl(tables, "topbook")
        g["tickers"] = sorted(set(tb["ticker"].to_pylist())) if tb.num_rows else []
    if "game_key" not in g:
        g["game_key"] = (touches["game_key"][0].as_py() if touches is not None and touches.num_rows else "")
    return g


def latency_counterfactuals(tables: dict, touches: pa.Table, latencies_ms=COUNTERFACTUAL_LATENCIES_MS, *,
                            game: dict | None = None, _gd: "_GameData | None" = None) -> pa.Table:
    """The touched contract's book at touch + latency: the last known state at or before that time, labelled
    ``LAST_KNOWN_STATE`` with its age, never interpolated. ``entry_ask_e4`` is the best ask and
    ``maker_price_e4`` is best bid + one tick; both are NULL unless the state is TRUSTED, and the maker price
    is also NULL unless the tick is observed (every mid-range level of the ticker is a whole cent) and the
    price would not cross the ask. ``ask_delta_e4`` / ``bid_delta_e4`` are against the touch observation."""
    gd = _gd or _GameData(tables, _game_for(tables, game, touches))
    rows = []
    for tr in _latched(touches):
        X = tr["ticker"]
        bk = gd.book(X)
        tick = gd.tick_e4(X)
        px = tr["threshold"] * 100
        for L in latencies_ms:
            L = int(L)
            t_q, pos = _position(gd, tr, L)
            r = {"game_key": gd.game_key, "ticker": X, "threshold": tr["threshold"], "definition": tr["definition"],
                 "touch_rec_idx": tr["touch_rec_idx"], "touch_wall_ns": tr["wall_ns"], "latency_ms": L,
                 "state_label": "LAST_KNOWN_STATE", "query_wall_ns": t_q}
            i = bk.row_at(pos) if bk is not None else -1
            if i >= 0:
                trusted = bool(bk.ok[i])
                bid, ask = bk.bid[i], bk.ask[i]
                srow = bk.row(i)
                r.update(state_rec_idx=bk.rec[i], state_age_ms=_ms(max(0, t_q - bk.eff[i])),
                         state_trust=srow["trust"], state_gen=srow["gen"], best_bid_e4=srow["best_bid_e4"],
                         bid_qty_h=srow["bid_qty_h"], best_ask_e4=srow["best_ask_e4"], ask_qty_h=srow["ask_qty_h"],
                         mid2_e4=srow["mid2_e4"], spread_e4=srow["spread_e4"], tick_e4=tick)
                if trusted and ask >= 0:
                    r["entry_ask_e4"] = ask
                    r["ask_le_threshold"] = ask <= px
                if trusted and tick and bid >= 0 and (ask < 0 or bid + tick < ask):
                    r["maker_price_e4"] = bid + tick
                if tr["best_ask_e4"] is not None and ask >= 0:
                    r["ask_delta_e4"] = ask - tr["best_ask_e4"]
                if tr["best_bid_e4"] is not None and bid >= 0:
                    r["bid_delta_e4"] = bid - tr["best_bid_e4"]
            rows.append(r)
    return _to_table(LATENCY_COUNTERFACTUALS, rows)


# =============================================================================== wick support


def wick_support(tables: dict, venue_or_archive_candles: pa.Table | None = None, *, game: dict | None = None,
                 _gd: "_GameData | None" = None) -> pa.Table:
    """Per ticker and UTC minute: when the YES bid made its lowest (the first time it reached that low; a
    carry-in state counts from the minute start), how long it stayed within 1 cent of that low, the depth at
    that moment, the opposite market's last known best ask, and how long until the bid was back at the minute's
    open. Data retention only: no stop is defined or evaluated. Only TRUSTED states count; ``dwell_ms`` and
    ``recovery_ms`` may run past the minute. ``venue_or_archive_candles`` (``candles_1m`` or venue
    ``candles_1m`` with ``yes_bid_low_e4``) adds the candle's low for comparison."""
    gd = _gd or _GameData(tables, _game_for(tables, game))
    candle_low: dict[tuple[str, int], int | None] = {}
    if venue_or_archive_candles is not None and venue_or_archive_candles.num_rows:
        cols = set(venue_or_archive_candles.column_names)
        tsc = "period_end_ts" if "period_end_ts" in cols else "end_period_ts"
        for r in venue_or_archive_candles.select(["ticker", tsc, "yes_bid_low_e4"]).to_pylist():
            candle_low[(r["ticker"], r[tsc])] = r["yes_bid_low_e4"]
    rows = []
    for X in gd.tickers:
        bk = gd.book(X)
        if bk is None:
            continue
        opp = next((t for t in gd.tickers if t != X), None) if len(gd.tickers) == 2 else None
        obk = gd.book(opp) if opp else None
        n = bk.n
        state = -1                                   # index of the latest row if it is TRUSTED, else -1
        i = 0
        while i < n:
            minute = bk.eff[i] // NS_MIN
            j = i
            while j < n and bk.eff[j] // NS_MIN == minute:
                j += 1
            seq = [state] if state >= 0 else []
            n_unt = 0
            for k in range(i, j):
                if bk.ok[k]:
                    seq.append(k)
                    state = k
                else:
                    n_unt += 1
                    state = -1
            bids = [(bk.bid[k], pos_) for pos_, k in enumerate(seq) if bk.bid[k] >= 0]
            if bids:
                low = min(b for b, _ in bids)
                lk = seq[next(p for b, p in bids if b == low)]
                first_bid = bk.bid[seq[0]]
                open_bid = first_bid if first_bid >= 0 else None
                low_wall = max(bk.eff[lk], minute * NS_MIN)
                r = {"game_key": gd.game_key, "ticker": X, "period_end_ts": (minute + 1) * 60, "open_bid_e4": open_bid,
                     "low_bid_e4": low, "low_wall_ns": low_wall, "low_rec_idx": bk.rec[lk],
                     "low_bid_qty_h": max(bk.bidq[lk], 0), "n_events": j - i, "n_untrusted_events": n_unt}
                lrow = bk.row(lk)
                r["depth_bid_3_qty_h"], r["depth_bid_5_qty_h"] = lrow["depth_bid_3_qty_h"], lrow["depth_bid_5_qty_h"]
                # dwell: first later state that is untrusted, has no bid, or sits above low + 1 cent
                e = bk.first_stop(lk + 1, n, low + 100)
                if e < 0:
                    r["dwell_ms"], r["dwell_end_reason"] = _ms(max(gd.data_end[0] - low_wall, 0)), "DATA_END"
                else:
                    r["dwell_ms"] = _ms(max(bk.eff[e] - low_wall, 0))
                    r["dwell_end_reason"] = ("UNTRUSTED" if not bk.ok[e] else "NO_BID" if bk.bid[e] < 0
                                             else "ABOVE_LOW_PLUS_1C")
                if open_bid is not None:
                    r["wick_depth_e4"] = open_bid - low
                    if low >= open_bid:
                        r["recovered"], r["recovery_ms"] = True, 0
                    else:
                        k2 = bk.first_bid_ge(lk + 1, n, open_bid)
                        if k2 < 0:
                            r["recovered"] = False
                        else:
                            r["recovered"], r["recovery_ms"] = True, _ms(max(bk.eff[k2] - low_wall, 0))
                else:
                    r["recovered"] = False
                if obk is not None:
                    oi = obk.row_at_wall(low_wall)
                    if oi >= 0:
                        orow = obk.row(oi)
                        r.update(opp_ticker=opp, opp_best_ask_e4=orow["best_ask_e4"], opp_ask_qty_h=orow["ask_qty_h"],
                                 opp_state_age_ms=_ms(max(0, low_wall - obk.eff[oi])), opp_trust=orow["trust"])
                    else:
                        r["opp_ticker"] = opp
                if candle_low:
                    cl = candle_low.get((X, (minute + 1) * 60))
                    r["candle_yes_bid_low_e4"] = cl
                    r["low_matches_candle"] = None if cl is None else cl == low
                rows.append(r)
            i = j
    return _to_table(WICK_SUPPORT, rows)


# =============================================================================== per-game driver


def shadow_tables_for_game(tables: dict, game: dict, espn_states, *, thresholds=THRESHOLDS,
                           latencies_ms=DEFAULT_LATENCIES_MS, counterfactual_latencies_ms=COUNTERFACTUAL_LATENCIES_MS,
                           venue_or_archive_candles: pa.Table | None = None, size_h: int = 100,
                           bounds=BOUNDS) -> dict[str, pa.Table]:
    """All four shadow tables of one game from its compacted tables (the game data is built once)."""
    gd = _GameData(tables, game)
    espn_states = list(espn_states or ())
    touches = detect_first_touches(tables, game, espn_states, thresholds, _gd=gd)
    return {
        "first_touch_events": touches,
        "virtual_maker": virtual_maker(tables, touches, espn_states, game, latencies_ms, bounds, size_h=size_h, _gd=gd),
        "latency_counterfactuals": latency_counterfactuals(tables, touches, counterfactual_latencies_ms, _gd=gd),
        "wick_support": wick_support(tables, venue_or_archive_candles, _gd=gd),
    }


def shadow_hash(table_hashes: dict[str, str]) -> str:
    """SHA-256 over ``SHADOW_ALGO_VERSION`` then the four content digests in declared order (cf. REPLAY_HASH)."""
    h = hashlib.sha256()
    h.update(SHADOW_ALGO_VERSION.encode("ascii"))
    for name in SHADOW_TABLE_NAMES:
        h.update(bytes.fromhex(table_hashes[name]))
    return h.hexdigest()


def shadow_dir(archive_root: str | Path, game: dict) -> Path:
    return game_dir(archive_root, game) / SHADOW_SUBDIR


def read_shadow_json(archive_root: str | Path, game: dict) -> dict | None:
    p = shadow_dir(archive_root, game) / "_shadow.json"
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def _counts(t: dict[str, pa.Table]) -> dict:
    ft = t["first_touch_events"].to_pylist()
    vm = t["virtual_maker"].to_pylist()
    c: dict = {"first_touch": {}, "unverified_candidates": {}, "certainty": {}, "lanes": {}, "virtual_maker": {}}
    for r in ft:
        key = f"{r['threshold']}/{r['definition']}"
        if r["row_kind"] == ROW_FIRST_TOUCH:
            c["first_touch"][key] = c["first_touch"].get(key, 0) + 1
            c["certainty"][r["first_touch_certainty"]] = c["certainty"].get(r["first_touch_certainty"], 0) + 1
            c["lanes"][r["lane"]] = c["lanes"].get(r["lane"], 0) + 1
        else:
            c["unverified_candidates"][key] = c["unverified_candidates"].get(key, 0) + 1
    for r in vm:
        key = f"{r['threshold']}/{r['definition']}/L{r['latency_ms']}"
        d = c["virtual_maker"].setdefault(key, {})
        d[r["fill_class"]] = d.get(r["fill_class"], 0) + 1
    return c


def run_game_shadow(archive_root: str | Path, game: dict, espn_states, *, write: bool = True, force: bool = False,
                    thresholds=THRESHOLDS, latencies_ms=DEFAULT_LATENCIES_MS,
                    counterfactual_latencies_ms=COUNTERFACTUAL_LATENCIES_MS,
                    venue_or_archive_candles: pa.Table | None = None) -> dict:
    """Load the game's compacted tables, run the shadow research and (``write``) store the four tables under
    ``<game_dir>/derived/v1/shadow/<table>.parquet`` with a small ``_shadow.json``. Idempotent: the inputs
    fingerprint (algo version, input ``replay_hash``, ESPN rows, parameters) is compared with the recorded one
    and, if equal and every file is intact, nothing is rewritten (``status = UNCHANGED``). Same inputs give
    the same content hashes. Returns the summary dict. Research only; submits nothing."""
    root = Path(archive_root)
    espn_states = list(espn_states or ())
    cj = read_compact_json(root, game)
    sdir = shadow_dir(root, game)
    if cj is None or cj.get("no_data"):
        return {"status": "NOT_COMPACTED" if cj is None else "NO_DATA", "algo_version": SHADOW_ALGO_VERSION,
                "replay_hash": None if cj is None else cj.get("replay_hash")}
    params = {"thresholds": sorted({int(t) for t in thresholds}), "latencies_ms": [int(x) for x in latencies_ms],
              "counterfactual_latencies_ms": [int(x) for x in counterfactual_latencies_ms],
              "fresh_ms": STATE_FRESH_MS, "ambiguity_ms": AMBIGUITY_MS, "max_life_ms": MAX_LIFE_MS,
              "expiry_mid2_e4": EXPIRY_MID2_E4, "size_h": 100, "venue_candles": venue_or_archive_candles is not None}
    fp_body = {"algo": SHADOW_ALGO_VERSION, "tables_version": TB.TABLES_VERSION, "replay_hash": cj.get("replay_hash"),
               "espn": espn_fingerprint(espn_states), "params": params,
               "game": {"sport": game.get("sport"), "tickers": sorted(map(str, game["tickers"])),
                        "scheduled_start_utc": game.get("scheduled_start_utc")}}
    if venue_or_archive_candles is not None:
        fp_body["candles"] = hashlib.sha256(json.dumps(
            venue_or_archive_candles.to_pylist(), sort_keys=True, default=str).encode()).hexdigest()
    fp = hashlib.sha256(canonical_json(fp_body).encode()).hexdigest()
    prev = read_shadow_json(root, game)
    if prev is not None and not force and prev.get("inputs_fingerprint") == fp and write:
        intact = all((sdir / i["file"]).exists() and sha256_file(sdir / i["file"]) == i["sha256"]
                     for i in prev.get("tables", {}).values())
        present = {p.name for p in sdir.glob("*.parquet")}
        if intact and present == {i["file"] for i in prev.get("tables", {}).values()}:
            out = dict(prev)
            out["status"] = "UNCHANGED"
            return out
    tabs = load_game_tables(root, game)
    out_tables = shadow_tables_for_game(tabs, game, espn_states, thresholds=thresholds,
                                        latencies_ms=latencies_ms,
                                        counterfactual_latencies_ms=counterfactual_latencies_ms,
                                        venue_or_archive_candles=venue_or_archive_candles)
    tinfo: dict[str, dict] = {}
    hashes: dict[str, str] = {}
    for name in SHADOW_TABLE_NAMES:
        t = out_tables[name]
        if write and t.num_rows:
            info = write_parquet(sdir / f"{name}.parquet", t, name)
            info["file"] = f"{name}.parquet"
            tinfo[name] = info
            hashes[name] = info["content_hash"]
        else:
            hashes[name] = content_hash(TB.sort_table(name, t))
            if t.num_rows:
                tinfo[name] = {"rows": t.num_rows, "content_hash": hashes[name]}
    summary = {
        "status": "WRITTEN" if write else "COMPUTED", "algo_version": SHADOW_ALGO_VERSION,
        "tables_version": TB.TABLES_VERSION, "replay_hash": cj.get("replay_hash"), "inputs_fingerprint": fp,
        "shadow_hash": shadow_hash(hashes), "table_hashes": hashes, "tables": tinfo, "params": params,
        "counts": _counts(out_tables),
        "generated_at": datetime.fromtimestamp(int(time.time()), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    if write:
        sdir.mkdir(parents=True, exist_ok=True)
        for p in sdir.glob("*.parquet"):
            if p.name not in {i["file"] for i in tinfo.values() if "file" in i}:
                p.unlink()
        atomic_write_json(sdir / "_shadow.json", summary)
    return summary
