"""Local Kalshi order book for one market. Prices in e4 (``6000`` = $0.60), quantities in hundredths
of a contract. YES asks are derived from NO bids: ``yes_ask_e4 = 10000 - best_no_bid_e4``.

Same units and derivation as the archive collector (research/kalshi_archive/collector/src/book.rs)
and the production ``CanonBook`` (apps/nba-001/src/v1/ws_book.rs). Parsing refuses sub-unit
precision rather than rounding.
"""

from __future__ import annotations

from typing import Optional

ONE_E4 = 10_000


class ParseError(ValueError):
    pass


def parse_fp(raw: object, scale: int) -> int:
    """``"0.6000"`` -> 6000 (scale 4); ``"12.00"`` -> 1200 (scale 2). Ints/floats accepted for cents
    payloads (``55`` -> 55 * 10**scale / 100 is NOT applied here; callers choose the mode)."""
    if isinstance(raw, bool) or raw is None:
        raise ParseError("empty")
    if isinstance(raw, int):
        return raw * (10 ** scale)
    if isinstance(raw, float):
        raw = repr(raw)
    s = str(raw).strip()
    neg = s.startswith("-")
    if neg:
        s = s[1:]
    if not s:
        raise ParseError("empty")
    if "." in s:
        ip, fp = s.split(".", 1)
    else:
        ip, fp = s, ""
    if (ip and not ip.isdigit()) or (fp and not fp.isdigit()) or (not ip and not fp):
        raise ParseError("not decimal")
    if len(fp) > scale:
        raise ParseError("too precise")
    v = int(ip or "0") * (10 ** scale) + (int(fp) * (10 ** (scale - len(fp))) if fp else 0)
    return -v if neg else v


def price_e4_from_cents(c: object) -> int:
    v = parse_fp(c, 2)  # cents with up to 2 decimals -> e4
    if not 0 <= v <= ONE_E4:
        raise ParseError("out of range")
    return v


def price_e4_from_dollars(d: object) -> int:
    v = parse_fp(d, 4)
    if not 0 <= v <= ONE_E4:
        raise ParseError("out of range")
    return v


def qty_h_from_contracts(q: object) -> int:
    return parse_fp(q, 2)


class Book:
    __slots__ = ("yes", "no", "_best_yes", "_best_no", "generation", "last_seq", "synced", "last_update_wall_ns")

    def __init__(self) -> None:
        self.yes: dict[int, int] = {}
        self.no: dict[int, int] = {}
        self._best_yes: Optional[int] = None
        self._best_no: Optional[int] = None
        self.generation = 0
        self.last_seq: Optional[int] = None
        self.synced = False
        self.last_update_wall_ns = 0

    # ---- mutation -------------------------------------------------------------------------------
    def load_snapshot(self, yes: list[tuple[int, int]], no: list[tuple[int, int]], wall_ns: int) -> None:
        self.yes = {p: q for p, q in yes if q > 0}
        self.no = {p: q for p, q in no if q > 0}
        self._best_yes = max(self.yes) if self.yes else None
        self._best_no = max(self.no) if self.no else None
        self.generation += 1
        self.synced = True
        self.last_update_wall_ns = wall_ns

    def apply_delta(self, side_yes: bool, price_e4: int, delta_h: int, wall_ns: int) -> bool:
        """Returns False (and leaves the book untouched) when the delta would go negative."""
        levels = self.yes if side_yes else self.no
        resting = levels.get(price_e4, 0)
        new = resting + delta_h
        if new < 0:
            return False
        if new == 0:
            levels.pop(price_e4, None)
            if side_yes and self._best_yes == price_e4:
                self._best_yes = max(levels) if levels else None
            elif not side_yes and self._best_no == price_e4:
                self._best_no = max(levels) if levels else None
        else:
            levels[price_e4] = new
            if side_yes:
                if self._best_yes is None or price_e4 > self._best_yes:
                    self._best_yes = price_e4
            else:
                if self._best_no is None or price_e4 > self._best_no:
                    self._best_no = price_e4
        self.last_update_wall_ns = wall_ns
        return True

    def mark_unsynced(self) -> None:
        self.synced = False

    # ---- queries --------------------------------------------------------------------------------
    @property
    def best_yes_bid_e4(self) -> Optional[int]:
        return self._best_yes

    @property
    def best_yes_ask_e4(self) -> Optional[int]:
        return None if self._best_no is None else ONE_E4 - self._best_no

    @property
    def best_yes_bid_qty_h(self) -> int:
        return 0 if self._best_yes is None else self.yes[self._best_yes]

    @property
    def best_yes_ask_qty_h(self) -> int:
        return 0 if self._best_no is None else self.no[self._best_no]

    def yes_bid_levels(self, n: int = 5) -> list[tuple[int, int]]:
        """Best-first (price_e4, qty_h)."""
        return sorted(self.yes.items(), key=lambda kv: -kv[0])[:n]

    def yes_ask_levels(self, n: int = 5) -> list[tuple[int, int]]:
        """Best-first (yes_ask_price_e4, qty_h) derived from NO bids."""
        return [(ONE_E4 - p, q) for p, q in sorted(self.no.items(), key=lambda kv: -kv[0])[:n]]

    def top(self) -> dict:
        return {
            "bid_e4": self._best_yes,
            "ask_e4": self.best_yes_ask_e4,
            "bid_qty_h": self.best_yes_bid_qty_h,
            "ask_qty_h": self.best_yes_ask_qty_h,
            "generation": self.generation,
            "synced": self.synced,
        }

    def walk_buy_yes(self, qty_h: int, limit_e4: int) -> tuple[int, int]:
        """Taker buy of YES: consume YES asks from best upward up to ``limit_e4``.
        Returns (filled_qty_h, cost_e4_times_qty_h) so that avg price = cost / filled."""
        remaining = qty_h
        cost = 0
        for price, avail in self.yes_ask_levels(n=10_000):
            if price > limit_e4 or remaining <= 0:
                break
            take = min(avail, remaining)
            cost += take * price
            remaining -= take
        return qty_h - remaining, cost

    def walk_sell_yes(self, qty_h: int, limit_e4: int) -> tuple[int, int]:
        """Taker sell of YES: hit YES bids from best downward down to ``limit_e4``."""
        remaining = qty_h
        proceeds = 0
        for price, avail in self.yes_bid_levels(n=10_000):
            if price < limit_e4 or remaining <= 0:
                break
            take = min(avail, remaining)
            proceeds += take * price
            remaining -= take
        return qty_h - remaining, proceeds

    def copy(self) -> "Book":
        b = Book()
        b.yes = dict(self.yes)
        b.no = dict(self.no)
        b._best_yes = self._best_yes
        b._best_no = self._best_no
        b.generation = self.generation
        b.last_seq = self.last_seq
        b.synced = self.synced
        b.last_update_wall_ns = self.last_update_wall_ns
        return b
