"""Paper-only replay of one NCAAB totals game under one (entry, exit, cancel) policy. No network, no orders, no production access.

Time model: a 1 s grid of RECEIPT-time state (quotes as of wall_ns <= t, ESPN clock as of first_seen_ns <= t). The bot evaluates every loop_s
seconds (V1 loop), or every second for reactive logic (adverse cancel, E2, X2/X3 take-profit). A decision at t reaches the exchange at t + latency.
Fills are PRINT-ONLY: conservative = prints strictly through our price, optimistic = at-or-through; partial fills = sum of print counts, each print
consumed once. Queue position and displayed depth are unknowable in this archive; both bounds are labelled everywhere.
Cancel race: a cancel decided at t is effective at t + latency; prints up to AMBIG seconds after the effective time still fill us (ambiguous = no credit)."""
from __future__ import annotations
import heapq, math, sys
from bisect import bisect_right
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import calc
from .policies import CONSTANTS as C

AMBIG = C["ambig_s"]; EPS = 1e-9
MAKER, TAKER = True, False

def fee_c1(price_c: float, maker: bool) -> float:
    """V1 autobot.fee_c: cents for ONE contract (ceil to the cent), used only to reproduce V1's own take-profit test."""
    p = price_c / 100; rate = calc.MAKER_RATE if maker else calc.TAKER_RATE
    return 100 * math.ceil(rate * p * (1 - p) * 100 - 1e-9) / 100

def net_sale_c(price: float, qty: float, maker: bool) -> float:
    """Net cents per contract from selling qty at price (dollars) after the exchange fee."""
    return 100 * (price * qty - calc.fee(qty, price, maker)) / qty

class Order:
    __slots__ = ("kind", "s", "px", "arrive", "expire", "end_fill", "scan", "cancelled", "f0", "dead", "tag")
    def __init__(self, kind, s, px, arrive, expire=math.inf, f0=None, tag=""):
        self.kind, self.s, self.px, self.arrive, self.expire, self.f0, self.tag = kind, s, px, arrive, expire, f0, tag
        self.end_fill = math.inf; self.scan = arrive; self.cancelled = False; self.dead = False

