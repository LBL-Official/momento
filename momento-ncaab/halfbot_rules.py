"""Frozen rules of the halftime pace-gap trade (research/ncaab_pace_gap_reversion/PROTOCOL.md Part B + FORWARD_PROTOCOL.md). Pure functions, no I/O.
Used by halfbot.py (DEMO exchange only). Changing any constant starts a new forward test."""
from __future__ import annotations
import math

GAP_MIN = 0.50                 # halftime pace gap that makes a window eligible
DWELL_S = 120.0                # first halftime receipt must persist this long (score unchanged) before the decision
QTY = 100                      # contracts per entry
ENTRY_TTL_S = 300              # resting NO bid lives this long
TP_C = 20                      # maker sell at entry + 20c, no stop (the 10c stop destroyed the in-sample result)
TIME_STOP_MIN = 32.0           # game minute: pull the offer and sell at the bid (taker, IOC)
NO_MID_LO, NO_MID_HI, MAX_SPREAD = 0.40, 0.60, 0.08
MAX_CONCURRENT, MAX_ENTRIES_PER_DAY = 3, 10

def implied_total(rungs):
    """50% crossing of the YES-mid curve. rungs: [{strike, yes_bid, yes_ask}] two-sided with spread <= 15c (no per-rung age filter: the quote is a ~2 s poll)."""
    pts = sorted((r["strike"], (r["yes_bid"] + r["yes_ask"]) / 2) for r in rungs
                 if r.get("yes_bid") is not None and r.get("yes_ask") is not None and r["yes_bid"] > 0 and r["yes_ask"] < 1 and r["yes_ask"] > r["yes_bid"] and r["yes_ask"] - r["yes_bid"] <= 0.15)
    if len(pts) < 3: return None
    for (k1, p1), (k2, p2) in zip(pts, pts[1:]):
        if p1 >= 0.5 >= p2 and p1 != p2: return k1 + (k2 - k1) * (p1 - 0.5) / (p1 - p2)
    return None

def pace_gap(I, S, e):
    """[(I - S)/(40 - e)] / (S/e) - 1; at halftime e = 20."""
    if I is None or S is None or S <= 0 or e < 3 or e >= 40: return None
    return ((I - S) / (40 - e)) / (S / e) - 1

def choose_entry(rungs):
    """Strike with NO mid closest to 50c inside [40, 60], spread <= 8c, NO bid > 0. Returns {ticker, strike, bid_c, ask_c} or None. NO bid = 1 - YES ask."""
    best = None
    for r in rungs:
        yb, ya = r.get("yes_bid"), r.get("yes_ask")
        if yb is None or ya is None or not (yb > 0 and ya < 1 and ya > yb): continue
        nb, nm, sp = 1 - ya, 1 - (yb + ya) / 2, ya - yb
        if nb <= 0 or sp > MAX_SPREAD + 1e-9 or not (NO_MID_LO <= nm <= NO_MID_HI): continue
        key = (abs(nm - 0.5), r["strike"])
        if best is None or key < best[0]: best = (key, {"ticker": r["ticker"], "strike": r["strike"], "bid_c": round(nb * 100), "ask_c": round((1 - yb) * 100)})
    return best[1] if best else None

def target_price_c(entry_c: int):
    t = entry_c + TP_C
    return t if t <= 98 else None

def game_minute(period, clock_s):
    """Regulation game minute from ESPN period and seconds left in the period."""
    if not period or period < 1: return None
    if period == 1: return 20.0 - clock_s / 60.0
    if period == 2: return 40.0 - clock_s / 60.0
    return 40.0 + (5.0 - clock_s / 60.0) + 5.0 * (period - 3)

def pnl_usd(entry_px, qty, exit_px, exit_kind, fees):
    """Net dollars for qty contracts bought at entry_px, exited at exit_px (cents/100) or settled ('settle_win' / 'settle_lose'); fees in dollars."""
    proceeds = {"settle_win": 1.0, "settle_lose": 0.0}.get(exit_kind, exit_px)
    return qty * (proceeds - entry_px) - fees
