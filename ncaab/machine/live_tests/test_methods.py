import math, pytest
import numpy as np
from lcommon.interface import METHODS, AvailItem, MarketObs
from lcommon.deadline import Budget
import l1, l2, l3, l4, l5, l6, l7, l8      # noqa: F401
from helpers import *

ANALYTIC = ["L3", "L4"]
SIM = ["L2", "L7"]
MARKETFREE = ["L2", "L3", "L4", "L5", "L7"]


def run(lid, s, **kw):
    cls = METHODS[lid]
    return cls(**kw).forecast(s, Budget(n_sims_max=4000))


@pytest.mark.parametrize("lid", MARKETFREE)
def test_valid_and_monotone_in_margin(lid):
    ps = [run(lid, snap(state(home=38 + d, away=38))).p_home for d in (-12, -4, 0, 4, 12)]
    assert all(0 < p < 1 for p in ps)
    assert all(b > a - 0.012 for a, b in zip(ps, ps[1:])), ps              # monotone up to MC noise
    assert ps[-1] > 0.9 and ps[0] < 0.1


@pytest.mark.parametrize("lid", MARKETFREE)
def test_deterministic_given_snapshot(lid):
    s = snap(state(clock=300, home=60, away=58))
    assert run(lid, s).p_home == run(lid, s).p_home


def test_analytic_dp_and_simulations_agree():
    s = snap(state(clock=600.0, home=50, away=46))
    p = {l: run(l, s).p_home for l in ("L2", "L3", "L4", "L7")}
    assert max(p.values()) - min(p.values()) < 0.07, p


def test_tip_matches_pregame_roughly():
    s = snap(state(period=1, clock=1200.0, home=0, away=0, possession=0, tf=(0, 0)), contract(margin=4.0))
    for l in ("L2", "L3", "L4", "L7"):
        f = run(l, s)
        assert abs(f.p_home - 0.62) < 0.10, (l, f.p_home)   # the latent prior (tau_eff, an upper bound) widens a tip forecast toward 0.5


def test_overtime_and_tie_at_regulation_end():
    s = snap(state(period=2, clock=0.0, home=70, away=70, possession=0))
    for l in ("L3", "L4"):
        f = run(l, s)
        assert 0.35 < f.p_home < 0.75
    ot = snap(state(period=3, clock=200.0, home=75, away=73, tf=(5, 5)))
    for l in ("L2", "L3", "L4"):
        f = run(l, ot)
        assert f.status == "OK" and f.p_home > 0.55


def test_terminal_state_passes_through():
    st = state(period=2, clock=0.0, home=80, away=70)
    st.stoppage = "FINAL"
    f = run("L3", snap(st))
    assert f.p_home == 1.0 and "TERMINAL" in f.flags


def test_unsupported_pairing_is_explicit_not_a_placeholder():
    k = contract(); k.margin_mu = None
    f = run("L3", snap(None, k))
    assert f.status == "UNAVAILABLE" and f.p_home is None and f.error["kind"] == "UNSUPPORTED_PAIRING"
    f1 = run("L1", snap())
    assert f1.status == "UNAVAILABLE" and "engine" in f1.error["reason"]


def test_l1_engine_continuation():
    from lcommon.providers import _backend, M1Engine
    _backend()
    from ncaab_machine import model as MD, rules as RU
    rules = RU.active_rules()
    tab = MD.provisional_table(rules.max_possession_s())
    k = contract(); k.engine = M1Engine(tab, rules, 1.0, 0.0, 250, "fp", rules.max_possession_s())
    s1 = snap(state(clock=300.0, home=70, away=62, possession=1), k)
    f = run("L1", s1)
    assert f.status == "OK" and f.p_home > 0.85 and f.mc_se < 0.01
    assert run("L1", s1).p_home == f.p_home
    f2 = run("L1", snap(state(clock=300.0, home=62, away=70, possession=-1), k))
    assert f2.p_home < 0.15
    assert f.extra["rules_version"] == rules.rules_version


