"""Derived (Tier 2, regenerable) data: 1-minute candles from topbook + trades, venue comparison,
and as-of lookup. Everything is integer; nothing is interpolated or forced to agree.

* ``candles_1m(topbook, trades)``: per ticker per UTC minute bid/ask OHLC (e4), trade OHLC,
  volume (hundredths), counts. Only TRUSTED book states contribute to OHLC. The carry-in of the
  previous trusted state is the open; a quiet minute is carried forward only while the latest state
  is TRUSTED (i.e. inside a generation that has not faulted).
* ``candle_compare(archive, venue)``: per-field discrepancy report against the venue candle table
  (repo warehouse schema). Reports, never reconciles.
* ``topbook_asof``: last known topbook row at or before a wall time. Never interpolates.
"""

from __future__ import annotations

import json
import time
from bisect import bisect_right
from pathlib import Path

import pyarrow as pa

from momento_archive import tables as TB
from momento_archive.compact import game_dir, read_compact_json, utc_iso_ns
from momento_archive.parquet_io import atomic_write_json, read_parquet, write_parquet

DERIVE_VERSION = "derive-v1.0.0"
DERIVED_SUBDIR = "derived/v1"
NS_PER_MIN = 60 * 1_000_000_000

# (archive column, venue column) for every compared field; venue names are the repo warehouse's.
CANDLE_FIELDS = [
    ("yes_bid_open_e4", "yes_bid_open_e4"), ("yes_bid_high_e4", "yes_bid_high_e4"),
    ("yes_bid_low_e4", "yes_bid_low_e4"), ("yes_bid_close_e4", "yes_bid_close_e4"),
    ("yes_ask_open_e4", "yes_ask_open_e4"), ("yes_ask_high_e4", "yes_ask_high_e4"),
    ("yes_ask_low_e4", "yes_ask_low_e4"), ("yes_ask_close_e4", "yes_ask_close_e4"),
    ("price_open_e4", "price_open_e4"), ("price_high_e4", "price_high_e4"),
    ("price_low_e4", "price_low_e4"), ("price_close_e4", "price_close_e4"),
    ("volume_h", "volume_hundredths"),
]
_BID_FIELDS = {"yes_bid_open_e4", "yes_bid_high_e4", "yes_bid_low_e4", "yes_bid_close_e4"}


# ------------------------------------------------------------------ candles


def _ohlc(vals: list):
    """(open, high, low, close) of a list that may hold None (empty side); None when absent."""
    if not vals:
        return None, None, None, None
    nn = [v for v in vals if v is not None]
    return vals[0], (max(nn) if nn else None), (min(nn) if nn else None), vals[-1]


