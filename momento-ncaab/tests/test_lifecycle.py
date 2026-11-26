import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import autobot, calc, exits, lots, orders

CFG = {**__import__("json").loads((Path(autobot.PARAMS_FILE).with_name("auto_params_v1_baseline.json")).read_text()), "exit_controller": 1, "tp_target_c": 1.25, "age_reduce_s": 0, "flatten_elapsed": 38.0, "requote_c": 2, "max_order_qty": 60}
T = "KXNCAAMBTOTAL-26NOV26MDSDSU-148"
def fill(fid, oid, n, no_price, side="ask", ts=1000.0, taker=False, fee=0.0):
    """Kalshi fill: book_side 'ask' = bought NO at no_price; 'bid' = sold NO."""
    return {"fill_id": fid, "trade_id": fid, "order_id": oid, "ticker": T, "book_side": side, "count_fp": str(n), "no_price_dollars": f"{no_price:.4f}", "yes_price_dollars": f"{1-no_price:.4f}",
            "is_taker": taker, "fee_cost": str(fee), "ts": ts}
def bids(*lv): return [(p / 100, q) for p, q in lv]                      # NO bids best-first, cents -> dollars
def lotstate(buys, sells=()):                                           # helper: rebuild from our own fills
    return lots.rebuild(list(buys) + list(sells), {"o1", "o2", "s1", "s2"}).get(T)

# ---------------- ownership and rebuild
def test_partial_fills_accumulate_and_duplicates_are_ignored():
    f = [fill("a", "o1", 10, .42, ts=1), fill("a", "o1", 10, .42, ts=1), fill("b", "o1", 5, .42, ts=2)]       # duplicate delivery of fill a
    s = lotstate(f); assert s["owned_qty"] == 15 and len(s["lots"]) == 2 and s["fills"] == 2
def test_late_message_is_applied_in_exchange_time_order():
    buys = [fill("a", "o1", 10, .40, ts=1), fill("c", "o1", 10, .45, ts=3)]; sell = [fill("s", "s1", 10, .50, "bid", ts=2)]
    s1 = lotstate(buys, sell); s2 = lotstate(list(reversed(buys + sell)))                                          # arrival order differs
    assert s1["owned_qty"] == s2["owned_qty"] == 10 and abs(s1["realized_usd"] - s2["realized_usd"]) < 1e-9
    assert s1["closed"][0]["buy_c"] == 40                                                                         # FIFO: the 40c lot is sold first
def test_restart_rebuilds_identical_state():
    f = [fill("a", "o1", 10, .42, ts=1), fill("b", "o1", 6, .44, ts=2), fill("s", "s1", 4, .50, "bid", ts=3)]
    a, b = lotstate(f), lotstate(list(f)); assert a["owned_qty"] == b["owned_qty"] == 12 and a["cost_usd"] == b["cost_usd"] and a["realized_usd"] == b["realized_usd"]
def test_other_bots_inventory_is_never_ours():
    f = [fill("a", "o1", 10, .42, ts=1), fill("x", "OTHERBOT", 80, .40, ts=2)]                                     # same ticker, another strategy's order
    s = lots.rebuild(f, {"o1"})[T]; assert s["owned_qty"] == 10
    assert lots.owned("rv-abc", "zzz", set()) is False and lots.owned("mm1-abc-123", "q", set()) and lots.owned("man-1", "o9", {"o9"}) and not lots.owned("man-1", "o8", {"o9"})
def test_sale_larger_than_owned_is_flagged_not_netted_against_others():
    f = [fill("a", "o1", 5, .42, ts=1), fill("s", "s1", 9, .50, "bid", ts=2)]; s = lotstate(f)
    assert s["owned_qty"] == 0 and abs(s["unattributed_sell_qty"] - 4) < 1e-9
def test_basis_includes_entry_fee_and_realized_uses_both_fees():
    s = lotstate([fill("a", "o1", 25, .42, ts=1)]); fee_c = 100 * calc.fee(25, .42, True) / 25
    assert abs(s["basis_c"] - (42 + fee_c)) < 1e-9
    s = lotstate([fill("a", "o1", 25, .42, ts=1)], [fill("s", "s1", 25, .46, "bid", ts=2, taker=True)])
    exit_c = 100 * calc.fee(25, .46, False) / 25; assert abs(s["realized_usd"] - 25 * (46 - 42 - fee_c - exit_c) / 100) < 1e-9

