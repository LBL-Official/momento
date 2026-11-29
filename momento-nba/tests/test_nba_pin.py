import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1])); sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "momento-ncaab"))
import edges, pin, calc

def test_market_rows_add_pinnacle_fair_edge_and_max_bid():
    fit = pin.fit_totals({str(L): {"points": L, "over": o, "under": u} for L, o, u in [(149.5, 1.80, 2.00), (150.5, 1.91, 1.91), (151.5, 2.03, 1.80)]})
    rungs = [{"ticker": f"T{k}", "strike": k, "yes_bid": yb, "yes_ask": ya, "no_bid": 1 - ya} for k, yb, ya in [(149.5, .54, .56), (150.5, .48, .50), (151.5, .43, .45)]]
    m = edges.market_rows(rungs, 100, fit)["T150.5"]
    assert abs(m["p_pin"] - 0.5) < 0.02 and m["cost_c"] is not None and abs(m["edge_pin_c"] - (100 * m["p_pin"] - m["cost_c"])) < 1e-9 and m["pin_bid_c"] is not None and m["pin_bid_c"] < 50
    assert edges.market_rows(rungs, 100)["T150.5"]["p_pin"] is None                                   # no Pinnacle line: columns stay empty
    integer = [{"ticker": "TI", "strike": 150.0, "yes_bid": .5, "yes_ask": .52, "no_bid": .48}]
    assert edges.market_rows(integer, 100, fit)["TI"]["p_pin"] is None                                 # integer strikes carry push mass: never priced from the half-point fit
