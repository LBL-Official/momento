"""Simulated fill engine for the market-maker game. PURE: no I/O, no network, never calls an order endpoint.

EVERYTHING HERE IS ASSUMED, NOT OBSERVED. A simulated fill is not a fill. Assumptions (all labelled on screen):
  * Resting orders (post-only): filled by archived PRINTS. conservative ("cons") = prints strictly through our price (bid: print < px; offer: print > px);
    optimistic ("opt") = at-or-through (bid: print <= px; offer: print >= px). Each print's contracts are consumed once, across all our orders.
    Queue position is unknowable (the archive has no order-level data), so the optimistic bound is NOT an upper bound on reality either (it ignores
    nothing about the queue; it just assumes we are first).
  * Sources with no prints (the 2 s ladder recorder) use QUOTE-CROSS fills: bid fills when the archived NO ask is <= (opt) / < (cons) our price, sized by the
    displayed ask size. Very few fills; labelled LOW FIDELITY.
  * Latency: an order or cancel reaches the exchange `lat` seconds after the user acts; fills only from prints AFTER arrival. After a cancel is effective,
    the conservative bound still lets prints up to `ambig` s later fill us (cancel race); the optimistic bound does not.
  * Post-only: a bid at or above the visible NO ask (offer at or below the visible NO bid) is rejected, at entry and again at arrival.
  * Takers: price = the visible L1 at arrival; size = displayed size when the source has sizes (both bounds), otherwise cons = prints in the next 5 s
    through the price (consumed once), opt = the full size at the touch. Depth beyond L1 is not in the archive; we never walk the book.
  * Fees: calc.fee: maker 0.0175 p(1-p), taker 0.07 p(1-p), per fill, rounded UP to the cent.
  * Engine time is quantized to 1 s so the result does not depend on how often the browser ticks (deterministic, rewind = re-simulation).
Positions are signed NO contracts: a NO offer with no inventory is a short NO, economically a YES bid at 100-p (same fee, same P&L).
"""
from __future__ import annotations
import heapq, math, sys
from bisect import bisect_right
from pathlib import Path
import importlib.util
_sp = importlib.util.spec_from_file_location("ncaab_calc", Path(__file__).resolve().parents[1] / "momento-ncaab" / "calc.py")   # by path: never shadows our own module names
calc = importlib.util.module_from_spec(_sp); _sp.loader.exec_module(calc)

EPS = 1e-9
GRID = 1.0            # engine time quantum (s)
SAMPLE = 2.0          # equity sampling grid (s)
TAKER_WINDOW = 5.0    # print-support window for takers when sizes are unknown (s)

def fee_usd(qty: float, px_c: float, maker: bool) -> float:
    return calc.fee(qty, px_c / 100.0, maker)

class Order:
    __slots__ = ("oid", "s", "side", "px", "qty", "filled", "placed", "arrive", "status", "end_fill", "scan", "cancel_eff", "reason", "qu", "qa")
    def __init__(self, oid, s, side, px, qty, placed, arrive):
        self.oid, self.s, self.side, self.px, self.qty, self.placed, self.arrive = oid, s, side, px, qty, placed, arrive
        self.filled = 0.0; self.status = "pending"; self.end_fill = math.inf; self.scan = arrive; self.cancel_eff = None; self.reason = ""; self.qu = 0.0; self.qa = 0.0
    def view(self):
        st = "cancelling" if self.status == "resting" and self.end_fill < math.inf else self.status
        return {"oid": self.oid, "s": self.s, "side": self.side, "px": self.px, "qty": self.qty, "filled": round(self.filled, 2), "status": st,
                "placed": self.placed, "arrive": self.arrive, "reason": self.reason}

