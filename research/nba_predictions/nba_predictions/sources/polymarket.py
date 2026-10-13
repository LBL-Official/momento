"""Polymarket NBA game moneyline: price at tip from the CLOB price history (live price before tip)."""
from __future__ import annotations

import datetime as dt
import json

from ..core import pick, teams

SOURCE = "polymarket"
NAME = "Polymarket exchange"
CODE = {"GS": "gsw", "NO": "nop", "NY": "nyk", "SA": "sas", "UTAH": "uta", "WSH": "was"}


def fetch(f, date, games):
    out = []
    for g in games:
        if g.away not in teams.TEAMS or g.home not in teams.TEAMS:
            continue
        a, h = CODE.get(g.away, g.away.lower()), CODE.get(g.home, g.home.lower())
        ev = None
        for x, y in ((a, h), (h, a)):
            r = f.json(f"https://gamma-api.polymarket.com/events?slug=nba-{x}-{y}-{date.isoformat()}")
            if r:
                ev = r[0]
                break
        if not ev:
            continue
        ml = [m for m in ev.get("markets", []) if m.get("sportsMarketType") == "moneyline"]
        if not ml:
            continue
        m = ml[0]
        names = json.loads(m["outcomes"])
        toks = json.loads(m["clobTokenIds"])
        hi = [i for i, n in enumerate(names) if teams.resolve(n) == g.home]
        if not hi:
            continue
        hi = hi[0]
        tip = int(g.tip_dt().timestamp())
        now = dt.datetime.now(dt.timezone.utc)
        if now.timestamp() < tip:
            ph, asof = float(json.loads(m["outcomePrices"])[hi]), now
        else:
            hist = f.json(f"https://clob.polymarket.com/prices-history?market={toks[hi]}"
                          f"&startTs={tip - 3600}&endTs={tip}&fidelity=1").get("history", [])
            if not hist:
                continue
            ph = float(hist[-1]["p"])
            asof = dt.datetime.fromtimestamp(hist[-1]["t"], dt.timezone.utc)
        out.append(pick(g, SOURCE, "market:polymarket", "market", "moneyline", "home" if ph >= 0.5 else "away",
                        prob=max(ph, 1 - ph), note=f"home {ph:.3f}",
                        url=f"https://polymarket.com/event/{ev['slug']}", captured=asof))
    return out
