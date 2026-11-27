import sys, math
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import autobot, orders, autoreport

CFG = autobot.validate_params({"min_elapsed": 5, "max_elapsed": 36, "game_budget_usd": 300, "max_strikes_per_game": 3, "strike_band_lo_c": 25, "strike_band_hi_c": 75, "min_spread_c": 2, "model_weight": 0.25,
    "max_tilt_c": 4, "max_model_gap": 0.10, "quote_edge_c": 2, "layers": 3, "layer_step_c": 2, "layer_decay": 0.6, "inv_skew_c_per_10": 0.5, "requote_c": 2, "order_expiry_s": 90, "take_enabled": 1, "take_edge_c": 5,
    "take_disl_c": 4, "take_clip": 20, "max_takes_per_pass": 1, "offer_enabled": 1, "max_order_qty": 60, "max_orders_per_min": 90, "daily_order_cap": 3000, "loop_s": 4,
    "exit_controller": 0, "tp_target_c": 1.25, "allow_new_bids": 1, "allow_maker_exits": 1, "allow_reduce_only_taker_exits": 1, "age_reduce_s": 0, "age_max_loss_c": 3.0, "age_reduce_frac": 0.5, "flatten_elapsed": 38.0, "bid_improve": 1, "adverse_cancel_c": 0})   # fixed test config (not the live file)
def row(t="T1", strike=150.5, bid=48, ask=52, bsz=200, asz=200, ph=0.50, ph2=0.50, nbr=0.50, crossed=False):
    return {"ticker": f"KXNCAAMBTOTAL-X-{t}", "strike": strike, "bid_c": bid, "ask_c": ask, "bid_sz": bsz, "ask_sz": asz, "p_house": ph, "p_hist": ph2, "p_nbr": nbr, "crossed": crossed}
G = {"gid": "1", "elapsed": 20.0, "period": 2 if False else 1}

# ---------------- parameters
def test_params_validate_and_bounds():
    assert autobot.validate_params(CFG) == CFG
    for k, v in (("game_budget_usd", 1), ("layers", 0), ("model_weight", 2), ("loop_s", 1)):
        with pytest.raises(ValueError): autobot.validate_params({**CFG, k: v})
    with pytest.raises(ValueError): autobot.validate_params({**CFG, "min_elapsed": 30, "max_elapsed": 10})
    with pytest.raises(ValueError): autobot.validate_params({**CFG, "strike_band_lo_c": 80, "strike_band_hi_c": 20})
    with pytest.raises(ValueError): autobot.validate_params({**CFG, "qty": 1} if False else {k: v for k, v in CFG.items() if k != "layers"})
    assert autobot.params_hash(CFG) != autobot.params_hash({**CFG, "min_elapsed": 6})

# ---------------- fair value
def test_fair_value_is_market_anchored_with_shrunk_tilt():
    f = autobot.fair_value(row(ph=0.70, ph2=0.70, nbr=0.50), CFG)                 # models say +20 points: tilt capped
    assert f["anchor_c"] == 50 and abs(f["tilt_c"] - min(CFG["max_tilt_c"], CFG["model_weight"] * 20)) < 1e-9 and f["fair_c"] <= 50 + CFG["max_tilt_c"]
    assert autobot.fair_value(row(ph=0.70, ph2=0.40, nbr=0.50), CFG)["tilt_c"] == 0       # models disagree: no tilt
    assert autobot.fair_value(row(ph=None, ph2=None, nbr=None), CFG)["anchor_c"] == 50     # falls back to the mid

# ---------------- quoting, layering, budget
def test_bid_layers_never_cross_step_down_and_decay():
    pl = autobot.plan(G, [row()], {}, [], {**CFG, "take_enabled": 0}); places = [a for a in pl["actions"] if a["type"] == "place"]
    bids = [a for a in places if a["kind"] == "maker_buy_no"]; assert len(bids) == CFG["layers"]
    ps = [a["price_c"] for a in bids]; assert ps == sorted(ps, reverse=True) and all(p < 52 for p in ps)             # below the ask, descending
    assert ps[0] <= 49 and ps[0] == min(math.floor(50 - CFG["quote_edge_c"]), 49, 51)                             # penny-improve only up to fair - edge
    assert bids[0]["qty"] >= bids[-1]["qty"]
