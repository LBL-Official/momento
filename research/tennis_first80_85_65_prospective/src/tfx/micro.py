"""Order-book repricing window around a FIRST80 trigger (PREREGISTRATION section 12).

Window: ``MICRO_PRE_S`` before the trigger through ``MICRO_POST_S`` after (or until the match ends). It records only
OBSERVABLE microstructure: nothing here asserts a mechanism (e.g. "market makers reprice together"); it reports
what the book did so that hypothesis can be examined afterwards.

Per level (cents, YES-price terms; ask levels are NO bids at 100 - level):
  * quantity added / removed on the bid side at 79, 80 and on the ask side at 80..85;
  * removals are split into "explained by a print at that price" and "cancelled" using the same trade-credit window as the
    queue model;
  * best-bid / best-ask movement, spread, top-of-book change count (quote replacement frequency), aggressive trade flow
    (taker YES-buys vs YES-sells), 3-level depth imbalance, and the gaps between major repricing events (mid move of
    one cent or more).
"""
from __future__ import annotations

from collections import deque

from . import config as C
from .book import Book, ONE

MAJOR_MID2 = 2 * C.E4_PER_CENT          # a one-cent midpoint move


class MicroRecorder:
    """Rolling pre-window buffer; after ``arm`` it keeps accumulating until the post window closes."""

    def __init__(self) -> None:
        self.buf: deque = deque()
        self.pre_ns = C.MICRO_PRE_S * C.NS_PER_S
        self.post_ns = C.MICRO_POST_S * C.NS_PER_S
        self.t_trigger: int | None = None
        self.events: list[tuple] = []
        self.done = False

    def add(self, t: int, kind: str, a=None, b=None, c=None, d=None) -> None:
        """kind: 'D' delta(side, price, delta_h) | 'T' trade(taker, price, count) | 'Q' quote(bid, ask, bq/aq packed)"""
        if self.done:
            return
        rec = (t, kind, a, b, c, d)
        if self.t_trigger is None:
            self.buf.append(rec)
            horizon = t - self.pre_ns
            while self.buf and self.buf[0][0] < horizon:
                self.buf.popleft()
        else:
            if t > self.t_trigger + self.post_ns:
                self.done = True
                return
            self.events.append(rec)

    def arm(self, t_trigger: int) -> None:
        self.t_trigger = t_trigger
        self.events = list(self.buf)
        self.buf.clear()

    def stats(self) -> dict:
        if self.t_trigger is None:
            return {}
        t0 = self.t_trigger
        out: dict = {"pre": self._window(t0 - self.pre_ns, t0), "post": self._window(t0, t0 + self.post_ns)}
        return out

    def _window(self, a: int, b: int) -> dict:
        evs = [e for e in self.events if a <= e[0] <= b]
        added: dict[str, int] = {}
        removed: dict[str, int] = {}
        printed: dict[str, int] = {}
        buy_vol = sell_vol = 0
        quotes = []
        big_moves = []
        last_mid = None
        for t, kind, x, y, z, w in evs:
            if kind == "D":
                side, price, dh = x, y, z
                lvl = None
                if side == "yes":
                    lvl = ("bid", price // C.E4_PER_CENT)
                else:
                    lvl = ("ask", (ONE - price) // C.E4_PER_CENT)
                if lvl[1] in C.MICRO_LEVELS_C:
                    key = f"{lvl[0]}_{lvl[1]}"
                    if dh > 0:
                        added[key] = added.get(key, 0) + dh
                    elif dh < 0:
                        removed[key] = removed.get(key, 0) - dh
            elif kind == "T":
                taker, price, cnt = x, y, z
                if taker == "yes":
                    buy_vol += cnt
                    key = f"ask_{price // C.E4_PER_CENT}"
                elif taker == "no":
                    sell_vol += cnt
                    key = f"bid_{price // C.E4_PER_CENT}"
                else:
                    continue
                printed[key] = printed.get(key, 0) + cnt
            elif kind == "Q":
                bid, ask, imb = x, y, z
                quotes.append((t, bid, ask, imb))
                if bid is not None and ask is not None:
                    m2 = bid + ask
                    if last_mid is not None and abs(m2 - last_mid[1]) >= MAJOR_MID2:
                        big_moves.append(t)
                    if last_mid is None or abs(m2 - last_mid[1]) >= MAJOR_MID2:
                        last_mid = (t, m2)
        cancelled = {k: max(0, v - printed.get(k, 0)) for k, v in removed.items()}
        spreads = [q[2] - q[1] for q in quotes if q[1] is not None and q[2] is not None]
        bids = [q[1] for q in quotes if q[1] is not None]
        asks = [q[2] for q in quotes if q[2] is not None]
        imbs = [q[3] for q in quotes if q[3] is not None]
        span_s = max(1e-9, (b - a) / C.NS_PER_S)
        gaps = [(big_moves[i + 1] - big_moves[i]) / C.NS_PER_S for i in range(len(big_moves) - 1)]
        return {
            "n_events": len(evs), "n_top_changes": len(quotes), "top_changes_per_s": len(quotes) / span_s,
            "qty_added_h": added, "qty_removed_h": removed, "qty_printed_h": printed, "qty_cancelled_h": cancelled,
            "taker_buy_yes_h": buy_vol, "taker_sell_yes_h": sell_vol,
            "best_bid_min_e4": min(bids) if bids else None, "best_bid_max_e4": max(bids) if bids else None,
            "best_ask_min_e4": min(asks) if asks else None, "best_ask_max_e4": max(asks) if asks else None,
            "spread_mean_e4": (sum(spreads) / len(spreads)) if spreads else None,
            "spread_max_e4": max(spreads) if spreads else None,
            "depth_imbalance_mean": (sum(imbs) / len(imbs)) if imbs else None,
            "n_major_reprices": len(big_moves), "major_reprice_gap_s_mean": (sum(gaps) / len(gaps)) if gaps else None,
        }


def depth_imbalance(book: Book) -> float | None:
    b, a = book.depth_bid(3), book.depth_ask(3)
    return None if (b + a) == 0 else (b - a) / (b + a)
