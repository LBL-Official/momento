"""Kalshi fee in integer centicents: a port of ``FeeModel::order_fee_centicents`` (strategies/nba/src/fees.rs:155-181).

Formula (verified for KXNBAGAME, ``quadratic_with_maker_fees`` at multiplier 1, research/vital/bots/nba-001/FEES.md):

    centicents = ceil(coef * M * C * p * (100 - p))      coef = 7/100 (taker) | 7/400 (maker), C contracts, p whole cents

Expected values below are computed by hand (comment shows the arithmetic) and cross-checked against the Rust unit test
``fee_model_taker_maker_and_rounding`` (strategies/nba/tests/first78_67.rs) and an independent ``Fraction`` oracle.
"""

from __future__ import annotations

import random
from fractions import Fraction
from math import ceil
from pathlib import Path

import pytest

from momento_archive import shadow as S

M = S.NBA_FEES


def oracle(liq: str, qty: Fraction, price_cents: Fraction, mult: Fraction = Fraction(1), cent: bool = False) -> int:
    """Independent exact-rational evaluation of the documented formula (no shared code with the port)."""
    coef = {"TAKER": Fraction(7, 100), "MAKER": Fraction(7, 400)}[liq]
    cc = ceil(coef * mult * qty * price_cents * (100 - price_cents))
    return (cc + 99) // 100 * 100 if cent else cc


@pytest.mark.parametrize("cents,expected", [
    # 7/400 * 1 * 1 * p * (100 - p) centicents, rounded up
    (80, 28),       # 7 * 80 * 20 / 400 = 28.0000 -> 28
    (78, 31),       # 7 * 78 * 22 / 400 = 30.0300 -> 31 (rounded up)
    (77, 31),       # 7 * 77 * 23 / 400 = 30.9925 -> 31
    (79, 30),       # 7 * 79 * 21 / 400 = 29.0325 -> 30
    (81, 27),       # 7 * 81 * 19 / 400 = 26.9325 -> 27
    (82, 26),       # 7 * 82 * 18 / 400 = 25.8300 -> 26
    (83, 25),       # 7 * 83 * 17 / 400 = 24.6925 -> 25
    (50, 44),       # 7 * 50 * 50 / 400 = 43.7500 -> 44
    (1, 2),         # 7 * 1 * 99 / 400 = 1.7325 -> 2
])
def test_maker_fee_one_contract_hand_values(cents, expected):
    assert S.order_fee_centicents("MAKER", 1, cents) == expected


def test_taker_fee_is_four_times_the_coefficient():
    assert S.order_fee_centicents("TAKER", 1, 50) == 175       # 7 * 50 * 50 / 100 = 175 exactly: $0.0175
    assert S.order_fee_centicents("TAKER", 1, 80) == 112       # 7 * 80 * 20 / 100 = 112 exactly
    assert S.order_fee_centicents("TAKER", 1, 78) == 121       # 7 * 78 * 22 / 100 = 120.12 -> 121
    assert S.order_fee_centicents("TAKER", 100, 50) == 17_500  # linear in contracts before the single rounding


def test_values_pinned_by_the_rust_unit_test_fee_model_taker_maker_and_rounding():
    # strategies/nba/tests/first78_67.rs: FeeModel(QuadraticWithMakerFees, 1000, Centicent)
    assert S.order_fee_centicents("TAKER", 1538, 78) == 184_745     # 0.07 * 1538 * 0.78 * 0.22 = $18.474456
    assert S.order_fee_centicents("MAKER", 1538, 78) == 46_187      # 0.0175 * 1538 * 0.78 * 0.22 = $4.618614
    assert S.order_fee_centicents("TAKER", 1538, 45) == 266_459
    assert S.order_fee_centicents("TAKER", 1538, 33) == 238_037
    assert S.order_fee_centicents("TAKER", 1538, 40) == 258_384


def test_the_rust_values_still_appear_in_the_rust_test_source():
    src = Path(__file__).resolve().parents[4] / "strategies" / "nba" / "tests" / "first78_67.rs"
    if not src.exists():
        pytest.skip("production repo test file not present in this checkout")
    text = src.read_text().replace("_", "")
    for v in ("184745", "46187", "266459", "238037", "258384"):
        assert v in text


def test_rounding_is_applied_once_to_the_order_total_not_per_contract():
    one = S.order_fee_centicents("MAKER", 1, 78)             # 31
    ten = S.order_fee_centicents("MAKER", 10, 78)            # 7 * 10 * 78 * 22 / 400 = 300.3 -> 301 (not 310)
    assert (one, ten) == (31, 301)
    assert S.order_fee_centicents("MAKER", 0, 78) == 0


def test_precision_cent_rounds_up_to_whole_cents():
    cent = S.FeeModel(precision="CENT")
    assert S.order_fee_centicents("MAKER", 1, 80, cent) == 100      # 28 cc -> $0.01
    assert S.order_fee_centicents("MAKER", 100, 80, cent) == 2800   # 2800 cc is already whole cents
    assert S.order_fee_centicents("MAKER", 101, 80, cent) == 2900   # 2828 cc -> 2900


