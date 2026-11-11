"""Maker execution simulator on the archive's top-of-book stream and public trade prints.

What exists: best bid/ask and displayed size after every change (collector receipt time), every public print
(price, count, taker side). What does not: our order, order-level queue, cancellations vs fills inside a level,
depth beyond the touch. A resting order's fill is therefore an inference under three stated scenarios:

  CONS : filled only when a print trades THROUGH our price (the whole level, including us, was consumed).
         Prints AT our price are assumed to go to orders ahead of us. A touch is never a fill.
  BASE : we join the back of the displayed size at arrival; the queue ahead shrinks only by prints at our price
         (no cancellations ahead of us are assumed); a print through our price fills us in full.
  OPT  : BASE, plus the queue ahead is capped by the smallest displayed size at our price while it is the best
         level (every size reduction is treated as a cancellation ahead of us).

Orders are post-only: an order that would be marketable when it arrives (0.5 s after the decision) is rejected.
All prices are YES cents on the YES book: BUY YES and SELL NO rest on the bid; BUY NO and SELL YES on the ask.
Taker orders execute 0.5 s after the decision at the opposite touch for at most the displayed size.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .common import NS, fee

LAT_NS = NS // 2
STALE_NS = 600 * NS


def book_of(side, action):
    return "B" if (side, action) in (("YES", "BUY"), ("NO", "SELL")) else "A"


def side_px(side, p_yes):
    return p_yes if side == "YES" else 100.0 - p_yes


@dataclass
class Fill:
    t: int
    j: int
    side: str
    action: str
    qty: float
    px: float          # cents of the contract side traded
    maker: bool
    fee: float


@dataclass
class Order:
    j: int
    side: str
    action: str
    qty: float
    P: float               # YES-book price (cents)
    book: str
    t_arr: int
    rem: float
    queue: float
    t_last: int
    behind: bool = False
    status: str = "OPEN"   # OPEN | FILLED | CANCELLED | REJECTED
    fills: list = field(default_factory=list)
    tag: str = ""


class Market:
    """Quotes + prints of one game, addressed by contract index."""

    def __init__(self, g, trades, specs, mode="BASE", lat_ns=LAT_NS):
        self.g, self.tr, self.specs, self.mode, self.lat = g, trades, specs, mode, lat_ns
        self.q = [g.quotes.get(s.ticker) for s in specs]
        self.t = [trades.get(s.ticker) for s in specs]
        self.det = [g.determined.get(s.ticker, 2 ** 62) for s in specs]
        self.deact = [g.deact.get(s.ticker, []) for s in specs]

    def top(self, j, t):
        q = self.q[j]
        if q is None or t >= self.det[j]:
            return None
        i = int(np.searchsorted(q.t, t, side="right")) - 1
        if i < 0 or not q.ok[i] or (t - q.t[i]) > STALE_NS:
            return None
        for a, b in self.deact[j]:
            if a <= t < b:
                return None
        return float(q.bid[i]), float(np.nan_to_num(q.bq[i])), float(q.ask[i]), float(np.nan_to_num(q.aq[i]))

    def mid(self, j, t):
        x = self.top(j, t)
        return None if x is None else 0.5 * (x[0] + x[2])

    # -- passive -------------------------------------------------------------------------------------------
    def post(self, j, side, action, qty, t_dec, price=None, tag=""):
        """Post-only resting order joining the best level of its natural side as seen at the decision time."""
        book = book_of(side, action)
        t_arr = t_dec + self.lat
        seen = self.top(j, t_dec)
        o = Order(j, side, action, qty, np.nan, book, t_arr, qty, 0.0, t_arr, tag=tag)
        if seen is None:
            o.status = "REJECTED"; return o
        P = price if price is not None else (seen[0] if book == "B" else seen[2])
        o.P = P
        x = self.top(j, t_arr)
        if x is None:
            o.status = "REJECTED"; return o
        bid, bq, ask, aq = x
        if (book == "B" and P >= ask) or (book == "A" and P <= bid):
            o.status = "REJECTED"; return o            # post-only: would cross
        if book == "B":
            o.queue = bq if P == bid else (0.0 if P > bid else 1e12); o.behind = P < bid
        else:
            o.queue = aq if P == ask else (0.0 if P < ask else 1e12); o.behind = P > ask
        if self.mode == "CONS":
            o.queue = 1e12
        return o

    def advance(self, o: Order, t_to: int):
        """Process prints in (o.t_last, t_to]. Appends fills; may set FILLED."""
        if o.status != "OPEN" or t_to <= o.t_last:
            return
        q, tr = self.q[o.j], self.t[o.j]
        if self.mode != "CONS" and q is not None:
            lo = int(np.searchsorted(q.t, o.t_last, side="right")); hi = int(np.searchsorted(q.t, t_to, side="right"))
            if hi > lo:
                px = q.bid[lo:hi] if o.book == "B" else q.ask[lo:hi]
                sz = q.bq[lo:hi] if o.book == "B" else q.aq[lo:hi]
                at = q.ok[lo:hi] & (px == o.P)
                if at.any():
                    if o.behind:                                   # our level became the touch: we are in it, at the back
                        o.queue = float(np.nan_to_num(sz[at][0])); o.behind = False
                    if self.mode == "OPT":
                        o.queue = min(o.queue, float(np.nanmin(sz[at])))
        if tr is not None:
            ia = int(np.searchsorted(tr.t, o.t_last, side="right")); ib = int(np.searchsorted(tr.t, t_to, side="right"))
            s = self.specs[o.j].series
            for m in range(ia, ib):
                y, n = tr.y[m], tr.n[m]
                if o.book == "B":
                    if tr.taker_yes[m] or y > o.P:
                        continue
                    through = y < o.P
                else:
                    if (not tr.taker_yes[m]) or y < o.P:
                        continue
                    through = y > o.P
                if through:
                    f = o.rem
                elif n <= o.queue + 1e-9:
                    o.queue -= n; continue
                else:
                    f = min(o.rem, n - o.queue); o.queue = 0.0
                px = side_px(o.side, o.P)
                o.fills.append(Fill(int(tr.t[m]), o.j, o.side, o.action, f, px, True, fee(s, f, px, maker=True)))
                o.rem -= f
                if o.rem <= 1e-9:
                    o.status = "FILLED"; break
        o.t_last = t_to

    def cancel(self, o: Order, t_dec: int):
        """Cancel requested at t_dec, effective after latency (fills in between stand)."""
        if o.status == "OPEN":
            self.advance(o, t_dec + self.lat)
            if o.status == "OPEN":
                o.status = "CANCELLED"

    # -- taker ---------------------------------------------------------------------------------------------
    def take(self, j, side, action, qty, t_dec):
        x = self.top(j, t_dec + self.lat)
        if x is None or qty <= 0:
            return []
        bid, bq, ask, aq = x
        if book_of(side, action) == "B":      # BUY YES / SELL NO would REST on the bid; as a taker they lift the ask
            p_yes, size = ask, aq
        else:
            p_yes, size = bid, bq
        f = min(qty, size)
        if f <= 0:
            return []
        px = side_px(side, p_yes)
        return [Fill(t_dec + self.lat, j, side, action, f, px, False, fee(self.specs[j].series, f, px, maker=False))]


class Ledger:
    def __init__(self):
        self.fills: list[Fill] = []
        self.pos: dict = {}        # (j, side) -> qty

    def add(self, fills):
        for f in fills:
            self.fills.append(f)
            k = (f.j, f.side)
            self.pos[k] = self.pos.get(k, 0.0) + (f.qty if f.action == "BUY" else -f.qty)

    def qty(self, j, side):
        return self.pos.get((j, side), 0.0)

    def cash(self):
        return sum((-f.qty * f.px / 100 if f.action == "BUY" else f.qty * f.px / 100) - f.fee for f in self.fills)

    def fees(self):
        return sum(f.fee for f in self.fills)

    def settle(self, specs, results):
        """Settlement value of open positions; None if any needed result is unknown."""
        v = 0.0
        for (j, side), q in self.pos.items():
            if abs(q) < 1e-9:
                continue
            r = results.get(specs[j].ticker)
            if r not in ("yes", "no"):
                return None
            v += q * (1.0 if r == ("yes" if side == "YES" else "no") else 0.0)
        return v

    def mark(self, mid_c):
        """Mark open positions at mid (YES cents array); NaN mid -> NaN."""
        v = 0.0
        for (j, side), q in self.pos.items():
            if abs(q) > 1e-9:
                m = mid_c[j]
                v += q * ((m if side == "YES" else 100 - m) / 100)
        return v
