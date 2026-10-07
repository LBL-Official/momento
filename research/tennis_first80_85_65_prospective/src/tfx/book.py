"""Order-book state used by the shadow engine (integer e4 prices, integer hundredths of a contract).

``yes`` holds resting YES bids, ``no`` holds resting NO bids. A NO bid at price ``n`` is a YES ask at ``10000 - n``
(exactly the archive replay's convention), so:

    best_bid = max(yes)               best_ask = 10000 - max(no)
    mid2     = best_bid + best_ask    (twice the midpoint; never rounded)

A ``Book`` is only DECIDABLE (``mid2`` / ``best_bid`` / ``best_ask`` returned) while ``trusted`` is True; after a
sequence fault the levels are kept for the record but nothing decides on them until the next snapshot.
"""
from __future__ import annotations

from bisect import bisect_left, insort
from typing import Iterable

ONE = 10_000


class Side:
    """Price -> qty with an ascending sorted price list (best bid / best NO bid is ``p[-1]``)."""

    __slots__ = ("q", "p")

    def __init__(self) -> None:
        self.q: dict[int, int] = {}
        self.p: list[int] = []

    def load(self, levels: Iterable[tuple[int, int]]) -> None:
        self.q = {int(p): int(q) for p, q in levels if int(q) > 0}
        self.p = sorted(self.q)

    def apply(self, price: int, delta: int) -> bool:
        cur = self.q.get(price, 0)
        nxt = cur + delta
        if nxt < 0:
            return False
        if nxt == 0:
            if cur:
                del self.q[price]
                del self.p[bisect_left(self.p, price)]
        else:
            if not cur:
                insort(self.p, price)
            self.q[price] = nxt
        return True

    def copy_levels(self) -> dict[int, int]:
        return dict(self.q)


class Book:
    __slots__ = ("yes", "no", "trusted", "ever_snapshot", "gen")

    def __init__(self) -> None:
        self.yes = Side()
        self.no = Side()
        self.trusted = False
        self.ever_snapshot = False
        self.gen = 0

    # ------------------------------------------------------------------ mutation
    def load(self, yes_levels: Iterable[tuple[int, int]], no_levels: Iterable[tuple[int, int]], gen: int = 0) -> None:
        self.yes.load(yes_levels)
        self.no.load(no_levels)
        self.trusted = True
        self.ever_snapshot = True
        self.gen = gen

    def apply(self, side: str, price: int, delta_h: int) -> bool:
        return (self.yes if side == "yes" else self.no).apply(price, delta_h)

    def fault(self) -> None:
        self.trusted = False

    # ------------------------------------------------------------------ reads (None unless trusted)
    def best_bid(self) -> tuple[int, int] | None:
        if not self.trusted or not self.yes.p:
            return None
        p = self.yes.p[-1]
        return p, self.yes.q[p]

    def best_ask(self) -> tuple[int, int] | None:
        if not self.trusted or not self.no.p:
            return None
        n = self.no.p[-1]
        return ONE - n, self.no.q[n]

    def mid2(self) -> int | None:
        bb, ba = self.best_bid(), self.best_ask()
        if bb is None or ba is None or bb[0] >= ba[0]:
            return None
        return bb[0] + ba[0]

    def spread(self) -> int | None:
        bb, ba = self.best_bid(), self.best_ask()
        return None if bb is None or ba is None else ba[0] - bb[0]

    def bid_qty_at(self, price: int) -> int:
        return self.yes.q.get(price, 0)

    def ask_qty_at(self, price: int) -> int:
        return self.no.q.get(ONE - price, 0)

    def depth_bid(self, n: int = 3) -> int:
        p = self.yes.p
        return sum(self.yes.q[x] for x in p[-n:])

    def depth_ask(self, n: int = 3) -> int:
        p = self.no.p
        return sum(self.no.q[x] for x in p[-n:])

    def walk_bids(self, qty_h: int, *, floor_e4: int | None = None,
                  taken: dict[int, int] | None = None) -> tuple[list[tuple[int, int]], int]:
        """Sell ``qty_h`` into the YES bids, best price first, never below ``floor_e4``.

        ``taken`` is liquidity this strategy already consumed in the same episode (the real book does not shrink in
        a shadow run), subtracted level by level. Returns ``([(price, qty)], unfilled_qty)``. Untrusted -> nothing."""
        out: list[tuple[int, int]] = []
        if not self.trusted:
            return out, qty_h
        left = qty_h
        for price in reversed(self.yes.p):
            if left <= 0:
                break
            if floor_e4 is not None and price < floor_e4:
                break
            avail = self.yes.q[price] - (taken.get(price, 0) if taken else 0)
            if avail <= 0:
                continue
            take = min(avail, left)
            out.append((price, take))
            left -= take
        return out, left

    def snapshot_levels(self) -> tuple[dict[int, int], dict[int, int]]:
        return self.yes.copy_levels(), self.no.copy_levels()
