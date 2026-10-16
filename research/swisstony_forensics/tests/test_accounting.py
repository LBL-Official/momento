"""Accounting invariants for the SwissTony pipeline.

Synthetic tests run anywhere; the `data` tests run only when the normalized
tables exist and check identities on the real ledger.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from complementary_arbitrage import fifo_pairs  # noqa: E402
from normalize import _game_key  # noqa: E402

NORM = ROOT / "data" / "normalized"


def _fills(rows):
    df = pd.DataFrame(rows, columns=["condition_id", "side", "ts", "price", "size", "fee", "role"])
    df["fill_uid"] = [f"u{i}" for i in range(len(df))]
    df["tx_hash"] = [f"t{i}" for i in range(len(df))]
    df["game_key"] = "g"
    df["phase"] = "LIVE"
    return df


def test_fifo_pairs_simple_round_trip():
    # buy 10 YES @0.40, later 6 NO @0.55, then 4 NO @0.70
    df = _fills([("c", 0, 1, 0.40, 10, 0, "TAKER"), ("c", 1, 5, 0.55, 6, 0, "MAKER"), ("c", 1, 9, 0.70, 4, 0, "TAKER")])
    pairs, inv = fifo_pairs(df)
    assert pairs.qty.sum() == pytest.approx(10)
    cost = (pairs.qty * (pairs.p1 + pairs.p2)).sum() / pairs.qty.sum()
    assert cost == pytest.approx((6 * 0.95 + 4 * 1.10) / 10)
    assert list(pairs.wait_s if "wait_s" in pairs else pairs.t2 - pairs.t1) == [4, 8]
    assert inv.net0.iloc[-1] == pytest.approx(0)
    assert inv.unpaired_cost.iloc[-1] == pytest.approx(0)


def test_fifo_pairs_leaves_residual():
    df = _fills([("c", 0, 1, 0.30, 5, 0, "TAKER"), ("c", 0, 2, 0.32, 5, 0, "TAKER"), ("c", 1, 3, 0.65, 7, 0, "TAKER")])
    pairs, inv = fifo_pairs(df)
    assert pairs.qty.sum() == pytest.approx(7)
    assert inv.net0.iloc[-1] == pytest.approx(3)
    assert inv.unpaired_cost.iloc[-1] == pytest.approx(3 * 0.32)


def test_fifo_separates_markets():
    df = _fills([("a", 0, 1, 0.5, 5, 0, "TAKER"), ("b", 1, 2, 0.4, 5, 0, "TAKER")])
    pairs, _ = fifo_pairs(df)
    assert len(pairs) == 0


def test_game_key():
    assert _game_key("fifwc-ecu-ger-2026-06-25-more-markets") == "fifwc-ecu-ger-2026-06-25"
    assert _game_key("nba-mia-ind-2026-01-10") == "nba-mia-ind-2026-01-10"


def test_attribution_identity_synthetic():
    # pair + directional == gross for a resolved binary market with no sells
    h0, c0, h1, c1, pay0 = 120.0, 0.42, 80.0, 0.55, 1.0
    q, d = min(h0, h1), abs(h0 - h1)
    pair = q * (1 - c0 - c1)
    directional = d * (pay0 - c0)
    gross = -(h0 * c0 + h1 * c1) + q + d * pay0
    assert pair + directional == pytest.approx(gross)


def test_outcome0_mapping():
    # taker BUY token1 @ q is seller-initiated in outcome-0 space at 1-q
    tok_side, side, price = 1, "BUY", 0.3
    px0 = price if tok_side == 0 else 1 - price
    aggr0 = 1 if (tok_side == 0) == (side == "BUY") else -1
    assert px0 == pytest.approx(0.7) and aggr0 == -1


data = pytest.mark.skipif(not (NORM / "condition_pnl.parquet").exists(), reason="normalized data not built")


@data
def test_real_condition_identity_and_no_sells():
    import duckdb
    con = duckdb.connect()
    sells = con.execute(f"select count(*) from read_parquet('{NORM / 'wallet_fills.parquet'}') where side='SELL'").fetchone()[0]
    assert sells == 0
    bad = con.execute(f"""select count(*) from read_parquet('{NORM / 'condition_pnl.parquet'}')
                          where resolved and abs(pnl_pair + pnl_directional - pnl_gross) > 0.01""").fetchone()[0]
    assert bad == 0


@data
def test_real_fee_allocation_matches_wallet_bill():
    import json
    rec = json.loads((NORM / "wallet_reconciliation.json").read_text())
    assert rec["fees"]["allocated_charged"] == pytest.approx(rec["fees"]["polymarket_charged"], rel=1e-9)
    assert rec["fees"]["allocated_net_of_refunds"] == pytest.approx(
        rec["fees"]["polymarket_charged"] - rec["fees"]["polymarket_refunded"], rel=1e-9)


@data
def test_real_roles_never_mixed_in_one_tx():
    import json
    s = json.loads((NORM / "wallet_daily_integrity.json").read_text())["summary"]
    assert s["txs_with_mixed_roles"] == 0
    assert s["taker_txs_with_more_than_one_wallet_row"] == 0


@data
def test_real_markouts_pre_state_is_strictly_before_fill():
    import duckdb
    p = NORM / "fill_markouts.parquet"
    if not p.exists():
        pytest.skip("markouts not built")
    con = duckdb.connect()
    leak = con.execute(f"select count(*) from read_parquet('{p}') where state_pre_ts >= ts").fetchone()[0]
    assert leak == 0
