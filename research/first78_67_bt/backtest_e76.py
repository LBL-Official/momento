"""FIRST78_67 (nba-001-v1 shadow policy) backtest on the Momento NBA warehouse.

Rules ported bar-for-bar from ROLLER/roller/choosin_texas/first78/eligibility.py and
strategies/nba/src/{signal,bars,slice}.rs:
  quality bar  : bid & ask present, bid<=ask, spread<=10c, volume>0 or an earlier quality bar
  entry        : contract-wise first quality bid-close up-cross of 78 (prior quality close <78);
                 first quality close >=78 => UNPROVEN_FIRST (contract dead); terminal after first cross
  window       : game period 2 or 3 at the signal minute, clock != 00:00
  top-out      : skip if signal bid close >=85 or ask close >=85
  one per game : earliest eligible contract (ties: ticker)
  stop         : first later quality bid close <=67; exit at that close (gaps are not filled at 67)
  else         : hold to settlement (100 / 0)
Candle path is NOT a fill. Two accounting layers are reported:
  ASSUMED  : buy 78, stop sold at 67 (the first78_67_portfolio_v1 convention)
  OBSERVED : buy at signal bid close, stop sold at the stop bar's bid close
Fee: 0.0175 * p * (1-p) dollars per contract per matched order (raw, no cent ceiling), none at settlement.
Game state at a candle close = last play-by-play action with timeActual <= end_period_ts.
"""
from __future__ import annotations

import glob
import json
import os
from datetime import datetime, timezone

import pandas as pd

ROOT = "/Users/user/Desktop/Momento/Backtesting Suite/Data/NBA/2025-2026/warehouse"
NORM = f"{ROOT}/normalized/nba"
PBP_LIVE = f"{ROOT}/raw/nba_stats/pbp_live"
OUT = os.path.dirname(os.path.abspath(__file__))

ENTRY, STOP, TOP_OUT, MAX_SPREAD = 76, 67, 85, 10
COEF = 0.0175
OOS_START = "2026-02-01"  # fixed before any return was computed


def fee_cents(p_cents: float) -> float:
    p = p_cents / 100.0
    return COEF * p * (1 - p) * 100.0


def parse_clock(c: str) -> float:
    # "PT11M23.00S"
    c = c[2:]
    m, s = c.split("M")
    return int(m) * 60 + float(s.rstrip("S"))


def load_pbp(nba_id: str):
    f = f"{PBP_LIVE}/{nba_id}.json"
    if not os.path.exists(f):
        return None
    acts = json.load(open(f))["game"]["actions"]
    rows = []
    for a in acts:
        ta = a.get("timeActual")
        if not ta or "period" not in a or "clock" not in a:
            continue
        ts = datetime.fromisoformat(ta.replace("Z", "+00:00")).timestamp()
        try:
            rows.append((ts, int(a["period"]), parse_clock(a["clock"]), int(a["scoreHome"]), int(a["scoreAway"]),
                         a.get("actionType")))
        except (ValueError, KeyError):
            continue
    if not rows:
        return None
    rows.sort(key=lambda r: r[0])
    return pd.DataFrame(rows, columns=["ts", "period", "rem", "sh", "sa", "atype"])


def state_at(pbp: pd.DataFrame, ts: int):
    i = pbp.ts.searchsorted(ts, side="right") - 1
    if i < 0:
        return None
    r = pbp.iloc[i]
    return r, ts - r.ts


def quality(bid, ask, vol, had):
    if bid is None or ask is None or bid > ask or ask - bid > MAX_SPREAD:
        return False
    return True if vol > 0 else had


def prep_bars(path: str) -> pd.DataFrame:
    c = pd.read_parquet(path)
    c = c[c.is_valid & ~c.is_duplicate].sort_values("end_period_ts")
    return c


