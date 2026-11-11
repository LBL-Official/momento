"""Continuous team-total market maker, 100% post-only (research simulation; submits nothing).

Clock: decisions every second (5 s as a sensitivity) on collector receipt time, using only the book and signals at
or before the decision. An order placed or repriced at t becomes live at t + 0.5 s; the order it replaces stays live
until then, so prints in that half second still hit the OLD order. A new order that would cross at t + 0.5 s is
rejected (post-only). Replay is deterministic: the only random element (the sign-randomised placebo) is seeded by
crc32 of the game key.

Both quotes are BUY orders: the bid buys YES at pb; the offer buys NO at 100 - pa. YES and NO of one contract net to
$1. There is NO taker order anywhere: inventory that passive quotes cannot close is held to settlement inside the
inventory caps. In the last two minutes, and outside the quoting band, only inventory-reducing quotes are posted.

Fills are inferred from public prints (a touch is never a fill). Per order, with V_at = taker volume that hit our
side AT our price and V_thr = taker volume that traded THROUGH it (a worse price for the taker):
    fill = min(remaining, max(0, V_at - queue_ahead) + V_thr),   queue_ahead -= V_at
  CONS : queue_ahead = infinity (only volume that traded through our price fills us)
  BASE : queue_ahead = displayed size at our price when the order arrives (back of the queue, nobody ahead cancels)
  OPT  : BASE, and queue_ahead is capped by the displayed size at our price at each later decision time
  SHARE: no queue order at all: we receive our size / (our size + size displayed at arrival) of every print at our
         price, plus the volume that traded through (a random-position model, used as a sensitivity only)
An order that improves the touch has queue 0 in BASE / OPT and is filled by volume that hit the old touch. Whether
other makers would have re-quoted in front of it cannot be known from the archive.

Policy switches (every threshold fixed before the comparison; see scripts/s04_backtest.py for the registry):
  improve   : quote one tick inside the touch when the spread is >= 3c          back_all : quote this many ticks BEHIND the touch
  skew      : |x| >= theta -> favourable side one tick more aggressive (kept passive), adverse side `back` ticks behind
  cancel    : |x| >= theta -> adverse side not quoted
  inv       : |net| >= inv_soft -> the adding side steps back a tick, the reducing side steps in; |net| >= inv_cap -> adding side off
  shock     : no quotes for shock_s seconds after a score change is seen
  one_sided : quote only the side the residual favours (plus the reducing side when inventory is held)
  fv        : fair-value quoting.  F = mid + fv_k * x ;  bid = floor(F - comp - g), ask = ceil(F + comp - g),
              g = gamma * net / inv_soft ticks; both clipped to stay passive
  hedge     : after team-total fills, rest post-only orders in the at-the-money total and margin contracts sized to
              bring the home-mean and away-mean deltas back to zero (a hedge that does not fill stays unhedged)
  refresh_s : cancel and re-post every refresh_s seconds (gives up queue priority)
  excl      : (lo, hi) mid range NOT quoted (wings-only);  lo / hi : quoting band
  signal_mode: real | randsign | flip | lagged | none        x = -slope * delta (cents, YES price move at full convergence)
"""
from __future__ import annotations

import collections, json, math, zlib
from dataclasses import dataclass

import numpy as np

NS = 1_000_000_000
LAT = NS // 2
INF = 1e12
MAKER_FEE = {"KXNBASPREAD": 0.0175, "KXNBATOTAL": 0.0175, "KXNBAGAME": 0.0175, "KXNBATEAMTOTAL": 0.0}
MARKS = (15, 30, 60, 120, 300)


@dataclass
class Policy:
    name: str
    improve: bool = False
    back_all: int = 0
    skew: bool = False
    cancel: bool = False
    inv: bool = False
    shock: bool = False
    one_sided: bool = False
    fv: bool = False
    hedge: bool = False
    signal_mode: str = "real"
    theta: float = 1.5
    back: int = 2
    size: float = 5.0
    inv_soft: float = 5.0
    inv_cap: float = 15.0
    shock_s: float = 10.0
    lo: float = 20.0
    hi: float = 80.0
    excl: tuple | None = None
    estimator: str = "dflex"
    fv_k: float = 0.33
    comp: float = 3.0
    gamma: float = 1.0
    refresh_s: float = 0.0


