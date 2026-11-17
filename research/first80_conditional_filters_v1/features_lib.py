"""Feature definitions F1-F16 (PREREG.md table), measured at an instant t with information available at t only.

Shared by build_features.py (replay signals) and build_live.py (live trades, t = opened_ms).
Missing values stay NaN (their own bucket, never imputed).
"""
from __future__ import annotations

import gzip
import json
import math
import re

import numpy as np
import pandas as pd

import v7common as C

REG_S = 2880.0


# ---------------------------------------------------------------- pregame line (spread / total)
def _num(x):
    try:
        return float(str(x).replace("+", ""))
    except (TypeError, ValueError):
        return None


def _parse_details(details: str):
    """'ATL -9.5' -> ('ATL', -9.5); 'EVEN'/'PK' -> (None, 0.0)."""
    if not details:
        return None, None
    d = details.strip()
    if d.upper() in ("EVEN", "PK", "PICK", "PICKEM"):
        return None, 0.0
    m = re.match(r"^([A-Z]{2,4})\s+([+-]?\d+(?:\.\d+)?)$", d)
    if not m:
        return None, None
    return C.e2k(m.group(1)), float(m.group(2))


def _line_from_item(it, team_code, team_is_home):
    """Signed point spread of the team (negative = favoured) and the total, from one provider item."""
    fav, val = _parse_details(it.get("details"))
    spread = None
    if val is not None:
        if fav is None:
            spread = 0.0
        else:
            spread = val if fav == team_code else -val
    if spread is None:
        side = (it.get("homeTeamOdds") if team_is_home else it.get("awayTeamOdds")) or {}
        for k in ("close", "current"):
            ps = ((side.get(k) or {}).get("pointSpread") or {}).get("american")
            if _num(ps) is not None:
                spread = _num(ps)
                break
    total = None
    for k in ("close", "current"):
        t = (((it.get(k) or {}).get("total")) or {}).get("american")
        if _num(t) is not None:
            total = _num(t)
            break
    if total is None:
        total = _num(it.get("overUnder"))
    return spread, total


def pregame_line(espn_id, team_code, team_is_home):
    """Prereg source first: ESPN summary pickcenter; then ESPN core API odds (recorded deviation). Live-odds providers
    (in-play lines) are never used. Returns (spread_team, total, source)."""
    if not espn_id:
        return None, None, None
    sm = C.espn_summary(espn_id)
    for src, items in (("summary_pickcenter", sm.get("pickcenter") or []), ("summary_odds", sm.get("odds") or [])):
        for it in items:
            name = ((it.get("provider") or {}).get("name") or "").lower()
            if "live" in name:
                continue
            sp, tot = _line_from_item(it, team_code, team_is_home)
            if sp is not None or tot is not None:
                return sp, tot, src
    o = C.espn_odds(espn_id)
    for it in o.get("items", []) if isinstance(o, dict) else []:
        name = ((it.get("provider") or {}).get("name") or "").lower()
        if "live" in name:
            continue
        sp, tot = _line_from_item(it, team_code, team_is_home)
        if sp is not None or tot is not None:
            return sp, tot, "core_odds"
    return None, None, None


# ---------------------------------------------------------------- tip-off price
def _wh_candles(path):
    d = pd.read_parquet(path, columns=["end_period_ts", "yes_bid_close_e4", "yes_ask_close_e4", "price_close_e4", "is_valid", "is_duplicate"])
    d = d[d.is_valid & ~d.is_duplicate].sort_values("end_period_ts")
    return d.end_period_ts.values.astype(float), d.yes_bid_close_e4.values / 100.0, d.yes_ask_close_e4.values / 100.0, d.price_close_e4.values / 100.0


def _api_candles(ticker):
    p = C.CACHE / "kalshi/candles" / f"{ticker}.json.gz"
    if not p.is_file():
        return None
    with gzip.open(p, "rt") as f:
        cs = json.load(f).get("candlesticks", [])

    def g(c, k, f):
        v = (c.get(k) or {}).get(f)
        return float(v) * 100 if v not in (None, "") else np.nan

    ts = np.array([float(c["end_period_ts"]) for c in cs])
    o = np.argsort(ts, kind="stable")
    bid = np.array([g(c, "yes_bid", "close_dollars") for c in cs])
    ask = np.array([g(c, "yes_ask", "close_dollars") for c in cs])
    pc = np.array([g(c, "price", "close_dollars") for c in cs])
    return ts[o], bid[o], ask[o], pc[o]


def candles_for(ticker, wh_path=None):
    if wh_path is not None and wh_path.is_file():
        return _wh_candles(wh_path)
    return _api_candles(ticker)


