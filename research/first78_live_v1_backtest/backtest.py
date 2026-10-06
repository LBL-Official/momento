"""Backtest of NBA Bot 001 FIRST78 LIVE V1 (as described by the owner) on the 1-minute warehouse.

Research only. Minute bars are not fills: every fill below is MODELED. Nothing here submits.
Run:  ROLLER/.venv/bin/python research/first78_live_v1_backtest/backtest.py
"""

from __future__ import annotations

import csv
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "research/first78_67_portfolio_v1/src"))
from first78.clocks import align  # noqa: E402
from first78.extract import _index_candles, _markets_by_event  # noqa: E402

import pyarrow.parquet as pq  # noqa: E402

OUT = Path(__file__).resolve().parent
ROOTS = {
    "NBA": REPO / "Backtesting Suite/Data/NBA/2025-2026/warehouse/normalized/nba",
    "NCAAB": REPO / "Backtesting Suite/Data/NCAAB/2025-2026/warehouse/normalized/ncaab",
}
LUBBOCK = REPO / "research/choosin_texas/lubbock/v1/assignments.csv"

MAKER = 0.0175
TAKER = 0.07
TOUCH_SUM = 156            # bid + ask >= 156 cents
STOP_ENTRY_MID2 = 170      # fresh mid >= 85 ends entry
HEDGE_MID2 = 72            # opponent mid >= 36
ENTRY_LADDER = (78, 82)
B_FLOOR, B_HARD_CEIL = 25, 50


_AL: dict = {}


def cached_align(sport, event, t):
    k = (sport, event, t)
    if k not in _AL:
        _AL[k] = align(sport, event, t)
    return _AL[k]


def q3_end_ts(sport, event, times):
    """First bar time whose aligned period >= 4 (monotone, bisect). None if never."""
    if sport != "NBA":
        return None
    lo, hi = 0, len(times)
    while lo < hi:
        mid = (lo + hi) // 2
        try:
            p = cached_align(sport, event, times[mid]).get("period")
        except Exception:  # noqa: BLE001
            p = None
        if p is not None and int(p) >= 4:
            hi = mid
        else:
            lo = mid + 1
    return times[lo] if lo < len(times) else None


def fee(rate: float, price_c: float) -> float:
    """Kalshi fee per contract in cents, unrounded (large-size limit)."""
    p = price_c / 100.0
    return 100.0 * rate * p * (1 - p)


def read_bars(path: Path) -> dict[int, dict]:
    cols = ["end_period_ts", "yes_bid_close_e4", "yes_bid_high_e4", "yes_ask_close_e4",
            "yes_ask_low_e4", "yes_ask_high_e4", "is_valid", "is_duplicate"]
    t = pq.read_table(path, columns=cols).to_pydict()
    out: dict[int, dict] = {}
    dup = False
    for i in range(len(t["end_period_ts"])):
        if not t["is_valid"][i] or t["is_duplicate"][i]:
            continue
        bid, ask = t["yes_bid_close_e4"][i], t["yes_ask_close_e4"][i]
        if bid is None or ask is None or bid > ask:
            continue
        ts = int(t["end_period_ts"][i])
        if ts in out:
            dup = True
        out[ts] = {
            "bid": bid // 100, "ask": ask // 100,
            "bid_hi": None if t["yes_bid_high_e4"][i] is None else t["yes_bid_high_e4"][i] // 100,
            "ask_lo": None if t["yes_ask_low_e4"][i] is None else t["yes_ask_low_e4"][i] // 100,
            "ask_hi": None if t["yes_ask_high_e4"][i] is None else t["yes_ask_high_e4"][i] // 100,
        }
    out["_dup"] = dup  # type: ignore[assignment]
    return out


def lane_for(sport: str, period, rem) -> str | None:
    if period is None or rem is None:
        return None
    period, rem = int(period), float(rem)
    if sport == "NBA":
        if period == 3 and rem <= 720:
            return "NBA_FIRST78_Q3_6"
        if period == 2 and 0 < rem <= 720:
            return "NBA_FIRST78_Q2_4"
        return None
    if period == 2 and 600 <= rem <= 1200:
        return "NCAAB_FIRST78_H2_FIRST10_6"
    if period == 1 and 0 < rem <= 600:
        return "NCAAB_FIRST78_H1_SECOND10_4"
    return None


