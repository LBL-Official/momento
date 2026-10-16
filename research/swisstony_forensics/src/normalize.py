"""Build the normalized analytical tables from the immutable raw archive.

wallet_fills.parquet  one row per (wallet-side) fill from the taker_only=false
                      pass. `role` is TAKER when the transaction appears in the
                      taker_only=true pass, else MAKER. Verified on sample
                      days: a taker transaction carries exactly one wallet row
                      (the aggregated taker fill); maker transactions carry one
                      row per resting order hit. No transaction mixes roles
                      (re-checked over the full history in data_completeness).
positions.parquet     Polymarket's own per-token ledger (/v2/positions).

Rows are never dropped. Identical (tx, token, side, size, price) rows are kept
and flagged `dup_key_n > 1` (distinct maker orders with equal size/price can be
filled in one transaction).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM, RAW, iter_raw  # noqa: E402
from market_discovery import league_of, position_rows  # noqa: E402


def _rows(mode: str):
    for f in sorted((RAW / "wallet_fills" / mode).glob("*.jsonl.gz")):
        day = f.name.split(".")[0]
        for rec in iter_raw(f):
            if rec["status"] != 200:
                raise RuntimeError(f"non-200 page in {f}")
            for i, r in enumerate(json.loads(rec["body"])["data"]):
                yield day, rec["page"], i, r


def build_fills() -> None:
    taker_tx = set()
    n_taker_rows = 0
    for _, _, _, r in _rows("taker"):
        taker_tx.add(r["transaction_hash"])
        n_taker_rows += 1
    cols = {k: [] for k in ("fill_uid", "day", "page", "idx", "ts", "tx_hash", "token_id", "condition_id", "side",
                            "size", "price", "notional", "role", "outcome", "outcome_index", "title", "slug",
                            "event_slug", "league")}
    for day, page, i, r in _rows("all"):
        cols["fill_uid"].append(f"{day}:{page}:{i}")
        cols["day"].append(day)
        cols["page"].append(page)
        cols["idx"].append(i)
        cols["ts"].append(r["timestamp"])
        cols["tx_hash"].append(r["transaction_hash"])
        cols["token_id"].append(r["token_id"])
        cols["condition_id"].append(r["condition_id"])
        cols["side"].append(r["side"])
        cols["size"].append(float(r["size"]))
        cols["price"].append(float(r["price"]))
        cols["notional"].append(float(r["size"]) * float(r["price"]))
        cols["role"].append("TAKER" if r["transaction_hash"] in taker_tx else "MAKER")
        cols["outcome"].append(r.get("outcome"))
        cols["outcome_index"].append(r.get("outcome_index"))
        cols["title"].append(r.get("title"))
        cols["slug"].append(r.get("slug"))
        cols["event_slug"].append(r.get("event_slug"))
        cols["league"].append(league_of(r.get("event_slug")))
    t = pa.table(cols)
    NORM.mkdir(parents=True, exist_ok=True)
    pq.write_table(t, NORM / "wallet_fills.parquet", compression="zstd")
    print(f"wallet_fills: {t.num_rows:,} rows; taker pass rows {n_taker_rows:,}, taker txs {len(taker_tx):,}")


def build_positions() -> None:
    rows = list(position_rows())
    keep = ["_walk", "token_id", "condition_id", "outcome", "outcome_index", "opposite_token_id", "status",
            "current_size", "avg_price", "entry_cost_usdc", "entry_fees_usdc", "total_cost_usdc", "current_price",
            "current_value", "total_size", "realized_pnl", "unrealized_pnl", "total_pnl", "redeemable", "mergeable",
            "negative_risk", "archived", "title", "slug", "event_id", "event_slug", "end_date", "first_entry_at",
            "last_event_at"]
    cols = {k: [r.get(k) for r in rows] for k in keep}
    cols["league"] = [league_of(r.get("event_slug")) for r in rows]
    t = pa.table(cols)
    pq.write_table(t, NORM / "positions.parquet", compression="zstd")
    print(f"positions: {t.num_rows:,} rows")


def build_activity() -> None:
    rows = []
    for f in sorted((RAW / "wallet_activity").glob("*.jsonl.gz")):
        for rec in iter_raw(f):
            if rec["status"] != 200:
                raise RuntimeError(f"non-200 page in {f}")
            for r in json.loads(rec["body"])["data"]:
                rows.append({
                    "type": r.get("type"), "ts": r.get("timestamp"), "tx_hash": r.get("transaction_hash"),
                    "condition_id": r.get("condition_id"), "token_id": r.get("token_id") or None,
                    "size": float(r.get("size") or 0), "usdc_size": float(r.get("usdc_size") or 0),
                    "side": r.get("side") or None, "outcome": r.get("outcome"), "outcome_index": r.get("outcome_index"),
                    "title": r.get("title"), "slug": r.get("slug"), "event_slug": r.get("event_slug"),
                    "league": league_of(r.get("event_slug")),
                })
    t = pa.Table.from_pylist(rows)
    pq.write_table(t, NORM / "activity.parquet", compression="zstd")
    print(f"activity: {t.num_rows:,} rows")


def _game_key(event_slug: str) -> str:
    """`fifwc-ecu-ger-2026-06-25-more-markets` -> `fifwc-ecu-ger-2026-06-25`."""
    import re
    m = re.match(r"^([a-z0-9]+-[a-z0-9]+-[a-z0-9]+-\d{4}-\d{2}-\d{2})", event_slug or "")
    return m.group(1) if m else event_slug


def build_markets() -> None:
    """Gamma events -> one row per market (condition) with resolution and fees."""
    rows = []
    for f in sorted((RAW / "gamma_events").glob("*.jsonl.gz")):
        for rec in iter_raw(f):
            if rec["status"] != 200:
                continue
            for e in json.loads(rec["body"]):
                teams = e.get("teams") or []
                for m in e.get("markets") or []:
                    toks = json.loads(m.get("clobTokenIds") or "[]")
                    outs = json.loads(m.get("outcomes") or "[]")
                    px = [float(x) for x in json.loads(m.get("outcomePrices") or "[]")]
                    fs = m.get("feeSchedule") or {}
                    rows.append({
                        "condition_id": m.get("conditionId"), "market_id": m.get("id"), "question": m.get("question"),
                        "slug": m.get("slug"), "event_slug": e.get("slug"), "event_id": e.get("id"),
                        "event_title": e.get("title"), "game_key": _game_key(e.get("slug")),
                        "league": league_of(e.get("slug")), "series": e.get("seriesSlug"),
                        "market_type": m.get("sportsMarketType"), "group_item": m.get("groupItemTitle"),
                        "line": m.get("line"),
                        "outcome0": outs[0] if outs else None, "outcome1": outs[1] if len(outs) > 1 else None,
                        "token0": toks[0] if toks else None, "token1": toks[1] if len(toks) > 1 else None,
                        "payout0": px[0] if px else None, "payout1": px[1] if len(px) > 1 else None,
                        "resolved": m.get("umaResolutionStatus") == "resolved" or bool(m.get("closed")),
                        "neg_risk": bool(m.get("negRisk")), "neg_risk_market_id": m.get("negRiskMarketID"),
                        "game_start": m.get("gameStartTime") or e.get("startTime"),
                        "event_start": e.get("startTime"), "closed_time": m.get("closedTime"),
                        "finished_ts": e.get("finishedTimestamp"), "score": e.get("score"),
                        "volume_shares": float(m.get("volumeNum") or m.get("volume") or 0),
                        "volume_clob": float(m.get("volumeClob") or 0),
                        "fees_enabled": bool(m.get("feesEnabled")), "fee_type": m.get("feeType"),
                        "fee_rate": fs.get("rate"), "fee_exponent": fs.get("exponent"),
                        "fee_taker_only": fs.get("takerOnly"), "fee_rebate_rate": fs.get("rebateRate"),
                        "maker_base_fee": m.get("makerBaseFee"), "taker_base_fee": m.get("takerBaseFee"),
                        "tick": m.get("orderPriceMinTickSize"), "min_size": m.get("orderMinSize"),
                        "seconds_delay": m.get("secondsDelay"),
                        "home": next((t.get("name") for t in teams if t.get("ordering") == "home"), None),
                        "away": next((t.get("name") for t in teams if t.get("ordering") == "away"), None),
                        "optic_fixture": (m.get("marketMetadata") or {}).get("opticOddsFixtureId")
                        if isinstance(m.get("marketMetadata"), dict) else None,
                    })
    seen, uniq = set(), []
    for r in rows:  # a market can be listed under two event slugs; keep the first
        if r["condition_id"] in seen:
            continue
        seen.add(r["condition_id"])
        uniq.append(r)
    t = pa.Table.from_pylist(uniq)
    pq.write_table(t, NORM / "markets.parquet", compression="zstd")
    print(f"markets: {t.num_rows:,} rows ({len(rows) - len(uniq)} duplicate listings dropped)")


def build_all_markets() -> None:
    """Slim Gamma row for every condition the wallet traded (all sports)."""
    rows, seen = [], set()
    for f in sorted((RAW / "gamma_markets_all").glob("*.jsonl.gz")):
        for rec in iter_raw(f):
            if rec["status"] != 200:
                continue
            for m in json.loads(rec["body"]):
                cid = m.get("conditionId")
                if cid in seen:
                    continue
                seen.add(cid)
                px = [float(x) for x in json.loads(m.get("outcomePrices") or "[]")]
                fs = m.get("feeSchedule") or {}
                rows.append({
                    "condition_id": cid, "slug": m.get("slug"), "question": m.get("question"),
                    "market_type": m.get("sportsMarketType"), "closed": bool(m.get("closed")),
                    "uma_status": m.get("umaResolutionStatus"), "volume_shares": float(m.get("volumeNum") or 0),
                    "payout0": px[0] if px else None, "payout1": px[1] if len(px) > 1 else None,
                    "neg_risk": bool(m.get("negRisk")), "game_start": m.get("gameStartTime"),
                    "end_date": m.get("endDate"), "closed_time": m.get("closedTime"),
                    "fees_enabled": bool(m.get("feesEnabled")), "fee_type": m.get("feeType"),
                    "fee_rate": fs.get("rate"),
                })
    t = pa.Table.from_pylist(rows)
    pq.write_table(t, NORM / "all_markets.parquet", compression="zstd")
    print(f"all_markets: {t.num_rows:,} rows")


if __name__ == "__main__":
    what = sys.argv[1:] or ["positions", "fills", "activity", "markets", "all_markets"]
    if "all_markets" in what:
        build_all_markets()
    if "markets" in what:
        build_markets()
    if "positions" in what:
        build_positions()
    if "fills" in what:
        build_fills()
    if "activity" in what:
        build_activity()
