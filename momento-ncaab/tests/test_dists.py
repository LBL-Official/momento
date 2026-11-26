import math, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import calc, dists, house

def test_each_historical_game_contributes_once_and_weights_normalize():
    o, p, (fs, cw) = dists.curve(20, 65, {"margin": 3, "pt": 153.5}, ["margin", "pt"])
    assert abs(cw[-1] - 1) < 1e-9 and o["n"] == int(house.HAS_PT.sum()) and 1 <= o["ess"] <= o["n"]

def test_ot_inclusive_never_below_regulation_only():
    o, p, _ = dists.curve(20, 65, {"margin": 3, "pt": 153.5}, ["margin", "pt"])
    assert o["q50"] >= o["reg_q50"] and o["q84"] >= o["reg_q84"]

def test_broader_kernel_raises_effective_sample():
    a = dists.curve(20, 65, {"margin": 3, "pt": 153.5}, ["margin", "pt"], bw_mult=1.0)[0]["ess"]
    b = dists.curve(20, 65, {"margin": 3, "pt": 153.5}, ["margin", "pt"], bw_mult=3.0)[0]["ess"]
    assert b > a

def test_missing_pt_features_run_simpler_comparison():
    o, *_ = dists.curve(20, 65, {"margin": 3}, ["margin"]); assert o["n"] == len(house.H)       # all games, no pregame-total requirement

def test_validation_folds_are_strictly_chronological():
    from importlib import util
    order = np.lexsort((house.GID.astype(float), house.SEASON)); rank = np.empty(len(order), int); rank[order] = np.arange(len(order))
    pts = order[house.HAS_PT[order]]; test = pts[int(len(pts) * .4):]
    for fold in np.array_split(test, 5):
        train = order[rank[order] < rank[fold].min()]
        assert rank[train].max() < rank[fold].min()                                   # no test game or later game in training
        assert not set(train) & set(fold)

def test_maryland_plus_10c_example_reconstruction():
    """Recorded state 2026-11-26 19:43:14-19:46:05Z: Maryland 52, SDSU 46, 11:49 left in 2H, O/U 147.5 (ticker -148), pregame total 153.5,
    YES bid 0.58 (size 3359) => NO ask 0.42, qty 100. House-v0 fair under P(T<=147)."""
    d = house.distribution(98, 11 + 49 / 60, 46 - 52, 153.5); p = d.p_le(147)
    b = calc.buy_cost([(0.42, 3359.42)], 100)
    assert abs(p - 0.5397971885022281) < 1e-9
    assert b["gross"] == 42.0 and b["fees"] == 1.71 and abs(b["cost_c"] - 43.71) < 1e-9
    assert abs(calc.edge_c(p, b["cost_c"]) - 10.2697) < 1e-3
    # historical baseline (margin + pregame total) gives a materially smaller edge
    o, pl, _ = dists.curve(28, 98, {"margin": -6, "pt": 153.5}, ["margin", "pt"])
    assert 0 < calc.edge_c(pl(147), b["cost_c"]) < 6
