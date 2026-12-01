import math, pytest
from fills import Engine, fee_usd
from fake import FakeFeed
from fills import calc

T0 = 1000.0
def eng(feed, bound="cons", lat=1.0):
    e = Engine(feed, bound, lat=lat, ambig=1.0); e.start(T0); return e

# ---------------------------------------------------------------- fees
def test_fee_rounds_up_to_the_cent_per_fill():
    assert fee_usd(100, 50, True) == 0.44            # 0.0175*100*.25 = 0.4375 -> 0.44
    assert fee_usd(100, 50, False) == 1.75           # 0.07*100*.25 = 1.75 exactly
    assert fee_usd(1, 50, True) == 0.01              # tiny fills still pay a cent
    assert fee_usd(100, 70, False) == pytest.approx(math.ceil(0.07 * 100 * .21 * 100 - 1e-9) / 100)
    assert fee_usd(3, 44, True) == calc.fee(3, 0.44, True)
    assert fee_usd(0, 50, True) == 0.0

def test_each_fill_pays_its_own_rounded_fee():
    f = FakeFeed(prints={0: [(1005, 39, 1), (1006, 39, 1)]}, l1={0: (40.0, 44.0, None, None)})
    e = eng(f); e.place(T0, 0, "bid", 40, 10); e.advance(1010)
    assert len(e.fills) == 2 and all(x["fee"] == 0.01 for x in e.fills) and e.fees == pytest.approx(0.02)

# ---------------------------------------------------------------- fill bounds
def test_conservative_needs_strictly_through_optimistic_accepts_at():
    pr = {0: [(1005, 40, 50)]}
    c = eng(FakeFeed(prints=pr), "cons"); o = eng(FakeFeed(prints=pr), "opt")
    for e in (c, o): e.place(T0, 0, "bid", 40, 30); e.advance(1010)
    assert sum(f["qty"] for f in c.fills) == 0 and sum(f["qty"] for f in o.fills) == 30
    pr2 = {0: [(1005, 39, 50)]}; c2 = eng(FakeFeed(prints=pr2), "cons"); c2.place(T0, 0, "bid", 40, 30); c2.advance(1010)
    assert sum(f["qty"] for f in c2.fills) == 30 and c2.fills[0]["px"] == 40          # filled at OUR price, maker

def test_offer_side_mirrors():
    f = FakeFeed(prints={0: [(1005, 45, 10), (1006, 46, 10)]}, l1={0: (40.0, 50.0, None, None)})
    c = eng(f, "cons"); o = eng(f, "opt")
    for e in (c, o): e.place(T0, 0, "offer", 45, 100); e.advance(1010)
    assert sum(x["qty"] for x in c.fills) == 10 and sum(x["qty"] for x in o.fills) == 20
    assert c.pos[0][0] == -10

def test_partial_fills_and_prints_consumed_once_across_orders():
    f = FakeFeed(prints={0: [(1005, 38, 60)]})
    e = eng(f, "cons"); e.place(T0, 0, "bid", 40, 50); e.place(T0, 0, "bid", 40, 50); e.advance(1010)
    assert sum(x["qty"] for x in e.fills) == 60            # 60 contracts printed, 100 wanted: shared, not double counted
    assert [o.filled for o in e.orders.values()] == [50, 10]

def test_latency_prints_before_arrival_do_not_fill():
    f = FakeFeed(prints={0: [(1000.5, 30, 100), (1002.0, 30, 100)]})
    e = eng(f, "opt", lat=1.0); e.place(T0, 0, "bid", 40, 100); e.advance(1010)
    assert len(e.fills) == 1 and e.fills[0]["t"] == 1002.0   # the print at 1000.5 predates arrival at 1001

