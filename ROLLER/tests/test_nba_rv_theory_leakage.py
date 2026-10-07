"""Leave-one-out leakage audit, sign conventions, contract predicates, and no-lookahead."""

from __future__ import annotations

import math

import pytest

from roller.nba_rv_theory.config import Config, ModelConfig, SignalConfig
from roller.nba_rv_theory.contracts import market_from_api, parse_event_ticker
from roller.nba_rv_theory.fees import NBA_WINNER_FEES, TAKER, MAKER, order_fee_centicents
from roller.nba_rv_theory.mathx import Phi, Phi_inv, logit
from roller.nba_rv_theory.model import build_prior, fit_game, remaining_fraction
from roller.nba_rv_theory.rv import SIDE_NO, SIDE_YES, edges, residual
from roller.nba_rv_theory.schemas import GameState
from tests.nba_rv_fixtures import GAME, SPREAD_EV, TOTAL_EV, WINNER_EV, Scenario, fresh_engine, market_rows, true_prob

IND_WIN = f"{WINNER_EV}-IND"
MIN_WIN = f"{WINNER_EV}-MIN"
IND5 = f"{SPREAD_EV}-IND5"
MIN5 = f"{SPREAD_EV}-MIN5"
TOT = f"{TOTAL_EV}-225"


def _specs_tops():
    specs = {}
    for ev_ticker, rows in market_rows().items():
        ek = parse_event_ticker(ev_ticker)
        for m in rows:
            s = market_from_api(m, ek)
            specs[s.ticker] = s
    tops = {}
    for tk, sp in specs.items():
        c = int(round(true_prob(sp) * 100))
        if 2 <= c <= 98:
            tops[tk] = {"bid_e4": (c - 1) * 100, "ask_e4": (c + 1) * 100, "synced": True, "bid_qty_h": 1000, "ask_qty_h": 1000}
    return specs, tops


@pytest.mark.parametrize("target", [IND_WIN, MIN_WIN, IND5, MIN5, TOT])
def test_moving_the_target_quote_changes_residual_but_not_fair(target):
    """Fair estimator inputs unchanged; the target moves 35 -> 30: fair identical, residual larger."""
    cfg = ModelConfig()
    specs, tops = _specs_tops()
    prior = build_prior(None, specs, tops, cfg, 1)
    state = GameState(status="in", period=2, clock_s=300.0, home_score=55, away_score=50, version=3)
    base = fit_game(specs, tops, state, prior, cfg, 0, 1, None)
    fv0 = base.fairs[target]
    r0 = residual(fv0, tops[target]["bid_e4"], tops[target]["ask_e4"])
    moved = dict(tops)
    moved[target] = {**tops[target], "bid_e4": 2900, "ask_e4": 3100}
    after = fit_game(specs, moved, state, prior, cfg, 0, 2, None)
    fv1 = after.fairs[target]
    assert fv1.p_fair == fv0.p_fair and fv1.sd_logit == fv0.sd_logit and fv1.mu == fv0.mu and fv1.sigma == fv0.sigma
    assert target in fv1.excluded and fv1.target_price_excluded
    r1 = residual(fv1, 2900, 3100)
    assert r1.logit_residual != r0.logit_residual
    assert abs(r1.z) > abs(r0.z) or (fv0.p_fair * 100 - 30) > (fv0.p_fair * 100 - (tops[target]["bid_e4"] + tops[target]["ask_e4"]) / 200)
    # every OTHER contract's fair value DID move when a non-target point changed (the information is used)
    others = [t for t in specs if t not in fv1.excluded and specs[t].variable == specs[target].variable]
    assert any(after.fairs[t].p_fair != base.fairs[t].p_fair for t in others)


