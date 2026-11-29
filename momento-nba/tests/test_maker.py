import sys, time, math
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1])); sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "momento-ncaab"))
import maker, pin, calc

def test_window_labels():
    g = lambda **k: {"state": "in", "elapsed": 10.0, "period": 1, "halftime": False, **k}
    assert maker.window_of(g(halftime=True, elapsed=20.0), "full") == "HT" and maker.window_of(g(elapsed=16.0), "full") == "1H-LAST"
    assert maker.window_of(g(period=2, elapsed=23.0), "full") == "2H-TO1" and maker.window_of(g(period=2, elapsed=33.0), "full") == "ALL"
    assert maker.window_of(g(elapsed=16.0), "h1") == "ALL" and maker.window_of({"state": "pre"}, "full") == "ALL"

def test_sensitivity_peaks_at_the_money_and_matches_the_normal_density():
    a = maker.sensitivity_c_per_pt(150.0, 150.0, 14.0); b = maker.sensitivity_c_per_pt(165.0, 150.0, 14.0)
    assert abs(a - 100 / (14 * math.sqrt(2 * math.pi))) < 1e-9 and b < a

def test_pin_moved_warning_only_when_kalshi_lags():
    now = time.time(); pinh = [(now - 80, 150.0), (now - 40, 150.5), (now, 151.0)]
    lag = [(now - 80, 150.2), (now, 150.3)]; follow = [(now - 80, 150.2), (now, 150.9)]
    w = maker.pin_warning(pinh, lag, now); assert w and "pull resting NO bids" in w["text"] and w["pin_move_pts"] > 0
    assert maker.pin_warning(pinh, follow, now) is None                                               # Kalshi followed: no warning
    assert maker.pin_warning([(now - 80, 150.0), (now, 150.3)], lag, now) is None                    # small move
    down = maker.pin_warning([(now - 80, 151.0), (now, 150.0)], lag, now); assert down and "cheap vs Pinnacle" in down["text"]

def test_suggested_bid_never_above_ask_minus_one_and_flags_queueing():
    s = maker.suggested_bid(0.62, 55, 57, 2000, pin); assert s["price_c"] == min(s["pin_bid_c"], 56) and s["price_c"] >= 55
    q = maker.suggested_bid(0.45, 55, 57, 2000, pin); assert q["price_c"] is None and "queue behind" in q["note"]
    assert maker.suggested_bid(0.001, 5, 7, 2000, pin) is None

def test_rows_rank_by_edge_and_carry_size_and_history():
    fit = pin.fit_totals({str(L): {"points": L, "over": o, "under": u} for L, o, u in [(149.5, 1.80, 2.00), (150.5, 1.91, 1.91), (151.5, 2.03, 1.80)]})
    rungs = [{"ticker": f"T{k}", "strike": k, "yes_bid": yb, "yes_ask": ya} for k, yb, ya in [(149.5, .53, .55), (150.5, .47, .49), (151.5, .41, .43), (162.5, .08, .10)]]
    rows = maker.build_rows(rungs, fit, 1000.0, "2H-TO1", {}, pin, calc)
    assert [r["strike"] for r in rows] and all(r["no_mid_c"] >= 20 and r["no_mid_c"] <= 80 for r in rows)               # far strikes are dropped
    top = rows[0]; assert top["edge_at_bid_c"] is not None and top["qty"] == int(1000 / (top["bid"]["price_c"] / 100)) and "sens_c_per_pt" in top
    es = [r.get("edge_at_bid_c") if r.get("edge_at_bid_c") is not None else -99 for r in rows]; assert es == sorted(es, reverse=True)
    assert maker.build_rows(rungs, None, 1000.0, "ALL", {}, pin, calc)[0].get("p_pin") is None                       # no Pinnacle line: no fair value, no suggested bid