class Game:
    """One game's quoting panel. `path` = the 5 s panel (prep/); with fine=True the books, prints and clock come from
    the 1 s panel (prep1/) and the signals from the 5 s panel row at or before each decision."""

    def __init__(self, path, fine=True):
        z5 = np.load(path, allow_pickle=True)
        self.meta = json.loads(str(z5["meta"]))
        self.specs = self.meta["specs"]
        if fine:
            z = np.load(path.replace("/prep/", "/prep1/"), allow_pickle=True)
            i5 = z["i5"]
            px = lambda k: np.where(z[k] == 255, np.nan, z[k].astype(float))
            self.step_s = float(z["step"])
        else:
            z = z5; i5 = np.arange(len(z5["t"]))
            px = lambda k: z[k].astype(float)
            self.step_s = 5.0
        self.t = z["t"]; self.N = len(self.t)
        self.k20m = int(round(1200 / self.step_s))
        self.bid, self.ask, self.bid2, self.ask2 = px("bid"), px("ask"), px("bid2"), px("ask2")
        self.bq, self.aq, self.bq2, self.aq2 = (np.nan_to_num(z[k].astype(float)) for k in ("bq", "aq", "bq2", "aq2"))
        self.mid = (self.bid + self.ask) / 2
        self.tau = z["tau"]; self.shock = z["shock"]; self.result = z["result"]
        self.sig = {k: z5[k][i5] for k in ("dflex", "dnorm", "dmed")}
        self.slope5 = z5["slope"].astype(float); self.i5 = i5
        self.sh, self.sa = z["sh"], z["sa"]
        tt, tj = z["tt"], z["tj"]
        self.tt = tt
        self.ty, self.tn, self.tk = z["ty"].astype(float), z["tn"].astype(float), z["tk"]
        n = len(self.specs)
        self.plo = np.zeros((n, self.N + 1), np.int64); self.pmid = np.zeros((n, self.N), np.int64)
        edges = np.r_[self.t, self.t[-1] + int(self.step_s * NS)]
        for j in range(n):
            a, b = np.searchsorted(tj, [j, j + 1])
            self.plo[j] = a + np.searchsorted(tt[a:b], edges, side="right")
            self.pmid[j] = a + np.searchsorted(tt[a:b], self.t + LAT, side="right")
        self.tt_idx = [j for j, s in enumerate(self.specs) if s[5] == "TEAM_TOTAL"]
        self.team = {j: (0 if self.specs[j][1] == "H" else 1) for j in self.tt_idx}
        self.fee = [MAKER_FEE.get(s[4], 0.0175) for s in self.specs]

    def slope_at(self, i, j):
        return self.slope5[self.i5[i], j]


def _vols(G: Game, a, b, P, bid_side):
    """(V_at, V_thr) of taker volume against a resting order at YES price P in prints [a, b)."""
    y = G.ty[a:b]; n = G.tn[a:b]; k = G.tk[a:b]
    if bid_side:
        m = ~k
        return float(n[m & (y == P)].sum()), float(n[m & (y < P)].sum())
    return float(n[k & (y == P)].sum()), float(n[k & (y > P)].sum())


def xbucket(v):
    """Residual aligned with the order's side: -2 strongly adverse .. +2 strongly favourable."""
    return -2 if v <= -3 else -1 if v <= -1.5 else 0 if v < 1.5 else 1 if v < 3 else 2