def open_price(tape, tip, candles):
    """F1: last print before the ESPN tip if one is within the last 30 min; else the 1-min candle close at the tip
    (last candle ending at or before the tip: traded close if the candle traded, else bid/ask close mid)."""
    ts, px = tape[0], tape[1]
    i = np.searchsorted(ts, tip, side="left") - 1
    if i >= 0 and ts[i] >= tip - 1800:
        return float(px[i]), "last_print"
    if candles is None:
        return np.nan, None
    cts, bid, ask, pc = candles
    j = np.searchsorted(cts, tip, side="right") - 1
    if j < 0:
        return np.nan, None
    if not np.isnan(pc[j]):
        return float(pc[j]), "candle_price_close"
    if 1 <= bid[j] and ask[j] <= 99 and bid[j] <= ask[j]:
        return float((bid[j] + ask[j]) / 2), "candle_mid"
    return np.nan, "candle_invalid_book"


# ---------------------------------------------------------------- tape-path features
def last_price_at(tape, t):
    ts, px = tape[0], tape[1]
    i = np.searchsorted(ts, t, side="right") - 1
    return float(px[i]) if i >= 0 else np.nan


def last_buy_at(tape, t):
    ts, px, buy = tape[0], tape[1], tape[2]
    i = np.searchsorted(ts, t, side="right") - 1
    while i >= 0 and not buy[i]:
        i -= 1
    return (float(px[i]), float(ts[i])) if i >= 0 else (np.nan, np.nan)


def path_features(tape, t):
    ts, px = tape[0], tape[1]
    n = np.searchsorted(ts, t, side="right")
    out = {}
    le70 = np.nonzero(px[:n] <= 70)[0]
    out["F13_min_since_le70"] = float((t - ts[le70[-1]]) / 60.0) if len(le70) else np.nan
    grid = t - 600 + 60 * np.arange(11)
    vals = np.array([last_price_at(tape, g) for g in grid])
    vals = vals[~np.isnan(vals)]
    out["F14_vol_1m_std"] = float(np.std(np.diff(vals))) if len(vals) >= 3 else np.nan
    a = np.searchsorted(ts, t - 900, side="left")
    seg = list(px[a:n])
    lvl = last_price_at(tape, t - 900)
    if not np.isnan(lvl):
        seg.append(lvl)
    out["F15_swing_15m"] = float(max(seg) - min(seg)) if seg else np.nan
    return out


# ---------------------------------------------------------------- game-state features (ESPN plays known at t)
def state_features(eg: C.EspnGame, t, team_is_home, spread_team, total):
    i = eg.idx_at(t)
    out = {}
    if i < 0:
        return out
    k, o = (0, 1) if team_is_home else (1, 0)
    hs, as_ = int(eg.hs[i]), int(eg.as_[i])
    p, rem = int(eg.per[i]), float(eg.rem[i])
    margin = (hs - as_) if team_is_home else (as_ - hs)
    secs_left = (4 - p) * 720 + rem if p <= 4 else 0.0
    elapsed = REG_S - secs_left
    frac = elapsed / REG_S
    out.update({"state_period": p, "state_clock_rem": rem, "state_lag_s": float(t - eg.avail[i]),
                "F3_margin": float(margin), "F4_secs_left": float(secs_left),
                "F5_lead_vs_time": margin / math.sqrt(secs_left / 60.0 + 1.0),
                "F7_total_pts": float(hs + as_)})
    fga, fta, oreb, tov = eg.c_fga[i].sum(), eg.c_fta[i].sum(), eg.c_oreb[i].sum(), eg.c_tov[i].sum()
    if elapsed > 0 and fga > 0:
        poss = fga + 0.44 * fta - oreb + tov
        out["F8_pace"] = float(poss / 2.0 * 48.0 * 60.0 / elapsed)
        out["F8_method"] = "possessions"
        out["poss_both"] = float(poss)
    elif elapsed > 0:
        out["F8_pace"] = float((hs + as_) / (elapsed / 60.0))
        out["F8_method"] = "points_per_min"
    out["F9_spread_dev"] = float(margin - (-spread_team) * frac) if spread_team is not None else np.nan
    out["F10_total_dev"] = float((hs + as_) - total * frac) if total is not None else np.nan
    m3t, m3o = int(eg.c_fg3m[i][k]), int(eg.c_fg3m[i][o])
    a3t, a3o = int(eg.c_fg3a[i][k]), int(eg.c_fg3a[i][o])
    out["F11a_3pm_diff"] = float(m3t - m3o)
    out["F11b_3pct_diff"] = float(100.0 * (m3t / a3t - m3o / a3o)) if a3t > 0 and a3o > 0 else np.nan
    out["F12_reb_diff"] = float(int(eg.c_reb[i][k]) - int(eg.c_reb[i][o]))
    out["F16_lead_changes"] = float(eg.c_lc[i])
    out.update({"fg3m_team": m3t, "fg3a_team": a3t, "fg3m_opp": m3o, "fg3a_opp": a3o})
    return out