class Sim:
    def __init__(self, G, pol, qty=25, lat=1.0, fill="cons", enforce_budget=True, ambig=AMBIG, taker_depth=None):
        self.G, self.pol, self.qty, self.lat, self.fill = G, pol, qty, lat, fill
        self.cons = fill == "cons"; self.depth = taker_depth or fill      # 'cons' = print-supported takers, 'opt' = L1-assumed-sufficient
        self.ambig = ambig; self.used = {}
        self.orders: list[Order] = []; self.pend = []; self.seq = 0
        self.cash = 0.0; self.fees = 0.0
        self.lot_q = 0.0; self.lot_cost = 0.0; self.lot_fee = 0.0; self.lot_s = -1; self.t_first = None
        self.cyc = None; self.cycles = []; self.fills_in = []; self.sales = []
        self.tk_busy = -1.0; self.age_done = set(); self.last_flat_try = -1e9
        self.forced_loss = 0.0; self.taker_attempts = 0; self.taker_fail = 0; self.taker_short = 0.0; self.canceled_before_fill = 0
        self.t_first_exit = None; self.t_full_exit = None; self.t_first_fill = None
        self.ft = G.fair_target() if pol["entry"] != "E2" else None

    # ------------------------------------------------------------------ primitives
    def L1(self, s, k):
        k = min(max(int(k), 0), self.G.n - 1)
        b, a = self.G.nb[s, k], self.G.na[s, k]
        return (None if math.isnan(b) or b <= 0.01 else float(b)), (None if math.isnan(a) else float(a))

    def kof(self, t): return min(max(int(t - self.G.T0), 0), self.G.n - 1)

    def _scan(self, s, side, px, t_a, t_b, want):
        """Prints with t_a < t <= t_b that fill an order at px. side 'buy' (our NO bid) or 'sell' (our NO offer)."""
        PT, PP, PC = self.G.PT[s], self.G.PP[s], self.G.PC[s]
        i0, i1 = bisect_right(PT, t_a), bisect_right(PT, t_b); out = []
        for i in range(i0, i1):
            p = PP[i]
            if side == "buy": ok = p < px - EPS if self.cons else p <= px + EPS
            else: ok = p > px + EPS if self.cons else p >= px - EPS
            if not ok: continue
            avail = PC[i] - self.used.get((s, i), 0.0)
            if avail <= EPS: continue
            q = min(want, avail); self.used[(s, i)] = self.used.get((s, i), 0.0) + q; out.append((PT[i], q)); want -= q
            if want <= EPS: break
        return out

    def push(self, eff, kind, data):
        self.seq += 1; heapq.heappush(self.pend, (eff, self.seq, kind, data))

    def process_until(self, t):
        while self.pend and self.pend[0][0] <= t:
            eff, _, kind, data = heapq.heappop(self.pend)
            self.run_fills(eff); self.apply(kind, data, eff)
        self.run_fills(t)

    def apply(self, kind, data, eff):
        if kind == "cancel":
            data.end_fill = min(data.end_fill, eff + self.ambig)
        elif kind == "taker":
            self.exec_taker(data, eff)

    def run_fills(self, t):
        for o in self.orders:
            if o.dead: continue
            lo, hi = max(o.scan, o.arrive), min(t, o.end_fill, o.expire)
            if hi > lo:
                if o.kind == "entry":
                    room = self.qty - self.lot_q
                    if self.lot_q > EPS and self.lot_s != o.s: room = 0.0
                    for ft, q in self._scan(o.s, "buy", o.px, lo, hi, max(room, 0.0)) if room > EPS else []:
                        self.entry_fill(o, ft, q)
                else:
                    for ft, q in self._scan(o.s, "sell", o.px, lo, hi, self.lot_q) if self.lot_q > EPS and self.lot_s == o.s else []:
                        self.sell(ft, q, o.px, MAKER, "offer")
                o.scan = hi
            if o.scan >= min(o.end_fill, o.expire) - 1e-12 and min(o.end_fill, o.expire) < math.inf: o.dead = True
            if o.kind == "entry" and self.qty - self.lot_q <= EPS: o.dead = True
            if o.kind == "exit" and self.lot_q <= EPS and o.scan >= o.arrive: o.dead = True
        if len(self.orders) > 8: self.orders = [o for o in self.orders if not o.dead]

    # ------------------------------------------------------------------ accounting
    def entry_fill(self, o, ft, q):
        px = o.px; fee = calc.fee(q, px, MAKER)
        self.cash -= px * q + fee; self.fees += fee
        if self.lot_q <= EPS:
            self.lot_s = o.s; self.t_first = ft; self.age_done = set(); self.k_first = self.kof(ft)
            self.cyc = {"s": o.s, "t0": ft, "k0": self.kof(ft), "qin": 0.0, "cost": 0.0, "fee_in": 0.0, "fq": 0.0, "sales": [], "kinds": set()}
        self.lot_q += q; self.lot_cost += px * q; self.lot_fee += fee
        f, _ = self.G.fair_c(o.s, self.kof(ft))
        c = self.cyc; c["qin"] += q; c["cost"] += px * q; c["fee_in"] += fee; c["fq"] += q * (f if f is not None else 100 * px)
        self.fills_in.append((ft, o.s, q, px))
        if self.t_first_fill is None: self.t_first_fill = ft

    def sell(self, ft, q, px, maker, kind, forced=False):
        q = min(q, self.lot_q)
        if q <= EPS: return 0.0
        fee = calc.fee(q, px, maker); frac = q / self.lot_q
        basis = (self.lot_cost + self.lot_fee) * frac
        self.cash += px * q - fee; self.fees += fee
        self.lot_cost -= self.lot_cost * frac; self.lot_fee -= self.lot_fee * frac; self.lot_q -= q
        self.cyc["sales"].append((ft, q, px, "maker" if maker else "taker")); self.cyc["kinds"].add("maker" if maker else "taker")
        self.sales.append((ft, q, px, maker, kind))
        pnl = px * q - fee - basis
        if forced and pnl < 0: self.forced_loss += pnl
        if self.t_first_exit is None: self.t_first_exit = ft - self.t_first_fill
        if self.lot_q <= EPS:
            self.lot_q = 0.0; self.lot_cost = self.lot_fee = 0.0; self.t_full_exit = ft - self.cyc["t0"]
            self.close_cycle(self.kof(ft), True)
        return q

    def close_cycle(self, k_end, closed):
        c = self.cyc
        if c is None: return
        c["k_end"] = k_end; c["closed"] = closed; self.cycles.append(c); self.cyc = None

    # ------------------------------------------------------------------ taker (reduce-only IOC at the observed L1 bid)
    def exec_taker(self, d, eff):
        s, req, lim, tag = d["s"], d["qty"], d["limit"], d["tag"]
        self.taker_attempts += 1
        if self.lot_q <= EPS or self.lot_s != s: return
        k = self.kof(eff); b, _ = self.L1(s, k)
        if b is None or b < lim - EPS: self.taker_fail += 1; return
        want = min(req, self.lot_q)
        if self.depth == "opt": q = want
        else:                                              # print-supported: volume traded at >= bid in the next 5 s, consumed once
            q = 0.0; PT, PP, PC = self.G.PT[s], self.G.PP[s], self.G.PC[s]
            for i in range(bisect_right(PT, eff), bisect_right(PT, eff + 5.0)):
                if PP[i] >= b - EPS:
                    a = PC[i] - self.used.get((s, i), 0.0)
                    if a > EPS:
                        t_ = min(want - q, a); self.used[(s, i)] = self.used.get((s, i), 0.0) + t_; q += t_
                        if q >= want - EPS: break
        if q < want - EPS: self.taker_short += want - q
        if q > EPS: self.sell(eff, q, b, TAKER, tag, forced=tag in ("aging", "flatten"))

    def send_taker(self, t, qty, limit, tag):
        self.push(t + self.lat, "taker", {"s": self.lot_s, "qty": qty, "limit": limit, "tag": tag}); self.tk_busy = t + self.lat + 0.5

    def cancel(self, o, t):
        if o.cancelled: return
        o.cancelled = True; self.push(t + self.lat, "cancel", o)

    def live_orders(self, kind):
        return [o for o in self.orders if o.kind == kind and not o.dead and not o.cancelled]

    # ------------------------------------------------------------------ entries
    def desired_price(self, k):
        G, p = self.G, self.pol
        t = G.tgt[k]
        if t < 0 or math.isnan(self.ft[k]): return None, None
        raw = math.floor(self.ft[k] - p["edge_c"] + 1e-9); nb_c, na_c = G.nbT[k], G.naT[k]
        px = min(raw, nb_c + 1, na_c - 1) if p["mode"] == "improve" else min(raw, nb_c)
        return (int(t), int(px)) if px >= 1 else (None, None)

    def entry_logic(self, k, t, is_pass):
        G, pol = self.G, self.pol
        live_ok = bool(G.newbid_ok[k]); cur = self.live_orders("entry"); cur = cur[-1] if cur else None
        if cur is not None and pol["cancel"] == "adverse" and t >= cur.arrive and cur.f0 is not None and live_ok:
            f, _ = G.fair_c(cur.s, k)
            if f is not None and f <= cur.f0 - C["adverse_c"] + 1e-9:
                self.cancel(cur, t); cur = None; self.canceled_before_fill += 1
        if not is_pass: return
        room = self.qty - self.lot_q
        if cur is not None:
            if not live_ok: self.cancel(cur, t); return
            s, d = self.desired_price(k)
            if d is not None and s == cur.s and d - 1 <= round(cur.px * 100) <= d: return
            self.cancel(cur, t)
        if not live_ok or room <= EPS: return
        if self.lot_q > EPS and G.tgt[k] != self.lot_s: return
        s, d = self.desired_price(k)
        if d is None: return
        arr = t + self.lat; exp = arr + C["ttl_s"] if pol["cancel"] == "ttl30" else math.inf
        f0, _ = G.fair_c(s, k)
        self.orders.append(Order("entry", s, d / 100.0, arr, exp, f0))

    def e2_logic(self, k, t):
        G = self.G; e2 = G.e2_events(); cfg = C["e2"]
        while self.e2_ptr < len(e2) and G.T0 + e2[self.e2_ptr][0] + cfg["obs_delay_s"] <= t:
            ek, s, pre = e2[self.e2_ptr]; self.e2_ptr += 1
            if self.qty - self.lot_q <= EPS or self.live_orders("entry") or not G.newbid_ok[ek]: continue
            if self.lot_q > EPS and self.lot_s != s: continue
            ka = self.kof(G.T0 + ek + cfg["obs_delay_s"]); _, na = self.L1(s, ka)
            px = pre / 100.0
            if na is not None: px = min(px, na - 0.01)
            if px < 0.01: continue
            arr = G.T0 + ek + cfg["obs_delay_s"] + self.lat
            self.orders.append(Order("entry", s, round(px, 2), arr, arr + cfg["hold_s"], None))

    # ------------------------------------------------------------------ exits
    def tick_target(self, cb_c, q):
        """Lowest integer-cent offer that nets >= +tp after the maker exit fee on the whole lot (cb_c includes the entry fee)."""
        for s in range(max(1, int(cb_c)), 100):
            if net_sale_c(s / 100.0, q, MAKER) - cb_c >= C["tp_net_c"] - 1e-9: return s
        return None

    def manage_offer(self, t, s, desired, band):
        cur = self.live_orders("exit"); cur = cur[-1] if cur else None
        if cur is not None:
            c = round(cur.px * 100)
            if (band and desired <= c <= desired + 1) or (not band and c == desired): return
            self.cancel(cur, t)
        self.orders.append(Order("exit", s, desired / 100.0, t + self.lat))

    def manage_exit(self, k, t, is_pass):
        G, ex, s = self.G, self.pol["exit"], self.lot_s
        b, a = self.L1(s, k); nbc = None if b is None else round(100 * b); nac = None if a is None else round(100 * a)
        q = self.lot_q; cb_c = 100 * (self.lot_cost + self.lot_fee) / q
        can_tk = t >= self.tk_busy
        if ex == "X0":
            if not is_pass or nbc is None or nac is None: return
            f, _ = G.fair_c(s, k)
            if f is None: return
            skew = 0.5 * q / 10
            s1 = min(99, max(math.ceil(f + 2.0 - skew - 1e-9), nac - 1, nbc + 1))
            self.manage_offer(t, s, s1, True)
            if can_tk and nbc - fee_c1(nbc, TAKER) - f >= 5.0 - 1e-9:
                self.send_taker(t, min(q, C["v1"]["take_clip"]), b, "ioc")
            return
        if is_pass:
            tg = self.tick_target(cb_c, q)
            if tg is not None: self.manage_offer(t, s, max(tg, nbc + 1 if nbc is not None else tg) if max(tg, (nbc or 0) + 1) <= 99 else tg, False)
        if ex in ("X2", "X3") and can_tk and b is not None:
            if net_sale_c(b, q, TAKER) - cb_c >= C["tp_net_c"] - 1e-9: self.send_taker(t, q, b, "tp"); return
        if ex == "X3" and b is not None:
            for thr in C["age_s"]:
                if thr in self.age_done or t - self.t_first < thr or not can_tk: continue
                self.age_done.add(thr)
                if net_sale_c(b, q, TAKER) - cb_c >= -C["age_max_loss_c"] - 1e-9:
                    for o in self.live_orders("exit"): self.cancel(o, t)
                    self.send_taker(t, q, b, "aging"); return
            if G.el[k] >= C["flatten_min"] and can_tk and t - self.last_flat_try >= 5.0:
                self.last_flat_try = t
                for o in self.live_orders("exit"): self.cancel(o, t)
                self.send_taker(t, q, 0.0, "flatten")

    # ------------------------------------------------------------------ main loop
    def run(self):
        G, pol = self.G, self.pol; self.e2_ptr = 0
        nz = np.nonzero(G.newbid_ok)[0]
        if len(nz) == 0 or not G.eligible: return self.finish()
        k0 = k = int(nz[0]); last_win = int(nz[-1]); kend = G.n - 1; ls = C["loop_s"]; ex = pol["exit"]; is_e2 = pol["entry"] == "E2"
        while k <= kend:
            t = G.T0 + k
            self.process_until(t)
            is_pass = (k - k0) % ls == 0
            if self.lot_q > EPS: self.manage_exit(k, t, is_pass)
            if is_e2: self.e2_logic(k, t)
            else: self.entry_logic(k, t, is_pass)
            window_over = k > last_win
            live_entry = bool(self.live_orders("entry")) or any(p[2] == "cancel" for p in self.pend)
            if window_over and self.lot_q <= EPS and not live_entry: break
            fast = (self.lot_q > EPS and ex in ("X2", "X3")) or (pol["cancel"] == "adverse" and live_entry and not is_e2)
            if is_e2:
                if self.lot_q <= EPS and not live_entry:
                    if self.e2_ptr >= len(G.e2_events()): break
                    nk = int(math.ceil(G.e2_events()[self.e2_ptr][0] + C["e2"]["obs_delay_s"])); k = max(k + 1, nk); continue
                k += 1 if (fast or live_entry or not window_over) else ls; continue
            k += 1 if fast else ls - (k - k0) % ls
        self.process_until(G.T0 + kend)
        return self.finish()

    # ------------------------------------------------------------------ settlement / liquidation / metrics
    def finish(self):
        G = self.G; kend = G.n - 1; tend = G.T0 + kend
        resid = self.lot_q; res = {}
        liq = 0.0; short = 0.0; payout = 0.0
        if resid > EPS:
            s = self.lot_s; b, _ = self.L1(s, kend)
            if b is None: liq_q = 0.0
            elif self.depth == "opt": liq_q = resid
            else:
                PT, PP, PC = G.PT[s], G.PP[s], G.PC[s]
                sup = sum(max(PC[i] - self.used.get((s, i), 0.0), 0.0) for i in range(bisect_right(PT, tend - 30.0), bisect_right(PT, tend)) if PP[i] >= b - EPS)
                liq_q = min(resid, sup)
            if liq_q > EPS: liq = b * liq_q - calc.fee(liq_q, b, TAKER)
            short = resid - liq_q
            payout = resid if G.no_wins[s] else 0.0
        self.close_cycle(kend, False) if self.cyc is not None else None
        # attribution per cycle (model-dependent: capture = fair-at-entry minus price paid; drift = exit minus fair-at-entry; carry = settlement minus fair-at-entry)
        cap = drift = carry = 0.0; mae = 0.0; resid_by_cycle = None
        for c in self.cycles:
            fbar = c["fq"] / c["qin"] if c["qin"] else 0.0
            cap += (c["fq"] - 100 * c["cost"]) / 100.0
            drift += sum(q * (100 * px - fbar) for _, q, px, _k in c["sales"]) / 100.0
            sold = sum(q for _, q, _, _ in c["sales"]); left = c["qin"] - sold
            if left > EPS and not c["closed"]: carry += left * ((100.0 if G.no_wins[c["s"]] else 0.0) - fbar) / 100.0
            seg = G.nb[c["s"], c["k0"]:c["k_end"] + 1]
            seg = seg[~np.isnan(seg)]
            if len(seg): mae = min(mae, 100 * (float(seg.min()) - c["cost"] / c["qin"]))
        acq = sum(c["qin"] for c in self.cycles)
        sold = sum(q for _, q, _, _, _ in self.sales)
        proceeds = sum(q * px for _, q, px, _, _ in self.sales)
        mo = {}
        for h in (15, 30, 60):
            num = den = 0.0
            for ft, s, q, px in self.fills_in:
                b, _ = self.L1(s, self.kof(ft + h))
                if b is None: continue
                num += q * (b - px) * 100; den += q
            mo[h] = (num, den)
        rt = {"maker/maker": 0, "maker/taker": 0, "taker/maker": 0, "other": 0, "maker/hold": 0}
        for c in self.cycles:
            ks = c["kinds"]
            if not ks: rt["maker/hold"] += 1
            elif ks == {"maker"}: rt["maker/maker"] += 1
            elif ks == {"taker"}: rt["maker/taker"] += 1
            else: rt["other"] += 1
        res.update(eligible=G.eligible, opps=G.opps, entered=acq > EPS, acq=acq, acq_cost=sum(c["cost"] for c in self.cycles),
                   entry_fees=sum(c["fee_in"] for c in self.cycles), sold=sold, proceeds=proceeds, cash=self.cash, fees=self.fees,
                   resid=resid, liq=liq, shortfall=short, payout=payout, net_liq=self.cash + liq, net_settle=self.cash + payout,
                   closed=bool(self.cycles) and all(c["closed"] for c in self.cycles), cycles=len(self.cycles), rt=rt,
                   t_first_exit=self.t_first_exit, t_full_exit=self.t_full_exit, markout={str(h): v for h, v in mo.items()}, mae_c=mae,
                   forced_loss=self.forced_loss, cap=cap, drift=drift, carry=carry, taker_attempts=self.taker_attempts, taker_fail=self.taker_fail,
                   taker_short=self.taker_short, cancels_adverse=self.canceled_before_fill, n_fills=len(self.fills_in))
        return res

def run_game(G, pol, **kw):
    return Sim(G, pol, **kw).run()