# ---------------- the regression: buy 42c, fair 47c, bid recovers to 46c
def test_take_profit_captures_the_round_trip_v1_would_hold():
    buy = lotstate([fill("a", "o1", 25, .42, ts=1)]); book = bids((46, 100), (45, 100))
    cap = exits.capabilities(paused=False, disarmed=False, score_stale=False, ladder_stale=False, book_stale=False, market_ok=True, allow_new_bids=True, allow_maker_exits=True, allow_taker_exits=True)
    pl = exits.exit_plan(ticker=T, lots=buy, bids=book, best_bid_c=46, best_ask_c=48, resting_offers=[], pending_sell_qty=0, pending_cancel_ids=set(), elapsed=20, period=1, cap=cap, cfg=CFG, now=1000.0)
    a = [x for x in pl["actions"] if x["type"] == "place"]; assert len(a) == 1 and a[0]["kind"] == "ioc_sell_no" and a[0]["qty"] == 25 and a[0]["price_c"] == 46
    net_c = pl["info"]["liq_net_usd"] * 100 / 25 - buy["basis_c"]; assert 1.7 < net_c < 1.9, net_c                         # about +1.8c per contract after both fees
    # V1: fair 47c, take only if bid - fee >= fair + 5c  -> keeps holding
    row = {"ticker": T, "strike": 147.5, "bid_c": 46, "ask_c": 48, "bid_sz": 100, "ask_sz": 100, "p_house": 0.47, "p_hist": 0.47, "p_nbr": 0.47, "crossed": False}
    v1 = autobot.plan({"gid": "1", "elapsed": 20, "period": 1}, [row], {T: {"no_held": 25.0, "cost_usd": 10.6}}, [], {**CFG, "exit_controller": 0})
    assert not [x for x in v1["actions"] if x.get("kind") == "ioc_sell_no"]

def test_take_profit_needs_real_depth_not_just_a_top_bid():
    buy = lotstate([fill("a", "o1", 25, .42, ts=1)]); cap = exits.capabilities(paused=False, disarmed=False, score_stale=False, ladder_stale=False, book_stale=False, market_ok=True, allow_new_bids=True, allow_maker_exits=True, allow_taker_exits=True)
    thin = bids((46, 5), (43, 100))                                                                                    # only 5 contracts at 46c, rest far below
    pl = exits.exit_plan(ticker=T, lots=buy, bids=thin, best_bid_c=46, best_ask_c=48, resting_offers=[], pending_sell_qty=0, pending_cancel_ids=set(), elapsed=20, period=1, cap=cap, cfg=CFG, now=1000.0)
    sells = [x for x in pl["actions"] if x.get("kind") == "ioc_sell_no"]; assert len(sells) == 1 and sells[0]["qty"] == 5                  # best executable partial
    assert pl["info"]["tp_qty"] == 5 and pl["info"]["liq_depth_qty"] == 25

# ---------------- reservations
def test_offers_plus_pending_never_exceed_owned():
    buy = lotstate([fill("a", "o1", 20, .42, ts=1)]); cap = exits.capabilities(paused=False, disarmed=False, score_stale=False, ladder_stale=False, book_stale=False, market_ok=True, allow_new_bids=True, allow_maker_exits=True, allow_taker_exits=False)
    resting = [{"order_id": "w", "price_c": 49, "remaining": 12.0}]
    pl = exits.exit_plan(ticker=T, lots=buy, bids=bids((40, 50)), best_bid_c=40, best_ask_c=50, resting_offers=resting, pending_sell_qty=5, pending_cancel_ids=set(), elapsed=20, period=1, cap=cap, cfg=CFG, now=1000.0)
    placed = sum(x["qty"] for x in pl["actions"] if x["type"] == "place"); assert 12 + 5 + placed <= 20 and pl["info"]["free"] == 3
    none_free = exits.exit_plan(ticker=T, lots=buy, bids=bids((40, 50)), best_bid_c=40, best_ask_c=50, resting_offers=[{"order_id": "w", "price_c": 49, "remaining": 20.0}], pending_sell_qty=0, pending_cancel_ids=set(), elapsed=20, period=1, cap=cap, cfg=CFG, now=1000.0)
    assert not [x for x in none_free["actions"] if x["type"] == "place"]