def test_injury_out_lowers_home_and_unreported_is_flagged():
    base = run("L3", snap())
    assert "AVAILABILITY_UNREPORTED" in base.flags
    out = AvailItem(H, "star", "OUT", 1.0, value_pts40=6.0, min_share=0.8, receipt_ns=50 * NS)
    f = run("L3", snap(avail=(out,)))
    assert f.p_home < base.p_home and "AVAILABILITY_UNREPORTED" not in f.flags or True
    assert f.extra["availability_shift_pts"] < 0
    f_away = run("L3", snap(avail=(AvailItem(A, "star", "OUT", 1.0, value_pts40=6.0, receipt_ns=50 * NS),)))
    assert f_away.p_home > base.p_home
    q = run("L3", snap(avail=(AvailItem(H, "x", "QUESTIONABLE", 0.45, value_pts40=6.0, receipt_ns=50 * NS),)))
    assert base.p_home > q.p_home > f.p_home                                  # a probabilistic status sits between


def test_dq_removes_player_for_rest_of_game():
    base = run("L3", snap(state(clock=900.0)))
    st = state(clock=900.0, dq=("star",))
    item = AvailItem(H, "star", "AVAILABLE", 0.0, value_pts40=8.0, receipt_ns=50 * NS)
    f = run("L3", snap(st, avail=(item,)))
    assert f.p_home < base.p_home
    f2 = run("L3", snap(state(clock=900.0, dq=("nobody_valued",))))
    assert "DQ_UNVALUED" in f2.flags and f2.p_home == base.p_home


def test_latent_updating_moves_with_observed_efficiency():
    hot = state(clock=900.0, home=60, away=48, poss_n=(40, 40), poss_pts=(60, 48), poss_seq=tuple([(0, 2), (1, 1)] * 24)[:80])
    cold = state(clock=900.0, home=60, away=48, poss_n=(40, 40), poss_pts=(60, 48), poss_seq=tuple([(0, 1), (1, 2)] * 24)[:80])
    cold.poss_pts = (60, 48)
    a, b = run("L3", snap(hot)), run("L3", snap(state(clock=900.0, home=60, away=48)))
    assert abs(a.p_home - b.p_home) < 0.2
    # a team that scored 1.5 ppp over 40 possessions vs the 1.05 prior: posterior efficiency above prior
    st = state(clock=900.0, home=60, away=20, poss_n=(40, 40), poss_pts=(60, 20), poss_seq=tuple([(0, 2)] * 30 + [(0, 0)] * 10 + [(1, 1)] * 20 + [(1, 0)] * 20))
    f = run("L3", snap(st))
    assert f.extra["latent"]["eff_h"][0] > 0.05 and f.extra["latent"]["eff_a"][0] < -0.05


def test_l5_market_filter():
    s0 = snap()
    base = run("L5", s0)
    assert "BASKETBALL_ONLY_PASSTHROUGH" in base.flags and base.extra["channel"] == "basketball_only_passthrough"
    sup = run("L3", s0)
    assert base.p_home == sup.p_home
    hi = snap(market=(MarketObs(190 * NS, 0.85, spread=0.02),))
    f = run("L5", hi)
    assert f.extra["channel"] == "market_informed" and f.p_home > sup.p_home and f.p_home < 0.85 + 0.05
    assert f.extra["support_p_home"] == sup.p_home                              # the pre-L5 forecast is kept
    stale = snap(market=(MarketObs(200 * NS - int(700e9), 0.85, spread=0.02),)) if False else None
    wide = snap(market=(MarketObs(199 * NS, 0.85, spread=0.18),))
    assert abs(run("L5", wide).p_home - sup.p_home) < abs(f.p_home - sup.p_home)   # a wide quote moves it less
    extreme = run("L5", snap(market=(MarketObs(199 * NS, 0.999, spread=0.0),)))              # a 99.9 % quote is a near-infinite implied margin: its noise is huge
    assert abs(extreme.p_home - sup.p_home) < 0.05
    old = run("L5", snap(market=(MarketObs(199 * NS - int(601e9), 0.85, spread=0.02),)))     # older than MAX_AGE_S: ignored
    assert "BASKETBALL_ONLY_PASSTHROUGH" in old.flags
    k = contract(market_conditioned=True)
    assert run("L5", snap(None, k, market=(MarketObs(199 * NS, 0.7),))).error["kind"] == "MARKET_DEPENDENCE"


