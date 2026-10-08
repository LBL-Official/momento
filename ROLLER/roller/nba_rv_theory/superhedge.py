"""Payoff-vector representation of Kalshi NBA contracts and lock detection.

Every executable contract is a predicate on M (margin) or on T (total), so a basket's guaranteed
terminal payoff separates: ``min_M sum(M-contracts) + min_T sum(T-contracts)``. Ignoring the joint
parity constraint between M and T is conservative (the true minimum over feasible states is >= the
separable minimum), so any lock found here is a real lock; some locks may be missed.

``exact winner-complement lock``: Home YES acquired at A, Away YES executable at B:
``lock_cost = A + B + fees``; if ``lock_cost < 100`` the package pays 100 for sure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from roller.nba_rv_theory.contracts import FAMILY_WINNER, MarketSpec, complement_winner_ticker
from roller.nba_rv_theory.fees import TAKER, FeeModel, fee_cents_per_contract

M_GRID = range(-70, 71)
T_GRID = range(120, 351)


@dataclass(slots=True)
class Leg:
    spec: MarketSpec
    side: str      # YES | NO
    qty: int
    cost_c: float  # per contract paid (YES price or NO price)

    def payoff(self, m: int, t: int) -> float:
        y = self.spec.payoff_yes(m, t)
        return self.qty * (y if self.side == "YES" else 100 - y)


def guaranteed_payoff(legs: list[Leg]) -> float:
    """Separable minimum terminal payoff in cents."""
    m_legs = [l for l in legs if l.spec.variable == "M"]
    t_legs = [l for l in legs if l.spec.variable == "T"]
    min_m = min((sum(l.payoff(m, 0) for l in m_legs) for m in M_GRID), default=0.0)
    min_t = min((sum(l.payoff(0, t) for l in t_legs) for t in T_GRID), default=0.0)
    return min_m + min_t


def basket_cost(legs: list[Leg]) -> float:
    return sum(l.qty * l.cost_c for l in legs)


@dataclass(slots=True)
class LockOpportunity:
    kind: str                    # WINNER_COMPLEMENT | BASKET
    position_ticker: str
    hedge_ticker: str
    hedge_side: str
    hedge_price_c: float
    hedge_qty: int
    hedge_fee_c: float
    lock_cost_c: float           # per contract, fees included
    guaranteed_payoff_c: float   # per contract
    profit_c: float              # per contract


def winner_complement_lock(pos_spec: MarketSpec, pos_side: str, entry_price_c: float, entry_fee_c_per: float,
                           tops: dict, fees: FeeModel) -> Optional[LockOpportunity]:
    """Exact complement for a winner position. Home YES @ A + Away YES @ B (or the NO of the same
    contract, which is the same claim: NO ask == 100 - YES bid)."""
    if pos_spec.family != FAMILY_WINNER:
        return None
    comp = complement_winner_ticker(pos_spec)
    cand = []
    if pos_side == "YES":
        top = tops.get(comp) if comp else None
        if top and top.get("synced") and top.get("ask_e4") is not None:
            cand.append((comp, "YES", top["ask_e4"] / 100.0))
        own = tops.get(pos_spec.ticker)
        if own and own.get("synced") and own.get("bid_e4") is not None:
            cand.append((pos_spec.ticker, "NO", 100.0 - own["bid_e4"] / 100.0))
    else:
        own = tops.get(pos_spec.ticker)
        if own and own.get("synced") and own.get("ask_e4") is not None:
            cand.append((pos_spec.ticker, "YES", own["ask_e4"] / 100.0))
        top = tops.get(comp) if comp else None
        if top and top.get("synced") and top.get("bid_e4") is not None:
            cand.append((comp, "NO", 100.0 - top["bid_e4"] / 100.0))
    best: Optional[LockOpportunity] = None
    for ticker, side, price_c in cand:
        if not 0 < price_c < 100:
            continue
        fee = fee_cents_per_contract(TAKER, max(1, min(99, int(round(price_c)))), fees)
        lock_cost = entry_price_c + entry_fee_c_per + price_c + fee
        profit = 100.0 - lock_cost
        kind = "SAME_CONTRACT_OFFSET" if ticker == pos_spec.ticker else "WINNER_COMPLEMENT"
        opp = LockOpportunity(kind, pos_spec.ticker, ticker, side, price_c, 1, fee, lock_cost, 100.0, profit)
        if best is None or opp.profit_c > best.profit_c:
            best = opp
    return best


def basket_lock(pos_spec: MarketSpec, pos_side: str, entry_price_c: float, entry_fee_c_per: float, specs: dict,
                tops: dict, fees: FeeModel) -> Optional[LockOpportunity]:
    """One-extra-leg superhedge search over all executable contracts of the same variable."""
    base = Leg(pos_spec, pos_side, 1, entry_price_c + entry_fee_c_per)
    best: Optional[LockOpportunity] = None
    for ticker, spec in specs.items():
        if spec.variable != pos_spec.variable:
            continue
        top = tops.get(ticker)
        if not top or not top.get("synced"):
            continue
        for side, price_c in (("YES", None if top.get("ask_e4") is None else top["ask_e4"] / 100.0),
                              ("NO", None if top.get("bid_e4") is None else 100.0 - top["bid_e4"] / 100.0)):
            if price_c is None or not 0 < price_c < 100:
                continue
            if ticker == pos_spec.ticker and side == pos_side:
                continue
            fee = fee_cents_per_contract(TAKER, max(1, min(99, int(round(price_c)))), fees)
            hedge = Leg(spec, side, 1, price_c + fee)
            g = guaranteed_payoff([base, hedge])
            cost = basket_cost([base, hedge])
            profit = g - cost
            if profit > 0 and (best is None or profit > best.profit_c):
                # YES+NO of the same contract always pays 100: a profitable buy-back, not a cross-contract lock
                kind = "SAME_CONTRACT_OFFSET" if ticker == pos_spec.ticker else "BASKET"
                best = LockOpportunity(kind, pos_spec.ticker, ticker, side, price_c, 1, fee, cost, g, profit)
    return best