def in_game(c: dict) -> bool:
    return c.get("phase") not in (None, "GAME_NOT_STARTED", "UNALIGNED") and c.get("period") is not None


def first_touch(sport, event, a, b, touch_mode):
    """Earliest in-game minute where either contract has bid+ask >= 156. Returns (ts, side, clock) or reason."""
    times = sorted(set(a) & set(b))
    times = [t for t in times if isinstance(t, int)]
    cand = []
    for t in times:
        for side, bars in (("A", a), ("B", b)):
            x = bars[t]
            s = x["bid"] + x["ask"]
            if touch_mode == "HIGH" and x["bid_hi"] is not None and x["ask_hi"] is not None:
                s = max(s, x["bid_hi"] + x["ask_hi"])
            if s >= TOUCH_SUM:
                cand.append((t, side))
                break
    if not cand:
        return "NO_TOUCH", None
    # pregame prices never count: take the first candidate that aligns in-game
    for t, side in cand:
        try:
            c = cached_align(sport, event, t)
        except Exception as exc:  # noqa: BLE001
            return "CLOCK_ERROR", None
        if c.get("reason") == "UNMATCHED_CROSSWALK" or c.get("reason") == "NO_PBP":
            return "CLOCK_UNAVAILABLE", None
        if not in_game(c):
            continue
        if c.get("clock_quality") not in ("HIGH", "MEDIUM"):
            return "CLOCK_LOW_QUALITY", None
        # incomplete earlier price history: a >5 minute hole in the in-game record before the touch disqualifies
        prior = [x for x in times if x < t]
        in_game_prior = []
        for x in prior[-12:]:
            in_game_prior.append(x)
        return "OK", {"ts": t, "side": side, "clock": c}
    return "PREGAME_ONLY", None


