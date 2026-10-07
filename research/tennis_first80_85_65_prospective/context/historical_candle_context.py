"""HISTORICAL, CANDLE-ONLY context on the Momento warehouse (ATP / WTA tour match winners, 2025-06 -> 2026-09-12).

THIS IS NOT THE STUDY AND NOT A RESULT OF THE STRATEGY. It is `PRE_STUDY_EXPLORATORY` context only:
  * one-minute candles: no sequence inside the minute, no L2, no fills, no taker side;
  * no in-play gate exists historically (Kalshi's `occurrence_datetime` is unreliable), so pre-match crossings are included;
  * midpoint is only BOUNDED from bid/ask OHLC (high bound = (bid_high + ask_high)/2, low bound = (bid_low + ask_low)/2);
  * tour only: no Challenger / ITF in the warehouse.
It measures exactly one thing: how much of a NAIVE one-minute-candle FIRST80 'win' depends on the entry bar and the target sharing
the same minute (the rip-through the study classifies as NO TRADE). It never feeds the prospective sample.
Thresholds are the frozen 80 / 85 / 65; nothing is searched.
"""
from __future__ import annotations

import collections
import glob
import json
import sys
import time
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.csv as pcsv

CANON = Path("/Users/user/Desktop/Momento/ROLLER/data/tennis/2025_2026/canonical")
COLS = ["ticker", "candle_timestamp", "yes_bid_open", "yes_bid_high", "yes_bid_low", "yes_bid_close", "yes_ask_open",
        "yes_ask_high", "yes_ask_low", "yes_ask_close", "volume", "is_valid"]
PRICE = COLS[2:10]
E4 = 100


def load() -> dict:
    ids: dict[str, int] = {}
    parts = collections.defaultdict(list)
    t0 = time.time()
    for f in sorted(glob.glob(str(CANON / "kalshi_candles" / "month=*.csv"))):
        ctypes = {c: pa.int32() for c in PRICE}
        ctypes.update({"ticker": pa.string(), "volume": pa.float64(), "is_valid": pa.int8(), "candle_timestamp": pa.timestamp("s", tz="UTC")})
        tbl = pcsv.read_csv(f, convert_options=pcsv.ConvertOptions(include_columns=COLS, column_types=ctypes,
                                                                   strings_can_be_null=True),
                            read_options=pcsv.ReadOptions(block_size=1 << 26))
        tk = tbl["ticker"].combine_chunks().dictionary_encode()
        uniq = tk.dictionary.to_pylist()
        remap = np.array([ids.setdefault(u, len(ids)) for u in uniq], dtype=np.int32)
        parts["tid"].append(remap[tk.indices.fill_null(0).to_numpy(zero_copy_only=False)])
        parts["ts"].append(tbl["candle_timestamp"].cast(pa.int64()).fill_null(0).to_numpy(zero_copy_only=False))
        for c in PRICE:
            parts[c].append(tbl[c].fill_null(-1).to_numpy(zero_copy_only=False).astype(np.int32))
        parts["vol"].append(tbl["volume"].fill_null(0).to_numpy(zero_copy_only=False).astype(np.float32))
        parts["valid"].append(tbl["is_valid"].fill_null(0).to_numpy(zero_copy_only=False).astype(np.int8))
        print(f"  loaded {Path(f).name}: {tbl.num_rows:,} rows ({time.time() - t0:.0f}s)", file=sys.stderr, flush=True)
        del tbl
    arr = {k: np.concatenate(v) for k, v in parts.items()}
    order = np.lexsort((arr["ts"], arr["tid"]))
    arr = {k: v[order] for k, v in arr.items()}
    arr["names"] = [None] * len(ids)
    for n, i in ids.items():
        arr["names"][i] = n
    return arr


def ticker_bars(a: dict, lo: int, hi: int) -> dict | None:
    bo, bh, bl, bc = (a[f"yes_bid_{k}"][lo:hi].astype(np.int64) for k in ("open", "high", "low", "close"))
    ao, ah, al, ac = (a[f"yes_ask_{k}"][lo:hi].astype(np.int64) for k in ("open", "high", "low", "close"))
    ok = ((a["valid"][lo:hi] == 1) & (bo >= E4) & (bc >= E4) & (ao > 0) & (ao <= 99 * E4) & (ac <= 99 * E4) & (ac > bc) & (ao > bo)
          & ((ao - bo) <= 10 * E4) & ((ac - bc) <= 10 * E4) & (bh >= bo) & (ah > 0))
    if ok.sum() < 5:
        return None
    sel = np.nonzero(ok)[0]
    return {"ts": a["ts"][lo:hi][sel], "mid_open": (bo + ao)[sel] / 2.0 / E4, "mid_close": (bc + ac)[sel] / 2.0 / E4,
            "hi": (bh + ah)[sel] / 2.0 / E4, "lo": (bl + al)[sel] / 2.0 / E4, "bid_hi": bh[sel] / E4, "vol": a["vol"][lo:hi][sel]}


def first_touch(b: dict) -> int | None:
    """index of the first bar whose mid HIGH bound reaches 80 after a bar that stayed below 80; None if the market began >= 79."""
    if b["mid_open"][0] >= 79.0:
        return None
    hi = b["hi"]
    for i in range(1, len(hi)):
        if hi[i] >= 80.0 and hi[:i].max() < 80.0:
            return i
    return None


def outcome(b: dict, i: int, include_entry_bar_target: bool) -> str:
    hi, lo = b["hi"], b["lo"]
    for j in range(i, len(hi)):
        if hi[j] >= 85.0 and (j > i or include_entry_bar_target):
            return "WIN"
        if lo[j] <= 65.0:
            return "LOSS"
    return "NO_BARRIER"


