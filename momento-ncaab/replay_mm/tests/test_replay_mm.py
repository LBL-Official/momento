import math, sys, types
from pathlib import Path
import numpy as np, pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import calc
from replay_mm import engine, data, policies
from replay_mm.engine import Sim, Order

class FakeG:
    """One-strike synthetic game: constant NO book bid/ask, caller-supplied prints, fixed fair."""
    def __init__(self, bid=0.46, ask=0.48, prints=(), fair=47.0, n=400, no_wins=True):
        self.T0 = 1000.0; self.n = n; self.tickers = ["T-146"]; self.strike = np.array([145.5]); self.suffix = np.array([146]); self.no_wins = np.array([no_wins])
        self.nb = np.full((1, n), bid); self.na = np.full((1, n), ask); self.age = np.zeros((1, n))
        pr = sorted(prints); self.PT = [[p[0] for p in pr]]; self.PP = [[p[1] for p in pr]]; self.PC = [[p[2] for p in pr]]
        self.el = np.full(n, 20.0); self.per = np.ones(n); self.newbid_ok = np.ones(n, dtype=bool)
        self.mid_c = 100 * (self.nb + self.na) / 2; self.spr_c = 100 * (self.na - self.nb)
        self.tgt = np.zeros(n, dtype=int); self.nbT = np.full(n, round(100 * bid)); self.naT = np.full(n, round(100 * ask)); self.eligible = True; self.opps = 1
        self._fair = fair
    def fair_target(self): return np.full(self.n, self._fair)
    def fair_c(self, s, k): return self._fair, True
    def e2_events(self): return []

def pol(name):
    return {p["name"]: p for p in policies.all_policies()}[name]

# ---------------------------------------------------------------- fees
def test_fee_math_rounds_up_per_fill():
    assert calc.fee(25, 0.42, True) == 0.11 and calc.fee(25, 0.46, False) == 0.44
    assert math.isclose(calc.fee(25, 0.50, False), math.ceil(0.07 * 25 * 0.25 * 100) / 100)
    assert calc.fee(0, 0.5) == 0.0

# ---------------------------------------------------------------- fill bounds
def test_fill_bounds_strict_vs_at_price():
    G = FakeG(prints=[(1010, 0.40, 5), (1011, 0.41, 5), (1012, 0.39, 5)])
    cons = Sim(G, pol("E0|X0|ttl30"), fill="cons"); opt = Sim(G, pol("E0|X0|ttl30"), fill="opt")
    c = cons._scan(0, "buy", 0.40, 1000, 1100, 25); o = opt._scan(0, "buy", 0.40, 1000, 1100, 25)
    assert [x[1] for x in c] == [5] and c[0][0] == 1012            # only the print strictly below 40c
    assert sorted(x[1] for x in o) == [5, 5] and len(o) == 2        # 40c and 39c prints (41c never fills a 40c bid)

def test_sell_bounds():
    G = FakeG(prints=[(1010, 0.60, 5), (1011, 0.61, 5)])
    assert [x[1] for x in Sim(G, pol("E0|X0|ttl30"), fill="cons")._scan(0, "sell", 0.60, 1000, 1100, 25)] == [5]
    assert len(Sim(G, pol("E0|X0|ttl30"), fill="opt")._scan(0, "sell", 0.60, 1000, 1100, 25)) == 2

def test_partial_fill_and_print_consumed_once():
    G = FakeG(prints=[(1010, 0.38, 10), (1011, 0.37, 8), (1012, 0.38, 20)])
    s = Sim(G, pol("E0|X0|ttl30"), fill="cons")
    f1 = s._scan(0, "buy", 0.40, 1000, 1100, 25)
    assert [round(q, 6) for _, q in f1] == [10, 8, 7]               # capped by the remaining size, partial on the last print
    f2 = s._scan(0, "buy", 0.40, 1000, 1100, 25)                    # a second order cannot reuse the same prints
    assert [round(q, 6) for _, q in f2] == [13]

def test_only_prints_after_arrival_fill():
    G = FakeG(prints=[(1005, 0.30, 25), (1020, 0.30, 25)])
    s = Sim(G, pol("E0|X0|ttl30"), fill="cons"); o = Order("entry", 0, 0.40, 1010.0); s.orders.append(o)
    s.process_until(1100); assert s.fills_in and s.fills_in[0][0] == 1020 and math.isclose(s.lot_q, 25)

