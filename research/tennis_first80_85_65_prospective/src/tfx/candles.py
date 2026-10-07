"""One-minute bars built from the captured event stream, and the NAIVE candle verdict.

Purpose: measure the false result this study exists to prevent. A one-minute candle backtest that sees
``previous minute = 79`` and ``this minute high = 90`` reports "entered 80, hit 85: WIN" without any evidence that
an 80 bid was filled before the market escaped. We build the same candles from our own L2 stream and record
(a) what a naive candle backtest would have concluded and (b) the conservative candle-only classification of
PREREGISTRATION section 8, so AMBIGUITY_REPORT can show how many naive winners are NO TRADE once the sequence is known.

Bars are wall-clock minutes (``t // 60 s``). Per bar: mid open/high/low/close (mid2 / 2 in e4), best-bid and best-ask
highs/lows, trade price high/low, trade volume, and the number of events.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import config as C

NS_MIN = 60 * C.NS_PER_S

NAIVE_WIN, NAIVE_LOSS, NAIVE_NO_BARRIER, NAIVE_NO_ENTRY = "NAIVE_WIN", "NAIVE_LOSS", "NAIVE_NO_BARRIER", "NAIVE_NO_ENTRY"
CLEAN, SAME_BAR_UNCONFIRMED, NO_CANDLE_ENTRY = "CANDLE_CLEAN_ENTRY", "ENTRY_TARGET_SAME_BAR_UNCONFIRMED", "NO_CANDLE_ENTRY"


@dataclass(slots=True)
class Bar:
    minute: int
    mid_open: int | None = None      # mid2 (twice mid, e4)
    mid_high: int | None = None
    mid_low: int | None = None
    mid_close: int | None = None
    bid_high: int | None = None
    bid_low: int | None = None
    ask_high: int | None = None
    ask_low: int | None = None
    px_high: int | None = None       # last-trade yes price (e4)
    px_low: int | None = None
    px_open: int | None = None
    px_close: int | None = None
    volume_h: int = 0
    n_events: int = 0


def _mx(a, b):
    return b if a is None else (a if b is None else max(a, b))


def _mn(a, b):
    return b if a is None else (a if b is None else min(a, b))


class MinuteBars:
    def __init__(self) -> None:
        self.bars: dict[int, Bar] = {}

    def _bar(self, t: int) -> Bar:
        m = t // NS_MIN
        b = self.bars.get(m)
        if b is None:
            b = self.bars[m] = Bar(m)
        return b

    def on_quote(self, t: int, bid: int | None, ask: int | None) -> None:
        b = self._bar(t)
        b.n_events += 1
        if bid is not None:
            b.bid_high, b.bid_low = _mx(b.bid_high, bid), _mn(b.bid_low, bid)
        if ask is not None:
            b.ask_high, b.ask_low = _mx(b.ask_high, ask), _mn(b.ask_low, ask)
        if bid is not None and ask is not None and bid < ask:
            m2 = bid + ask
            if b.mid_open is None:
                b.mid_open = m2
            b.mid_high, b.mid_low, b.mid_close = _mx(b.mid_high, m2), _mn(b.mid_low, m2), m2

    def on_trade(self, t: int, yes_price: int, count_h: int) -> None:
        b = self._bar(t)
        b.n_events += 1
        b.volume_h += count_h
        if b.px_open is None:
            b.px_open = yes_price
        b.px_high, b.px_low, b.px_close = _mx(b.px_high, yes_price), _mn(b.px_low, yes_price), yes_price

    def ordered(self) -> list[Bar]:
        return [self.bars[k] for k in sorted(self.bars)]


def _hi(b: Bar) -> int | None:
    """Naive 'candle high' in mid2 units: last-trade high scaled to mid2 if present, else the mid high."""
    cands = []
    if b.px_high is not None:
        cands.append(2 * b.px_high)
    if b.mid_high is not None:
        cands.append(b.mid_high)
    return max(cands) if cands else None


def _lo(b: Bar) -> int | None:
    cands = []
    if b.px_low is not None:
        cands.append(2 * b.px_low)
    if b.mid_low is not None:
        cands.append(b.mid_low)
    return min(cands) if cands else None


def naive_candle_verdict(bars: list[Bar]) -> dict:
    """What a naive one-minute candle backtest says (entry at 80 in the first bar whose high reaches 80 after a bar
    that stayed below 80; target 85 / stop 65 tested from the ENTRY BAR INCLUSIVE; a bar containing both counts as the
    target). This is the biased reading the study quantifies, never a result."""
    prev_high = None
    entry_i = None
    for i, b in enumerate(bars):
        h = _hi(b)
        if h is None:
            continue
        if h >= C.MID2_80 and prev_high is not None and prev_high < C.MID2_80:
            entry_i = i
            break
        prev_high = h
    if entry_i is None:
        return {"naive_candle_outcome": NAIVE_NO_ENTRY, "naive_entry_minute": None, "naive_barrier_minute": None}
    for j in range(entry_i, len(bars)):
        h, l = _hi(bars[j]), _lo(bars[j])
        if h is not None and h >= C.MID2_TARGET:
            return {"naive_candle_outcome": NAIVE_WIN, "naive_entry_minute": bars[entry_i].minute,
                    "naive_barrier_minute": bars[j].minute}
        if l is not None and l <= C.MID2_STOP:
            return {"naive_candle_outcome": NAIVE_LOSS, "naive_entry_minute": bars[entry_i].minute,
                    "naive_barrier_minute": bars[j].minute}
    return {"naive_candle_outcome": NAIVE_NO_BARRIER, "naive_entry_minute": bars[entry_i].minute,
            "naive_barrier_minute": None}


def candle_only_class(prev_bar: Bar | None, entry_bar: Bar | None) -> str:
    """PREREGISTRATION section 8 when ONLY one-minute candles exist: an entry bar that originates below 80, reaches 80
    and also reaches 85 (or more) cannot prove an 80 fill before the target -> ENTRY_TARGET_SAME_BAR_UNCONFIRMED
    (NO CONFIRMED TRADE). Otherwise the entry bar is clean (still only a candle: not a fill)."""
    if entry_bar is None:
        return NO_CANDLE_ENTRY
    h = _hi(entry_bar)
    if h is not None and h >= C.MID2_TARGET:
        return SAME_BAR_UNCONFIRMED
    return CLEAN
