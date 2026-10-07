"""Optional HISTORICAL BACKFILL of completed tennis match markets through the official public REST endpoints.

Provenance is explicit and permanent: everything written here is ``HISTORICAL_BACKFILL``: candle-only (one-minute OHLC) and
trade-print data fetched AFTER the fact. Kalshi does not retain historical L2, so no order book can be backfilled and none is
invented. Backfilled rows are NEVER part of the prospective sample, a signal ledger or any inference number; they exist for
context (e.g. how often a one-minute candle contains both 80 and 85) and for the candle-only ambiguity classification.

Output (under ``<out>/backfill/``): ``PROVENANCE.json``, ``events.jsonl``, ``candles/<ticker>.parquet``, ``trades/<ticker>.parquet``.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import tfx  # noqa: F401
from momento_archive.config import ArchiveConfig
from momento_archive.kalshi_public import KalshiPublic

from . import config as C
from . import ledger as LG
from .discovery import _append_jsonl, fmt_utc, parse_utc

LABEL = "HISTORICAL_BACKFILL"


def backfill(out_dir: str | Path, *, series=None, max_events: int = 50, max_pages: int = 2, client: KalshiPublic | None = None,
             skip_existing: bool = True) -> dict:
    out = Path(out_dir) / "backfill"
    out.mkdir(parents=True, exist_ok=True)
    kp = client or KalshiPublic(ArchiveConfig())
    (out / "PROVENANCE.json").write_text(json.dumps({
        "label": LABEL, "prospective": False, "l2": "SOURCE_UNAVAILABLE (Kalshi retains no historical order book)",
        "note": "candle + trade-print data fetched after the fact; never merged into the prospective sample"}, indent=1) + "\n")
    stats = {"events": 0, "tickers": 0, "candle_rows": 0, "trade_rows": 0, "errors": 0}
    for s in (series or C.SERIES):
        if stats["events"] >= max_events:
            break
        try:
            events = [e for page in kp.iter_events(s, "settled", nested=True, max_pages=max_pages) for e in page]
        except Exception as exc:                                    # noqa: BLE001
            _append_jsonl(out / "events.jsonl", {"series": s, "error": repr(exc)[:300], "at": fmt_utc(time.time_ns())})
            stats["errors"] += 1
            continue
        for e in events:
            if stats["events"] >= max_events:
                break
            ms = [m for m in (e.get("markets") or []) if isinstance(m.get("ticker"), str)]
            if len(ms) != 2:
                continue
            stats["events"] += 1
            _append_jsonl(out / "events.jsonl", {"label": LABEL, "event_ticker": e.get("event_ticker"), "series": s,
                                                 "tickers": [m["ticker"] for m in ms], "title": e.get("title"),
                                                 "result": {m["ticker"]: m.get("result") for m in ms},
                                                 "competition": (e.get("product_metadata") or {}).get("competition")})
            for m in ms:
                tk = m["ticker"]
                a = parse_utc(m.get("open_time"))
                b = parse_utc(m.get("settlement_ts") or m.get("updated_time") or m.get("close_time"))
                if not a or not b:
                    continue
                start, end = int(a.timestamp()), int(min(b.timestamp(), a.timestamp() + 3 * 86400))
                if skip_existing and (out / "candles" / f"{tk}.parquet").exists():
                    continue
                cf = kp.fetch_candles_for_market(tk, start, end, series=s, settled_ts=int(b.timestamp()))
                tf = kp.fetch_trades_for_market(tk, start, end, settled_ts=int(b.timestamp()))
                stats["errors"] += len(cf.errors) + len(tf.errors)
                for rows, kind in ((cf.rows, "candles"), (tf.rows, "trades")):
                    flat = [{"label": LABEL, "ticker": tk, "payload": json.dumps(r, sort_keys=True)} for r in rows]
                    LG.write_rows(flat, out / kind / f"{tk}.parquet")
                stats["tickers"] += 1
                stats["candle_rows"] += len(cf.rows)
                stats["trade_rows"] += len(tf.rows)
    return stats


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Optional historical backfill of completed tennis match markets (candle-only).")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--max-events", type=int, default=50)
    ap.add_argument("--series", nargs="*")
    a = ap.parse_args(argv)
    print(json.dumps(backfill(a.out, series=a.series, max_events=a.max_events), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