def test_reprice_cancels_first_and_does_not_double_sell_in_the_same_pass():
    buy = lotstate([fill("a", "o1", 20, .42, ts=1)]); cap = exits.capabilities(paused=False, disarmed=False, score_stale=False, ladder_stale=False, book_stale=False, market_ok=True, allow_new_bids=True, allow_maker_exits=True, allow_taker_exits=False)
    stale_offer = [{"order_id": "w", "price_c": 70, "remaining": 20.0}]                                                # far above the target: reprice
    pl = exits.exit_plan(ticker=T, lots=buy, bids=bids((40, 50)), best_bid_c=40, best_ask_c=48, resting_offers=stale_offer, pending_sell_qty=0, pending_cancel_ids=set(), elapsed=20, period=1, cap=cap, cfg=CFG, now=1000.0)
    assert [x["type"] for x in pl["actions"]] == ["cancel"]                                                            # the new offer waits until the cancel is acknowledged (inventory stays reserved)
def test_queue_kept_when_offer_is_within_requote():
    buy = lotstate([fill("a", "o1", 20, .42, ts=1)]); cap = exits.capabilities(paused=False, disarmed=False, score_stale=False, ladder_stale=False, book_stale=False, market_ok=True, allow_new_bids=True, allow_maker_exits=True, allow_taker_exits=False)
    mo = exits.maker_offer_price(buy["basis_c"], CFG["tp_target_c"], 20, 40, 48); keep = [{"order_id": "w", "price_c": mo["post_c"] + CFG["requote_c"], "remaining": 20.0}]
    pl = exits.exit_plan(ticker=T, lots=buy, bids=bids((40, 50)), best_bid_c=40, best_ask_c=48, resting_offers=keep, pending_sell_qty=0, pending_cancel_ids=set(), elapsed=20, period=1, cap=cap, cfg=CFG, now=1000.0)
    assert pl["actions"] == []

# ---------------- offer price, aging, pre-close, depth
def test_offer_is_the_lowest_tick_that_earns_the_target_after_fees():
    mo = exits.maker_offer_price(42.44, 1.25, 25, 40, 48); p = mo["p_min"]
    assert p - exits.fee_per_c(p, 25, True) - 42.44 >= 1.25 and (p - 1) - exits.fee_per_c(p - 1, 25, True) - 42.44 < 1.25
def test_preclose_unwinds_any_price_and_reports_shortfall():
    buy = lotstate([fill("a", "o1", 25, .60, ts=1)]); cap = exits.capabilities(paused=False, disarmed=False, score_stale=False, ladder_stale=False, book_stale=False, market_ok=True, allow_new_bids=True, allow_maker_exits=True, allow_taker_exits=True)
    pl = exits.exit_plan(ticker=T, lots=buy, bids=bids((40, 10)), best_bid_c=40, best_ask_c=45, resting_offers=[{"order_id": "w", "price_c": 70, "remaining": 20.0}], pending_sell_qty=0, pending_cancel_ids=set(), elapsed=38.5, period=1, cap=cap, cfg=CFG, now=1000.0)
    assert any(x["type"] == "cancel" for x in pl["actions"]) and pl["info"]["shortfall"] is True and "shortfall" in pl["info"]["next"]
def test_aging_sells_only_within_the_loss_limit():
    buy = lotstate([fill("a", "o1", 20, .50, ts=1)]); cfg = {**CFG, "age_reduce_s": 60, "age_max_loss_c": 4.0, "age_reduce_frac": 0.5}
    cap = exits.capabilities(paused=False, disarmed=False, score_stale=False, ladder_stale=False, book_stale=False, market_ok=True, allow_new_bids=True, allow_maker_exits=False, allow_taker_exits=True)
    ok = exits.exit_plan(ticker=T, lots=buy, bids=bids((49, 100)), best_bid_c=49, best_ask_c=50, resting_offers=[], pending_sell_qty=0, pending_cancel_ids=set(), elapsed=20, period=1, cap=cap, cfg=cfg, now=buy["first_ts"] + 100)
    assert [x["qty"] for x in ok["actions"] if x["type"] == "place"] == [10]
    deep = exits.exit_plan(ticker=T, lots=buy, bids=bids((40, 100)), best_bid_c=40, best_ask_c=50, resting_offers=[], pending_sell_qty=0, pending_cancel_ids=set(), elapsed=20, period=1, cap=cap, cfg=cfg, now=buy["first_ts"] + 100)
    assert not [x for x in deep["actions"] if x["type"] == "place"]                                                    # a 10c loss exceeds the 4c limit: no forced sale