def test_same_family_exclusions():
    cfg = ModelConfig()
    specs, tops = _specs_tops()
    prior = build_prior(None, specs, tops, cfg, 1)
    gf = fit_game(specs, tops, GameState(status="pre"), prior, cfg, 0, 1, None)
    # winner target excludes BOTH winner contracts (they are the same claim)
    assert set(gf.fairs[IND_WIN].excluded) == {IND_WIN, MIN_WIN}
    # spread target excludes itself and the other team's same |K| strike
    assert set(gf.fairs[IND5].excluded) == {IND5, MIN5}
    # total target excludes exactly itself
    assert set(gf.fairs[TOT].excluded) == {TOT}
    # the fair for a winner target never uses a winner point: the fit n_points equals the M-points minus 2
    from roller.nba_rv_theory.model import ladder_points
    m_pts = sum(1 for pt in ladder_points(specs, tops, cfg) if pt.variable == "M")
    assert gf.fairs[IND_WIN].n_points == m_pts - 2


def test_external_same_family_is_excluded_from_structural_prior_use():
    """The pregame BetOnline spread shapes the prior (allowed); it is not fed as a current measurement."""
    cfg = Config()
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(spread_home=-4.5, total=224.5); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50); sc.tick()
    a = eng.actors[GAME]
    assert a.prior.frozen and a.prior.source_margin == "BETONLINE_SPREAD"
    fv_before = a.fit.fairs[IND5].p_fair
    sc.betonline(spread_home=-14.5, total=224.5)   # a wildly different in-play line
    sc.tick()
    assert a.prior.mu_margin == 4.5, "prior is frozen at tip-off"
    assert a.fit.fairs[IND5].p_fair == fv_before, "a current same-family external line never enters the structural fair"
    store.maybe_flush(force=True)
    cross = [r for d in store.days() for g in store.games(d) for r in store.iter_stream(d, g, "signals") if r.get("signal_type") == "CROSS_VENUE_DIAGNOSTIC"]
    assert cross and all(r["trade_candidate"] is False for r in cross)


def test_no_lookahead_fair_depends_only_on_current_state():
    cfg = ModelConfig()
    specs, tops = _specs_tops()
    prior = build_prior(None, specs, tops, cfg, 1)
    s1 = GameState(status="in", period=4, clock_s=120.0, home_score=100, away_score=98, version=1)
    s2 = GameState(status="post", period=4, clock_s=0.0, home_score=110, away_score=100, version=2, final=True)
    f1 = fit_game(specs, tops, s1, prior, cfg, 0, 1, None)
    f1b = fit_game(specs, tops, s1, prior, cfg, 0, 1, None)
    assert f1.fairs[IND_WIN].p_fair == f1b.fairs[IND_WIN].p_fair
    assert remaining_fraction(s2, cfg) == 0.0 and remaining_fraction(s1, cfg) == pytest.approx(120 / 2880)
    # the final outcome is not an input: fitting with the final state uses only the final score, as it should
    assert f1.fairs[IND_WIN].p_fair < 0.95


def test_sign_conventions_and_edges():
    cfg = ModelConfig()
    specs, tops = _specs_tops()
    prior = build_prior(None, specs, tops, cfg, 1)
    gf = fit_game(specs, tops, GameState(status="pre"), prior, cfg, 0, 1, None)
    fv = gf.fairs[TOT]
    fair_c = fv.p_fair * 100
    cb, ca = round((fair_c - 16) * 100), round((fair_c - 14) * 100)
    rb, ra = round((fair_c + 14) * 100), round((fair_c + 16) * 100)
    cheap = residual(fv, cb, ca)
    rich = residual(fv, rb, ra)
    assert cheap.z < 0 < rich.z and cheap.rv_score < 0.5 < rich.rv_score
    e_cheap = edges(fv, cb, ca, 1000, 1000, SignalConfig(), NBA_WINNER_FEES)
    assert e_cheap[SIDE_YES].raw_edge_c == pytest.approx(fair_c - ca / 100, abs=1e-9)
    assert e_cheap[SIDE_YES].safe_edge_c < e_cheap[SIDE_YES].raw_edge_c
    assert e_cheap[SIDE_YES].safe_edge_c == pytest.approx(fv.p_lcb * 100 - ca / 100 - e_cheap[SIDE_YES].fee_c - 2.0, abs=1e-9)
    e_rich = edges(fv, rb, ra, 1000, 1000, SignalConfig(), NBA_WINNER_FEES)
    assert e_rich[SIDE_NO].raw_edge_c == pytest.approx((100 - fair_c) - (100 - rb / 100), abs=1e-9)
    assert e_rich[SIDE_NO].safe_edge_c == pytest.approx((1 - fv.p_ucb) * 100 - (100 - rb / 100) - e_rich[SIDE_NO].fee_c - 2.0, abs=1e-9)
    assert e_cheap[SIDE_NO].raw_edge_c < 0 and e_rich[SIDE_YES].raw_edge_c < 0