def test_budget_bounds_resting_notional():
    pl = autobot.plan(G, [row(), row("T2", 154.5, 44, 48), row("T3", 158.5, 38, 42)], {}, [], {**CFG, "take_enabled": 0})
    notional = sum(a["price_c"] * a["qty"] / 100 for a in pl["actions"] if a["type"] == "place")
    assert 0 < notional <= CFG["game_budget_usd"] + 1e-6
def test_inventory_reduces_budget_and_skews_quotes_down():
    base = autobot.plan(G, [row()], {}, [], {**CFG, "take_enabled": 0})
    inv = {"KXNCAAMBTOTAL-X-T1": {"no_held": 40.0, "cost_usd": 150.0}}
    p2 = autobot.plan(G, [row()], inv, [], {**CFG, "take_enabled": 0})
    b0 = [a for a in base["actions"] if a["kind"] == "maker_buy_no"][0]["price_c"]; b1 = [a for a in p2["actions"] if a.get("kind") == "maker_buy_no"][0]["price_c"]
    assert b1 <= b0 and p2["notes"]["budget_left_usd"] == CFG["game_budget_usd"] - 150.0
    assert any(a.get("kind") == "maker_sell_no" for a in p2["actions"])                                           # offers against inventory
def test_offers_never_exceed_inventory_and_stay_above_bid():
    inv = {"KXNCAAMBTOTAL-X-T1": {"no_held": 10.0, "cost_usd": 5.0}}
    pl = autobot.plan(G, [row()], inv, [], {**CFG, "take_enabled": 0}); offs = [a for a in pl["actions"] if a.get("kind") == "maker_sell_no"]
    assert sum(a["qty"] for a in offs) <= 10 and all(a["price_c"] > 48 for a in offs)
def test_no_inventory_no_offers():
    assert not [a for a in autobot.plan(G, [row()], {}, [], CFG)["actions"] if a.get("kind") == "maker_sell_no"]
def test_window_and_period():
    assert not [a for a in autobot.plan({**G, "elapsed": 2.0}, [row()], {}, [], CFG)["actions"] if a["type"] == "place"]
    late = autobot.plan({**G, "elapsed": 38.0}, [row()], {}, [{"order_id": "o", "ticker": "KXNCAAMBTOTAL-X-T1", "kind": "bid", "price_c": 45, "remaining": 5}], CFG)
    assert [a["type"] for a in late["actions"]] == ["cancel"]                                                      # window over: bids pulled, no new ones
    assert not autobot.plan({**G, "period": 3}, [row()], {}, [], CFG)["actions"]
def test_strike_selection_prefers_wide_spreads_and_respects_band():
    rows = [row("A", 140.5, 48, 50), row("B", 144.5, 47, 53), row("C", 148.5, 5, 9), row("D", 152.5, 45, 52)]
    pl = autobot.plan(G, rows, {}, [], {**CFG, "max_strikes_per_game": 2, "take_enabled": 0}); t = {a["ticker"] for a in pl["actions"]}
    assert t == {"KXNCAAMBTOTAL-X-B", "KXNCAAMBTOTAL-X-D"} and "KXNCAAMBTOTAL-X-C" not in t                       # widest spreads; 5-9c strike outside the band