class Engine:
    def __init__(self, feed, bound: str, lat: float = 1.0, ambig: float = 1.0, qa_default: float = 0.0):
        assert bound in ("cons", "opt")
        self.feed, self.bound, self.cons = feed, bound, bound == "cons"
        self.lat = float(lat); self.ambig = float(ambig) if self.cons else 0.0; self.qa_default = float(qa_default)
        self.t = None                      # engine time (quantized)
        self.orders: dict[int, Order] = {}; self.seq = 0; self.pend = []
        self.used: dict = {}
        self.cash = 0.0; self.fees = 0.0; self.realized = 0.0
        self.pos: dict[int, list] = {}      # s -> [signed qty, avg price in dollars]
        self.fills: list[dict] = []; self.log: list[dict] = []
        self.eq: list[tuple] = []           # (t, equity) on the SAMPLE grid
        self.peak = 0.0; self.maxdd = 0.0; self.underwater_s = 0.0; self.started = False
        self.n_taker_short = 0.0; self.settled = None

    # ------------------------------------------------------------------ time
    def start(self, t: float):
        if self.t is None: self.t = math.floor(t / GRID) * GRID; self._next_sample = math.ceil(self.t / SAMPLE) * SAMPLE

    def advance(self, t: float):
        """Run to floor(t) on the 1 s grid (events, fills, equity samples). Idempotent."""
        tq = math.floor(t / GRID) * GRID
        if self.t is None: self.start(t)
        while self.t + GRID <= tq + 1e-9:
            self._run_to(self.t + GRID); self.t += GRID
            while self._next_sample <= self.t + 1e-9:
                self._sample(self._next_sample); self._next_sample += SAMPLE

    def _run_to(self, x: float):
        while self.pend and self.pend[0][0] <= x + 1e-9:
            eff, _, kind, d = heapq.heappop(self.pend)
            self._fills(eff); self._apply(kind, d, eff)
        self._fills(x)

    def _push(self, eff, kind, d):
        self.seq += 1; heapq.heappush(self.pend, (eff, self.seq, kind, d))

    # ------------------------------------------------------------------ user actions (t = replay clock at the moment of the action)
    def place(self, t: float, s: int, side: str, px: int, qty: float, qa=None) -> dict:
        self.start(t)
        px = int(px); qty = round(float(qty), 2)
        if side not in ("bid", "offer"): return self._rej(t, "bad side")
        if not (1 <= px <= 99): return self._rej(t, "price must be 1..99 cents")
        if qty <= 0: return self._rej(t, "size must be > 0")
        nb, na, _, _ = self.feed.l1(s, t)
        bad = self._cross(side, px, nb, na)
        if bad: return self._rej(t, bad)
        self.seq += 1; o = Order(self.seq, s, side, px, qty, t, t + self.lat); o.qu = self.qa_default if qa is None else float(qa); self.orders[o.oid] = o
        self._push(o.arrive, "arrive", o); self.log.append({"t": t, "ev": "order", **o.view()})
        return {"ok": True, "oid": o.oid}

    def cancel(self, t: float, oid: int) -> dict:
        o = self.orders.get(oid)
        if o is None or o.status not in ("pending", "resting"): return {"ok": False, "reason": "not open"}
        if o.cancel_eff is None: o.cancel_eff = t + self.lat; self._push(o.cancel_eff, "cancel", o)
        self.log.append({"t": t, "ev": "cancel_sent", "oid": oid}); return {"ok": True}

    def take(self, t: float, s: int, side: str, qty: float, limit: int) -> dict:
        """side 'buy' = lift the NO ask (taker), 'sell' = hit the NO bid. limit in cents (max price for buy, min for sell)."""
        self.start(t); qty = round(float(qty), 2)
        if side not in ("buy", "sell") or qty <= 0 or not (1 <= int(limit) <= 99): return self._rej(t, "bad taker request")
        self._push(t + self.lat, "taker", {"s": s, "side": side, "qty": qty, "limit": int(limit), "sent": t})
        self.log.append({"t": t, "ev": "take_sent", "s": s, "side": side, "qty": qty, "limit": int(limit)}); return {"ok": True}

    def _rej(self, t, why):
        self.log.append({"t": t, "ev": "rejected", "reason": why}); return {"ok": False, "reason": why}

    @staticmethod
    def _cross(side, px, nb, na):
        if side == "bid" and na is not None and px >= na: return f"post-only: bid {px}c is at/above the NO ask {na:g}c (would take)"
        if side == "offer" and nb is not None and px <= nb: return f"post-only: offer {px}c is at/below the NO bid {nb:g}c (would take)"
        return None

    # ------------------------------------------------------------------ event application
    def _apply(self, kind, d, eff):
        if kind == "arrive":
            o = d
            if o.status != "pending": return
            if o.cancel_eff is not None and o.cancel_eff <= eff: o.status = "cancelled"; return
            nb, na, _, _ = self.feed.l1(o.s, eff); bad = self._cross(o.side, o.px, nb, na)
            if bad: o.status = "rejected"; o.reason = bad + " at arrival"; self.log.append({"t": eff, "ev": "rejected", "oid": o.oid, "reason": o.reason}); return
            o.status = "resting"; o.scan = eff; o.qa = self._queue_ahead(o, eff, nb, na)
        elif kind == "cancel":
            o = d
            if o.status == "resting": o.end_fill = eff + self.ambig
            elif o.status == "pending": o.status = "cancelled"
        elif kind == "taker": self._exec_taker(d, eff)
        elif kind == "taker_done": self._book(*d)

    def _queue_ahead(self, o, eff, nb, na):
        """Contracts assumed to be ahead of us at our price when the order arrives (used by the OPTIMISTIC bound only, for prints AT our price).
        Displayed size when we join the best level and the source has sizes; otherwise the user's assumption; 0 when we improve the touch."""
        nbs, nas = self.feed.l1(o.s, eff)[2:]
        best, sz = (nb, nbs) if o.side == "bid" else (na, nas)
        if best is None: return 0.0
        better = o.px > best if o.side == "bid" else o.px < best
        if better: return 0.0
        if o.px == round(best) and self.feed.sizes_known and sz is not None: return float(sz)
        return o.qu

    def _fills(self, x: float):
        for o in list(self.orders.values()):
            if o.status != "resting": continue
            hi = min(x, o.end_fill); lo = o.scan
            if hi > lo: self._scan_order(o, lo, hi); o.scan = hi
            if o.filled >= o.qty - EPS: o.status = "filled"
            elif o.end_fill <= x + 1e-9: o.status = "cancelled"

    def _scan_order(self, o: Order, lo: float, hi: float):
        want = o.qty - o.filled
        if want <= EPS: return
        if self.feed.has_prints:
            for (idx, pt, ppx, cnt) in self.feed.prints_between(o.s, lo, hi):
                if o.side == "bid": ok = ppx < o.px - EPS if self.cons else ppx <= o.px + EPS
                else: ok = ppx > o.px + EPS if self.cons else ppx >= o.px - EPS
                if not ok: continue
                avail = cnt - self.used.get((o.s, idx), 0.0)
                if avail <= EPS: continue
                if not self.cons and o.qa > EPS and abs(ppx - o.px) <= EPS:       # a print AT our price first works through the queue ahead of us
                    c = round(min(o.qa, avail), 2); o.qa = round(o.qa - c, 2); self.used[(o.s, idx)] = self.used.get((o.s, idx), 0.0) + c; avail = round(avail - c, 2)
                    if avail <= EPS: continue
                q = round(min(want, avail), 2)
                if q <= EPS: continue
                self.used[(o.s, idx)] = self.used.get((o.s, idx), 0.0) + q
                self._book(pt, o, o.side, o.px, q, True, "print"); want -= q
                if want <= EPS: return
        else:
            for (qt, nb, na, nbs, nas) in self.feed.snapshots_between(o.s, lo, hi):
                if o.side == "bid":
                    ok = na is not None and (na < o.px - EPS if self.cons else na <= o.px + EPS); lvl = na; sz = nas; key = (o.s, "a", na, nas)
                else:
                    ok = nb is not None and (nb > o.px + EPS if self.cons else nb >= o.px - EPS); lvl = nb; sz = nbs; key = (o.s, "b", nb, nbs)
                if not ok: continue
                avail = (sz if sz is not None else want) - self.used.get(key, 0.0)
                if avail <= EPS: continue
                q = round(min(want, avail), 2)
                if q <= EPS: continue
                self.used[key] = self.used.get(key, 0.0) + q
                self._book(qt, o, o.side, o.px, q, True, "quote-cross"); want -= q
                if want <= EPS: return

    def _exec_taker(self, d, eff):
        s, side, qty, lim = d["s"], d["side"], d["qty"], d["limit"]
        nb, na, nbs, nas = self.feed.l1(s, eff)
        px, sz = (na, nas) if side == "buy" else (nb, nbs)
        if px is None or (side == "buy" and px > lim + EPS) or (side == "sell" and px < lim - EPS):
            self.log.append({"t": eff, "ev": "taker_miss", "s": s, "side": side, "reason": "no visible price within the limit at arrival"}); return
        oside = "bid" if side == "buy" else "offer"
        if self.feed.sizes_known:
            q = round(min(qty, sz or 0.0), 2)
            if q > EPS: self._book(eff, None, oside, px, q, False, "taker L1-size", s=s)
            if q < qty - EPS: self.n_taker_short += qty - q
            return
        if not self.cons:
            self._book(eff, None, oside, px, qty, False, "taker L1-assumed", s=s); return
        # conservative, sizes unknown: only what prints support in the next TAKER_WINDOW s (consumed once). Booked at eff, announced at eff+window.
        q = 0.0
        for (idx, pt, ppx, cnt) in self.feed.prints_between(s, eff - 1e-9, eff + TAKER_WINDOW):
            if (side == "buy" and ppx <= px + EPS) or (side == "sell" and ppx >= px - EPS):
                a = cnt - self.used.get((s, idx), 0.0)
                if a > EPS:
                    t_ = round(min(qty - q, a), 2); self.used[(s, idx)] = self.used.get((s, idx), 0.0) + t_; q += t_
                    if q >= qty - EPS: break
        if q < qty - EPS: self.n_taker_short += qty - q
        if q > EPS: self._push(eff + TAKER_WINDOW, "taker_done", (eff, None, oside, px, round(q, 2), False, "taker print-supported", s))

    # ------------------------------------------------------------------ accounting
    def _book(self, t, o, side, px, q, maker, how, s=None):
        s = o.s if o is not None else s
        fee = fee_usd(q, px, maker); sgn = 1.0 if side == "bid" else -1.0
        self.cash += -sgn * px / 100.0 * q - fee; self.fees += fee
        if o is not None: o.filled += q
        p = self.pos.setdefault(s, [0.0, 0.0]); qq, a = p
        if qq == 0 or (qq > 0) == (sgn > 0):
            nq = qq + sgn * q; p[1] = (abs(qq) * a + q * px / 100.0) / abs(nq) if nq else 0.0; p[0] = nq
        else:
            closed = min(abs(qq), q); self.realized += (1.0 if qq > 0 else -1.0) * (px / 100.0 - a) * closed
            nq = qq + sgn * q
            if abs(nq) < EPS: p[0], p[1] = 0.0, 0.0
            elif (nq > 0) == (qq > 0): p[0] = nq
            else: p[0], p[1] = nq, px / 100.0
        p[0] = round(p[0], 2)
        self.fills.append({"t": t, "oid": o.oid if o else None, "s": s, "side": side, "px": px, "qty": round(q, 2), "maker": maker, "fee": fee, "how": how,
                           "kind": "NO bid" if side == "bid" else "NO offer"})
        if not maker: self.fills[-1]["kind"] = "NO take (buy)" if side == "bid" else "NO take (sell)"

    def mark(self, t: float):
        """Mark-to-bid value of the inventory (long NO at the NO bid, short NO at the NO ask: what flattening would cost, before exit fees)."""
        m = 0.0
        for s, (q, a) in self.pos.items():
            if abs(q) < EPS: continue
            nb, na, _, _ = self.feed.l1(s, t)
            m += q * self._mkpx(s, q, t)
        return m

    def equity(self, t: float): return self.cash + self.mark(t)

    def _sample(self, g):
        if not self.fills and not self.pos: return
        e = self.equity(g); self.eq.append((g, e))
        if not self.started: self.started = True; self.peak = max(0.0, e)
        if e > self.peak + 1e-9: self.peak = e
        else:
            if e < self.peak - 1e-9: self.underwater_s += SAMPLE
        self.maxdd = max(self.maxdd, self.peak - e)

    # ------------------------------------------------------------------ results
    def settle(self, no_wins: dict):
        """no_wins: {s: bool}. Contracts pay $1 per NO if the game total settles under the strike."""
        pay = sum(q * (1.0 if no_wins.get(s) else 0.0) for s, (q, _) in self.pos.items())
        self.settled = {"payoff": pay, "total": self.cash + pay, "by_strike": {s: {"q": q, "no_wins": bool(no_wins.get(s)), "value": q * (1.0 if no_wins.get(s) else 0.0)} for s, (q, _) in self.pos.items() if abs(q) > EPS}}
        return self.settled

    def summary(self, t: float) -> dict:
        mk = self.mark(t); tot = self.cash + mk
        unreal = sum(q * ((self._mkpx(s, q, t)) - a) for s, (q, a) in self.pos.items() if abs(q) > EPS)
        return {"bound": self.bound, "inventory": {s: {"q": q, "avg_c": round(100 * a, 2)} for s, (q, a) in self.pos.items() if abs(q) > EPS},
                "cash": round(self.cash, 2), "mark": round(mk, 2), "realized": round(self.realized, 2), "unrealized": round(unreal, 2), "fees": round(self.fees, 2),
                "total": round(tot, 2), "max_dd": round(self.maxdd, 2), "underwater_s": self.underwater_s, "n_fills": len(self.fills), "taker_short": round(self.n_taker_short, 2),
                "settled": self.settled}

    def _mkpx(self, s, q, t):
        nb, na, _, _ = self.feed.l1(s, t)
        if q > 0: return 0.0 if nb is None else nb / 100.0      # nothing bid = nothing to sell into: worth 0 to liquidate
        return 1.0 if na is None else na / 100.0                 # nothing offered = cover at the $1 cap
