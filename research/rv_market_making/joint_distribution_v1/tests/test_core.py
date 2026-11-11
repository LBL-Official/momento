"""Unit tests: payoff lattice, exact-arbitrage LP, joint fit, fill simulator. Synthetic data only (no archive needed)."""
import os, sys

import numpy as np
from scipy.optimize import linprog

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from jd.arb import taker_costs, unit_lp  # noqa: E402
from jd.basket import Leg, build_simple, exposures, terminal  # noqa: E402
from jd.dist import fair_yes, fit_joint, fit_marginal, ladder_obs, sens, surv  # noqa: E402
from jd.payoff import Lattice, Spec, yes_payoff  # noqa: E402
from jd.sim import Market, Order  # noqa: E402


def specs():
    out = [Spec(f"T{k}", "T", k + 0.5, +1, "KXNBATOTAL", "TOTAL") for k in range(199, 240, 2)]
    out += [Spec(f"H{k}", "H", k + 0.5, +1, "KXNBATEAMTOTAL", "TEAM_TOTAL") for k in range(99, 125, 2)]
    out += [Spec(f"A{k}", "A", k + 0.5, +1, "KXNBATEAMTOTAL", "TEAM_TOTAL") for k in range(95, 121, 2)]
    out += [Spec(f"M{k}", "M", k + 0.5, +1, "KXNBASPREAD", "SPREAD") for k in range(1, 14, 2)]
    out += [Spec(f"m{k}", "M", -(k + 0.5), -1, "KXNBASPREAD", "SPREAD") for k in range(1, 14, 2)]
    out += [Spec("WH", "M", 0.0, +1, "KXNBAGAME", "WINNER"), Spec("WA", "M", 0.0, -1, "KXNBAGAME", "WINNER")]
    return out


def test_identities_and_user_example():
    H, A = np.meshgrid(np.arange(60, 200), np.arange(60, 200), indexing="ij")
    T, M = H + A, H - A
    assert np.all((T + M) % 2 == 0)                      # parity
    ok = H != A
    # T >= 220 and M >= 10  =>  H >= 115 : YES H>114.5 + NO T>219.5 + NO M>9.5 pays >= 1 everywhere
    pay = (H > 114.5).astype(int) + (~(T > 219.5)).astype(int) + (~(M > 9.5)).astype(int)
    assert pay[ok].min() == 1
    # the naive (1, -1/2, -1/2) contract basket is NOT a replication: its payoff varies with the score
    naive = (H > 114.5) - 0.5 * (T > 219.5) - 0.5 * (M > 9.5)
    assert len(np.unique(naive[ok])) > 2


def test_lattice_atoms_and_feasibility():
    sp = specs(); L = Lattice(sp)
    for (h, a) in ((110, 104), (120, 131), (99, 100)):
        row = L.P[L.atom_id[h, a]]
        assert all(bool(row[j]) == bool(yes_payoff(s, h, a)) for j, s in enumerate(sp))
    assert L.atom_id[100, 100] == -1                     # no ties
    f0, f1 = L.feasible(0, 0), L.feasible(110, 100)
    assert set(f1) < set(f0)


def test_no_arbitrage_when_one_distribution_prices_everything():
    sp = specs(); L = Lattice(sp)
    th = np.array([112.0, 108.0, 11.0, 11.0, 0.15])
    p = 100 * fair_yes(th, sp)
    bid, ask = np.floor(p) - 1, np.ceil(p) + 1
    ok = (bid > 0) & (ask < 100)
    bid, ask = np.where(ok, bid, np.nan), np.where(ok, ask, np.nan)
    cy, cn = taker_costs(sp, bid, ask)
    v, x, y = unit_lp(L.P[L.feasible(0, 0)], cy, cn)
    assert v >= 1 - 1e-9


def test_lp_finds_planted_arbitrage_and_matches_full_lp():
    sp = specs(); L = Lattice(sp); Pf = L.P[L.feasible(0, 0)]
    th = np.array([112.0, 108.0, 11.0, 11.0, 0.15])
    p = 100 * fair_yes(th, sp)
    bid, ask = np.floor(p) - 1, np.ceil(p) + 1
    j = [s.ticker for s in sp].index("H115"); jt = [s.ticker for s in sp].index("T219"); jm = [s.ticker for s in sp].index("M9")
    # violate relation 3: make YES H>115.5 cheap while T>219.5 and M>9.5 bids are rich (H >= (220+10)/2 = 115... strike 114.5 safe; use H113)
    j = [s.ticker for s in sp].index("H113")
    ask[j] = 20; bid[j] = 19; bid[jt] = 75; ask[jt] = 76; bid[jm] = 60; ask[jm] = 61
    cy, cn = taker_costs(sp, bid, ask)
    v, x, y = unit_lp(Pf, cy, cn)
    assert v < 1
    pay = Pf @ x + (1 - Pf) @ y
    assert pay.min() >= 1 - 1e-7                         # the basket really guarantees $1 on every atom
    iy = np.flatnonzero(np.isfinite(cy)); in_ = np.flatnonzero(np.isfinite(cn))
    A = np.hstack([Pf[:, iy], 1 - Pf[:, in_]]).astype(float)
    r = linprog(np.r_[cy[iy], cn[in_]], A_ub=-A, b_ub=-np.ones(len(A)), bounds=(0, None), method="highs")
    assert abs(r.fun - v) < 1e-7                         # row generation == full programme