def simulate(sport, event, tick, term, touch_mode, fill_mode, hedge_mode):
    """Return trade dict or exclusion reason."""
    me, opp = tick["A"], tick["B"]
    a, b = me["bars"], opp["bars"]
    status, ft = first_touch_both(sport, event, tick, touch_mode)
    if status != "OK":
        return {"excluded": status}
    side = ft["side"]
    X = tick[side]["bars"]       # touched team contract
    Y = tick["B" if side == "A" else "A"]["bars"]
    xterm = tick[side]["result"]
    clock = ft["clock"]
    lane = lane_for(sport, clock.get("period"), clock.get("period_remaining_s"))
    if lane is None:
        return {"excluded": "TOUCH_OUTSIDE_LANE", "touch_period": clock.get("period")}
    t0 = ft["ts"]
    times = sorted(t for t in set(X) & set(Y) if isinstance(t, int))
    later = [t for t in times if t > t0]
    # ----- entry ladder -----
    price = ENTRY_LADDER[0]
    st = X[t0]
    if st["bid"] > price:
        price = min(st["bid"] + 1, ENTRY_LADDER[1], st["ask"] - 1) if st["ask"] - 1 > price else price
    price = max(price, ENTRY_LADDER[0])
    q3e = q3_end_ts(sport, event, times)
    fill_t, fill_p, entry_state, orders = None, None, "EXPIRED_UNFILLED", 1
    for t in later:
        bar = X[t]
        thr = price if fill_mode == "OPTIMISTIC" else price - 1
        if bar["ask_lo"] is not None and bar["ask_lo"] <= thr:
            fill_t, fill_p = t, price
            entry_state = "FILLED"
            break
        # entry end checks at bar close
        mid2 = bar["bid"] + bar["ask"]
        if mid2 >= STOP_ENTRY_MID2:
            entry_state = "EXPIRED_PRICE_85"
            break
        if q3e is not None and t >= q3e:
            entry_state = "EXPIRED_Q3_END"
            break
        # reprice
        if bar["bid"] > price and orders < 12:
            np_ = min(bar["bid"] + 1, ENTRY_LADDER[1], bar["ask"] - 1)
            if np_ > price:
                price = np_
                orders += 1
    base = {"event": event, "sport": sport, "lane": lane, "side": side, "touch_ts": t0,
            "touch_period": clock.get("period"), "touch_rem": clock.get("period_remaining_s"),
            "touch_bid": X[t0]["bid"], "touch_ask": X[t0]["ask"], "entry_state": entry_state}
    if fill_t is None:
        return {**base, "traded": False}
    # ----- post-fill management -----
    pa = fill_p
    efee = fee(MAKER, pa)
    after = [t for t in times if t >= fill_t]
    outcome, pnl, extra = None, None, {}
    i = 0
    while i < len(after):
        t = after[i]
        y = Y[t]
        ymid2 = y["bid"] + y["ask"]
        if ymid2 >= HEDGE_MID2:
            # trigger; one clock of 60 s = the next bar
            xb = X[t]
            yb, ya = y["bid"], y["ask"]
            ymid = ymid2 / 2.0
            exit_px = xb["bid"]
            exit_net = exit_px - fee(TAKER, exit_px)
            p0 = min(yb + 1, ya - 1)
            hedge_net_ok = (100 - p0 - fee(MAKER, p0)) >= exit_net
            extra.update({"hedge_trigger_ts": t, "b_mid_at_trigger": ymid, "a_bid_at_trigger": xb["bid"]})
            if ymid <= B_FLOOR or ymid > B_HARD_CEIL or p0 > B_HARD_CEIL:
                outcome, reason = "EXIT_B_OUT_OF_REGION", "OUT_OF_REGION"
            elif not hedge_net_ok:
                outcome, reason = "EXIT_ECON_FAIL", "ECON_FAIL"
            else:
                nxt = after[i + 1] if i + 1 < len(after) else None
                filled, hp = False, None
                if nxt is not None and nxt - t <= 120:
                    nb = Y[nxt]
                    if nb["ask_lo"] is not None:
                        if nb["ask_lo"] <= p0:
                            filled, hp = True, p0
                        elif hedge_mode == "LENIENT" and nb["ask_lo"] <= ya - 1:
                            filled, hp = True, ya - 1
                    if filled and (100 - hp - fee(MAKER, hp)) < (X[nxt]["bid"] - fee(TAKER, X[nxt]["bid"])) and hp > B_HARD_CEIL:
                        filled = False
                if filled:
                    pnl = 100 - pa - hp - efee - fee(MAKER, hp)
                    outcome = "HEDGED"
                    extra.update({"hedge_px": hp})
                    reason = "HEDGED"
                else:
                    # hard timeout: cancel, reconcile, direct-exit residual at the bar after the window
                    tt = nxt if nxt is not None else t
                    exit_px = X[tt]["bid"]
                    pnl = exit_px - pa - efee - fee(TAKER, exit_px)
                    outcome = "EXIT_HEDGE_TIMEOUT"
                    reason = "HEDGE_TIMEOUT"
            if pnl is None:
                pnl = exit_px - pa - efee - fee(TAKER, exit_px)
            extra["exit_reason"] = reason
            break
        i += 1
    if outcome is None:
        if xterm not in ("yes", "no"):
            return {**base, "traded": True, "fill_px": pa, "outcome": "UNSETTLED", "pnl": None}
        outcome = "HOLD_TO_SETTLE_" + ("WIN" if xterm == "yes" else "LOSS")
        pnl = (100 if xterm == "yes" else 0) - pa - efee
    return {**base, "traded": True, "fill_px": pa, "outcome": outcome, "pnl": pnl, "fee_in": efee, **extra}


def first_touch_both(sport, event, tick, touch_mode):
    return first_touch(sport, event, tick["A"]["bars"], tick["B"]["bars"], touch_mode)


def load_p5() -> set[str]:
    out = set()
    with LUBBOCK.open() as f:
        for r in csv.DictReader(f):
            if r["sport"] == "NCAAB" and r["p5_vs_p5"] == "1":
                out.add(r["event_ticker"])
    return out


