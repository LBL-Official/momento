#!/usr/bin/env python3
"""2025 vs 2026 NBA preseason: macro path comparison from ARCHIVED data, one code path for both seasons.

Kept separate from any regular-season inference. Macro metrics (touch frequency, lane distribution, hold
win rate, spread, volume, price trajectory, time-to-90, post-touch drawdown, settlement) are computed from
1-minute candles + ESPN plays for BOTH seasons. Microstructure metrics (depth, queue, sub-minute dynamics)
exist ONLY for games captured live in 2026-27; 2025 has no order-book history, so there is nothing to
compare them with and none is invented.

    ROLLER/.venv/bin/python research/live_microstructure_2026_27/compare_2025_2026.py
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import statistics as st
import sys
from bisect import bisect_right
from pathlib import Path

import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import retain_preseason_2025 as R25  # noqa: E402  (plays loader, lane, constants)

T = 80
MAX_SPREAD = 10
FEE_80 = R25.FEE_80
TRAJ_MINUTES = (0, 30, 60, 90, 120)


def fisher_two_sided(a: int, b: int, c: int, d: int) -> float:
    """Two-sided Fisher exact p for [[a, b], [c, d]] (stdlib only)."""
    n, r1, c1 = a + b + c + d, a + b, a + c

    def pmf(x):
        return math.comb(r1, x) * math.comb(n - r1, c1 - x) / math.comb(n, c1)
    p0 = pmf(a)
    lo, hi = max(0, c1 - (n - r1)), min(r1, c1)
    return min(1.0, sum(pmf(x) for x in range(lo, hi + 1) if pmf(x) <= p0 * (1 + 1e-9)))


def read_rows(path: Path, cols: dict[str, str]) -> list[dict]:
    names = pq.read_schema(path).names
    use = {k: v for k, v in cols.items() if v in names}
    return [{k: r[v] for k, v in use.items()} for r in pq.read_table(path, columns=list(use.values())).to_pylist()]


def bars_2025(dst: Path, ticker: str) -> list[dict]:
    files = sorted((dst / "candles_1m").rglob(f"{ticker}.parquet"))
    if not files:
        return []
    rows = read_rows(files[0], {"ts": "end_period_ts", "bid": "yes_bid_close_e4", "ask": "yes_ask_close_e4",
                                "vol": "volume_hundredths", "valid": "is_valid", "dup": "is_duplicate"})
    return [r for r in rows if r.get("valid", True) and not r.get("dup", False)]


def bars_2026(gdir: Path, ticker: str) -> list[dict]:
    p = gdir / "venue" / "venue_candles_1m.parquet"
    if not p.exists():
        return []
    rows = read_rows(p, {"ts": "period_end_ts", "bid": "yes_bid_close_e4", "ask": "yes_ask_close_e4",
                         "vol": "volume_h", "ticker": "ticker"})
    return [r for r in rows if r.get("ticker") == ticker]


def plays_2026(gdir: Path):
    p = gdir / "espn" / "espn_plays.parquet"
    if not p.exists():
        return []
    rows = [r for r in pq.read_table(p, columns=["wallclock_ns", "period", "clock_ms"]).to_pylist()
            if r["wallclock_ns"] and r["period"] is not None and r["clock_ms"] is not None]
    rows.sort(key=lambda r: r["wallclock_ns"])
    return [(r["wallclock_ns"] // 1_000_000_000, r["period"], r["clock_ms"] / 1000.0) for r in rows]


def game_metrics(home_t: str, away_t: str, raw: dict[str, list[dict]], plays: list, res: dict) -> dict | None:
    if len(plays) < 50 or "yes" not in {res.get(home_t), res.get(away_t)}:
        return None
    tip, end = plays[0][0], plays[-1][0]
    q: dict[str, dict[int, dict]] = {}
    vol = 0
    spreads = []
    for tk in (home_t, away_t):
        q[tk] = {}
        for r in raw[tk]:
            if not (tip < r["ts"] <= end + 60):
                continue
            vol += r.get("vol") or 0
            b, a = r.get("bid"), r.get("ask")
            if b is None or a is None or b > a:
                continue
            b, a = b // 100, a // 100
            if b < 1 or a > 99 or a - b > MAX_SPREAD:
                continue
            q[tk][r["ts"]] = {"bid": b, "ask": a}
            spreads.append(a - b)
    ig = sorted(set(q[home_t]) | set(q[away_t]))
    first = next((t for t in ig if t in q[home_t] and t in q[away_t]), None)
    if first is None:
        return None
    fav = home_t if (q[home_t][first]["bid"] + q[home_t][first]["ask"]) >= (q[away_t][first]["bid"] + q[away_t][first]["ask"]) else away_t
    out = {"duration_min": round((end - tip) / 60, 1), "in_game_volume_contracts": vol // 100,
           "mean_spread_c": round(sum(spreads) / len(spreads), 2) if spreads else None,
           "favorite_won": int(res.get(fav) == "yes"), "touch": False}
    traj = {}
    for m in TRAJ_MINUTES:
        t = min((x for x in ig if x in q[fav] and x >= tip + m * 60), default=None, key=lambda x: x)
        traj[m] = (q[fav][t]["bid"] + q[fav][t]["ask"]) / 2 if t is not None and t <= tip + m * 60 + 300 else None
    out["fav_mid_by_elapsed_min"] = traj
    t90 = next((t for t in ig for tk in (home_t, away_t) if q[tk].get(t, {}).get("bid", 0) >= 90), None)
    out["time_to_90_min"] = round((t90 - tip) / 60, 1) if t90 else None
    pts = [p[0] for p in plays]
    for t in ig:
        for tk in (home_t, away_t):
            x = q[tk].get(t)
            if x and x["bid"] >= T:
                i = bisect_right(pts, t) - 1
                period, rem = (plays[i][1], plays[i][2]) if i >= 0 else (None, None)
                later = [q[tk][u]["bid"] for u in ig if u > t and u in q[tk]]
                won = res.get(tk) == "yes"
                out.update(touch=True, touch_period=period, lane=R25.lane_of(period, rem) if period else "",
                           hold_won=int(won), hold_net_cents=(100 - T - FEE_80) if won else (-T - FEE_80),
                           max_post_touch_drawdown_c=(x["bid"] - min(later)) if later else 0,
                           touch_elapsed_min=round((t - tip) / 60, 1))
                return out
    return out


def season_rows(kind: str, root: Path) -> list[dict]:
    rows = []
    if kind == "2025":
        dst = root / "legacy" / "2025-26-preseason"
        idx = list(csv.DictReader(open(dst / "games" / "preseason_2025_index.csv")))
        for r in idx:
            raw = {r["home_ticker"]: bars_2025(dst, r["home_ticker"]), r["away_ticker"]: bars_2025(dst, r["away_ticker"])}
            sp = next((dst / "espn").glob(f"{r['espn_game_id']}.json"), None)
            plays = R25.load_plays(sp) if sp else []
            res = {r["home_ticker"]: r["settlement_home"], r["away_ticker"]: r["settlement_away"]}
            m = game_metrics(r["home_ticker"], r["away_ticker"], raw, plays, res)
            if m:
                rows.append({"game": f"{r['away']}@{r['home']}", "date": r["game_date"], **m})
    else:
        for p in sorted((root / "registry" / "games").glob("*.json")):
            d = json.loads(p.read_text())
            for g in d["games"]:
                if g.get("sport") != "NBA" or d["schedule_date"] < "2026-10-01":
                    continue
                gdir = root / "games" / "NBA" / d["schedule_date"] / g["game_key"]
                home_t, away_t = f"{g['game_key']}-{g['home_code']}", f"{g['game_key']}-{g['away_code']}"
                res = {}
                for sub in ("backfill", "rest"):
                    sp = gdir / sub / "status.parquet"
                    if sp.exists():
                        for r in pq.read_table(sp, columns=["ticker", "result"]).to_pylist():
                            if r["ticker"] and r["result"]:
                                res[r["ticker"]] = r["result"].lower()
                m = game_metrics(home_t, away_t, {home_t: bars_2026(gdir, home_t), away_t: bars_2026(gdir, away_t)},
                                 plays_2026(gdir), res)
                if m:
                    rows.append({"game": f"{g['away_code']}@{g['home_code']}", "date": d["schedule_date"], **m})
    return rows


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(st.median(xs), 2) if xs else None


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    touched = [r for r in rows if r["touch"]]
    lane = [r for r in touched if r["lane"] in ("Q2", "Q3")]
    per = {f"Q{k}": sum(1 for r in touched if r["touch_period"] == k) for k in (1, 2, 3, 4)}
    per["OT/other"] = sum(1 for r in touched if r["touch_period"] not in (1, 2, 3, 4))
    return {
        "games": n, "games_with_in_game_80_touch": len(touched),
        "touch_share": round(len(touched) / n, 3) if n else None, "touch_period_counts": per,
        "in_lane_q2_q3": len(lane), "in_lane_share_of_games": round(len(lane) / n, 3) if n else None,
        "in_lane_hold_wins": sum(r["hold_won"] for r in lane),
        "in_lane_hold_win_rate": round(sum(r["hold_won"] for r in lane) / len(lane), 3) if lane else None,
        "in_lane_hold_net_ev_c": round(sum(r["hold_net_cents"] for r in lane) / len(lane), 2) if lane else None,
        "median_mean_spread_c": med([r["mean_spread_c"] for r in rows]),
        "median_in_game_volume_contracts": med([r["in_game_volume_contracts"] for r in rows]),
        "median_time_to_90_min": med([r["time_to_90_min"] for r in rows]),
        "share_reaching_90": round(sum(1 for r in rows if r["time_to_90_min"] is not None) / n, 3) if n else None,
        "median_max_post_touch_drawdown_c": med([r.get("max_post_touch_drawdown_c") for r in touched]),
        "favorite_win_rate": round(sum(r["favorite_won"] for r in rows) / n, 3) if n else None,
        "fav_mid_median_by_elapsed_min": {str(m): med([r["fav_mid_by_elapsed_min"].get(m) for r in rows])
                                          for m in TRAJ_MINUTES},
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.environ.get("MOMENTO_ARCHIVE_ROOT", str(Path.home() / "MomentoArchive" / "2026-27")))
    ap.add_argument("--out", default=str(HERE / "reports"))
    args = ap.parse_args()
    root, out = Path(args.root), Path(args.out)
    r25, r26 = season_rows("2025", root), season_rows("2026", root)
    s25, s26 = summarize(r25), summarize(r26)
    tests = {}
    if s25["games"] and s26["games"]:
        tests["touch_share_fisher_p"] = round(fisher_two_sided(
            s26["games_with_in_game_80_touch"], s26["games"] - s26["games_with_in_game_80_touch"],
            s25["games_with_in_game_80_touch"], s25["games"] - s25["games_with_in_game_80_touch"]), 3)
        tests["in_lane_share_fisher_p"] = round(fisher_two_sided(
            s26["in_lane_q2_q3"], s26["games"] - s26["in_lane_q2_q3"],
            s25["in_lane_q2_q3"], s25["games"] - s25["in_lane_q2_q3"]), 3)
        if s26["in_lane_q2_q3"] and s25["in_lane_q2_q3"]:
            tests["in_lane_hold_win_fisher_p"] = round(fisher_two_sided(
                s26["in_lane_hold_wins"], s26["in_lane_q2_q3"] - s26["in_lane_hold_wins"],
                s25["in_lane_hold_wins"], s25["in_lane_q2_q3"] - s25["in_lane_hold_wins"]), 3)
    result = {
        "scope": "NBA PRESEASON ONLY; not regular-season inference",
        "method_note": "1-minute candles + ESPN play-by-play for both seasons, one shared code path; PROXY_NOT_EXACT",
        "season_2025": s25, "season_2026": s26, "tests": tests,
        "microstructure": {"2025": "ORDERBOOK_HISTORY_AVAILABLE = NO: no depth, queue or sub-minute data exists",
                           "2026": "metrics requiring the live order book are 2026-27-only and appear only for games "
                                   "captured by the live collector (none captured yet in the preseason)"},
        "limitations": ["2026 candles are raw API candles without the warehouse's is_valid/is_duplicate flags",
                        "tiny samples; differences are not statistically distinguishable unless a p-value says so"],
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "preseason_2025_vs_2026.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    keys = [("games", "Games analysed"), ("games_with_in_game_80_touch", "Games with an in-game 80 touch"),
            ("touch_share", "Touch share"), ("in_lane_q2_q3", "In Q2/Q3 lane"),
            ("in_lane_hold_win_rate", "Hold win rate (in lane)"), ("in_lane_hold_net_ev_c", "Hold net EV, in lane (c)"),
            ("median_mean_spread_c", "Median mean spread (c)"),
            ("median_in_game_volume_contracts", "Median in-game volume (contracts)"),
            ("median_time_to_90_min", "Median minutes to first 90 bid"), ("share_reaching_90", "Share reaching 90"),
            ("median_max_post_touch_drawdown_c", "Median max post-touch drawdown (c)"),
            ("favorite_win_rate", "Favorite (at first quality bar) win rate")]
    md = ["# NBA preseason: 2025 vs 2026 (macro path comparison)", "",
          "Preseason only. 1-minute candles + ESPN plays for both seasons through one code path. PROXY_NOT_EXACT.", "",
          "| Metric | 2026 preseason | 2025 preseason |", "|---|---|---|"]
    md += [f"| {label} | {s26[k]} | {s25[k]} |" for k, label in keys]
    md += [f"| Touch period counts (Q1/Q2/Q3/Q4/OT) | {list(s26['touch_period_counts'].values())} | {list(s25['touch_period_counts'].values())} |",
           "", "Fisher exact p-values (2026 vs 2025): " + ", ".join(f"{k}={v}" for k, v in tests.items()), "",
           "**Microstructure:** 2025 has no order-book history (`ORDERBOOK_HISTORY_AVAILABLE = NO`). Depth/queue metrics "
           "are 2026-27-only and exist only for games captured live. None are shown here because none have been captured yet.", "",
           "Limitations: " + "; ".join(result["limitations"]) + "."]
    (out / "preseason_2025_vs_2026.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
