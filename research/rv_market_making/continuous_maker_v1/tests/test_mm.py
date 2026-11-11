"""Unit tests for the post-only quoting simulator on synthetic books and prints (no archive needed)."""
import inspect, os, sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import cm.mm as mm  # noqa: E402
from cm.flex import Curve, fit_shift_scale, reference  # noqa: E402
from cm.mm import NS, Game, Policy, run  # noqa: E402
from scipy.special import ndtr  # noqa: E402


def game(bid, ask, prints, result=1.0, bq=100.0, aq=100.0, tau=0.5, bid2=None, ask2=None, shock=None, dflex=0.0, slope=3.0):
    """One team-total contract, 1 s steps. prints: list of (t_seconds, yes_price, qty, taker_yes)."""
    G = Game.__new__(Game)
    N = len(bid)
    G.meta = dict(game="TEST"); G.specs = [["X", "H", 110.5, 1, "KXNBATEAMTOTAL", "TEAM_TOTAL"]]
    G.step_s = 1.0; G.N = N; G.t = (np.arange(N) * NS).astype(np.int64)
    G.k20m = 1200; G.tt = None
    col = lambda v: np.asarray(v, float).reshape(N, 1)
    G.bid, G.ask = col(bid), col(ask)
    G.bid2 = col(bid if bid2 is None else bid2); G.ask2 = col(ask if ask2 is None else ask2)
    G.bq = G.bq2 = np.full((N, 1), bq); G.aq = G.aq2 = np.full((N, 1), aq)
    G.mid = (G.bid + G.ask) / 2
    G.tau = np.full(N, tau); G.shock = np.zeros(N, bool) if shock is None else np.asarray(shock, bool); G.result = np.array([result])
    G.sig = {k: np.full((N, 2), dflex) for k in ("dflex", "dnorm", "dmed")}
    G.slope5 = np.full((N, 1), slope); G.i5 = np.arange(N)
    G.sh = G.sa = np.zeros(N)
    pr = sorted(prints)
    tt = np.array([int(p[0] * NS) for p in pr], np.int64)
    G.ty = np.array([p[1] for p in pr], float); G.tn = np.array([p[2] for p in pr], float); G.tk = np.array([p[3] for p in pr], bool)
    edges = np.r_[G.t, G.t[-1] + NS]
    G.plo = np.searchsorted(tt, edges, side="right")[None, :]; G.pmid = np.searchsorted(tt, G.t + NS // 2, side="right")[None, :]
    G.tt_idx = [0]; G.team = {0: 0}; G.fee = [0.0]
    return G


BASE = Policy("b", signal_mode="none")


def test_no_taker_code_path():
    src = inspect.getsource(mm)
    assert "def take" not in src and "taker_fee" not in src.lower()


def test_touch_is_not_a_fill_and_queue():
    b, a = [40] * 10, [44] * 10
    # 60 contracts sold at our bid: queue of 100 ahead -> nothing in BASE, nothing in CONS
    for mode in ("CONS", "BASE"):
        r = run(game(b, a, [(3.7, 40, 60, False)]), BASE, mode)
        assert r["fills"] == 0
    # 130 sold at our bid: BASE fills (130 - 100, capped at our size 5); CONS still nothing (no trade through)
    assert run(game(b, a, [(3.7, 40, 130, False)]), BASE, "BASE")["qty"] == 5
    assert run(game(b, a, [(3.7, 40, 130, False)]), BASE, "CONS")["qty"] == 0
    # 3 contracts sold THROUGH our bid (at 39): filled 3 in every mode, never more than the volume
    for mode in ("CONS", "BASE", "OPT"):
        assert run(game(b, a, [(3.7, 39, 3, False)]), BASE, mode)["qty"] == 3
    # a taker BUY never fills a resting bid
    assert run(game(b, a, [(3.7, 39, 50, True)]), BASE, "BASE")["qty"] == 0


def test_post_only_rejects_a_crossing_order():
    # the ask seen at decision time is 44 but the book 0.5 s later has dropped to 39/40: a bid at 40 would cross
    N = 6
    r = run(game([40] * N, [44] * N, [], bid2=[38] * N, ask2=[40] * N), BASE, "BASE")
    assert r["rejected"] >= 1 and r["fills"] == 0


def test_old_order_stays_live_for_half_a_second():
    # book drops at step 3 (the policy re-quotes lower); a sell at 39 arrives 0.2 s later and still hits the OLD bid at 40
    b = [40, 40, 40, 36, 36, 36, 36, 36]; a = [44, 44, 44, 40, 40, 40, 40, 40]
    r = run(game(b, a, [(3.2, 39, 5, False)]), BASE, "CONS", keep_path=True)
    assert r["qty"] == 5 and r["fills"] == 1 and r["fill_list"][0]["yes_px"] == 40
    # the same print 0.7 s after the decision meets the NEW bid at 36 and does not fill it
    assert run(game(b, a, [(3.7, 39, 5, False)]), BASE, "CONS")["qty"] == 0


def test_yes_and_no_net_to_one_dollar():
    # buy 5 YES at 40 (sell through) and 5 NO at 56 (= YES offer 44, buy through): locked 5 * (1 - 0.40 - 0.56) = +0.20
    b, a = [40] * 12, [44] * 12
    r = run(game(b, a, [(2.7, 39, 5, False), (5.7, 45, 5, True)], result=0.0), BASE, "CONS")
    assert abs(r["pnl"] - 0.20) < 1e-9 and r["round_trip_pairs"] == 5 and r["settle_open_contracts"] == 0
    r1 = run(game(b, a, [(2.7, 39, 5, False), (5.7, 45, 5, True)], result=1.0), BASE, "CONS")
    assert abs(r1["pnl"] - 0.20) < 1e-9          # settlement does not matter once both sides are held


def test_inventory_cap_and_run_off():
    b, a = [40] * 40, [44] * 40
    sells = [(k + 0.7, 39, 5, False) for k in range(2, 30)]
    r = run(game(b, a, sells), Policy("c", signal_mode="none", inv_cap=10), "CONS")
    assert r["max_abs_inventory"] <= 10
    # last two minutes: no new exposure is quoted at all
    r2 = run(game(b, a, sells, tau=0.01), BASE, "CONS")
    assert r2["fills"] == 0 and r2["submitted"] == 0


def test_residual_cancellation_pulls_the_adverse_side():
    b, a = [40] * 12, [44] * 12
    buys = [(3.7, 45, 5, True)]                    # a taker buys through our offer
    # x = -slope * delta = +6: YES is cheap -> the offer (adverse side) is not quoted, so no fill
    r = run(game(b, a, buys, dflex=-2.0), Policy("x", cancel=True), "CONS")
    assert r["fills"] == 0
    assert run(game(b, a, buys, dflex=-2.0), BASE, "CONS")["fills"] == 1


def test_shock_pause():
    b, a = [40] * 12, [44] * 12
    shock = [False] * 12; shock[3] = True
    assert run(game(b, a, [(4.7, 39, 5, False)], shock=shock), Policy("s", shock=True, signal_mode="none"), "CONS")["fills"] == 0
    assert run(game(b, a, [(4.7, 39, 5, False)], shock=shock), BASE, "CONS")["fills"] == 1


def test_flexible_reference_recovers_a_shift():
    kT = np.arange(199.5, 240, 2); kM = np.r_[np.arange(-15.5, 0, 2), np.arange(1.5, 16, 2)]
    cT = Curve(kT, ndtr((220 - kT) / 13)); cM = Curve(kM, ndtr((4 - kM) / 10))
    gx = np.arange(90, 135, 0.5)
    ref = reference(cT, cM, "H", 0.0, 13, 10, 4, gx)            # home ~ N(112, sqrt(13^2 + 10^2) / 2)
    k = np.arange(100.5, 125, 2)
    sd = np.sqrt(13 ** 2 + 10 ** 2) / 2
    p = ndtr((112 + 1.5 - k) / sd)                               # a team-total ladder sitting 1.5 points high
    d, s, rmse, mu = fit_shift_scale(k, p, np.ones(len(k)), gx, ref)
    assert abs(mu - 112) < 0.3 and abs(d - 1.5) < 0.3 and 0.9 <= s <= 1.1


def test_fair_value_quotes_stay_passive_and_deterministic():
    b, a = [40] * 12, [44] * 12
    pol = Policy("fv", fv=True, comp=1.0, fv_k=1.0)
    g = game(b, a, [(3.7, 39, 5, False)], dflex=-2.0)          # x = +6: fair 48 -> bid would be 47, clipped to 43 (one below the ask)
    r = run(g, pol, "CONS", keep_path=True)
    assert all(q["pb"] is None or q["pb"] <= 43 for q in r["quotes"]) and r["rejected"] == 0
    r2 = run(game(b, a, [(3.7, 39, 5, False)], dflex=-2.0), Policy("p", skew=True, cancel=True, signal_mode="randsign"), "BASE")
    r3 = run(game(b, a, [(3.7, 39, 5, False)], dflex=-2.0), Policy("p", skew=True, cancel=True, signal_mode="randsign"), "BASE")
    assert r2["pnl"] == r3["pnl"] and r2["submitted"] == r3["submitted"]
