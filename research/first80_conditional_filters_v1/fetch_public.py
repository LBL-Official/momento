"""Fetch (once, cached) the public data the study needs. Public GETs only: ESPN site API (scoreboard, summary incl.
play-by-play), ESPN core API (pregame odds), Kalshi public market endpoints (events, trades, candlesticks).
No bot host, no AWS, no Kalshi key, no write endpoint.

Writes cache/game_index.json: one row per NBA game (DEV + 2026-27) with espn id, Kalshi tickers and data sources.

Run: ROLLER/.venv/bin/python research/first80_bucket_ev_v7/fetch_public.py
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

import v7common as C

MON = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
HO_FIRST, HO_LAST = date(2026, 10, 2), date(2026, 11, 17)


def kdate(d: date) -> str:
    return f"{d.year % 100:02d}{MON[d.month - 1]}{d.day:02d}"


def wh_trade_files(wh: Path):
    return {p.stem: p for p in (wh / "normalized/nba/trades").rglob("*.parquet")}


def match_espn(gdate: str, home: str, away: str):
    d0 = date.fromisoformat(gdate)
    for dd in (0, -1, 1):
        d = d0 + timedelta(days=dd)
        for eid, st, h, a, done in C.espn_games_on(d.strftime("%Y%m%d")):
            if h == home and a == away:
                return eid, st
    return None, None


def dev_games():
    games = json.loads((C.WH_DEV / "normalized/nba/games/nba_games.json").read_text())
    tf = wh_trade_files(C.WH_DEV)
    out = []
    for g in games:
        if g.get("season_phase") != "REGULAR_SEASON":
            continue
        ht, at = g["home_market_ticker"], g["away_market_ticker"]
        if not ht or not at:
            ht, at = C.S.f.derive_home_away(g["event_id"], g.get("market_tickers") or [])
        out.append({"set": "DEV", "event_id": g["event_id"], "game_date": g["game_date"], "phase": g["season_phase"],
                    "scheduled_start": g["scheduled_start"], "home": g["home_team_code"], "away": g["away_team_code"],
                    "home_ticker": ht, "away_ticker": at, "tape": "warehouse" if (ht in tf and at in tf) else None})
    return out


def holdout_games():
    """Every NBA game on the ESPN scoreboard 2026-10-02..2026-11-04 with a Kalshi KXNBAGAME event."""
    games = json.loads((C.WH_HO / "normalized/nba/games/nba_games.json").read_text())
    wh = {g["event_id"]: g for g in games}
    tf = wh_trade_files(C.WH_HO)
    out, d = [], HO_FIRST
    while d <= HO_LAST:
        for eid, st, h, a, done in C.espn_games_on(d.strftime("%Y%m%d")):
            ev = f"KXNBAGAME-{kdate(d)}{a}{h}"
            row = {"set": "HOLDOUT", "event_id": ev, "game_date": d.isoformat(), "espn_id": eid, "espn_start_ts": st,
                   "home": h, "away": a, "home_ticker": f"{ev}-{h}", "away_ticker": f"{ev}-{a}", "espn_completed": done}
            g = wh.get(ev)
            if g:
                row.update({"phase": g["season_phase"], "scheduled_start": g["scheduled_start"]})
            row["tape"] = "warehouse" if (row["home_ticker"] in tf and row["away_ticker"] in tf) else None
            out.append(row)
        d += timedelta(days=1)
    return out


def main():
    rows = dev_games() + holdout_games()
    # ESPN ids for DEV (scoreboards are cached; sequential to keep the ESPN load polite)
    for r in rows:
        if r["set"] == "DEV":
            r["espn_id"], r["espn_start_ts"] = match_espn(r["game_date"], r["home"], r["away"])
    print("games", len(rows), "dev no espn", sum(1 for r in rows if r["set"] == "DEV" and not r["espn_id"]), flush=True)

    def espn_pull(r):
        if r.get("espn_id"):
            C.espn_summary(r["espn_id"])
            C.espn_odds(r["espn_id"])

    with ThreadPoolExecutor(6) as ex:
        for i, _ in enumerate(ex.map(espn_pull, rows)):
            if i % 200 == 0:
                print("espn", i, flush=True)

    # Kalshi public: holdout events (market results; tape for games the warehouse lacks)
    def kalshi_pull(r):
        if r["set"] != "HOLDOUT":
            return
        ev = C.kalshi_event(r["event_id"])
        if ev.get("_http_404") or "event" not in ev:
            r["kalshi"] = "NO_EVENT"
            return
        mk = {m["ticker"]: m for m in ev["event"].get("markets", [])}
        r["kalshi"] = "OK"
        r["results"] = {t: mk.get(t, {}).get("result") for t in (r["home_ticker"], r["away_ticker"])}
        r["market_status"] = {t: mk.get(t, {}).get("status") for t in (r["home_ticker"], r["away_ticker"])}
        if r["tape"] == "warehouse":
            # the 2026-27 warehouse was ingested before many games were played: keep its tape only when it runs at least
            # 2 h past the ESPN start on both contracts (an NBA game lasts >= 2 h), else replay on the public tape
            tf = wh_trade_files(C.WH_HO)
            last = min(pd.read_parquet(tf[t], columns=["timestamp"]).timestamp.max().timestamp() for t in (r["home_ticker"], r["away_ticker"]))
            r["warehouse_tape_last_ts"] = last
            if last >= float(r["espn_start_ts"]) + 2 * 3600:
                return
            r["warehouse_tape"] = "TRUNCATED"
        if r["home_ticker"] not in mk or r["away_ticker"] not in mk:
            r["kalshi"] = "MARKET_MISSING"
            return
        st = int(r["espn_start_ts"])
        lo = st - 25 * 3600
        hi = max(int(C.iso_ts(mk[t]["close_time"])) for t in (r["home_ticker"], r["away_ticker"])) + 3600
        hi = min(hi, st + 8 * 3600)
        for t in (r["home_ticker"], r["away_ticker"]):
            C.kalshi_trades(t, lo, hi)
            C.kalshi_candles(t, lo, st + 3600)
        r["tape"] = "kalshi_public"
        r["tape_window"] = [lo, hi]

    with ThreadPoolExecutor(4) as ex:
        for i, _ in enumerate(ex.map(kalshi_pull, rows)):
            if i % 100 == 0:
                print("kalshi", i, flush=True)
    (C.CACHE / "game_index.json").write_text(json.dumps(rows, indent=0, default=str))
    print("done", len(rows), flush=True)


if __name__ == "__main__":
    main()