def test_exits_ignore_entry_window_and_entry_filters():
    buy = lotstate([fill("a", "o1", 10, .42, ts=1)]); cap = exits.capabilities(paused=False, disarmed=False, score_stale=False, ladder_stale=False, book_stale=False, market_ok=True, allow_new_bids=True, allow_maker_exits=True, allow_taker_exits=True)
    cfg = {**CFG, "max_elapsed": 8, "min_spread_c": 30}                                                                # entry window long over, absurd spread filter
    pl = exits.exit_plan(ticker=T, lots=buy, bids=bids((40, 50)), best_bid_c=40, best_ask_c=48, resting_offers=[], pending_sell_qty=0, pending_cancel_ids=set(), elapsed=35, period=1, cap=cap, cfg=cfg, now=1000.0)
    assert any(x.get("kind") == "maker_sell_no" for x in pl["actions"])

# ---------------- pause / stale / emergency matrix
def caps(**k):
    base = dict(paused=False, disarmed=False, score_stale=False, ladder_stale=False, book_stale=False, market_ok=True, allow_new_bids=True, allow_maker_exits=True, allow_taker_exits=True); base.update(k); return exits.capabilities(**base)
def test_capability_matrix():
    c = caps(); assert c["new_bids"] and c["maker_exits"] and c["taker_exits"] and not c["cancel_bids"]
    c = caps(paused=True); assert not c["new_bids"] and c["maker_exits"] and c["taker_exits"] and c["cancel_bids"]               # PAUSE: exits continue
    c = caps(disarmed=True); assert not c["new_bids"] and not c["maker_exits"] and c["taker_exits"] and c["cancel_bids"]         # DISARM: only reduce-only sales
    c = caps(score_stale=True); assert not c["new_bids"] and c["maker_exits"] and c["taker_exits"]                              # stale score: entries stop, exits do not need it
    c = caps(book_stale=True); assert not c["new_bids"] and not c["maker_exits"] and not c["taker_exits"] and c["cancel_bids"]  # stale book: nothing can be priced
    c = caps(market_ok=False); assert not c["new_bids"] and not c["maker_exits"] and not c["taker_exits"]                       # suspended / not active
    c = caps(allow_taker_exits=False); assert c["maker_exits"] and not c["taker_exits"]
def test_exit_gates_need_book_and_identity_but_not_score():
    base = {"now": 1.8e9, "arming": {"mode": "DEMO", "armed": True, "caps": {"max_contracts": 300, "max_notional_usd": 300.0}, "reasons": []}, "qty": 5, "price_c": 44, "identity_ok": True, "identity_reason": None,
            "tick": 0.01, "best_no_ask_c": 46, "best_no_bid_c": 42, "ladder_age_s": 60, "book_age_s": 0.5, "espn_poll_age_s": 99, "state": "in", "score_age_s": 500, "timeout": False, "kind": "maker_sell_no"}
    assert orders.gates(base) == []                                                                                    # score/ESPN/ladder hopelessly stale: an exit is still allowed
    assert orders.gates({**base, "book_age_s": 5}); assert orders.gates({**base, "identity_ok": False, "identity_reason": "x"})
    assert orders.gates({**base, "kind": "maker_buy_no", "price_c": 40}), "entries stay blocked by stale data"

# ---------------- accounting on the real fill schema
def test_ticker_outcome_uses_book_side():
    f = [fill("a", "o1", 10, .52, ts=1), fill("s", "s1", 4, .60, "bid", ts=2)]                                          # bought 10 NO @52c, sold 4 @60c
    r = autobot.ticker_outcome(f, {"o1", "s1"}, "no"); assert abs(r["cash"] - (10 * .48 - 4 * .40)) < 1e-9 and r["net_yes"] == -6 and abs(r["net_usd"] - (10 * .48 - 4 * .40)) < 1e-9
    r = autobot.ticker_outcome(f, {"o1", "s1"}, "yes"); assert abs(r["net_usd"] - (10 * .48 - 4 * .40 - 6)) < 1e-9