def run(G: Game, pol: Policy, mode: str, keep_path: bool = False, watch=None) -> dict:
    N = G.N; step = G.step_s
    d = G.sig[pol.estimator].copy()
    if pol.signal_mode == "randsign":
        rng = np.random.default_rng(zlib.crc32(G.meta["game"].encode()))
        d = d * rng.choice([-1.0, 1.0], 2)[None, :]
    elif pol.signal_mode == "flip":
        d = -d
    elif pol.signal_mode == "lagged":
        d = np.vstack([np.full((G.k20m, 2), np.nan), d[:-G.k20m]]) if N > G.k20m else np.full_like(d, np.nan)
    elif pol.signal_mode == "none":
        d = np.zeros_like(d)
    real_d = G.sig["dflex"]                      # the true residual, used ONLY to label orders and fills in the diagnostics
    kk = [int(round(h / step)) for h in MARKS]
    orders = {}        # (j, side) -> [P, queue, rem, behind, got_fill, i_placed, level, xb_place, queue0]
    yq = {}; nq = {}; cost = {}
    cash = 0.0; fees = 0.0
    st = dict(submitted=0, filled_orders=0, cancels=0, rejected=0, fills=0, qty=0.0, spread=0.0, order_steps=0, quote_steps=0, hedge_fills=0, hedge_qty=0.0,
              hedge_submitted=0, cap_peak=0.0)
    mk = [0.0] * len(MARKS)
    sec = collections.defaultdict(float)         # exposure: (xb, level, spread bucket, shock, wing) -> order-seconds
    fl = collections.defaultdict(lambda: [0.0] * (4 + len(MARKS)))   # fills: same key + pre-positioned flag -> n, qty, spread$, markouts$, settlement$
    fills = []; olog = []; qlog = []
    last_shock = -10 ** 9
    eq_path = np.zeros(N); inv_path = np.zeros(N)
    hedge_js = [j for j, s in enumerate(G.specs) if s[5] in ("TOTAL", "SPREAD")] if pol.hedge else []
    mid, bid, ask = G.mid, G.bid, G.ask

    def real_x(i, j):
        sl = G.slope_at(i, j); dd = real_d[i, G.team[j]]
        return -sl * dd if (sl == sl and dd == dd) else 0.0

    def apply_fill(j, side, qty, o, i):
        nonlocal cash, fees
        P = o[0]
        px = P if side == 0 else 100 - P
        f = G.fee[j] * qty * (px / 100) * (1 - px / 100)
        cash -= qty * px / 100 + f; fees += f
        book = yq if side == 0 else nq
        book[j] = book.get(j, 0.0) + qty
        cost[(j, side)] = cost.get((j, side), 0.0) + qty * px / 100
        m0 = mid[i, j]
        sgn = 1 if side == 0 else -1
        tt_ = G.specs[j][5] == "TEAM_TOTAL"
        ms = []
        for h, k in zip(MARKS, kk):
            m1 = mid[min(i + k, N - 1), j]
            ms.append((m1 - m0) * sgn if (m1 == m1 and m0 == m0) else float("nan"))
        e0 = (m0 - P) * sgn if m0 == m0 else float("nan")
        if tt_:
            st["fills"] += 1; st["qty"] += qty
            if e0 == e0:
                st["spread"] += qty * e0 / 100
            for q_, v in enumerate(ms):
                if v == v:
                    mk[q_] += qty * v / 100
            x = real_x(i, j)
            xb = xbucket(x if side == 0 else -x)
            sp = ask[i, j] - bid[i, j]
            key = (xb, o[6], 0 if sp <= 2 else 1 if sp <= 4 else 2 if sp <= 6 else 3, int((i - last_shock) * step < 10), int(not 35 <= (m0 if m0 == m0 else 50) <= 65),
                   int(o[7] == 0 and xb >= 1))
            a_ = fl[key]
            a_[0] += 1; a_[1] += qty
            if e0 == e0:
                a_[2] += qty * e0 / 100
            for q_, v in enumerate(ms):
                if v == v:
                    a_[3 + q_] += qty * v / 100
            r_ = G.result[j]
            if r_ == r_:
                a_[3 + len(MARKS)] += qty * (100 * r_ - P) * sgn / 100       # value at settlement minus price paid
        else:
            st["hedge_fills"] += 1; st["hedge_qty"] += qty
        if keep_path:
            fills.append(dict(i=int(i), t=int(G.t[i]), j=int(j), ticker=G.specs[j][0], side="YES" if side == 0 else "NO", qty=round(float(qty), 2), yes_px=float(P),
                              paid_c=float(px), mid=None if m0 != m0 else float(m0), edge_c=None if e0 != e0 else round(float(e0), 2),
                              mark={str(h): (None if v != v else round(float(v), 2)) for h, v in zip(MARKS, ms)}, queue0=None if o[8] >= INF else float(o[8]),
                              age_s=float((i - o[5]) * step), x_place=o[9] if len(o) > 9 else None, x_fill=round(float(real_x(i, j)), 2) if tt_ else None, tt=bool(tt_)))

    def desired_tt(i, j):
        """-> (pb, pa, x, why)"""
        b, a = bid[i, j], ask[i, j]
        if not (b == b and a == a) or a <= b:
            return None, None, 0.0, "no usable book"
        m = (a + b) / 2
        net = yq.get(j, 0.0) - nq.get(j, 0.0)
        out_band = not (pol.lo <= m <= pol.hi) or (pol.excl is not None and pol.excl[0] <= m <= pol.excl[1])
        if G.tau[i] <= 2 / 48 or out_band:
            why = "run-off (last 2 min)" if G.tau[i] <= 2 / 48 else "outside quoting band"
            if net > 0.5:
                return None, a, 0.0, why + ": offer only, to reduce a long"
            if net < -0.5:
                return b, None, 0.0, why + ": bid only, to reduce a short"
            return None, None, 0.0, why + ": flat, no quotes"
        if pol.shock and (i - last_shock) * step < pol.shock_s:
            return None, None, 0.0, "score change seen: quotes pulled"
        x = 0.0
        sl = G.slope_at(i, j); dd = d[i, G.team[j]]
        if sl == sl and dd == dd:
            x = -sl * dd
        why = []
        fav = 0
        if abs(x) >= pol.theta:
            fav = 1 if x > 0 else -1
        if pol.fv:
            F = m + pol.fv_k * x
            g = pol.gamma * net / pol.inv_soft
            pb = math.floor(F - pol.comp - g); pa = math.ceil(F + pol.comp - g)
            pb = min(pb, a - 1); pa = max(pa, b + 1)
            why.append(f"fair {F:.1f} (mid {m:.1f} + {pol.fv_k:g}*{x:+.1f}), comp {pol.comp:g}, inv shift {g:+.1f}")
            if pol.cancel and fav:
                if fav > 0:
                    pa = None
                else:
                    pb = None
                why.append("adverse side cancelled")
        else:
            pb, pa = b, a
            if pol.improve and a - b >= 3:
                pb, pa = b + 1, a - 1; why.append("one tick inside")
            if pol.back_all:
                pb, pa = b - pol.back_all, a + pol.back_all; why.append(f"{pol.back_all} tick(s) behind the touch")
            if not why:
                why.append("join touch")
            if pol.one_sided:
                if fav == 0:
                    pb = pa = None; why = ["residual small: no quote"]
                elif fav > 0:
                    pa = None; why.append(f"residual {x:+.1f}c: bid only")
                else:
                    pb = None; why.append(f"residual {x:+.1f}c: offer only")
                if net > 0.5 and pa is None:
                    pa = a; why.append("offer to reduce long")
                if net < -0.5 and pb is None:
                    pb = b; why.append("bid to reduce short")
            elif fav and (pol.skew or pol.cancel):
                if fav > 0:
                    if pol.skew and pb is not None and a - pb >= 2:
                        pb += 1
                    pa = None if pol.cancel else (pa + pol.back if pa is not None else None)
                    why.append(f"residual {x:+.1f}c: YES cheap -> bid in, offer {'off' if pol.cancel else 'back'}")
                else:
                    if pol.skew and pa is not None and pa - b >= 2:
                        pa -= 1
                    pb = None if pol.cancel else (pb - pol.back if pb is not None else None)
                    why.append(f"residual {x:+.1f}c: YES rich -> offer in, bid {'off' if pol.cancel else 'back'}")
            if pol.inv:
                if net >= pol.inv_soft:
                    if pb is not None:
                        pb -= 1
                    if pa is not None and pa - 1 > b and (pb is None or pa - 1 > pb):
                        pa -= 1
                    why.append(f"long {net:.0f}: bid back, offer in")
                elif net <= -pol.inv_soft:
                    if pa is not None:
                        pa += 1
                    if pb is not None and pb + 1 < a and (pa is None or pb + 1 < pa):
                        pb += 1
                    why.append(f"short {-net:.0f}: offer back, bid in")
        if net >= pol.inv_cap and pb is not None:
            pb = None; why.append("long cap: no bid")
        if net <= -pol.inv_cap and pa is not None:
            pa = None; why.append("short cap: no offer")
        if pb is not None and (pb < 1 or pb >= a):
            pb = None
        if pa is not None and (pa > 99 or pa <= b):
            pa = None
        return pb, pa, x, "; ".join(why)

    def end_order(key, i, reason):
        o = orders.pop(key)
        if keep_path and (watch is None or key[0] in watch):
            olog.append(dict(j=int(key[0]), ticker=G.specs[key[0]][0], side="bid" if key[1] == 0 else "offer", px=float(o[0]), i0=int(o[5]), i1=int(i), t0=int(G.t[o[5]]),
                             t1=int(G.t[min(i, N - 1)]), queue0=None if o[8] >= INF else float(o[8]), level=int(o[6]), filled=bool(o[4]), end=reason))

    def place(i, j, side, P, qty, tt_=True):
        key = (j, side)
        o = orders.get(key)
        if o is not None and P is not None and o[0] == P and o[2] > 1e-9 and not (pol.refresh_s and (i - o[5]) * step >= pol.refresh_s):
            if o[3]:
                if side == 0 and bid[i, j] == P:
                    o[1], o[3] = (INF if mode == "CONS" else G.bq[i, j]), False
                elif side == 1 and ask[i, j] == P:
                    o[1], o[3] = (INF if mode == "CONS" else G.aq[i, j]), False
            elif mode == "OPT":
                if side == 0 and bid[i, j] == P:
                    o[1] = min(o[1], G.bq[i, j])
                elif side == 1 and ask[i, j] == P:
                    o[1] = min(o[1], G.aq[i, j])
            return
        if o is not None:
            st["cancels"] += 1
            end_order(key, i, "repriced" if P is not None else "cancelled")
        if P is None or qty < 1:
            return
        b2, a2 = G.bid2[i, j], G.ask2[i, j]
        st["submitted" if tt_ else "hedge_submitted"] += 1
        if not (b2 == b2 and a2 == a2) or (side == 0 and P >= a2) or (side == 1 and P <= b2):
            st["rejected"] += 1
            if keep_path and (watch is None or j in watch):
                olog.append(dict(j=int(j), ticker=G.specs[j][0], side="bid" if side == 0 else "offer", px=float(P), i0=int(i), i1=int(i), t0=int(G.t[i]), t1=int(G.t[i]),
                                 queue0=None, level=0, filled=False, end="rejected (would cross)"))
            return
        if side == 0:
            q, behind, lvl = (G.bq2[i, j], False, 0) if P == b2 else ((0.0, False, 1) if P > b2 else (INF, True, -1))
        else:
            q, behind, lvl = (G.aq2[i, j], False, 0) if P == a2 else ((0.0, False, 1) if P < a2 else (INF, True, -1))
        q0 = q
        if mode == "CONS":
            q = INF
        x = real_x(i, j) if tt_ else 0.0
        orders[key] = [P, q, qty, behind, False, i, lvl, xbucket(x if side == 0 else -x), q0, round(float(x), 2)]

    def process(i, phase):
        for key in list(orders):
            j, side = key
            a = G.plo[j, i] if phase == 0 else G.pmid[j, i]
            b = G.pmid[j, i] if phase == 0 else G.plo[j, i + 1]
            if b <= a:
                continue
            o = orders[key]
            vat, vthr = _vols(G, a, b, o[0], side == 0)
            if vat == 0.0 and vthr == 0.0:
                continue
            if mode == "SHARE":       # proportional share of at-price volume: our size against the size displayed when we arrived
                share = 0.0 if o[8] >= INF else o[2] / (o[2] + o[8])
                f = min(o[2], vat * share + vthr)
            else:
                f = min(o[2], max(0.0, vat - o[1]) + vthr)
                o[1] = max(0.0, o[1] - vat)
            if f > 1e-9:
                apply_fill(j, side, f, o, i)
                if not o[4]:
                    o[4] = True; st["filled_orders"] += 1
                o[2] -= f
                if o[2] <= 1e-9:
                    end_order(key, i, "filled")

    def ladder_slope(i, j):
        s = G.specs[j]; best = None
        for k, s2 in enumerate(G.specs):
            if k != j and s2[1] == s[1] and s2[3] == s[3] and s2[5] == s[5] and mid[i, k] == mid[i, k] and abs(s2[2] - s[2]) <= 4:
                f = abs(mid[i, k] - mid[i, j]) / max(abs(s2[2] - s[2]), 1e-9)
                best = f if best is None else max(best, f)
        return best if (best is not None and best == best) else None

    prev_q = {}
    for i in range(N - 1):
        if G.shock[i]:
            last_shock = i
        process(i, 0)
        live = 0
        shock_now = int((i - last_shock) * step < 10)
        for j in G.tt_idx:
            b_, a_ = bid[i, j], ask[i, j]
            has = (j, 0) in orders or (j, 1) in orders or j in yq or j in nq
            if not has and not (b_ == b_ and a_ == a_ and pol.lo <= (a_ + b_) / 2 <= pol.hi):
                continue
            pb, pa, x, why = desired_tt(i, j)
            net = yq.get(j, 0.0) - nq.get(j, 0.0)
            place(i, j, 0, pb, min(pol.size, pol.inv_cap - net))
            place(i, j, 1, pa, min(pol.size, pol.inv_cap + net))
            if keep_path and (watch is None or j in watch) and prev_q.get(j) != (pb, pa, why.split(" (")[0][:24]):
                prev_q[j] = (pb, pa, why.split(" (")[0][:24])
                qlog.append(dict(i=int(i), t=int(G.t[i]), j=int(j), pb=pb, pa=pa, x=round(float(x), 2), net=float(net), why=why))
            rx = real_x(i, j)
            sp = a_ - b_ if (a_ == a_ and b_ == b_) else 9
            sb = 0 if sp <= 2 else 1 if sp <= 4 else 2 if sp <= 6 else 3
            m_ = (a_ + b_) / 2 if (a_ == a_ and b_ == b_) else 50
            wing = int(not 35 <= m_ <= 65)
            for side in (0, 1):
                o = orders.get((j, side))
                if o is not None:
                    live += 1
                    sec[(xbucket(rx if side == 0 else -rx), o[6], sb, shock_now, wing)] += step
        if pol.hedge:
            DH = DA = 0.0
            for j in G.tt_idx:
                net = yq.get(j, 0.0) - nq.get(j, 0.0)
                sl = G.slope_at(i, j)
                if net and sl == sl:
                    if G.team[j] == 0:
                        DH += net * sl
                    else:
                        DA += net * sl
            hT = hM = 0.0; atm = {"T": None, "M": None}
            for j in hedge_js:
                s = G.specs[j]; m = mid[i, j]
                net = yq.get(j, 0.0) - nq.get(j, 0.0)
                if net:
                    f = ladder_slope(i, j) or 0.0
                    if s[1] == "T":
                        hT += net * f
                    else:
                        hM += net * f * s[3]
                if m == m and 25 <= m <= 75 and G.tau[i] > 2 / 48:
                    if atm[s[1]] is None or abs(m - 50) < abs(mid[i, atm[s[1]]] - 50):
                        atm[s[1]] = j
            want = {"T": -(DH + DA) / 2 - hT, "M": -(DH - DA) / 2 - hM}
            wanted = set()
            for v in "TM":
                j = atm[v]
                if j is None:
                    continue
                f = ladder_slope(i, j)
                if not f or f < 0.3 or want[v] != want[v]:
                    continue
                e = want[v] * (G.specs[j][3] if v == "M" else 1)
                q = min(10.0, round(abs(e) / f))
                if q >= 1:
                    side = 0 if e > 0 else 1
                    place(i, j, side, bid[i, j] if side == 0 else ask[i, j], q, tt_=False); wanted.add((j, side))
            for key in [k for k in orders if G.specs[k[0]][5] != "TEAM_TOTAL" and k not in wanted]:
                st["cancels"] += 1; end_order(key, i, "hedge no longer needed")
        st["order_steps"] += live; st["quote_steps"] += 1 if live else 0
        process(i, 1)
        eq = cash; iv = 0.0; cap = 0.0
        for j in set(yq) | set(nq):
            y_, n_ = yq.get(j, 0.0), nq.get(j, 0.0)
            m = mid[i, j]
            if not m == m:
                m = 100.0 * G.result[j] if G.result[j] == G.result[j] else 50.0
            eq += (y_ * m + n_ * (100 - m)) / 100
            cap += cost.get((j, 0), 0.0) + cost.get((j, 1), 0.0) - min(y_, n_)
            if G.specs[j][5] == "TEAM_TOTAL":
                iv += abs(y_ - n_)
        eq_path[i] = eq; inv_path[i] = iv
        if cap > st["cap_peak"]:
            st["cap_peak"] = cap
    for key in list(orders):
        end_order(key, N - 1, "session end")
    settle = 0.0; censored = False; open_abs = 0.0; pairs = 0.0; hedge_open = 0.0; worst = 0.0; positions = []
    locked = 0.0; open_pnl = 0.0; hedge_pnl = 0.0     # cash attribution at average cost: completed YES+NO pairs, unmatched inventory at settlement, hedges
    for j in set(yq) | set(nq):
        y_, n_ = yq.get(j, 0.0), nq.get(j, 0.0)
        r = G.result[j]
        if not r == r:
            censored = True; continue
        settle += y_ * r + n_ * (1 - r)
        cy_, cn_ = cost.get((j, 0), 0.0), cost.get((j, 1), 0.0)
        ay = cy_ / y_ if y_ else 0.0; an = cn_ / n_ if n_ else 0.0
        pr = min(y_, n_)
        lk = pr * (1 - ay - an)
        op = (y_ - pr) * (r - ay) + (n_ - pr) * ((1 - r) - an)
        if G.specs[j][5] == "TEAM_TOTAL":
            pairs += pr; open_abs += abs(y_ - n_); locked += lk; open_pnl += op
        else:
            hedge_open += abs(y_ - n_); hedge_pnl += lk + op
        worst += min(y_, n_)
        if keep_path and (y_ or n_):
            positions.append(dict(ticker=G.specs[j][0], yes=round(y_, 2), no=round(n_, 2), cost_yes=round(cost.get((j, 0), 0.0), 2), cost_no=round(cost.get((j, 1), 0.0), 2),
                                  result="yes" if r == 1 else "no", settle=round(y_ * r + n_ * (1 - r), 2)))
    pnl = cash + settle
    eq_path[N - 1] = pnl; inv_path[N - 1] = inv_path[N - 2] if N > 1 else 0
    peak = np.maximum.accumulate(eq_path)
    out = dict(game=G.meta["game"], policy=pol.name, mode=mode, pnl=None if censored else float(pnl), fees=float(fees), hours=float(st["quote_steps"] * step / 3600),
               order_hours=float(st["order_steps"] * step / 3600), max_drawdown=float((peak - eq_path).max()), min_equity=float(eq_path.min()),
               settle_open_contracts=float(open_abs), hedge_open_contracts=float(hedge_open), round_trip_pairs=float(pairs), mean_abs_inventory=float(inv_path.mean()),
               max_abs_inventory=float(inv_path.max()), worst_case_settlement=float(cash + worst), adv60=float(mk[2]), adv300=float(mk[4]),
               locked_pairs_pnl=float(locked), open_inventory_pnl=float(open_pnl), hedge_pnl=float(hedge_pnl - fees),
               marks={str(h): float(v) for h, v in zip(MARKS, mk)}, carry=None if censored else float(pnl - st["spread"] - mk[2]),
               **{k: (float(v) if isinstance(v, float) else v) for k, v in st.items()},
               sec={"|".join(map(str, k)): round(v, 1) for k, v in sec.items()}, fl={"|".join(map(str, k)): [round(x, 4) for x in v] for k, v in fl.items()})
    if keep_path:
        out.update(eq_path=eq_path.tolist(), inv_path=inv_path.tolist(), fill_list=fills, orders=olog, quotes=qlog, positions=positions)
    return out