def test_post_only_rejects_at_entry_and_at_arrival():
    f = FakeFeed(l1={0: (40.0, 44.0, None, None)})
    e = eng(f); r = e.place(T0, 0, "bid", 44, 10); assert not r["ok"] and "post-only" in r["reason"]
    r = e.place(T0, 0, "offer", 40, 10); assert not r["ok"]
    g = FakeFeed(l1={0: lambda t: (40.0, 44.0, None, None) if t < 1000.5 else (40.0, 43.0, None, None)})   # ask drops to our price before the order arrives
    e2 = eng(g); assert e2.place(T0, 0, "bid", 43, 10)["ok"]; e2.advance(1005)
    assert e2.orders[1].status == "rejected" and not e2.fills

def test_cancel_race_cons_fills_inside_ambiguity_window_opt_does_not():
    f = FakeFeed(prints={0: [(1004.5, 30, 100)]})                # cancel sent 1003 -> effective 1004; print 0.5 s later
    c = eng(f, "cons"); o = eng(f, "opt")
    for e in (c, o): e.place(T0, 0, "bid", 40, 100); e.advance(1003); e.cancel(1003, 1); e.advance(1010)
    assert sum(x["qty"] for x in c.fills) == 100 and sum(x["qty"] for x in o.fills) == 0
    assert o.orders[1].status == "cancelled" and c.orders[1].status == "filled"      # the race cost the conservative bound a fill it did not get to cancel

# ---------------------------------------------------------------- takers
def test_taker_sizes_known_capped_to_displayed_size_and_pays_taker_fee():
    f = FakeFeed(sizes_known=True, has_prints=False, l1={0: (40.0, 44.0, 500.0, 70.0)})
    e = eng(f, "cons"); e.take(T0, 0, "buy", 100, 45); e.advance(1010)
    assert e.fills[0]["qty"] == 70 and e.fills[0]["px"] == 44 and not e.fills[0]["maker"] and e.fills[0]["fee"] == fee_usd(70, 44, False)
    assert e.n_taker_short == 30

def test_taker_unknown_sizes_cons_print_supported_opt_full():
    f = FakeFeed(prints={0: [(1002, 44, 25), (1003, 50, 99)]})            # only the print <= our ask supports a buy
    c = eng(f, "cons"); o = eng(f, "opt")
    for e in (c, o): e.take(T0, 0, "buy", 100, 45); e.advance(1020)
    assert sum(x["qty"] for x in c.fills) == 25 and sum(x["qty"] for x in o.fills) == 100

def test_taker_respects_limit():
    f = FakeFeed(l1={0: (40.0, 44.0, None, None)}); e = eng(f, "opt"); e.take(T0, 0, "buy", 10, 43); e.advance(1010)
    assert not e.fills and any(x["ev"] == "taker_miss" for x in e.log)

# ---------------------------------------------------------------- accounting
def test_avg_cost_realized_and_total_identity():
    f = FakeFeed(prints={0: [(1002, 38, 100), (1003, 50, 100)]}, l1={0: (47.0, 52.0, None, None)})
    e = eng(f, "opt"); e.place(T0, 0, "bid", 40, 100); e.place(T0, 0, "offer", 50, 60); e.advance(1010)
    assert e.pos[0] == [40.0, 0.4]
    assert e.realized == pytest.approx(0.10 * 60)
    s = e.summary(1010)
    assert s["total"] == pytest.approx(s["realized"] + s["unrealized"] - s["fees"], abs=0.011)

def test_short_no_via_offer_and_cover():
    f = FakeFeed(prints={0: [(1002, 60, 50), (1004.5, 50, 50)]}, l1={0: (55.0, 59.0, None, None)})
    e = eng(f, "opt"); e.place(T0, 0, "offer", 60, 50); e.advance(1003); assert e.pos[0][0] == -50
    e.place(1003, 0, "bid", 52, 50); e.advance(1010)
    assert e.pos[0][0] == 0 and e.realized == pytest.approx(0.08 * 50)

def test_mark_is_zero_when_nothing_is_bid():
    f = FakeFeed(prints={0: [(1002, 30, 10)]}, l1={0: lambda t: (40.0, 44.0, None, None) if t < 1500 else (None, 1.0, None, None)})
    e = eng(f, "opt"); e.place(T0, 0, "bid", 40, 10); e.advance(1010)
    assert e.mark(1010) == pytest.approx(10 * 0.40) and e.mark(1600) == 0.0