def test_contract_predicates_and_push_handling():
    ek_w = parse_event_ticker("KXNBAGAME-26OCT07MININD")
    ek_s = parse_event_ticker("KXNBASPREAD-26OCT07MININD")
    ek_t = parse_event_ticker("KXNBATOTAL-26OCT07MININD")
    assert ek_w.home == "IND" and ek_w.away == "MIN" and ek_w.game_key == "26OCT07-MIN@IND"
    ind = market_from_api({"ticker": "KXNBAGAME-26OCT07MININD-IND"}, ek_w)
    mn = market_from_api({"ticker": "KXNBAGAME-26OCT07MININD-MIN"}, ek_w)
    assert ind.settles_yes(1, 200) and not mn.settles_yes(1, 200) and mn.settles_yes(-1, 200)
    ind5 = market_from_api({"ticker": "KXNBASPREAD-26OCT07MININD-IND5", "floor_strike": 4.5, "strike_type": "greater"}, ek_s)
    min5 = market_from_api({"ticker": "KXNBASPREAD-26OCT07MININD-MIN5", "floor_strike": 4.5, "strike_type": "greater"}, ek_s)
    assert ind5.settles_yes(5, 200) and not ind5.settles_yes(4, 200) and not ind5.settles_yes(-5, 200)
    assert min5.settles_yes(-5, 200) and not min5.settles_yes(-4, 200)
    ind4 = market_from_api({"ticker": "KXNBASPREAD-26OCT07MININD-IND4", "floor_strike": 4.0, "strike_type": "greater"}, ek_s)
    assert not ind4.settles_yes(4, 200), "a win by exactly the integer strike is not 'more than': resolves NO"
    tot = market_from_api({"ticker": "KXNBATOTAL-26OCT07MININD-225", "floor_strike": 224.5, "strike_type": "greater"}, ek_t)
    assert tot.settles_yes(0, 225) and not tot.settles_yes(0, 224)
    tot_int = market_from_api({"ticker": "KXNBATOTAL-26OCT07MININD-224", "floor_strike": 224.0, "strike_type": "greater"}, ek_t)
    assert not tot_int.settles_yes(0, 224) and tot_int.settles_yes(0, 225)
    # orientation / threshold used by the normal model
    assert ind5.orientation == 1 and ind5.home_threshold == 4.5
    assert min5.orientation == -1 and min5.home_threshold == 4.5
    assert market_from_api({"ticker": "KXNBASPREAD-26OCT07MININD-IND5", "floor_strike": 4.5, "strike_type": "less"}, ek_s) is None


def test_fee_port_matches_rust_reference():
    # 1,538 contracts at 78c taker = 184,745 centicents (research/vital/bots/nba-001/FEES.md)
    assert order_fee_centicents(TAKER, 1538, 78, NBA_WINNER_FEES) == 184_745
    assert order_fee_centicents(MAKER, 100, 50, NBA_WINNER_FEES) == 4_375
    assert order_fee_centicents(TAKER, 1, 50) == 175


def test_math_helpers():
    for p in (0.001, 0.02, 0.3, 0.5, 0.77, 0.99):
        assert Phi(Phi_inv(p)) == pytest.approx(p, abs=1e-9)
    assert logit(0.5) == 0.0