# ---------------- reconcile: keep queue position, cancel what is stale
def test_resting_order_within_requote_is_kept_and_stale_one_cancelled():
    pl0 = autobot.plan(G, [row()], {}, [], {**CFG, "take_enabled": 0}); p1 = [a for a in pl0["actions"] if a["kind"] == "maker_buy_no"][0]["price_c"]
    keep = {"order_id": "k", "ticker": "KXNCAAMBTOTAL-X-T1", "kind": "bid", "price_c": p1 - 1, "remaining": 3}
    stale = {"order_id": "s", "ticker": "KXNCAAMBTOTAL-X-T1", "kind": "bid", "price_c": 60, "remaining": 3}                        # overpaying: above any desired layer
    pl = autobot.plan(G, [row()], {}, [keep, stale], {**CFG, "take_enabled": 0}); ids = {a.get("order_id") for a in pl["actions"] if a["type"] == "cancel"}
    assert "s" in ids and "k" not in ids
    placed = [a for a in pl["actions"] if a["type"] == "place"]; assert len(placed) == CFG["layers"] - 1                  # the kept order covers one layer

# ---------------- selective taker
def test_taker_needs_dislocation_and_edge_after_fee():
    cheap = row(bid=40, ask=42, nbr=0.52, ph=0.55, ph2=0.55)                          # ask 42 vs neighbor 52: 10c dislocation, fair ~53
    pl = autobot.plan(G, [cheap], {}, [], CFG); takes = [a for a in pl["actions"] if a.get("kind") == "ioc_buy_no"]
    assert len(takes) == 1 and takes[0]["price_c"] == 42 and takes[0]["qty"] <= CFG["take_clip"]
    no_disl = row(bid=40, ask=42, nbr=0.44, ph=0.70, ph2=0.70)                        # the model likes it but the ladder does not (dislocation 2c < 4c)
    assert not [a for a in autobot.plan(G, [no_disl], {}, [], CFG)["actions"] if a.get("kind") == "ioc_buy_no"]
    assert not [a for a in autobot.plan(G, [cheap], {}, [], {**CFG, "take_enabled": 0})["actions"] if a.get("kind") == "ioc_buy_no"]
def test_taker_sell_only_held_and_reduce_only_kind():
    rich = row(bid=60, ask=62, nbr=0.50, ph=0.50, ph2=0.50)
    assert not [a for a in autobot.plan(G, [rich], {}, [], CFG)["actions"] if a.get("kind") == "ioc_sell_no"]
    inv = {"KXNCAAMBTOTAL-X-T1": {"no_held": 8.0, "cost_usd": 4.0}}
    s = [a for a in autobot.plan(G, [rich], inv, [], CFG)["actions"] if a.get("kind") == "ioc_sell_no"]; assert len(s) == 1 and s[0]["qty"] <= 8 and s[0]["price_c"] == 60

# ---------------- order bodies for every kind
def test_order_bodies_for_all_kinds():
    t = "KXNCAAMBTOTAL-26NOV26MDSDSU-148"
    b = orders.order_body_kind("maker_buy_no", t, 52, 3, 1_800_000_100); assert (b["side"], b["price"], b["post_only"], b["time_in_force"], b["reduce_only"]) == ("ask", "0.4800", True, "good_till_canceled", False) and "expiration_time" in b
    b = orders.order_body_kind("maker_sell_no", t, 60, 3, 1_800_000_100); assert (b["side"], b["price"], b["post_only"], b["reduce_only"]) == ("bid", "0.4000", True, False)
    b = orders.order_body_kind("ioc_buy_no", t, 42, 5, 0); assert (b["side"], b["price"], b["time_in_force"], b["post_only"], b["reduce_only"]) == ("ask", "0.5800", "immediate_or_cancel", False, False) and "expiration_time" not in b
    b = orders.order_body_kind("ioc_sell_no", t, 60, 5, 0); assert (b["side"], b["price"], b["time_in_force"], b["reduce_only"]) == ("bid", "0.4000", "immediate_or_cancel", True)

def gctx(**kw):
    c = {"now": 1.8e9, "arming": {"mode": "DEMO", "armed": True, "caps": {"max_contracts": 300, "max_notional_usd": 300.0}, "reasons": []}, "qty": 5, "price_c": 42, "identity_ok": True, "identity_reason": None,
         "tick": 0.01, "best_no_ask_c": 42, "best_no_bid_c": 40, "ladder_age_s": 1, "book_age_s": 0.5, "espn_poll_age_s": 2, "state": "in", "score_age_s": 5, "timeout": False, "kind": "ioc_buy_no"}
    c.update(kw); return c