def test_settlement_and_drawdown():
    f = FakeFeed(prints={0: [(1002, 30, 100)]}, l1={0: lambda t: (40.0, 44.0, None, None) if t < 1020 else (10.0, 14.0, None, None)})
    e = eng(f, "opt"); e.place(T0, 0, "bid", 40, 100); e.advance(1100)
    assert e.maxdd > 25 and e.underwater_s > 0
    r = e.settle({0: True}); assert r["payoff"] == 100 and r["total"] == pytest.approx(100 - 40 - e.fees)
    e2 = eng(f, "opt"); e2.place(T0, 0, "bid", 40, 100); e2.advance(1100); assert e2.settle({0: False})["total"] == pytest.approx(-40 - e2.fees)

# ---------------------------------------------------------------- determinism
def _run(step):
    f = FakeFeed(prints={0: [(1002 + i * 1.7, 36 + (i % 5), 7) for i in range(60)], 1: [(1003 + i * 2.1, 60 - (i % 4), 9) for i in range(50)]},
                 l1={0: (40.0, 44.0, None, None), 1: (58.0, 62.0, None, None)})
    e = eng(f, "cons"); e.place(T0, 0, "bid", 40, 80); e.place(T0, 1, "bid", 59, 40); e.place(T0, 0, "offer", 43, 30)
    t = T0
    while t < 1150: t += step; e.advance(t)
    return [(x["t"], x["s"], x["qty"], x["px"]) for x in e.fills], e.eq

def test_result_does_not_depend_on_how_often_the_clock_ticks():
    a = _run(0.25); b = _run(7.5); c = _run(60.0)
    assert a[0] == b[0] == c[0] and len(a[0]) > 3

# ---------------------------------------------------------------- quote-cross source
def test_quote_cross_fills_only_when_ask_through_bid_and_uses_displayed_size():
    snaps = {0: [(1005, 38.0, 41.0, 100.0, 40.0), (1006, 38.0, 40.0, 100.0, 25.0), (1007, 38.0, 39.0, 100.0, 60.0)]}
    f = FakeFeed(has_prints=False, sizes_known=True, snaps=snaps, l1={0: (38.0, 41.0, 100.0, 40.0)})
    c = eng(f, "cons"); o = eng(f, "opt")
    for e in (c, o): e.place(T0, 0, "bid", 40, 100); e.advance(1010)
    assert sum(x["qty"] for x in o.fills) == 25 + 60 and sum(x["qty"] for x in c.fills) == 60      # cons needs ask < 40, opt ask <= 40
    assert all(x["how"] == "quote-cross" for x in o.fills)

def test_queue_ahead_optimistic_only():
    f = FakeFeed(prints={0: [(1002, 40, 60), (1003, 40, 60)]}, l1={0: (40.0, 44.0, None, None)})
    o = Engine(f, "opt", lat=1.0, ambig=1.0, qa_default=100); o.start(T0); o.place(T0, 0, "bid", 40, 50); o.advance(1010)
    assert sum(x["qty"] for x in o.fills) == 20
    c = Engine(f, "cons", lat=1.0, ambig=1.0, qa_default=100); c.start(T0); c.place(T0, 0, "bid", 40, 50); c.advance(1010); assert not c.fills
    g = FakeFeed(prints={0: [(1002, 41, 60)]}, l1={0: (40.0, 44.0, None, None)})
    h = Engine(g, "opt", lat=1.0, ambig=1.0, qa_default=100); h.start(T0); h.place(T0, 0, "bid", 41, 50); h.advance(1010); assert sum(x["qty"] for x in h.fills) == 50
    s = FakeFeed(prints={0: [(1002, 40, 150)]}, l1={0: (40.0, 44.0, 100.0, 80.0)}, sizes_known=True)
    k = Engine(s, "opt", lat=1.0, ambig=1.0, qa_default=0); k.start(T0); k.place(T0, 0, "bid", 40, 80); k.advance(1010); assert sum(x["qty"] for x in k.fills) == 50
