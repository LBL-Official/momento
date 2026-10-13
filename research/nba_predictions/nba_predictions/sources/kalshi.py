"""Kalshi KXNBAGAME winner market: the YES mid at tip (last 1-minute candle before tip), public API, no auth.

For a game not yet started the live yes_bid / yes_ask mid is used. The pick is stamped with the price's own
time, so a price taken from history at tip is a pre-tip prediction even when fetched afterwards.
"""
from __future__ import annotations

import datetime as dt
import urllib.error

from ..core import pick

SOURCE = "kalshi"
NAME = "Kalshi exchange"
API = "https://api.elections.kalshi.com/trade-api/v2"
CODE = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}


def _code(abbr, name):
    return CODE.get(abbr, abbr if len(abbr) == 3 else name.split()[-1][:3].upper())


def _d(x):
    return None if x in (None, "") else float(x)


def fetch(f, date, games):
    out = []
    for g in games:
        a, h = _code(g.away, g.away_name), _code(g.home, g.home_name)
        ev = None
        for x, y in ((a, h), (h, a)):
            try:
                ticker = f"KXNBAGAME-{date:%y%b%d}{x}{y}".upper()
                ev = f.json(f"{API}/events/{ticker}?with_nested_markets=true")
                break
            except urllib.error.HTTPError:
                continue
        if not ev:
            continue
        mk = {m["ticker"].rsplit("-", 1)[-1]: m for m in (ev.get("markets") or ev["event"].get("markets") or [])}
        m = mk.get(h)
        if not m:
            continue
        tip = int(g.tip_dt().timestamp())
        now = dt.datetime.now(dt.timezone.utc)
        if now.timestamp() < tip:
            bid, ask = _d(m.get("yes_bid_dollars")), _d(m.get("yes_ask_dollars"))
            asof = now
        else:
            c = f.json(f"{API}/series/KXNBAGAME/markets/{m['ticker']}/candlesticks"
                       f"?start_ts={tip - 3600}&end_ts={tip}&period_interval=1").get("candlesticks", [])
            if not c:
                continue
            last = c[-1]
            bid, ask = _d(last["yes_bid"].get("close_dollars")), _d(last["yes_ask"].get("close_dollars"))
            asof = dt.datetime.fromtimestamp(last["end_period_ts"], dt.timezone.utc) - dt.timedelta(seconds=1)
        if not bid or not ask:
            continue
        ph = (bid + ask) / 2
        out.append(pick(g, SOURCE, "market:kalshi", "market", "moneyline", "home" if ph >= 0.5 else "away",
                        prob=max(ph, 1 - ph), note=f"{m['ticker']} home bid/ask {bid:.2f}/{ask:.2f}",
                        url=f"https://kalshi.com/markets/kxnbagame/{ev['event']['event_ticker'].lower()}",
                        captured=asof))
    return out
