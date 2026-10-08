"""Residuals, RV_SCORE and safe edge. Sign conventions (unit tested):

* ``p_market`` is the two-sided MID of the target's executable book in probability units.
* ``logit_residual r = logit(p_market) - logit(p_fair)``: positive = market RICH, negative = CHEAP.
* ``z = r / sigma_residual`` with ``sigma_residual^2 = sd_logit_fair^2 + half_spread_logit^2``.
* ``RV_SCORE = Phi(z)``: near 0 = extremely cheap (buy YES), near 1 = extremely rich (buy NO).
* YES buy: ``raw_edge = 100*p_fair - ask_c``; ``safe_edge = 100*p_lcb - ask_c - fee - slip - adverse``.
* NO buy: ``no_ask_c = 100 - bid_c``; ``raw_edge = 100*(1-p_fair) - no_ask_c``;
  ``safe_edge = 100*(1-p_ucb) - no_ask_c - fee - slip - adverse``.
All edges are cents per contract.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from roller.nba_rv_theory.config import SignalConfig
from roller.nba_rv_theory.fees import TAKER, FeeModel, fee_cents_per_contract, unverified_buffer_c
from roller.nba_rv_theory.mathx import Phi, logit
from roller.nba_rv_theory.model import FairValue

SIDE_YES = "YES"
SIDE_NO = "NO"


@dataclass(slots=True)
class Edge:
    side: str
    exec_price_c: float          # executable ask for the side (YES ask, or NO ask = 100 - YES bid)
    exec_qty_h: int
    raw_edge_c: float
    safe_edge_c: float
    fee_c: float
    slippage_c: float
    adverse_c: float
    fair_bound_c: float          # the conservative fair bound used (LCB for YES, 1-UCB for NO)


@dataclass(slots=True)
class Residual:
    p_market_mid: float
    logit_residual: float
    sigma_residual: float
    z: float
    rv_score: float
    spread_c: float


def residual(fv: FairValue, bid_e4: int, ask_e4: int) -> Residual:
    """Mid-based residual (RV_SCORE, logging)."""
    return residual_at(fv, (bid_e4 + ask_e4) / 2.0, (ask_e4 - bid_e4) / 100.0)


def residual_at(fv: FairValue, price_e4: float, spread_c: float) -> Residual:
    """Residual of an EXECUTABLE price (ask for a YES buy, bid for a NO buy / YES sell) against fair.
    The quote half-spread still enters sigma_residual as market noise."""
    m = min(max(price_e4 / 10_000.0, 0.005), 0.995)
    half_spread_p = max(0.005, spread_c / 200.0)
    half_logit = half_spread_p / (m * (1.0 - m))
    sig = math.sqrt(fv.sd_logit ** 2 + half_logit ** 2)
    r = logit(m) - logit(fv.p_fair)
    z = r / sig
    return Residual(m, r, sig, z, Phi(z), spread_c)


def edges(fv: FairValue, bid_e4: Optional[int], ask_e4: Optional[int], bid_qty_h: int, ask_qty_h: int,
          cfg: SignalConfig, fees: FeeModel) -> dict:
    out = {}
    buf = unverified_buffer_c(fees)   # FEE_UNVERIFIED families carry an extra conservative buffer
    if ask_e4 is not None and 0 < ask_e4 < 10_000:
        ask_c = ask_e4 / 100.0
        fee = fee_cents_per_contract(TAKER, max(1, min(99, int(round(ask_c)))), fees) + buf
        out[SIDE_YES] = Edge(SIDE_YES, ask_c, ask_qty_h, 100.0 * fv.p_fair - ask_c,
                             100.0 * fv.p_lcb - ask_c - fee - cfg.taker_slippage_cents - cfg.adverse_selection_cents,
                             fee, cfg.taker_slippage_cents, cfg.adverse_selection_cents, 100.0 * fv.p_lcb)
    if bid_e4 is not None and 0 < bid_e4 < 10_000:
        no_ask_c = 100.0 - bid_e4 / 100.0
        fee = fee_cents_per_contract(TAKER, max(1, min(99, int(round(no_ask_c)))), fees) + buf
        out[SIDE_NO] = Edge(SIDE_NO, no_ask_c, bid_qty_h, 100.0 * (1.0 - fv.p_fair) - no_ask_c,
                            100.0 * (1.0 - fv.p_ucb) - no_ask_c - fee - cfg.taker_slippage_cents - cfg.adverse_selection_cents,
                            fee, cfg.taker_slippage_cents, cfg.adverse_selection_cents, 100.0 * (1.0 - fv.p_ucb))
    return out


def side_for_z(z: float) -> str:
    """Cheap (z < 0) -> buy YES; rich (z > 0) -> buy NO."""
    return SIDE_YES if z < 0 else SIDE_NO
