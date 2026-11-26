import math, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import calc

# --- Maryland acceptance fixture: halftime, MD 31 SDSU 34, 800 No on over 145.5 at 51.44c
def test_maryland_required_rates():
    o = calc.scoring(145.5, 65, 20, 1)
    assert o["scored"] == 65 and o["points_needed_over"] == 81 and o["max_additional_under"] == 80
    assert math.isclose(o["r_required"], 4.05) and math.isclose(o["r_observed"], 3.25)
    assert round(o["pct_faster"] * 100, 1) == 24.6
    assert math.isclose(o["req_per40"], 162.0) and math.isclose(o["obs_per40"], 130.0)

def test_maryland_position_basis():
    qty, avg = 800, 0.5144
    assert round(qty * avg, 2) == 411.52
    assert round(qty - qty * avg, 2) == 388.48          # payoff if under wins, net of basis

def test_regulation_end_overtime_and_zero_denominator():
    assert calc.scoring(145.5, 140, 0, 2)["state"] == "REG_END"
    o = calc.scoring(145.5, 150, 0, 3); assert o["state"] == "OVERTIME" and o["r_required"] is None
    p = calc.scoring(145.5, 0, 40, 1); assert p["state"] == "PREGAME" and p["r_observed"] is None
    assert calc.scoring(145.5, 0, 39, 1)["pct_faster"] is None        # zero scored so far: no ratio

# --- bid ladder walk
BIDS = [(0.58, 200), (0.57, 300), (0.55, 500), (0.50, 1000)]
def test_walk_caps_at_inventory_and_reports_unfilled():
    w = calc.walk_bids(BIDS, 400, inventory=300); assert w["capped_to"] == 300 and w["executable"] == 300 and w["unfilled"] == 100
    thin = calc.walk_bids([(0.5, 40)], 100, 100); assert thin["executable"] == 40 and thin["unfilled"] == 60

def test_successive_trims_consume_each_level_once():
    t = calc.trim_table(BIDS, [100, 400, 800], 800)
    succ = t["successive"]; assert sum(s["executable"] for s in succ) == 800
    assert t["independent"][0]["avg"] == 0.58                            # 100 from the top
    levels = {}
    for s in succ:
        for p, q in s["levels"]: levels[p] = levels.get(p, 0) + q
    assert levels[0.58] == 200 and levels[0.57] == 300 and levels[0.55] == 300   # never more than displayed depth

def test_fees_round_up_per_fill():
    assert calc.fee(100, 0.5) == 1.75 and calc.fee(100, 0.5, maker=True) == 0.44
    assert calc.fee(0, 0.5) == 0

# --- hold vs sell
def test_hold_vs_sell():
    d = calc.decision(300, 124.0, 0.62, [(0.58, 300)])
    assert d["full_depth"] and math.isclose(d["v_hold"], 186.0)
    assert math.isclose(d["delta_v"], d["v_hold"] - d["v_sell"]) and math.isclose(d["p_breakeven"], d["v_sell"] / 300)
    part = calc.decision(800, 411.52, 0.5, [(0.5, 100)]); assert not part["full_depth"] and part["slice_qty"] == 100

def test_ev_settle():
    assert round(calc.ev_settle_cents(0.5033, 411.52, 800), 2) == -1.11    # p_house 50.33c vs 51.44c basis

# --- Virginia-Marquette reconstruction (cash flows from the account record; tape not available locally)
def test_virginia_marquette_reconciliation():
    buys = 200 * 0.47 + 100 * 0.30; sells = 300 * 0.58
    assert round(buys, 2) == 124.00 and round(sells, 2) == 174.00 and round(sells - buys, 2) == 50.00
    fees_modeled = calc.fee(200, .47, True) + calc.fee(100, .30, True) + calc.fee(300, .58, True)   # all maker
    implied = (sells - buys) - 47.48
    assert abs(fees_modeled - implied) <= 0.011, (fees_modeled, implied)

# --- neighbor fair
def rg(k, nb, na): return {"ticker": f"T{int(k)}", "strike": k, "no_bid": nb, "yes_bid": 1 - na, "yes_ask": 1 - nb}
def test_neighbor_excludes_own_strike_and_is_monotone():
    L = [rg(140.5, .30, .32), rg(143.5, .45, .47), rg(145.5, .20, .60), rg(148.5, .60, .62), rg(151.5, .75, .77)]
    f = calc.neighbor_fair(L, "T145")
    assert f["p"] is not None and 0.46 < f["p"] < 0.61 and f["below"] == "T143" and f["above"] == "T148"
    # the own wide quote (0.20/0.60) must not influence the fit
    L2 = [dict(r) for r in L]; L2[2] = rg(145.5, .01, .99)
    assert math.isclose(calc.neighbor_fair(L2, "T145")["p"], f["p"])
def test_neighbor_suppressed_without_both_sides():
    assert calc.neighbor_fair([rg(140.5, .3, .32), rg(145.5, .4, .42)], "T145")["p"] is None
def test_pav_fixes_violation():
    out = calc.iso_increasing([1, 2, 3], [.5, .4, .7], [1, 1, 1]); assert out[0] == out[1] and out[1] <= out[2]