def candles_1m(topbook: pa.Table, trades: pa.Table, *, trade_sources: tuple[str, ...] = ("ws",),
               trade_time: str = "wall") -> pa.Table:
    """1-minute candles per ticker (UTC minutes). ``period_end_ts`` is the minute end in epoch seconds.

    Book fields: state changes are the topbook rows. Within a minute only TRUSTED rows contribute to
    OHLC; ``n_untrusted_events`` counts UNCERTAIN rows. Carry-in: the trusted state at the end of the
    previous minute is the open (and is included in high/low). A minute with no book event is carried
    forward (open=high=low=close=state, ``n_events`` 0) only while the latest state is TRUSTED, up to the
    last book/trade event of the ticker. Wall time is made monotonic with a running maximum so a wall
    clock step can never move an event to an earlier minute.

    Trade fields: yes-price OHLC over trades of ``trade_sources`` (time = receive wall time, or the
    exchange ``src_ts_ms`` when ``trade_time="src"`` and present); ``volume_h`` sums ``count_h``.
    """
    if trade_time not in ("wall", "src"):
        raise ValueError("trade_time must be 'wall' or 'src'")
    book: dict[str, list] = {}
    for r in topbook.select(["rec_idx", "ticker", "wall_ns", "best_bid_e4", "best_ask_e4", "trust"]).to_pylist():
        book.setdefault(r["ticker"], []).append(r)
    trs: dict[str, list] = {}
    cols = ["rec_idx", "item_idx", "source", "ticker", "wall_ns", "src_ts_ms", "yes_price_e4", "count_h"]
    for r in trades.select(cols).to_pylist():
        if r["source"] in trade_sources:
            t = r["wall_ns"]
            if trade_time == "src" and r["src_ts_ms"] is not None:
                t = r["src_ts_ms"] * 1_000_000
            trs.setdefault(r["ticker"], []).append((t, r["rec_idx"], r["item_idx"], r["yes_price_e4"], r["count_h"]))
    out = TB.Builder(TB.CANDLES_1M)
    for ticker in sorted(set(book) | set(trs)):
        rows = sorted(book.get(ticker, []), key=lambda r: r["rec_idx"])
        by_min: dict[int, list] = {}
        run = None
        for r in rows:
            run = r["wall_ns"] if run is None else max(run, r["wall_ns"])
            by_min.setdefault(run // NS_PER_MIN, []).append(r)
        tr_by_min: dict[int, list] = {}
        for t, ri, ii, p, c in sorted(trs.get(ticker, [])):
            tr_by_min.setdefault(t // NS_PER_MIN, []).append((p, c))
        keys = list(by_min) + list(tr_by_min)
        if not keys:
            continue
        state = None                      # (bid, ask) of the latest TRUSTED state, None if unknown
        for m in range(min(keys), max(keys) + 1):
            evs = by_min.get(m, [])
            tm = tr_by_min.get(m, [])
            seq: list = [state] if state is not None else []
            n_unt = 0
            for r in evs:
                if r["trust"] == "TRUSTED":
                    state = (r["best_bid_e4"], r["best_ask_e4"])
                    seq.append(state)
                else:
                    n_unt += 1
                    state = None
            if not evs and state is None and not tm:
                continue
            bids = [s[0] for s in seq]
            asks = [s[1] for s in seq]
            bo, bh, bl, bc = _ohlc(bids)
            ao, ah, al, ac = _ohlc(asks)
            prices = [p for p, _ in tm if p is not None]
            po, ph, pl, pc = _ohlc(prices)
            vol = sum(c for _, c in tm if c is not None)
            out.add(ticker, (m + 1) * 60, bo, bh, bl, bc, ao, ah, al, ac, po, ph, pl, pc, vol, len(tm),
                    len(evs), n_unt)
    return TB.sort_table("candles_1m", out.to_arrow())


# ------------------------------------------------------------------ comparison with venue candles


def _num(v):
    """Venue cell -> int | None. NaN/None -> None; an integral float -> int; anything else is refused."""
    if v is None:
        return None
    if isinstance(v, float):
        if v != v:
            return None
        if v == int(v):
            return int(v)
        raise ValueError(f"non-integral venue value {v!r}")
    return int(v)


def candle_compare(archive_candles: pa.Table, venue_candles: pa.Table, *, venue_zero_bid_is_empty: bool = True,
                   restrict_to_archive_span: bool = True) -> tuple[pa.Table, dict]:
    """Compare archive candles with venue (warehouse ``candles_1m``) candles. Never forces equality.

    Returns ``(diff_table, summary)``. ``diff_table`` (schema ``candle_diff``) has one row per
    (ticker, minute, field) that does not match, ``kind`` in DIFF / ARCHIVE_ONLY / VENUE_ONLY, plus
    minute-level rows (field ``*``) ARCHIVE_ONLY_MINUTE / VENUE_ONLY_MINUTE. The venue marks an
    empty bid side as 0; with ``venue_zero_bid_is_empty`` such cells are read as NULL (counted in the
    summary). Venue minutes outside the archive's captured span are not diffed when
    ``restrict_to_archive_span`` (counted as ``venue_minutes_outside_span``).
    """
    vcols = set(venue_candles.column_names)
    ts_col = "end_period_ts" if "end_period_ts" in vcols else "period_end_ts"
    arch = {(r["ticker"], r["period_end_ts"]): r for r in archive_candles.to_pylist()}
    ven: dict[tuple, dict] = {}
    zero_norm = 0
    for r in venue_candles.to_pylist():
        row = {}
        for a, v in CANDLE_FIELDS:
            val = _num(r.get(v))
            if venue_zero_bid_is_empty and a in _BID_FIELDS and val == 0:
                val = None
                zero_norm += 1
            row[a] = val
        ven[(r["ticker"], _num(r[ts_col]))] = row
    span: dict[str, tuple[int, int]] = {}
    for (tk, ts) in arch:
        lo, hi = span.get(tk, (ts, ts))
        span[tk] = (min(lo, ts), max(hi, ts))
    out = TB.Builder(TB.CANDLE_DIFF)
    per_field = {a: {"compared": 0, "match": 0, "diff": 0, "archive_only": 0, "venue_only": 0,
                     "max_abs_delta": 0, "sum_abs_delta": 0} for a, _ in CANDLE_FIELDS}
    arch_only = ven_only = outside = matched_keys = diff_in_untrusted = 0
    for key in sorted(set(arch) | set(ven)):
        tk, ts = key
        a, v = arch.get(key), ven.get(key)
        if a is None:
            lo, hi = span.get(tk, (None, None))
            if restrict_to_archive_span and (lo is None or ts < lo or ts > hi):
                outside += 1
                continue
            ven_only += 1
            out.add(tk, ts, "*", "VENUE_ONLY_MINUTE", None, None, None)
            continue
        if v is None:
            arch_only += 1
            out.add(tk, ts, "*", "ARCHIVE_ONLY_MINUTE", None, None, None)
            continue
        matched_keys += 1
        any_diff = False
        for f, _ in CANDLE_FIELDS:
            av, vv = a[f], v[f]
            st = per_field[f]
            st["compared"] += 1
            if av == vv:
                st["match"] += 1
                continue
            any_diff = True
            if av is None:
                st["venue_only"] += 1
                out.add(tk, ts, f, "VENUE_ONLY", None, vv, None)
            elif vv is None:
                st["archive_only"] += 1
                out.add(tk, ts, f, "ARCHIVE_ONLY", av, None, None)
            else:
                d = av - vv
                st["diff"] += 1
                st["max_abs_delta"] = max(st["max_abs_delta"], abs(d))
                st["sum_abs_delta"] += abs(d)
                out.add(tk, ts, f, "DIFF", av, vv, d)
        if any_diff and a["n_untrusted_events"] > 0:
            diff_in_untrusted += 1
    for st in per_field.values():
        st["mean_abs_delta"] = (st["sum_abs_delta"] / st["diff"]) if st["diff"] else 0
    diff = TB.sort_table("candle_diff", out.to_arrow())
    n_diff_fields = sum(s["diff"] + s["archive_only"] + s["venue_only"] for s in per_field.values())
    summary = {
        "archive_minutes": len(arch), "venue_minutes": len(ven), "matched_minutes": matched_keys,
        "archive_only_minutes": arch_only, "venue_only_minutes": ven_only,
        "venue_minutes_outside_span": outside, "venue_zero_bid_normalized": zero_norm,
        "field_discrepancies": n_diff_fields, "minutes_with_diff_in_untrusted_minutes": diff_in_untrusted,
        "identical": n_diff_fields == 0 and arch_only == 0 and ven_only == 0, "per_field": per_field,
    }
    return diff, summary


def read_venue_candles(candles_dir: str | Path, tickers: list[str]) -> pa.Table:
    """Read repo-warehouse venue candles (``.../candles_1m/month=*/<ticker>.parquet``) read-only."""
    root = Path(candles_dir)
    parts = []
    for t in tickers:
        for p in sorted(root.glob(f"**/{t}.parquet")):
            parts.append(read_parquet(p))
    if not parts:
        return pa.table({"ticker": pa.array([], pa.string()), "end_period_ts": pa.array([], pa.int64())})
    return pa.concat_tables(parts, promote_options="default")


# ------------------------------------------------------------------ as-of lookup


class TopBookIndex:
    """Bulk as-of index over a topbook table (one bisect per query)."""

    def __init__(self, topbook: pa.Table):
        self._rows: dict[str, list[dict]] = {}
        self._eff: dict[str, list[int]] = {}
        for r in topbook.to_pylist():
            self._rows.setdefault(r["ticker"], []).append(r)
        for t, rows in self._rows.items():
            rows.sort(key=lambda r: (r["rec_idx"], r["gen"]))
            eff, run = [], None
            for r in rows:
                run = r["wall_ns"] if run is None else max(run, r["wall_ns"])
                eff.append(run)
            self._eff[t] = eff

    def asof(self, ticker: str, wall_ns: int):
        rows = self._rows.get(ticker)
        if not rows:
            return None, None
        i = bisect_right(self._eff[ticker], wall_ns)
        if i == 0:
            return None, None
        row = rows[i - 1]
        return row, wall_ns - row["wall_ns"]


def topbook_asof(topbook: pa.Table, ticker: str, wall_ns: int):
    """Last known topbook state of ``ticker`` at or before ``wall_ns`` as ``(row, age_ns)``.

    The row is returned as recorded: its ``trust`` column says whether the state was TRUSTED or the
    market had faulted (UNCERTAIN: the values are the last known, not current). It never interpolates,
    never extrapolates forward and never falls back to an older trusted row when the latest row is
    UNCERTAIN. Returns ``(None, None)`` when no row exists at or before ``wall_ns``. Rows are ordered
    by ``rec_idx`` with a running-max wall clock, so a wall step backwards cannot reorder history.
    For many queries build one ``TopBookIndex``.
    """
    return TopBookIndex(topbook).asof(ticker, wall_ns)


# ------------------------------------------------------------------ per-game derivation


def derived_dir(archive_root: str | Path, game: dict) -> Path:
    return game_dir(archive_root, game) / DERIVED_SUBDIR


def derive_game(archive_root: str | Path, game: dict, *, venue_candles: pa.Table | None = None) -> dict:
    """Compute and write ``derived/v1/candles_1m.parquet`` (+ ``candle_diff``/summary when a venue
    table is given) from the game's compacted tables. Idempotent; returns the ``_derive.json`` dict."""
    from momento_archive.compact import load_game_tables
    cj = read_compact_json(archive_root, game)
    if cj is None:
        raise FileNotFoundError("game has not been compacted")
    tabs = load_game_tables(archive_root, game, ("topbook", "trades"))
    dd = derived_dir(archive_root, game)
    candles = candles_1m(tabs["topbook"], tabs["trades"])
    info = {"derive_version": DERIVE_VERSION, "tables_version": TB.TABLES_VERSION,
            "replay_hash": cj.get("replay_hash"), "source_tables": {
                n: cj["tables"][n]["content_hash"] for n in ("topbook", "trades") if n in cj["tables"]}}
    files = {}
    if candles.num_rows:
        files["candles_1m"] = write_parquet(dd / "candles_1m.parquet", candles, "candles_1m")
    elif (dd / "candles_1m.parquet").exists():
        (dd / "candles_1m.parquet").unlink()
    if venue_candles is not None:
        diff, summary = candle_compare(candles, venue_candles)
        if diff.num_rows:
            files["candle_diff"] = write_parquet(dd / "candle_diff.parquet", diff, "candle_diff")
        elif (dd / "candle_diff.parquet").exists():
            (dd / "candle_diff.parquet").unlink()
        atomic_write_json(dd / "candle_compare.json", summary)
        info["candle_compare"] = {"identical": summary["identical"], "field_discrepancies": summary["field_discrepancies"]}
    info["files"] = files
    info["generated_at"] = utc_iso_ns(int(time.time()) * 1_000_000_000)
    atomic_write_json(dd / "_derive.json", info)
    return info


def read_derive_json(archive_root: str | Path, game: dict) -> dict | None:
    p = derived_dir(archive_root, game) / "_derive.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None