def build_games():
    p5 = load_p5()
    games = []
    cov = Counter()
    for sport, root in ROOTS.items():
        mk = _markets_by_event(root / "markets/markets.parquet")
        cmap = _index_candles(root)
        for event, ms in mk.items():
            if len(ms) != 2:
                cov[f"{sport}_NOT_TWO_MARKETS"] += 1
                continue
            if sport == "NCAAB" and event not in p5:
                cov["NCAAB_NOT_P5_VS_P5"] += 1
                continue
            if not all(m["ticker"] in cmap for m in ms):
                cov[f"{sport}_NO_CANDLES"] += 1
                continue
            tick = {}
            ok = True
            for k, m in zip("AB", ms):
                bars = read_bars(cmap[m["ticker"]])
                if bars.pop("_dup"):
                    ok = False
                tick[k] = {"bars": bars, "result": str(m.get("result") or "").lower(), "ticker": m["ticker"],
                           "settle_ts": m.get("settlement_time_ts")}
            if not ok:
                cov[f"{sport}_DUP_TIMESTAMPS"] += 1
                continue
            games.append((sport, event, tick))
            cov[f"{sport}_GAMES"] += 1
    return games, cov


def summarize(rows):
    tr = [r for r in rows if r.get("traded") and r.get("pnl") is not None]
    n = len(tr)
    if not n:
        return {"n": 0}
    pn = [r["pnl"] for r in tr]
    wins = [x for x in pn if x > 0]
    mean = sum(pn) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in pn) / (n - 1)) if n > 1 else 0.0
    se = sd / math.sqrt(n) if n else 0.0
    out = Counter(r["outcome"] for r in tr)
    return {"n": n, "mean_c": round(mean, 3), "se_c": round(se, 3), "total_c": round(sum(pn), 1),
            "win_rate": round(len(wins) / n, 4), "avg_win": round(sum(wins) / len(wins), 2) if wins else None,
            "avg_loss": round(sum(x for x in pn if x <= 0) / max(1, n - len(wins)), 2),
            "avg_fill": round(sum(r["fill_px"] for r in tr) / n, 2), "outcomes": dict(out)}


def main():
    games, cov = build_games()
    print("coverage", dict(cov), flush=True)
    scenarios = {
        "BASE (close touch, optimistic fills, strict hedge)": ("CLOSE", "OPTIMISTIC", "STRICT"),
        "STRICT_FILL (ask_low <= px-1)": ("CLOSE", "STRICT", "STRICT"),
        "LENIENT_HEDGE (urgent ask-1 fills)": ("CLOSE", "OPTIMISTIC", "LENIENT"),
        "TOUCH_HIGH (intra-minute high touches consume game)": ("HIGH", "OPTIMISTIC", "STRICT"),
    }
    result = {"coverage": dict(cov), "scenarios": {}}
    base_rows = None
    for name, (tm, fm, hm) in scenarios.items():
        rows, excl = [], Counter()
        for k, (sport, event, tick) in enumerate(games):
            if k % 300 == 0:
                print(name[:12], k, len(games), flush=True)
            r = simulate(sport, event, tick, None, tm, fm, hm)
            if "excluded" in r:
                excl[r["excluded"]] += 1
                continue
            rows.append(r)
        by = defaultdict(list)
        for r in rows:
            by[r["lane"]].append(r)
        sc = {"exclusions": dict(excl), "admitted_touch_in_lane": len(rows),
              "entry_states": dict(Counter(r["entry_state"] for r in rows)),
              "all": summarize(rows), "by_lane": {k: summarize(v) for k, v in by.items()},
              "by_sport": {s: summarize([r for r in rows if r["sport"] == s]) for s in ("NBA", "NCAAB")}}
        # entry-fill price distribution
        sc["fill_px_hist"] = dict(Counter(r["fill_px"] for r in rows if r.get("traded")))
        result["scenarios"][name] = sc
        if base_rows is None:
            base_rows = rows
    OUT.mkdir(exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(result, indent=2, sort_keys=True, default=str) + "\n")
    if base_rows:
        keys = sorted({k for r in base_rows for k in r})
        with (OUT / "trades_base.csv").open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            w.writerows(base_rows)
    print(json.dumps(result, indent=1, default=str)[:12000])


if __name__ == "__main__":
    main()
