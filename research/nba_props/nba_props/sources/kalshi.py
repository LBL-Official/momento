"""Kalshi NBA player-stat markets (public trade-api, read only; no key, nothing is traded).

Kalshi lists a ladder of YES contracts per player ("Paul George: 25+", floor_strike 24.5). Every rung is kept as
an exchange line with p_over = the YES mid; the rung whose mid is nearest 50% is tagged variant main (the
exchange's implied median), the others alt. Markets open on game day.
"""
from __future__ import annotations

import re

from .. import core, games as G

SOURCE = "kalshi"
NAME = "Kalshi player props"
KIND = "exchange"
EVERY = 30
SERIES = {"KXNBAPTS": "pts", "KXNBAREB": "reb", "KXNBAAST": "ast", "KXNBA3PT": "fg3m", "KXNBAPRA": "pra",
          "KXNBAPR": "pr", "KXNBAPA": "pa", "KXNBARA": "ra", "KXNBASTL": "stl", "KXNBABLK": "blk",
          "KXNBASTOCK": "stl_blk", "KXNBAFTM": "ftm", "KXNBA2D": "dd", "KXNBA3D": "td"}
URL = "https://api.elections.kalshi.com/trade-api/v2/markets?series_ticker={s}&status=open&limit=1000"
EV_RX = re.compile(r"-\d{2}[A-Z]{3}\d{2}([A-Z]+)$")


def _c(x) -> float | None:
    try:
        return float(x) * 100
    except (TypeError, ValueError):
        return None


def parse(series: str, markets: list[dict], ctx: core.Ctx) -> list[dict]:
    stat = SERIES[series]
    rows = []
    for m in markets:
        title = m.get("title") or m.get("yes_sub_title") or ""
        name = title.split(":")[0].strip()
        if not name:
            continue
        bid, ask = _c(m.get("yes_bid_dollars")), _c(m.get("yes_ask_dollars"))
        mid = (bid + ask) / 2 if bid is not None and ask is not None and ask > 0 and ask >= bid else None
        teams = EV_RX.search(m.get("event_ticker") or "")
        g = None
        when = core.parse_ts(m.get("occurrence_datetime") or m.get("expected_expiration_time"))
        if teams:
            s = teams.group(1)
            for i in range(2, 5):
                a, b = G.tri(s[:i]), G.tri(s[i:])
                if a and b:
                    g = G.match_game(ctx.games, a, b, when, slack_h=30)
                    if g:
                        break
        if not g:
            continue
        line = m.get("floor_strike")
        if stat in ("dd", "td"):
            line = 0.5
        rows.append((g, name, line, bid, ask, mid, m))
    out = []
    best: dict[tuple, float] = {}
    for g, name, line, bid, ask, mid, m in rows:
        if mid is not None:
            k = (g["game_id"], name)
            best[k] = min(best.get(k, 9), abs(mid - 50))
    for g, name, line, bid, ask, mid, m in rows:
        main = mid is not None and abs(mid - 50) == best.get((g["game_id"], name))
        pkey = ctx.reg.resolve(SOURCE, name, None)
        out.append(core.line_rec(SOURCE, KIND, g["game_id"], pkey, stat, line, variant="main" if main else "alt",
                                 over=None if bid is None else f"c{bid:.0f}/{ask:.0f}",
                                 p_over=None if mid is None else mid / 100, name=name, note=m.get("ticker")))
    return out


def fetch(ctx: core.Ctx) -> dict:
    out = []
    for s in SERIES:
        out += parse(s, ctx.f.json(URL.format(s=s)).get("markets", []), ctx)
    return {"lines": out, "picks": []}


CANDLES = ("https://api.elections.kalshi.com/trade-api/v2/series/{s}/markets/{t}/candlesticks"
           "?start_ts={a}&end_ts={b}&period_interval=1")


def _close(side: dict | None) -> float | None:
    if not side:
        return None
    v = side.get("close_dollars", side.get("close"))
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v * 100 if side.get("close_dollars") is not None else v


def backfill(ctx: core.Ctx, rows: list[dict], t_from: float, t_to: float) -> dict[str, list]:
    """Kalshi keeps 1-minute candles: fill a gap in each rung's YES mid (the rung's line never moves), one
    `backfill` row per minute the mid changed. The boards and books keep no history; their gaps stay holes."""
    out: dict[str, list] = {}
    for r in rows:
        tk = r.get("note") or ""
        if not tk.startswith("KX"):
            continue
        d = ctx.f.json(CANDLES.format(s=tk.split("-")[0], t=tk, a=int(t_from), b=int(t_to)))
        last = None
        for c in d.get("candlesticks", []):
            bid, ask = _close(c.get("yes_bid")), _close(c.get("yes_ask"))
            if bid is None or ask is None or ask <= 0 or ask < bid:
                continue
            mid = round((bid + ask) / 200, 4)
            if mid == last:
                continue
            last = mid
            out.setdefault(r["game_id"], []).append({
                "t": core.iso(core.dt.datetime.fromtimestamp(c["end_period_ts"], core.dt.timezone.utc)), "ev": "backfill",
                **{f: r.get(f) for f in ("site", "kind", "pkey", "stat", "variant", "line")},
                "over": f"c{bid:.0f}/{ask:.0f}", "under": None, "p_over": mid})
    return out
