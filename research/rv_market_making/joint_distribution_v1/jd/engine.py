"""Episode detection and the strategy engine (builder x entry policy x completion x exit x fill scenario).

Episode (signal): team X's team-total ladder mean (fit B) differs from the mean implied by the total and margin
ladders (fit A) by at least `thr` points with |d| / se >= 2, in play, with a valid joint fit C. d > 0: team total
rich -> short X (dir = -1). Re-arm after |d| < thr / 2 and 300 s. Every strategy runs on the SAME episodes.
Control episode: same game and team, a seeded random valid time with |d| < 0.3, random direction.

Decisions are taken on the 15 s panel clock with information at or before that time; orders arrive 0.5 s later;
fills use exact print times. Settlement uses each contract's own settled result from the exchange catalog.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

import numpy as np

from .basket import Basket, Leg, basket_report, build_jdopt, build_simple, exposures, sgn
from .common import NS, WORK, hours_for, load, load_trades, universe
from .dist import fair_yes, lattice_probs, sens
from .payoff import Lattice, Spec
from .sim import Ledger, Market

BUF = 3
ENTRY_STEPS = 8          # 120 s
STAGE_STEPS = 4          # 60 s
EXIT_STEPS = 20          # 300 s
MODES = ("CONS", "BASE", "OPT")


@dataclass
class Episode:
    game: str
    i: int
    team: str       # 'H' | 'A'
    dir: int        # +1 long team, -1 short team
    d: float
    z: float
    thr: float
    control: bool = False


class Ctx:
    def __init__(self, gk, with_market=True):
        z = np.load(f"{WORK}/panel/{gk}.npz", allow_pickle=True)
        self.meta = json.loads(str(z["meta"]))
        self.gk = gk
        self.specs = [Spec(*s) for s in self.meta["specs"]]
        self.results = self.meta["results"]
        self.t = z["t"]; self.N = len(self.t)
        self.bid = z["bid"].astype(float); self.ask = z["ask"].astype(float)
        self.mid = (self.bid + self.ask) / 2
        self.C = z["C"]; self.Cse = z["Cse"]; self.tau = z["tau"]; self.sh = z["sh"]; self.sa = z["sa"]
        self.period = z["period"]; self.clock_ms = z["clock_ms"]
        self.m = {v: z["m" + v] for v in "TMHA"}
        self.live = self.t >= self.meta["live_start_ns"]
        mT, mM, mH, mA = (self.m[v] for v in "TMHA")
        self.d = {"H": mH[:, 0] - (mT[:, 0] + mM[:, 0]) / 2, "A": mA[:, 0] - (mT[:, 0] - mM[:, 0]) / 2}
        seR = np.sqrt(mT[:, 2] ** 2 + mM[:, 2] ** 2) / 2
        self.se = {"H": np.sqrt(mH[:, 2] ** 2 + seR ** 2), "A": np.sqrt(mA[:, 2] ** 2 + seR ** 2)}
        self.L = Lattice(self.specs)
        self._feas = {}
        self._bk = {}
        if with_market:
            cs, reg, _, _ = universe()
            self.g = load(gk)
            tr = load_trades(gk, hours_for(reg[gk]))
            self.mk = {m: Market(self.g, tr, self.specs, m) for m in MODES}

    def feas(self, i):
        key = (max(0, int(self.sh[i]) - BUF), max(0, int(self.sa[i]) - BUF))
        if key not in self._feas:
            self._feas[key] = self.L.feasible(*key)
        return self._feas[key]

    def atom_w(self, i, f):
        """Probability of each feasible atom under the joint fit at i (sum of lattice-point densities)."""
        U = self.L.U
        H, A = np.meshgrid(np.arange(U + 1), np.arange(U + 1), indexing="ij")
        dens = lattice_probs(self.C[i], np.c_[H.ravel(), A.ravel()]).reshape(U + 1, U + 1)
        ids = self.L.atom_id
        ok = (ids >= 0) & (H >= max(0, self.sh[i])) & (A >= max(0, self.sa[i]))
        w = np.bincount(ids[ok], weights=dens[ok], minlength=self.L.P.shape[0])
        return w[f]

    def valid(self, i):
        return bool(self.live[i] and np.isfinite(self.C[i, 0]) and self.tau[i] > 2 / 48)

    def episodes(self, thr, seed=7):
        eps = []
        for team in "HA":
            d, se = self.d[team], self.se[team]
            armed, last = True, -10 ** 9
            for i in range(self.N - ENTRY_STEPS - 2):
                if not self.valid(i) or not np.isfinite(d[i]):
                    continue
                if not armed and abs(d[i]) < thr / 2 and (i - last) * 15 >= 300:
                    armed = True
                if armed and abs(d[i]) >= thr and abs(d[i]) / max(se[i], 1e-6) >= 2:
                    eps.append(Episode(self.gk, i, team, -1 if d[i] > 0 else 1, float(d[i]), float(abs(d[i]) / se[i]), thr))
                    armed, last = False, i
        rng = np.random.default_rng(abs(hash((self.gk, seed))) % 2 ** 32)
        ctr = []
        for e in eps:
            d = self.d[e.team]
            cand = [i for i in range(self.N - ENTRY_STEPS - 2) if self.valid(i) and np.isfinite(d[i]) and abs(d[i]) < 0.3]
            if cand:
                i = int(rng.choice(cand))
                ctr.append(Episode(self.gk, i, e.team, int(rng.choice([-1, 1])), float(d[i]), 0.0, thr, True))
        return eps, ctr

    def basket(self, ep: Episode, builder: str):
        key = (ep.i, ep.team, ep.dir, builder)
        if key not in self._bk:
            i = ep.i
            if builder == "JDOPT":
                b = build_jdopt(self.specs, self.C[i], self.bid[i], self.ask[i], self.L.P[self.feas(i)])
            else:
                b = build_simple(builder, self.specs, ep.team, ep.dir, self.C[i], self.bid[i], self.ask[i])
            self._bk[key] = b
        return self._bk[key]

    def conv_index(self, ep: Episode, i_from, band=0.25):
        """First panel index >= i_from where the residual is inside band*thr or has flipped sign; None if never."""
        d = self.d[ep.team]
        s0 = np.sign(ep.d)
        for i in range(i_from, self.N):
            if np.isfinite(d[i]) and (abs(d[i]) <= band * ep.thr or np.sign(d[i]) != s0):
                return i
        return None


def _dead(ctx, ep, i):
    d = ctx.d[ep.team][i]
    return ep.control is False and np.isfinite(d) and (abs(d) < 0.5 * ep.thr or np.sign(d) != np.sign(ep.d))


def run(ctx: Ctx, ep: Episode, builder: str, entry: str, complete: str, exit_: str, mode: str) -> dict:
    mk: Market = ctx.mk[mode]
    led = Ledger()
    i0 = ep.i; t = ctx.t
    b = ctx.basket(ep, builder)
    rec = dict(game=ctx.gk, i=i0, t=int(t[i0]), team=ep.team, dir=ep.dir, d=ep.d, z=ep.z, thr=ep.thr, control=ep.control,
               builder=builder, entry=entry, complete=complete, exit=exit_, mode=mode, tau=float(ctx.tau[i0]))
    if b is None:
        rec.update(status="NO_BASKET", pnl=0.0, fees=0.0, capital=0.0, n_fill=0)
        return rec
    legs = b.legs
    orders = []
    i_end = min(i0 + ENTRY_STEPS, ctx.N - 1)

    def P_legs():
        return [l for l in legs if l.role == "P"]

    def H_legs():
        return [l for l in legs if l.role == "H"]

    if entry == "TAKER":
        for l in legs:
            led.add(mk.take(l.j, l.side, "BUY", l.qty, int(t[i0])))
        i_c = i0 + 1
    elif entry in ("SIMUL", "SIMUL_IMP", "SIMUL_HOLD", "TAKER_P"):
        # SIMUL_HOLD: the orders rest for 600 s and are NOT pulled when the residual closes (a patient maker).
        # TAKER_P   : the mispriced (primary) legs are taken at once, the hedges are quoted passively.
        hold = entry == "SIMUL_HOLD"
        if hold:
            i_end = min(i0 + 40, ctx.N - 1)
        def px(l):
            # SIMUL_IMP: improve the touch by one tick (still passive, inside the spread) when the spread is >= 3c
            if entry != "SIMUL_IMP":
                return None
            x = mk.top(l.j, int(t[i0]))
            if x is None or x[2] - x[0] < 3:
                return None
            return x[0] + 1 if l.side == "YES" else x[2] - 1
        rest = legs
        if entry == "TAKER_P":
            for l in P_legs():
                led.add(mk.take(l.j, l.side, "BUY", l.qty, int(t[i0])))
            rest = H_legs()
        orders = [mk.post(l.j, l.side, "BUY", l.qty, int(t[i0]), price=px(l), tag=l.role) for l in rest]
        i_c = i_end
        for i in range(i0 + 1, i_end + 1):
            for o in orders:
                mk.advance(o, int(t[i]))
            if (not hold and _dead(ctx, ep, i)) or all(o.status != "OPEN" for o in orders):
                i_c = i; break
        for o in orders:
            mk.cancel(o, int(t[i_c])); led.add(o.fills)
    elif entry in ("SEQ_P", "SEQ_H"):
        s1 = P_legs() if entry == "SEQ_P" else H_legs()
        s2 = H_legs() if entry == "SEQ_P" else P_legs()
        if not s1:
            s1, s2 = legs, []
        o1 = [mk.post(l.j, l.side, "BUY", l.qty, int(t[i0]), tag=l.role) for l in s1]
        i_s = min(i0 + STAGE_STEPS, ctx.N - 1)
        for i in range(i0 + 1, i_s + 1):
            for o in o1:
                mk.advance(o, int(t[i]))
            if _dead(ctx, ep, i) or all(o.status != "OPEN" for o in o1):
                i_s = i; break
        for o in o1:
            mk.cancel(o, int(t[i_s])); led.add(o.fills)
        # cumulative completed fraction of stage 1 through time -> stage-2 child orders at each increase
        ev = sorted({f.t for o in o1 for f in o.fills})
        F_prev = 0.0; o2 = []
        for te in ev:
            F = min(sum(f.qty for f in o.fills if f.t <= te) / o.qty for o in o1)
            if F > F_prev + 1e-9:
                for l in s2:
                    o2.append((mk.post(l.j, l.side, "BUY", l.qty * (F - F_prev), te, tag=l.role), te + STAGE_STEPS * 15 * NS))
                F_prev = F
        t_c = int(t[i_s])
        for o, t_x in o2:
            mk.advance(o, t_x); mk.cancel(o, t_x); led.add(o.fills); t_c = max(t_c, t_x)
        orders = o1 + [o for o, _ in o2]
        i_c = min(int(np.searchsorted(t, t_c, side="left")), ctx.N - 1)
    elif entry == "DYN":
        live = {}
        i_c = i_end
        for i in range(i0, i_end):
            inv = [Leg(j, sd, q, "I") for (j, sd), q in led.pos.items() if q > 1e-9]
            if _dead(ctx, ep, i):
                i_c = i; break
            nb = b if i == i0 else build_jdopt(ctx.specs, ctx.C[i], ctx.bid[i], ctx.ask[i], ctx.L.P[ctx.feas(i)], inventory=inv) \
                if np.isfinite(ctx.C[i, 0]) else None
            want = {(l.j, l.side): l for l in (nb.legs if nb else [])}
            for k in list(live):
                o = live[k]
                x = mk.top(o.j, int(t[i]))
                join = None if x is None else (x[0] if o.book == "B" else x[2])
                if k not in want or o.status != "OPEN" or join != o.P:
                    mk.cancel(o, int(t[i])); led.add(o.fills); o.fills = []; del live[k]
            for k, l in want.items():
                if k not in live:
                    live[k] = mk.post(l.j, l.side, "BUY", l.qty, int(t[i]), tag=l.role); orders.append(live[k])
            for o in live.values():
                mk.advance(o, int(t[i + 1])); led.add(o.fills); o.fills = []
        for o in live.values():
            mk.cancel(o, int(t[i_c])); led.add(o.fills); o.fills = []
    else:
        raise ValueError(entry)

    n_entry_fills = len(led.fills)
    filled = {(l.j, l.side): led.qty(l.j, l.side) for l in legs}
    Pq = sum(l.qty for l in P_legs()) or 1.0
    fP = sum(filled[(l.j, l.side)] for l in P_legs()) / Pq if P_legs() else 0.0
    Hq = sum(l.qty for l in H_legs())
    fH = sum(filled[(l.j, l.side)] for l in H_legs()) / Hq if Hq else np.nan
    rec.update(n_legs=len(legs), fill_P=fP, fill_H=fH, rejected=sum(o.status == "REJECTED" for o in orders))

    # ---- completion --------------------------------------------------------------------------------------
    t_c = int(t[i_c])
    if complete == "TAKER_HEDGE" and entry != "TAKER" and builder != "SINGLE" and entry != "DYN":
        for l in H_legs():
            need = fP * l.qty - led.qty(l.j, l.side)
            if need > 0.5:
                led.add(mk.take(l.j, l.side, "BUY", need, t_c))
            elif need < -0.5:
                led.add(mk.take(l.j, l.side, "SELL", -need, t_c))
    elif complete == "TAKER_HEDGE" and entry == "DYN" and np.isfinite(ctx.C[i_c, 0]):
        # emergency: flatten whatever leaves |delta| above the limit by selling the positions that carry it
        D = sens(ctx.C[i_c], ctx.specs)
        inv = [Leg(j, sd, q, "I") for (j, sd), q in led.pos.items() if q > 1e-9]
        ex = exposures(inv, D)
        if max(abs(ex[0]), abs(ex[1])) > 0.08:
            for l in inv:
                led.add(mk.take(l.j, l.side, "SELL", l.qty, t_c))
    if np.isfinite(ctx.C[i_c, 0]):
        D = sens(ctx.C[i_c], ctx.specs)
        inv = [Leg(j, sd, q, "I") for (j, sd), q in led.pos.items() if abs(q) > 1e-9]
        ex = exposures(inv, D) if inv else np.zeros(4)
        rec.update(delta_H=float(ex[0]), delta_A=float(ex[1]), vega=float(ex[2]))
    capital = sum(q * 1.0 for q in [0])  # placeholder replaced below
    cost_open = -sum((-f.qty * f.px / 100 if f.action == "BUY" else f.qty * f.px / 100) for f in led.fills)
    rec["capital"] = float(max(cost_open, 0.0))
    rec["entry_cash"] = float(led.cash())

    # ---- exit --------------------------------------------------------------------------------------------
    exit_kind = "SETTLE"
    if exit_ != "SETTLE" and any(abs(q) > 1e-9 for q in led.pos.values()):
        ix = ctx.conv_index(ep, i_c) if not ep.control else min(i_c + 8, ctx.N - 1)
        if ix is not None and ix < ctx.N - 1:
            tx = int(t[ix])
            if exit_ == "TAKER_EXIT":
                for (j, sd), q in list(led.pos.items()):
                    if q > 1e-9:
                        led.add(mk.take(j, sd, "SELL", q, tx))
                exit_kind = "TAKER"
            else:
                xo = [mk.post(j, sd, "SELL", q, tx, tag="X") for (j, sd), q in list(led.pos.items()) if q > 1e-9]
                ie = min(ix + EXIT_STEPS, ctx.N - 1)
                for o in xo:
                    mk.advance(o, int(t[ie])); mk.cancel(o, int(t[ie])); led.add(o.fills)
                exit_kind = "PASSIVE"
                if exit_ == "PASSIVE_TAKER":
                    for (j, sd), q in list(led.pos.items()):
                        if q > 1e-9:
                            led.add(mk.take(j, sd, "SELL", q, int(t[ie])))
                    exit_kind = "PASSIVE+TAKER"
            rec["exit_i"] = int(ix)
    open_q = sum(abs(q) for q in led.pos.values())
    sv = led.settle(ctx.specs, ctx.results)
    if sv is None:
        rec.update(status="CENSORED", pnl=np.nan, fees=led.fees(), n_fill=len(led.fills))
        return rec
    pnl = led.cash() + sv
    rec.update(status="NO_FILL" if not led.fills else "TRADED", pnl=float(pnl), fees=float(led.fees()),
               n_fill=len(led.fills), n_maker=sum(f.maker for f in led.fills), settled_qty=float(open_q),
               settle_value=float(sv), exit_kind=exit_kind,
               fills=[[f.t, f.j, f.side, f.action, round(f.qty, 3), f.px, int(f.maker), round(f.fee, 5)] for f in led.fills],
               legs=[[l.j, l.side, l.qty, l.role] for l in legs], n_entry_fills=n_entry_fills)
    return rec


def paper(ctx: Ctx, ep: Episode, builder: str) -> dict | None:
    """Frictionless view of the intended basket: entered and marked at mid. Separates residual convergence from
    portfolio repricing, by role, and gives the terminal payoff profile."""
    b = ctx.basket(ep, builder)
    if b is None:
        return None
    i0 = ep.i
    f = ctx.feas(i0)
    rep = basket_report(b, ctx.specs, ctx.C[i0], ctx.bid[i0], ctx.ask[i0], ctx.L.P[f], ctx.atom_w(i0, f))
    ic = ctx.conv_index(ep, i0 + 1) if not ep.control else min(i0 + 8, ctx.N - 1)
    out = dict(game=ctx.gk, i=i0, team=ep.team, dir=ep.dir, d=ep.d, thr=ep.thr, control=ep.control, builder=builder,
               conv_i=ic, **rep)

    def val(i, role=None):
        v = 0.0
        for l in b.legs:
            if role and l.role != role:
                continue
            m = ctx.mid[i, l.j]
            if not np.isfinite(m):
                return np.nan
            v += l.qty * ((m if l.side == "YES" else 100 - m) / 100)
        return v

    if ic is not None:
        out.update(conv_s=(ic - i0) * 15, dV=val(ic) - val(i0), dV_P=val(ic, "P") - val(i0, "P"), dV_H=val(ic, "H") - val(i0, "H"),
                   d_at_conv=float(ctx.d[ep.team][ic]))
        # scoring-shock hedge quality: step changes of basket vs primary-only value while the score changes
        hi = min(max(ic, i0 + 4), i0 + 80, ctx.N - 1)
        vb = np.array([val(i) for i in range(i0, hi + 1)]); vp = np.array([val(i, "P") for i in range(i0, hi + 1)])
        sc = (np.diff(ctx.sh[i0:hi + 1]) != 0) | (np.diff(ctx.sa[i0:hi + 1]) != 0)
        db, dp = np.diff(vb), np.diff(vp)
        ok = sc & np.isfinite(db) & np.isfinite(dp)
        out.update(shock_n=int(ok.sum()), shock_ss_basket=float(np.sum(db[ok] ** 2)), shock_ss_primary=float(np.sum(dp[ok] ** 2)))
    # settlement of the paper basket entered at mid
    sv = 0.0
    for l in b.legs:
        r = ctx.results.get(ctx.specs[l.j].ticker)
        if r not in ("yes", "no"):
            sv = np.nan; break
        sv += l.qty * (1.0 if r == ("yes" if l.side == "YES" else "no") else 0.0)
    out["settle_pnl_mid"] = float(sv - rep["cost_mid"]) if np.isfinite(sv) else np.nan
    return out
