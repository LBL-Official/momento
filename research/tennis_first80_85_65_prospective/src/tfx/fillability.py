"""PRE-ENTRY-ONLY fillability evidence (FILL-CONDITIONING BIAS AUDIT, PREREGISTRATION amendment 6).

THE RULE THIS MODULE EXISTS TO ENFORCE: a fillability classification may use ONLY information available at or before the trigger
(the moment the first 79 midpoint is observed). It must never become more likely to say "fillable" because the market LATER fell
back through 80, hit a stop, printed at 80, or made a future low. Everything that happens after the trigger is either an actual
(shadow-engine) fill, which is decided causally in ``lifecycle.py``, or an outcome, which is never an input here.

Feature table (name | timestamp | available at/before entry?). Every feature below is YES; the audit test
(``tests/test_fill_audit.py``) proves it by appending different futures to an identical prefix and asserting identical output.

  history_s               time since the first retained midpoint (<= 300 s)     <= trigger   YES
  t_since_le{75,77,78}_s  seconds since the midpoint was last <= 75 / 77 / 78   <= trigger   YES   (up-velocity: small = jump)
  n_quote_updates_{5,10,30}s  top-of-book changes in the window before trigger  <= trigger   YES
  spread_c                best ask - best bid at the trigger                    = trigger    YES
  bid_depth_best / bid79 / bid80 / ask_depth3  displayed quantity at trigger    = trigger    YES
  sell_through_30s        taker SELL prints at <= 80c in the 30 s before        <= trigger   YES   (flow that could hit a bid)
  buy_30s                 taker BUY prints in the 30 s before                   <= trigger   YES
  --- NOT used, by rule ---
  later decline back through 80, eventual stop, future low, future candles, any print after the trigger, the structural label.

The V1 classifier below is fixed a priori (no outcome existed when it was written) and is validated, never fitted, against ACTUAL
shadow fills (``aggregate.pre_entry_calibration``).
"""
from __future__ import annotations

from collections import deque

from . import config as C

NS = C.NS_PER_S
HIST_CAP_S = 300.0
HIST_MIN_S = 30.0
HIGH_MAX_SPREAD_C = 2.0
HIGH_MIN_T_SINCE_LE77_S = 15.0
HIGH_MIN_SELL_THROUGH_FRAC = 0.5          # of the requested size, in the 30 s before the trigger

HIGH, LOW, INDETERMINATE = "PRE_ENTRY_HIGH_CONFIDENCE_FILLABLE", "PRE_ENTRY_LOW_CONFIDENCE", "INDETERMINATE"


def pre_entry_features(t: int, mid_hist, micro_buf, *, spread_c, bid_depth_best_h, bid79_h, bid80_h, ask_depth3_h,
                       requested_h: int) -> dict:
    """``mid_hist``: iterable of (t_ns, mid2) with t_ns <= t; ``micro_buf``: iterable of micro records (t, kind, a, b, c, d) with
    t_ns <= t (kinds 'Q' quote change, 'T' trade(taker, price_e4, count_h))."""
    hist = [(ts, m) for ts, m in mid_hist if ts <= t and ts >= t - int(HIST_CAP_S * NS)]
    f: dict = {"history_s": ((t - hist[0][0]) / NS) if hist else 0.0}
    for lvl in (75, 77, 78):
        thr = 2 * C.c2e4(lvl)
        last = next((ts for ts, m in reversed(hist) if m <= thr), None)
        f[f"t_since_le{lvl}_s"] = ((t - last) / NS) if last is not None else HIST_CAP_S
        f[f"t_since_le{lvl}_censored"] = last is None
    q = [r for r in micro_buf if r[0] <= t]
    for w in (5, 10, 30):
        f[f"n_quote_updates_{w}s"] = sum(1 for r in q if r[1] == "Q" and r[0] > t - w * NS)
    sells = [r for r in q if r[1] == "T" and r[0] > t - 30 * NS and r[2] == "no" and r[3] <= C.ENTRY_E4_MAX]
    buys = [r for r in q if r[1] == "T" and r[0] > t - 30 * NS and r[2] == "yes"]
    f["sell_through_30s_h"] = sum(r[4] for r in sells)
    f["buy_30s_h"] = sum(r[4] for r in buys)
    f["n_prints_30s"] = sum(1 for r in q if r[1] == "T" and r[0] > t - 30 * NS)
    f.update({"spread_c": spread_c, "bid_depth_best_h": bid_depth_best_h, "bid79_h": bid79_h, "bid80_h": bid80_h,
              "ask_depth3_h": ask_depth3_h, "requested_h": requested_h})
    return f


def classify_pre_entry(f: dict) -> str:
    if f.get("spread_c") is None or f.get("history_s", 0.0) < HIST_MIN_S:
        return INDETERMINATE
    if (f["spread_c"] <= HIGH_MAX_SPREAD_C and f["t_since_le77_s"] >= HIGH_MIN_T_SINCE_LE77_S
            and f["sell_through_30s_h"] >= HIGH_MIN_SELL_THROUGH_FRAC * f["requested_h"]):
        return HIGH
    return LOW


FEATURE_TABLE = (
    ("history_s", "<= trigger", True), ("t_since_le{75,77,78}_s (up-velocity)", "<= trigger", True),
    ("n_quote_updates_{5,10,30}s", "<= trigger", True), ("spread_c", "= trigger", True),
    ("bid_depth_best / bid79 / bid80 / ask_depth3", "= trigger", True), ("sell_through_30s (taker sells at <= 80c)", "<= trigger", True),
    ("buy_30s", "<= trigger", True), ("order resting? (shadow order live time)", "trigger + submit latency (decided at trigger)", True),
    ("queue ahead at activation", "order live time (book at that instant)", True),
    ("actual / shadow fill print", "after entry: this IS the fill (causal; the exchange-ack analogue)", True),
    ("later decline back through 80", "after entry", False), ("eventual stop / target", "after entry", False),
    ("future low / future candles", "after entry", False), ("prints at 80 AFTER the trigger (as evidence of fillability)", "after entry", False),
)
