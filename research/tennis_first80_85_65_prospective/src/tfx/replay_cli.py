"""``research/replay_tennis_first80 --market <ticker>``: rebuild ONE match from the raw tapes and print why a trade was counted.

Prints the match disposition, the canonical trigger, every order / ack / reject / amend / cancel / fill / target / stop
event of the primary SHADOW lifecycle with the queue-relevant book state, the structural path, the microstructure
window, and then compares the replayed signal row with the one stored in ``signal_ledger.parquet`` (REPRODUCED / MISMATCH).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import tfx  # noqa: F401
import momento_archive.tape as T

from . import config as C
from . import ledger as LG
from .match_engine import PRIMARY_LABEL, iso_ns
from .runner import load_specs, process_root
from .stream import stream_paths

COMPARE_KEYS = ("eligibility", "execution_outcome", "barrier_outcome", "filled_contracts", "entry_vwap_c", "target_vwap_c",
                "stop_fill_vwap_c", "gross_pnl_usd", "fees_usd", "net_pnl_usd", "struct_label_trigger", "no_fill_reason",
                "candidate_ns", "first_fill_ts", "target_fill_ts", "stop_trigger_ts")


def _header_first_rec(p: Path) -> int:
    return T.parse_header(p.read_bytes()[:T.HEADER_LEN]).first_rec_idx


def select_segments(root: Path, rec_first: int | None, rec_last: int | None) -> tuple[list[Path], list[Path]]:
    segs = stream_paths(root, "kalshi")
    rest = stream_paths(root, "rest")
    if rec_first is None or rec_last is None:
        return segs, rest
    firsts = [_header_first_rec(p) for p in segs]
    keep = []
    for i, p in enumerate(segs):
        nxt = firsts[i + 1] if i + 1 < len(segs) else 2 ** 62
        if firsts[i] <= rec_last and nxt > rec_first:
            keep.append(p)
    # live-state segments overlapping the same wall-clock span
    if keep:
        hdrs = [T.parse_header(p.read_bytes()[:T.HEADER_LEN]) for p in keep]
        t0, t1 = hdrs[0].created_wall_ns, T.parse_header(keep[-1].read_bytes()[:T.HEADER_LEN]).created_wall_ns + 6 * 3600 * 10 ** 9
        rk = []
        rh = [T.parse_header(p.read_bytes()[:T.HEADER_LEN]).created_wall_ns for p in rest]
        for i, p in enumerate(rest):
            nxt = rh[i + 1] if i + 1 < len(rest) else 2 ** 62
            if rh[i] <= t1 and nxt >= t0 - 3600 * 10 ** 9:
                rk.append(p)
        rest = rk
    return keep, rest


def find_spec(specs, market: str):
    for s in specs:
        if market == s.event_ticker or market in s.tickers:
            return s
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="replay_tennis_first80")
    ap.add_argument("--market", required=True, help="market ticker (KXATPMATCH-...-BOR) or event ticker")
    ap.add_argument("--root", default=os.environ.get("MOMENTO_TENNIS_ROOT", str(Path.home() / "MomentoArchive" / "tennis-2026-27")))
    ap.add_argument("--study-dir", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--full-log", action="store_true", help="print the whole lifecycle log of every shadow configuration")
    a = ap.parse_args(argv)
    root, sdir = Path(a.root), Path(a.study_dir)
    spec = find_spec(load_specs(root), a.market)
    if spec is None:
        print(f"no match metadata for {a.market!r} under {root}/metadata/matches.jsonl", file=sys.stderr)
        return 2
    from . import freeze as FZ
    fz = FZ.read_freeze(sdir)
    start_ns = fz["study_start_ns"] if fz else 2 ** 62
    sig_rows = {r["match_id"]: r for r in LG.read_rows(sdir / "signal_ledger.parquet")}
    stored = sig_rows.get(spec.event_ticker)
    mrow = {r["match_id"]: r for r in LG.read_rows(sdir / "match_ledger.parquet")}.get(spec.event_ticker)
    rf = (mrow or {}).get("rec_first")
    rl = (mrow or {}).get("rec_last")
    ks, rs = select_segments(root, rf, rl)
    from .stream import merged_records
    recs = merged_records(root, kalshi_paths=ks, rest_paths=rs)
    results, stats = process_root(root, [spec], start_ns, records=recs, trace_events={spec.event_ticker})
    r = results[0]
    out = {"match": spec.event_ticker, "disposition": r.match_row["disposition"], "sample": r.match_row["sample"],
           "segments": {"kalshi": [str(p.relative_to(root)) for p in ks], "rest": [str(p.relative_to(root)) for p in rs]}}
    if r.signal_row is None:
        out["signal"] = None
        print(json.dumps(out, indent=1, default=str)) if a.json else _print_nosignal(out, r)
        return 0
    row = r.signal_row
    out["signal_row"] = row
    out["trace"] = r.trace
    out["capacity_rows"] = len(r.capacity_rows)
    if stored is not None:
        diffs = {k: (stored.get(k), row.get(k)) for k in COMPARE_KEYS if stored.get(k) != row.get(k)}
        out["ledger_comparison"] = "REPRODUCED" if not diffs else "MISMATCH"
        out["ledger_diffs"] = diffs
    else:
        out["ledger_comparison"] = "NO_STORED_ROW"
    if a.json:
        print(json.dumps(out, indent=1, default=str))
        return 0
    _print_signal(out, r, a.full_log)
    return 0 if out["ledger_comparison"] in ("REPRODUCED", "NO_STORED_ROW") else 1


def _print_nosignal(out, r) -> None:
    print(f"MATCH {out['match']}  sample={out['sample']}  disposition={out['disposition']}  (no canonical FIRST80 signal)")
    print("tape segments:", out["segments"])


def _print_signal(out, r, full: bool) -> None:
    row = out["signal_row"]
    print(f"MATCH {out['match']}  sample={out['sample']}  disposition={out['disposition']}")
    print(f"tape segments: kalshi={len(out['segments']['kalshi'])} rest={len(out['segments']['rest'])}")
    print("\n--- trigger / phase / structural path ---")
    for k in ("candidate_ts", "ticker", "player_yes", "prior_mid_c", "trigger_mid_c", "phase_class", "eligibility",
              "in_signal_primary", "struct_t80_s", "struct_t85_s", "struct_t65_s", "struct_label_trigger",
              "struct_label_80", "same_minute_85_flag", "cross_through_flag", "naive_candle_outcome", "candle_only_class"):
        print(f"  {k:28s} {row.get(k)}")
    print("\n--- decision trace ---")
    for e in r.trace:
        print("  ", {k: v for k, v in e.items() if k not in ("t",)})
    print("\n--- primary SHADOW lifecycle (queue-relevant book state on each event) ---")
    import json as _j
    lg = row.get("lifecycle_log_json")
    if lg:
        base = None
        for l in _j.loads(lg):
            base = l["t"] if base is None else base
            d = {k: v for k, v in l.items() if k not in ("trusted", "t")}
            print(f"   +{(l['t'] - base) / 1e9:9.3f}s", d)
    else:
        print("   (candidate not simulated: ineligible)", "eligibility =", row.get("eligibility"))
    if not row.get("strategy_trade"):
        print("   NO STRATEGY TRADE:", row.get("no_fill_reason"))
    print("\n--- execution fields ---")
    for k in ("execution_outcome", "entry_outcome", "requested_contracts", "filled_contracts", "fill_fraction", "entry_vwap_c",
              "entry_end_reason", "entry_queue_ahead_contracts", "target_fill_qty", "target_vwap_c", "stop_fill_qty",
              "stop_fill_vwap_c", "stop_slippage_c", "barrier_outcome", "exec_first_barrier", "rip_through_flag",
              "missed_win_no_fill", "missed_loss_no_fill", "gross_pnl_usd", "fees_usd", "net_pnl_usd", "data_quality_flags"):
        print(f"  {k:28s} {row.get(k)}")
    print(f"\nLEDGER COMPARISON: {out['ledger_comparison']}", out.get("ledger_diffs") or "")


if __name__ == "__main__":
    sys.exit(main())
