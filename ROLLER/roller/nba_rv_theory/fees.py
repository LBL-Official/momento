"""Kalshi fee model. Faithful port of ``strategies/nba/src/fees.rs`` (verified for KXNBAGAME,
multiplier 1, research/vital/bots/nba-001/FEES.md). KXNBASPREAD / KXNBATOTAL report the same
``fee_type = quadratic_with_maker_fees`` and ``fee_multiplier = 1`` on the public series endpoint
(probed 2026-10-07) but have NOT been verified against fills; they are labelled as such.
"""

from __future__ import annotations

from dataclasses import dataclass

TAKER = "TAKER"
MAKER = "MAKER"


class FeeError(ValueError):
    pass


@dataclass(frozen=True)
class FeeModel:
    fee_type: str = "quadratic_with_maker_fees"
    multiplier_milli: int = 1000
    verified: bool = True


NBA_WINNER_FEES = FeeModel(verified=True)
NBA_LADDER_FEES = FeeModel(verified=False)  # spread/total: series endpoint only


def _coefficient(fee_type: str, liquidity: str) -> tuple[int, int]:
    if fee_type in ("quadratic", "quadratic_with_maker_fees") and liquidity == TAKER:
        return 7, 100
    if fee_type == "quadratic_with_maker_fees" and liquidity == MAKER:
        return 7, 400
    if fee_type == "quadratic" and liquidity == MAKER:
        return 0, 1
    raise FeeError("unsupported fee type / liquidity")


def order_fee_centicents(liquidity: str, qty: int, price_cents: int, model: FeeModel = NBA_WINNER_FEES) -> int:
    """``ceil(coef * M * C * p * (100 - p))`` centicents, rounded once per order."""
    if not 1 <= price_cents <= 99 or qty < 0:
        raise FeeError("invalid price")
    num, den = _coefficient(model.fee_type, liquidity)
    numerator = num * model.multiplier_milli * qty * price_cents * (100 - price_cents)
    denominator = den * 1000
    return (numerator + denominator - 1) // denominator


def fee_cents_per_contract(liquidity: str, price_cents: int, model: FeeModel = NBA_WINNER_FEES) -> float:
    """Per-contract fee in cents (fractional; the order-level rounding is applied in the fill model)."""
    return order_fee_centicents(liquidity, 1, price_cents, model) / 100.0