# ---------------------------------------------------------------- cancel race
def test_cancel_race_no_credit_when_ambiguous():
    # cancel decided at 1100 with 1.0 s latency -> effective 1101. A print at 1101.5 is inside the ambiguity band -> still fills us.
    G = FakeG(prints=[(1101.5, 0.30, 25)])
    s = Sim(G, pol("E0|X0|none"), fill="cons", lat=1.0); o = Order("entry", 0, 0.40, 1050.0); s.orders.append(o)
    s.process_until(1100); s.cancel(o, 1100.0); s.process_until(1200)
    assert math.isclose(s.lot_q, 25), "ambiguous ordering must not be credited as an avoided fill"

def test_cancel_race_credit_only_when_clearly_before():
    G = FakeG(prints=[(1103.0, 0.30, 25)])                           # 2 s after the effective time (> 1 s ambiguity)
    s = Sim(G, pol("E0|X0|none"), fill="cons", lat=1.0); o = Order("entry", 0, 0.40, 1050.0); s.orders.append(o)
    s.process_until(1100); s.cancel(o, 1100.0); s.process_until(1200)
    assert s.lot_q == 0.0
    G2 = FakeG(prints=[(1103.0, 0.30, 25)])                          # slower latency: effective 1103 -> the print is not clearly after
    s2 = Sim(G2, pol("E0|X0|none"), fill="cons", lat=3.0); o2 = Order("entry", 0, 0.40, 1050.0); s2.orders.append(o2)
    s2.process_until(1100); s2.cancel(o2, 1100.0); s2.process_until(1200)
    assert math.isclose(s2.lot_q, 25)

# ---------------------------------------------------------------- no lookahead
def test_state_uses_only_receipt_time_at_or_before_t():
    day = types.SimpleNamespace(date="2026-11-10", q={}, tr={}, state={})
    tip = 5000.0; ts = np.array([tip - 100, tip + 50.0]); day.q["KXNCAAMBTOTAL-26NOV10AAABBB-146"] = (ts, np.array([4000, 6000]), np.array([5000, 7000]))
    day.q["KXNCAAMBTOTAL-26NOV10AAABBB-151"] = (ts, np.array([1000, 1000]), np.array([2000, 2000]))
    row = types.SimpleNamespace(event="KXNCAAMBTOTAL-26NOV10AAABBB", espn_id="1", final_total=150.0, ot=False, tip_ns=tip * 1e9)
    G = data.GameData(day, row)
    k_before = int(tip + 49.9 - G.T0); k_at = int(tip + 50.0 - G.T0)
    assert math.isclose(G.nb[0, k_before], 1 - 0.5) and math.isclose(G.nb[0, k_at], 1 - 0.7)     # NO bid = 1 - YES ask, new quote visible only from its receipt second
    assert math.isclose(G.na[0, k_before], 1 - 0.4) and math.isclose(G.na[0, k_at], 1 - 0.6)
    assert G.no_wins.tolist() == [False, True]                                                       # final 150: >=146 YES; <151 NO

# ---------------------------------------------------------------- residual inventory is not valued at the last trade
def test_residual_valued_at_l1_bid_not_last_trade():
    G = FakeG(bid=0.30, ask=0.34, prints=[(1390.0, 0.99, 100)], no_wins=False, n=400)
    s = Sim(G, pol("E0|X0|ttl30"), fill="cons")
    s.entry_fill(Order("entry", 0, 0.30, 1000.0), 1001.0, 25.0)
    r = s.finish()
    assert r["resid"] == 25.0 and r["payout"] == 0.0                  # NO loses: settlement carry is 0, not the 0.99 print
    assert math.isclose(r["liq"], 0.30 * 25 - calc.fee(25, 0.30, False))   # liquidation at the L1 bid after the taker fee
    assert r["shortfall"] == 0.0 and r["net_liq"] > r["net_settle"]
    G2 = FakeG(bid=0.30, ask=0.34, prints=[(1100.0, 0.99, 100)], no_wins=False)   # print outside the trailing 30 s: no support
    s2 = Sim(G2, pol("E0|X0|ttl30"), fill="opt", taker_depth="cons"); s2.entry_fill(Order("entry", 0, 0.30, 1000.0), 1001.0, 25.0)
    r2 = s2.finish(); assert r2["shortfall"] == 25.0 and r2["liq"] == 0.0   # shortfall flagged, never valued