def main() -> int:
    a = load()
    tid, n = a["tid"], len(a["tid"])
    bounds = np.nonzero(np.diff(tid))[0] + 1
    starts = np.concatenate(([0], bounds))
    ends = np.concatenate((bounds, [n]))
    bars = {}
    for lo, hi in zip(starts, ends):
        b = ticker_bars(a, int(lo), int(hi))
        if b is not None:
            bars[a["names"][int(tid[lo])]] = b
    events = collections.defaultdict(dict)
    for tk, b in bars.items():
        events[tk.rsplit("-", 1)[0]][tk] = b
    rows = []
    for ev, d in events.items():
        if len(d) != 2:
            continue
        cands = []
        for tk, b in d.items():
            i = first_touch(b)
            if i is not None:
                cands.append((int(b["ts"][i]), tk, i))
        if not cands:
            continue
        # both sides must have begun below 79 (the repository's MARKET_BEGAN_ABOVE convention)
        if any(b["mid_open"][0] >= 79.0 for b in d.values()):
            continue
        ts0, tk, i = min(cands)
        b = d[tk]
        prev_hi = float(b["hi"][i - 1])
        rows.append({"event": ev, "series": ev.split("-")[0], "ticker": tk, "month": time.strftime("%Y-%m", time.gmtime(ts0)),
                     "entry_hi": float(b["hi"][i]), "prev_hi": prev_hi, "same_bar_85": bool(b["hi"][i] >= 85.0),
                     "jump": float(b["hi"][i]) - prev_hi,
                     "naive": outcome(b, i, True), "same_bar_excluded": outcome(b, i, False),
                     "entry_vol": float(b["vol"][i])})
    res = summarize(rows, len(events), len(bars))
    out = Path(__file__).resolve().parent
    (out / "HISTORICAL_CANDLE_CONTEXT.json").write_text(json.dumps(res, indent=1, sort_keys=True))
    (out / "HISTORICAL_CANDLE_CONTEXT.md").write_text(render(res))
    print(render(res))
    return 0


def rate(k, n):
    return None if not n else k / n


def cut(rows):
    c = collections.Counter(r["naive"] for r in rows)
    sb = [r for r in rows if r["same_bar_85"]]
    wins = [r for r in rows if r["naive"] == "WIN"]
    clean = [r for r in rows if not r["same_bar_85"]]
    cw = sum(1 for r in clean if r["naive"] == "WIN")
    cl = sum(1 for r in clean if r["naive"] == "LOSS")
    ex = collections.Counter(r["same_bar_excluded"] for r in rows)
    return {
        "n_candidates": len(rows), "naive_outcomes": dict(c),
        "naive_win_rate_of_decided": rate(c["WIN"], c["WIN"] + c["LOSS"]),
        "same_bar_80_and_85_bars": len(sb), "same_bar_share_of_candidates": rate(len(sb), len(rows)),
        "same_bar_share_of_naive_wins": rate(sum(1 for r in wins if r["same_bar_85"]), len(wins)),
        "win_rate_if_same_bar_entries_removed": rate(cw, cw + cl), "n_after_removing_same_bar": cw + cl,
        "win_rate_target_must_be_a_LATER_bar": rate(ex["WIN"], ex["WIN"] + ex["LOSS"]),
        "jump_ge_5c_into_entry_bar": rate(sum(1 for r in rows if r["jump"] >= 5.0), len(rows)),
        "entry_bar_high_ge_82": rate(sum(1 for r in rows if r["entry_hi"] >= 82.0), len(rows)),
    }


def summarize(rows, n_events, n_tickers) -> dict:
    out = {"label": "PRE_STUDY_EXPLORATORY / HISTORICAL candle-only context. NOT the study, NOT a strategy result.",
           "events_with_two_usable_tickers": n_events, "tickers_with_usable_bars": n_tickers, "all": cut(rows)}
    for s in sorted({r["series"] for r in rows}):
        out[s] = cut([r for r in rows if r["series"] == s])
    return out


def pct(x):
    return "n/a" if x is None else f"{100 * x:.1f}%"


def render(res) -> str:
    L = ["# HISTORICAL CANDLE-ONLY CONTEXT (not a result)", "", f"> {res['label']}", "",
         "Warehouse ATP/WTA tour one-minute candles, 2025-06 -> 2026-09-12. Midpoint bounded from bid/ask OHLC. No in-play gate (pre-match "
         "crossings included), no fills, no L2. Frozen 80 / 85 / 65. A naive candle backtest enters at the first bar whose mid HIGH reaches 80 "
         "after a bar below 80 and counts the target from that same bar.", ""]
    keys = ["n_candidates", "naive_win_rate_of_decided", "same_bar_share_of_candidates", "same_bar_share_of_naive_wins",
            "win_rate_if_same_bar_entries_removed", "win_rate_target_must_be_a_LATER_bar", "jump_ge_5c_into_entry_bar", "entry_bar_high_ge_82"]
    cols = [k for k in res if isinstance(res[k], dict)]
    L.append("| metric | " + " | ".join(cols) + " |")
    L.append("|---|" + "---|" * len(cols))
    for k in keys:
        L.append(f"| {k} | " + " | ".join((pct(res[c][k]) if k != "n_candidates" else str(res[c][k])) for c in cols) + " |")
    L.append("")
    L.append("naive outcomes: " + "; ".join(f"{c}: {res[c]['naive_outcomes']}" for c in cols))
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    sys.exit(main())