def test_taker_gates():
    assert orders.gates(gctx()) == []
    assert any("must equal" in r for r in orders.gates(gctx(price_c=45)))                                  # no paying through the book
    assert any("1.5 s" in r for r in orders.gates(gctx(book_age_s=2.0)))
    assert any("only allowed on the demo" in r for r in orders.gates(gctx(arming={"mode": "LIVE", "armed": True, "caps": {"max_contracts": 5, "max_notional_usd": 5.0}, "reasons": []})))
    assert orders.gates(gctx(kind="ioc_sell_no", price_c=40)) == []
    assert any("must equal" in r for r in orders.gates(gctx(kind="ioc_sell_no", price_c=39)))
    assert any("cross" in r for r in orders.gates(gctx(kind="maker_sell_no", price_c=40)))
    assert orders.gates(gctx(kind="maker_sell_no", price_c=44)) == []
    assert any("unknown order kind" in r for r in orders.gates(gctx(kind="weird")))

# ---------------- accounting from fills
def test_report_reflects_current_parameters():
    ex = {"when": "t", "game": "A @ B", "score": "40-42", "elapsed": 20.0, "left": 20.0, "budget_left": 300, "quotes": [{"strike": 150.5, "ticker": "x", "bid_c": 48, "ask_c": 52, "anchor_c": 50.0, "tilt_c": 1.0, "fair_c": 51.0, "held": 0, "skew_c": 0.0, "bid1": 49, "offer1": 53}],
          "actions": [{"type": "place", "kind": "maker_buy_no", "ticker": "KXNCAAMBTOTAL-X-T1", "price_c": 49, "qty": 10, "why": "layer bid"}], "body": {"side": "ask"}, "gates": []}
    md = autoreport.render({**CFG, "game_budget_usd": 123.0, "min_elapsed": 7}, "abc123", ex, {"enabled": True}, None)
    assert "$123" in md and "minute **7**" in md and "abc123" in md and "maker_buy_no" in md and "Questions for the reviewer" in md

# ---------------- replay-winner segment: join at fair - 4c, cancel on adverse fair move
WIN = {**CFG, "layers": 1, "quote_edge_c": 4.0, "bid_improve": 0, "adverse_cancel_c": 2.0, "take_enabled": 0}
def test_join_mode_never_improves_the_best_bid():
    pl = autobot.plan(G, [row(bid=40, ask=50, ph=None, ph2=None, nbr=None)], {}, [], WIN)           # fair 45, fair-4 = 41, bid 40: join at 40, not 41
    b = [a for a in pl["actions"] if a["type"] == "place" and a["kind"] == "maker_buy_no"]; assert b and b[0]["price_c"] == 40 and b[0]["fair0"] == 45
    pl2 = autobot.plan(G, [row(bid=40, ask=50, ph=None, ph2=None, nbr=None)], {}, [], {**WIN, "bid_improve": 1})
    assert [a for a in pl2["actions"] if a["type"] == "place"][0]["price_c"] == 41
def test_adverse_cancel_fires_at_two_cents_and_only_with_a_recorded_fair():
    r = row(bid=40, ask=50, ph=None, ph2=None, nbr=None); t = r["ticker"]; res = lambda f0: [{"order_id": "o1", "ticker": t, "kind": "bid", "price_c": 40, "remaining": 25, "fair0": f0}]
    cx = lambda f0: [a for a in autobot.plan(G, [r], {}, res(f0), WIN)["actions"] if a["type"] == "cancel"]
    assert cx(46.9) == [] and cx(47.0) and "adverse" in cx(47.0)[0]["why"]                         # fair now 45: moved 2.0c
    assert cx(None) == []                                                                          # unknown placement fair (restart): no adverse cancel
    assert autobot.plan(G, [r], {}, res(47.0), {**WIN, "adverse_cancel_c": 0})["actions"] == [a for a in autobot.plan(G, [r], {}, res(47.0), {**WIN, "adverse_cancel_c": 0})["actions"]]