# ---------------------------------------------------------------- V1 regression
def v1_case(exit_name):
    G = FakeG(bid=0.46, ask=0.48, fair=47.0)
    s = Sim(G, pol(f"E0|{exit_name}|ttl30"), fill="opt", lat=1.0)
    s.entry_fill(Order("entry", 0, 0.42, 1000.0), 1010.0, 25.0)
    s.t_first = 1010.0
    s.manage_exit(20, 1020.0, True); s.process_until(1100.0)
    return s

def test_v1_regression_x2_sells_x0_holds():
    cb = 100 * (25 * 0.42 + calc.fee(25, 0.42, True)) / 25               # 42.44c all-in (maker entry fee 0.11 on 25)
    taker_fee_c = 100 * calc.fee(25, 0.46, False) / 25                   # 1.76c
    expected = 46 - taker_fee_c - cb
    assert math.isclose(expected, 1.8, abs_tol=0.01)                     # about +1.8c net per contract after both fees
    s2 = v1_case("X2")
    assert s2.sales and s2.sales[0][4] == "tp" and math.isclose(s2.sales[0][2], 0.46)
    net = 100 * s2.cash / 25
    assert math.isclose(net, expected, abs_tol=1e-6), (net, expected)
    s0 = v1_case("X0")
    assert not any(k in ("tp", "ioc") for *_x, k in s0.sales) and s0.lot_q == 25   # V1 holds: bid - fee = 44c is 3c below fair, IOC needs +5c above fair

def test_x2_depth_print_supported_vs_l1():
    G = FakeG(bid=0.46, ask=0.48, fair=47.0, prints=[(1021.5, 0.46, 10)])
    s = Sim(G, pol("E0|X2|ttl30"), fill="cons", lat=1.0)                  # strict fills, print-supported takers
    s.entry_fill(Order("entry", 0, 0.42, 1000.0), 1010.0, 25.0); s.t_first = 1010.0
    s.manage_exit(20, 1020.0, True); s.process_until(1100.0)
    assert math.isclose(s.lot_q, 15) and s.taker_short == 15               # only 10 contracts traded at >= the bid in the next 5 s
    r = s.finish(); assert r["resid"] == 15

def test_policy_grid_is_predeclared_and_hashed():
    a = policies.all_policies(); assert len(a) == 76 and len({p["hash"] for p in a}) == 76
    assert policies.V1_NAME in {p["name"] for p in a}
    with pytest.raises(ValueError): data.Day("2026-11-25")                  # frozen holdout is not loadable

def test_v1_entry_price_rule():
    # fair 47.3c, NO book 44/50: min(floor(47.3-2)=45, bid+1=45, ask-1=49) = 45c; with bid 40/50 -> bid+1 = 41c
    G = FakeG(bid=0.44, ask=0.50, fair=47.3); s = Sim(G, pol("E0|X0|ttl30")); assert s.desired_price(10) == (0, 45)
    G2 = FakeG(bid=0.40, ask=0.50, fair=47.3); assert Sim(G2, pol("E0|X0|ttl30")).desired_price(10) == (0, 41)
    j = Sim(G2, pol("E1-join4|X0|none")); assert j.desired_price(10) == (0, 40)       # join: min(floor(fair-4)=43, best bid 40)
    G3 = FakeG(bid=0.44, ask=0.50, fair=47.3); assert Sim(G3, pol("E1-join4|X0|none")).desired_price(10) == (0, 43)   # below the touch when lower... fair-4 = 43 < bid 44

def test_x1_target_is_lowest_tick_with_net_1p25():
    s = Sim(FakeG(), pol("E0|X1|ttl30")); cb = 42.44
    t = s.tick_target(cb, 25)
    assert engine.net_sale_c(t / 100, 25, True) - cb >= 1.25 and engine.net_sale_c((t - 1) / 100, 25, True) - cb < 1.25

def test_adverse_cancel_needs_neighbour_fair_drop_of_2c():
    G = FakeG(prints=[(1300.0, 0.30, 25)]); s = Sim(G, pol("E1-join3|X0|adverse"), fill="cons", lat=1.0)
    o = Order("entry", 0, 0.40, 1010.0, f0=47.0); s.orders.append(o)
    G.fair_c = lambda s_, k: (45.5, True); s.entry_logic(40, 1040.0, False); assert not o.cancelled        # -1.5c: no cancel
    G.fair_c = lambda s_, k: (44.9, True); s.entry_logic(41, 1041.0, False); assert o.cancelled            # -2.1c: cancel (effective 1042)
    s.process_until(1400.0); assert s.lot_q == 0.0                                                         # the 1300 s print is long after the cancel