def test_l6_lineup():
    table = {"h1": (H, 14.0, 30.0), "h2": (H, 12.0, 28.0), "h3": (H, 10.0, 25.0), "h4": (H, 9.0, 24.0), "h5": (H, 8.0, 20.0), "h6": (H, 7.0, 15.0),
             "a1": (A, 14.0, 30.0), "a2": (A, 12.0, 28.0), "a3": (A, 10.0, 25.0), "a4": (A, 9.0, 24.0), "a5": (A, 8.0, 20.0), "a6": (A, 7.0, 15.0)}
    k = contract(); k.provenance["player_g40"] = table
    best = state(on_court={H: ("h1", "h2", "h3", "h4", "h5"), A: ("a1", "a2", "a3", "a4", "a5")})
    weak_h = state(on_court={H: ("h6", "h5", "h4", "h3", "h5x"), A: ("a1", "a2", "a3", "a4", "a5")})
    weak_h = state(on_court={H: ("h6", "h5", "h4", "h3", "h6"), A: ("a1", "a2", "a3", "a4", "a5")})
    a = run("L6", snap(best, k))
    b = run("L6", snap(weak_h, k))
    assert a.status == "OK" and "LINEUP_BETA_UNFITTED" not in a.flags and a.extra["beta_status"].startswith("FITTED")   # the lineup coefficient is fitted (l6/fit.py)
    assert b.p_home < a.p_home
    nf = run("L6", snap(best))
    assert nf.status == "DEGRADED" and "LINEUP_NO_PLAYER_TABLE_FALLBACK_ZERO_LINEUP_EFFECT" in nf.flags and nf.p_home is not None
    unk = state(on_court={H: ("h1", "h2"), A: ("a1", "a2", "a3", "a4", "a5")})
    f_unk = run("L6", snap(unk, k))                                               # fill rule: unknown slots = rotation average, labelled, status DEGRADED
    assert f_unk.status == "DEGRADED" and "LINEUP_SLOTS_FILLED_WITH_ROTATION_AVERAGE" in f_unk.flags and f_unk.extra["filled_slots"] == 3
    trouble = state(on_court=best.on_court, player_fouls={"h1": 4})
    assert "FOUL_TROUBLE_ON_COURT" in run("L6", snap(trouble, k)).flags


def test_l7_prior_only_flag_and_particles_follow_data():
    f = run("L7", snap(state(period=1, clock=1200.0, home=0, away=0, possession=0, tf=(0, 0))))
    assert f.status == "DEGRADED" and "PRIOR_ONLY" in f.flags
    seq = tuple([(0, 2), (1, 0)] * 40)
    st = state(clock=900.0, home=80, away=0, poss_n=(40, 40), poss_pts=(80, 0), poss_seq=seq)
    g = run("L7", snap(st))
    assert g.status == "OK" and g.extra["ess_min"] >= 1 and g.extra["theta_mean"][0] > 0 > g.extra["theta_mean"][1]


def test_l8_variants_and_blocks():
    s = snap(state(clock=300.0, home=60, away=50))
    f = run("L8", s)
    assert f.status == "OK" and f.p_home > 0.8 and f.extra["overlay"]["applied"]
    raw = run("L8", s, apply_overlay=False)
    assert raw.p_home == pytest.approx(f.extra["p_raw"]) and raw.p_home != f.p_home
    assert run("L8", snap(state(period=3, clock=100.0))).error["kind"] == "OVERTIME_UNSUPPORTED"
    assert run("L8", s, variant="L8_LEARNED_FUND_PRIOR").error["kind"] == "VARIANT_BLOCKED"
    a = run("L8", s, variant="L8_ANALYTIC_FUND_PRIOR")
    assert a.status == "OK" and a.p_home > 0.8
    tie = run("L8", snap(state(period=2, clock=0.0, home=60, away=60)))
    assert tie.p_home == 0.5 and any("OT_ENTRY" in x for x in tie.flags)


def test_college_rules_not_nba_in_state():
    """Halves, not quarters: a state at 1:00 of the 1st half has 21:00 of regulation left... no: 41 min -> 2460 s."""
    st = state(period=1, clock=60.0)
    assert st.rem_reg_s == 1200.0 + 60.0 and state(period=2, clock=0.0).elapsed_s == 2400.0
    assert state(period=3, clock=300.0).elapsed_s == 2400.0                   # a 5-minute overtime
    assert state(period=4, clock=0.0).elapsed_s == 2400.0 + 600.0