def scan_contract(c: pd.DataFrame):
    """Return dict(status, cross_idx, quality list)."""
    had = False
    seen_below = False
    q = []
    cross = None
    status = "NO_CROSS"
    for r in c.itertuples():
        bid = r.yes_bid_close_e4 // 100 if r.yes_bid_close_e4 is not None else None
        ask = r.yes_ask_close_e4 // 100 if r.yes_ask_close_e4 is not None else None
        if not quality(bid, ask, r.volume_hundredths, had):
            continue
        first = not had
        had = True
        q.append((r.end_period_ts, bid, ask, r.yes_bid_low_e4 // 100))
        if cross is not None or status == "UNPROVEN_FIRST":
            continue
        if first and bid >= ENTRY:
            status = "UNPROVEN_FIRST"
        elif bid < ENTRY:
            seen_below = True
        elif seen_below:
            cross = len(q) - 1
            status = "CROSSED"
    if not q:
        status = "NO_QUALITY_BARS"
    return status, cross, q


def main():
    games = pd.read_parquet(f"{NORM}/games/nba_games.parquet")
    mk = pd.read_parquet(f"{NORM}/markets/markets.parquet").set_index("ticker")
    xw = {x["event_id"]: x for x in json.load(open(f"{NORM}/pbp/game_crosswalk.json"))}
    cand_files = {}
    for f in glob.glob(f"{NORM}/candles_1m/*/*.parquet"):
        cand_files[os.path.basename(f)[:-8]] = f

    games = games[games.season_phase != "PRESEASON"].sort_values("game_date")
    trades, skips = [], []
    for g in games.itertuples():
        x = xw.get(g.event_id)
        tick = [t for t in g.market_tickers.split(",")]
        if not x or x.get("match_status") != "MATCHED":
            skips.append((g.event_id, "NO_PBP_MATCH"))
            continue
        pbp = load_pbp(x["nba_game_id"])
        if pbp is None:
            skips.append((g.event_id, "NO_PBP_CLOCK"))
            continue
        home_code = g.home_team_code
        cands = []  # eligible crossings
        for t in tick:
            if t not in cand_files:
                continue
            status, ci, q = scan_contract(prep_bars(cand_files[t]))
            if status != "CROSSED":
                skips.append((t, status))
                continue
            ts, bid, ask, low = q[ci]
            st = state_at(pbp, ts)
            if st is None:
                skips.append((t, "NO_STATE_AT_SIGNAL"))
                continue
            r, lag = st
            if lag > 600:
                skips.append((t, "PBP_STALE"))
                continue
            period, rem = int(r.period), float(r.rem)
            if period not in (2, 3) or rem <= 0:
                skips.append((t, f"OUT_OF_WINDOW_P{period}"))
                continue
            if bid >= TOP_OUT or ask >= TOP_OUT:
                skips.append((t, "TOP_OUT"))
                continue
            team = t.rsplit("-", 1)[1]
            is_home = team == home_code
            diff = (r.sh - r.sa) if is_home else (r.sa - r.sh)
            cands.append(dict(ticker=t, ts=ts, bid=bid, ask=ask, low=low, q=q, ci=ci, period=period, rem=rem,
                              diff=int(diff), is_home=is_home, lag=lag, sh=int(r.sh), sa=int(r.sa)))
        if not cands:
            continue
        c = sorted(cands, key=lambda d: (d["ts"], d["ticker"]))[0]
        # stop scan: quality bars strictly after the entry minute
        stop = None
        for ts, bid, ask, low in c["q"][c["ci"] + 1:]:
            if bid <= STOP:
                stop = (ts, bid)
                break
        payout = float(mk.loc[c["ticker"], "settlement_value_e4"]) / 100.0  # cents
        won_game = payout > 0
        e_obs = c["bid"]
        f_in_a, f_in_o = fee_cents(ENTRY), fee_cents(e_obs)
        if stop:
            exit_obs, exit_a = stop[1], STOP
            net_a = exit_a - ENTRY - f_in_a - fee_cents(exit_a)
            net_o = exit_obs - e_obs - f_in_o - fee_cents(exit_obs)
            outcome = "STOP"
        else:
            net_a = payout - ENTRY - f_in_a
            net_o = payout - e_obs - f_in_o
            outcome = "HOLD_WIN" if won_game else "HOLD_LOSS"
        trades.append(dict(
            event_id=g.event_id, game_date=g.game_date, phase=g.season_phase, ticker=c["ticker"],
            nba_game_id=x["nba_game_id"], signal_ts=c["ts"],
            signal_utc=datetime.fromtimestamp(c["ts"], timezone.utc).isoformat(),
            period=c["period"], clock_rem_s=c["rem"], pbp_lag_s=c["lag"], is_home=c["is_home"],
            score_home=c["sh"], score_away=c["sa"], diff_at_entry=c["diff"],
            entry_bid=e_obs, entry_ask=c["ask"], intrabar_ambiguity=c["low"] <= STOP,
            outcome=outcome, stop_ts=stop[0] if stop else None, stop_close=stop[1] if stop else None,
            stop_minutes_after=(stop[0] - c["ts"]) / 60 if stop else None,
            team_won_game=won_game, settle_cents=payout,
            net_assumed_c=net_a, net_observed_c=net_o,
            cost_assumed_c=ENTRY + f_in_a, cost_observed_c=e_obs + f_in_o,
            sample="OOS" if g.game_date >= OOS_START else "RESEARCH",
        ))
    df = pd.DataFrame(trades)
    df.to_csv(f"{OUT}/trades_e76.csv", index=False)
    sk = pd.DataFrame(skips, columns=["key", "reason"])
    sk.to_csv(f"{OUT}/skips_e76.csv", index=False)
    print(len(df), "trades;", df["sample"].value_counts().to_dict())
    print(sk.reason.value_counts().to_dict())


if __name__ == "__main__":
    main()