def test_multiplier_and_fee_types():
    half = S.FeeModel(multiplier_milli=500)
    assert S.order_fee_centicents("MAKER", 1, 50, half) == 22       # 7 * 500 * 50 * 50 / 400000 = 21.875 -> 22
    quad = S.FeeModel(fee_type="quadratic")
    assert S.order_fee_centicents("MAKER", 5, 50, quad) == 0        # `quadratic` charges makers nothing
    assert S.order_fee_centicents("TAKER", 1, 50, quad) == 175
    for liq, bad in (("MAKER", S.FeeModel(fee_type="flat")),
                     ("MAKER", S.FeeModel(fee_type="quadratic_with_combo_maker_fees")),
                     ("TAKER", S.FeeModel(fee_type="mystery"))):
        with pytest.raises(S.FeeError):
            S.order_fee_centicents(liq, 1, 50, bad)
    assert S.FeeError.__mro__[1] is ValueError


@pytest.mark.parametrize("price", [0, 100, -5, 150])
def test_invalid_prices_are_refused(price):
    with pytest.raises(S.FeeError):
        S.order_fee_centicents("MAKER", 1, price)
    with pytest.raises(S.FeeError):
        S.order_fee_centicents_h("MAKER", 100, price * 100)


def test_negative_multiplier_is_refused():
    with pytest.raises(S.FeeError):
        S.order_fee_centicents("MAKER", 1, 50, S.FeeModel(multiplier_milli=-1))
    with pytest.raises(S.FeeError):
        S.order_fee_centicents_h("MAKER", 100, 5000, S.FeeModel(multiplier_milli=-1))
    with pytest.raises(S.FeeError):
        S.order_fee_centicents_h("MAKER", -1, 5000)


def test_fractional_quantity_formula_equals_the_whole_contract_port_on_whole_contracts():
    rng = random.Random(11)
    for _ in range(2000):
        qty, cents = rng.randrange(0, 3000), rng.randrange(1, 100)
        model = rng.choice([S.NBA_FEES, S.FeeModel(multiplier_milli=500), S.FeeModel(precision="CENT"),
                            S.FeeModel(fee_type="quadratic")])
        for liq in ("MAKER", "TAKER"):
            assert S.order_fee_centicents_h(liq, qty * 100, cents * 100, model) == \
                S.order_fee_centicents(liq, qty, cents, model)


def test_both_functions_agree_with_an_independent_exact_oracle():
    rng = random.Random(23)
    for _ in range(3000):
        qty_h, p_e4 = rng.randrange(0, 500_000), rng.randrange(1, 10_000)
        mult = rng.choice([1000, 500, 250, 2000])
        cent = rng.random() < 0.2
        model = S.FeeModel(multiplier_milli=mult, precision="CENT" if cent else "CENTICENT")
        for liq in ("MAKER", "TAKER"):
            want = oracle(liq, Fraction(qty_h, 100), Fraction(p_e4, 100), Fraction(mult, 1000), cent)
            assert S.order_fee_centicents_h(liq, qty_h, p_e4, model) == want
    for _ in range(1000):
        qty, cents = rng.randrange(0, 5000), rng.randrange(1, 100)
        assert S.order_fee_centicents("MAKER", qty, cents) == oracle("MAKER", Fraction(qty), Fraction(cents))


def test_fractional_hand_values_and_maker_fee_helper():
    # 0.25 contract at 80c: 7/400 * 0.25 * 80 * 20 = 7.0 centicents exactly
    assert S.maker_fee_cc(25, 8000) == 7
    # 0.55 contract at 78c: 7/400 * 0.55 * 78 * 22 = 16.5165 -> 17
    assert S.maker_fee_cc(55, 7800) == 17
    # the nominal 1.00 contract at the six thresholds (tested above for whole cents)
    assert [S.maker_fee_cc(100, c * 100) for c in range(77, 84)] == [31, 31, 30, 28, 27, 26, 25]
    # a sub-cent price is fine for the e4 form: 7/400 * 1 * 79.5 * 20.5 = 28.5206... -> 29
    assert S.maker_fee_cc(100, 7950) == 29


def test_fee_is_never_a_float_and_never_the_unrounded_research_formula():
    v = S.maker_fee_cc(100, 8000)
    assert isinstance(v, int) and v == 28
    # the research helper (first_touch_shadow.maker_fee_cents) is a float in cents: 0.0175 * 0.8 * 0.2 * 100 = 0.28 cents;
    # this port is 28 centicents = 0.28 cents but as an integer and rounded UP per order (30.03 -> 31 at 78c)
    assert S.maker_fee_cc(100, 7800) == 31 and 100 * 0.0175 * 0.78 * 0.22 * 100 == pytest.approx(30.03, abs=1e-9)
