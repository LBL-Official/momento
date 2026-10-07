"""Kalshi trading fees, exact integer / rational arithmetic.

Semantics follow ``strategies/nba/src/fees.rs`` and ``research/vital/bots/nba-001/FEES.md``:

* taker fee  = 0.07   * M * C * P * (1 - P)
* maker fee  = 0.0175 * M * C * P * (1 - P)   ONLY when the series ``fee_type`` is ``quadratic_with_maker_fees``
               (``quadratic`` charges makers nothing)
* the trade fee is rounded UP to $0.000001 per fill; the per-order balance-alignment rounding (cent / centicent)
  never exceeds the single-fill ceiling and is ignored here;
* settlement carries no fee;
* any other ``fee_type`` (flat, combo maker fees, unread) is UNVERIFIED: ``fee_micro`` raises ``FeeUnverified``.

The fee type / multiplier are read per series at discovery time and stored with the match metadata, so a later
schedule change never rewrites history. ``C`` is ``qty_h / 100``; prices are ``price_e4``.
"""
from __future__ import annotations

from fractions import Fraction
from math import ceil

from . import config as C

MAKER = "MAKER"
TAKER = "TAKER"
SUPPORTED = ("quadratic", "quadratic_with_maker_fees")


class FeeUnverified(Exception):
    """The series fee type is not one the repository verified."""


def multiplier_milli(raw) -> int | None:
    """Series ``fee_multiplier`` (number or string) -> thousandths, exactly; None if unreadable."""
    if raw is None or isinstance(raw, bool):
        return None
    text = str(raw).strip()
    whole, _, frac = text.partition(".")
    if not whole.lstrip("-").isdigit() or (frac and not frac.isdigit()) or len(frac) > 3 or whole.startswith("-"):
        return None
    frac = (frac + "000")[:3]
    return int(whole) * 1000 + int(frac)


def fee_micro(liquidity: str, qty_h: int, price_e4: int, fee_type: str | None, mult_milli: int | None) -> int:
    """Fee in micro-dollars ($0.000001) for one fill, rounded up."""
    if fee_type not in SUPPORTED or mult_milli is None:
        raise FeeUnverified(f"fee_type={fee_type!r} multiplier_milli={mult_milli!r}")
    if qty_h <= 0:
        return 0
    if not 0 < price_e4 < 10_000:
        return 0                                        # settlement-like prices carry no trade fee
    if liquidity == TAKER:
        num, den = C.TAKER_COEF
    elif liquidity == MAKER:
        if fee_type == "quadratic":
            return 0
        num, den = C.MAKER_COEF_WITH_MAKER_FEES
    else:
        raise ValueError(f"unknown liquidity {liquidity!r}")
    dollars = (Fraction(num, den) * Fraction(mult_milli, 1000) * Fraction(qty_h, C.H_PER_CONTRACT)
               * Fraction(price_e4, 10_000) * Fraction(10_000 - price_e4, 10_000))
    return ceil(dollars * 1_000_000)


def micro_to_cents(micro: int) -> float:
    return micro / 10_000.0


def per_contract_fee_c(liquidity: str, price_c: float, fee_type: str, mult_milli: int) -> float:
    """Unrounded per-contract fee in cents at a cent price (used for breakeven algebra / sensitivities)."""
    if fee_type not in SUPPORTED or mult_milli is None:
        raise FeeUnverified(fee_type)
    p = price_c / 100.0
    if liquidity == TAKER:
        coef = 7 / 100
    else:
        coef = 0.0 if fee_type == "quadratic" else 7 / 400
    return coef * (mult_milli / 1000.0) * p * (1 - p) * 100.0


def net_breakeven_p(avg_net_win_c: float, avg_net_loss_c: float) -> float:
    """p_BE_net = L / (W + L), with W the mean net winner and L the absolute mean net loser (cents)."""
    d = avg_net_win_c + avg_net_loss_c
    return float("nan") if d <= 0 else avg_net_loss_c / d