def test_joint_fit_recovers_parameters():
    sp = specs()
    th = np.array([113.0, 107.5, 10.5, 11.5, 0.2])
    p = 100 * fair_yes(th, sp)
    obs = ladder_obs(sp, p - 0.5, p + 0.5)
    f = fit_joint(obs, [112, 108, 11, 11, 0.0])
    assert np.allclose(f["theta"], th, atol=0.05)
    k, pr, sd = obs["T"][1:]
    m = fit_marginal(k, pr, sd)
    assert abs(m["mu"] - 220.5) < 0.05
    D = sens(th, sp)
    jt = [s.ticker for s in sp].index("T219")
    assert D[jt, 0] > 0 and abs(D[jt, 0] - D[jt, 1]) < 1e-6      # a total contract has equal home and away delta


def test_sensbal_is_delta_neutral_but_not_payoff_neutral():
    sp = specs(); L = Lattice(sp)
    th = np.array([112.0, 108.0, 11.0, 11.0, 0.15])
    p = 100 * fair_yes(th, sp)
    bid, ask = p - 1, p + 1
    j = [s.ticker for s in sp].index("H111"); bid[j] -= 4; ask[j] -= 4            # home team total cheap
    b = build_simple("SENSBAL", sp, "H", +1, th, bid, ask, qty=100.0)
    ex = exposures(b.legs, sens(th, sp))
    prim = abs(exposures([l for l in b.legs if l.role == "P"], sens(th, sp))[0])
    assert abs(ex[0]) < 0.05 * prim and abs(ex[1]) < 0.05 * prim
    pay = terminal(b.legs, L.P[L.feasible(0, 0)])
    assert pay.max() - pay.min() > 100                    # settlement outcome is far from constant


class _Q:
    def __init__(self, t, bid, bq, ask, aq):
        self.t = np.array(t, np.int64); self.bid = np.array(bid, float); self.bq = np.array(bq, float)
        self.ask = np.array(ask, float); self.aq = np.array(aq, float); self.ok = np.ones(len(t), bool)


class _T:
    def __init__(self, t, y, n, ty):
        self.t = np.array(t, np.int64); self.y = np.array(y, float); self.n = np.array(n, float); self.taker_yes = np.array(ty, bool)


class _G:
    def __init__(self, q):
        self.quotes = {"X": q}; self.determined = {}; self.deact = {}


def _mk(mode, trades):
    NS = 1_000_000_000
    q = _Q([0, 5 * NS], [40, 40], [100, 100], [44, 44], [50, 50])
    sp = [Spec("X", "H", 110.5, +1, "KXNBATEAMTOTAL", "TEAM_TOTAL")]
    return Market(_G(q), {"X": trades}, sp, mode), NS


def test_touch_is_not_a_fill_and_queue_is_respected():
    NS = 1_000_000_000
    tr = _T([2 * NS, 3 * NS, 4 * NS], [40, 40, 39], [60, 60, 5], [False, False, False])   # sells at our bid, then through
    for mode, want in (("CONS", [10.0]), ("BASE", [10.0])):
        mk, _ = _mk(mode, tr)
        o = mk.post(0, "YES", "BUY", 10, 0)
        mk.advance(o, 10 * NS)
        assert o.status == "FILLED" and [f.qty for f in o.fills] == want
    # BASE: queue 100 ahead; 120 traded at our price -> filled by the second print; CONS waits for the print through
    mk, _ = _mk("BASE", tr); o = mk.post(0, "YES", "BUY", 10, 0); mk.advance(o, int(3.5 * NS)); assert o.status == "FILLED"
    mk, _ = _mk("CONS", tr); o = mk.post(0, "YES", "BUY", 10, 0); mk.advance(o, int(3.5 * NS)); assert o.status == "OPEN"
    # only 60 traded at our price: nobody is filled in BASE (queue 100 ahead)
    mk, _ = _mk("BASE", _T([2 * NS], [40], [60], [False])); o = mk.post(0, "YES", "BUY", 10, 0); mk.advance(o, 10 * NS); assert o.status == "OPEN"
    # buys (taker yes) never fill a resting bid
    mk, _ = _mk("BASE", _T([2 * NS], [44], [500], [True])); o = mk.post(0, "YES", "BUY", 10, 0); mk.advance(o, 10 * NS); assert o.status == "OPEN"


def test_post_only_and_taker():
    mk, NS = _mk("BASE", _T([], [], [], []))
    o = mk.post(0, "YES", "BUY", 10, 0, price=44)       # would cross the ask
    assert o.status == "REJECTED"
    f = mk.take(0, "NO", "BUY", 80, 0)                  # buy NO = hit the YES bid at 40 -> NO price 60, size 100
    assert f[0].px == 60 and f[0].qty == 80 and not f[0].maker and f[0].fee > 0
    f = mk.take(0, "YES", "BUY", 80, 0)                 # lifts the ask: only 50 displayed
    assert f[0].px == 44 and f[0].qty == 50
