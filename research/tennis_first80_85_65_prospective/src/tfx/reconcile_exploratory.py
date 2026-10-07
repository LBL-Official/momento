"""Reconcile the EXPLORATORY tennis record (e.g. '19 wins, 3 losses') against what was genuinely executable.

Input: ``context/exploratory_22.csv`` with columns ``ticker, recorded_outcome (W/L) [, notes, actual_fill_price_c, actual_fill_qty,
actual_fill_time_utc]``. Each ticker's PUBLIC print tape (microsecond timestamps, taker side) is rebuilt with the SAME causal rules
as the engine, never with a retrospective 'was 80 occupied' test:

  trigger     the first print at or above 79c after prints below it (LAST-TRADE PROXY for the midpoint; flagged: no book exists)
  order       a maker bid live 250 ms after the trigger, kept until the FIRST of: a print >= 85 (NO TRADE), a print <= 65, 10 minutes
  fill        credited ONLY when a taker SELL printed THROUGH the bid (price < 79c) while the order was live: that fills the whole level
              whatever the queue. Sell prints exactly at 79-80 are QUEUE-DEPENDENT (unknown queue) -> INSUFFICIENT_DATA, never a fill
  no fill     PROVEN when no taker sell printed at or below 80c while the order was live; with a >= 82c escape it is RIP_THROUGH_NO_FILL
  target      credited when a taker BUY printed above 85 after the fill; exactly 85 is queue-dependent
  stop        a print <= 65 after the fill (last-trade proxy; the real stop walks the bid book, so slippage is NOT estimated)

A user-supplied ACTUAL fill (price / quantity / time) overrides the model and gives ACTUAL_EXECUTABLE_TRADE.
Nothing after the order's life (a later fall back through 80, the eventual outcome) is used to decide whether the order filled.
"""
from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import config as C
from . import fillability as FA

NS = C.NS_PER_S
E4 = C.E4_PER_CENT
CATS = ("ACTUAL_EXECUTABLE_TRADE", "CREDIBLE_SHADOW_TRADE", "RIP_THROUGH_NO_FILL", "INSUFFICIENT_DATA")


def _iso_ns(s: str) -> int:
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    d = dt - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return ((d.days * 86400 + d.seconds) * 1_000_000 + d.microseconds) * 1000


def _price_e4(v) -> int | None:
    try:
        return int(round(float(v) * 10_000))
    except (TypeError, ValueError):
        return None


def parse_prints(rows: list[dict]) -> list[dict]:
    out = []
    for i, r in enumerate(rows):
        p = _price_e4(r.get("yes_price_dollars"))
        if p is None and r.get("yes_price") is not None:
            p = int(round(float(r["yes_price"]) * 100))
        q = r.get("count_fp", r.get("count"))
        try:
            h = int(round(float(q) * 100))
            t = _iso_ns(r["created_time"])
        except (TypeError, ValueError, KeyError):
            continue
        if p is None:
            continue
        out.append({"t": t, "p": p, "h": h, "taker": r.get("taker_side"), "i": i})
    out.sort(key=lambda x: (x["t"], x["i"]))
    return out


def reconstruct(prints: list[dict], *, requested_contracts: int = C.PRIMARY_CONTRACTS, submit_ms: int = C.SUBMIT_LATENCY_MS,
                ttl_s: float = C.ENTRY_TTL_S, actual: dict | None = None) -> dict:
    res: dict = {"n_prints": len(prints), "data_quality": ["TRIGGER_FROM_LAST_TRADE_PROXY", "NO_IN_PLAY_GATE", "NO_L2_QUEUE_UNKNOWN"]}
    if len(prints) < 5:
        return {**res, "category": "INSUFFICIENT_DATA", "reason": "TOO_FEW_PRINTS", "first80_state": "NO_TRIGGER"}
    if prints[0]["p"] >= C.ENTRY_E4_LOW:
        return {**res, "category": "INSUFFICIENT_DATA", "reason": "STARTED_IN_REGION", "first80_state": "STARTED_IN_REGION"}
    trig = next((i for i in range(1, len(prints)) if prints[i]["p"] >= C.ENTRY_E4_LOW and prints[i - 1]["p"] < C.ENTRY_E4_LOW), None)
    if trig is None:
        return {**res, "category": "INSUFFICIENT_DATA", "reason": "NEVER_REACHED_79", "first80_state": "NO_TRIGGER"}
    t0 = prints[trig]["t"]
    res.update({"first80_state": "TRIGGERED", "trigger_ts": _fmt(t0), "trigger_price_c": prints[trig]["p"] / E4})
    # pre-entry features from prints at or before the trigger ONLY
    hist = [(x["t"], 2 * x["p"]) for x in prints[: trig + 1]]
    micro = [(x["t"], "T", x["taker"], x["p"], x["h"], None) for x in prints[: trig + 1]]
    feats = FA.pre_entry_features(t0, hist, micro, spread_c=None, bid_depth_best_h=0, bid79_h=0, bid80_h=0, ask_depth3_h=0,
                                  requested_h=requested_contracts * C.H_PER_CONTRACT)
    res["pre_entry"] = {k: v for k, v in feats.items() if not k.endswith("_censored")}
    res["pre_entry_fillability"] = FA.INDETERMINATE            # no spread / depth exists for prints-only data
    t_live = t0 + submit_ms * C.NS_PER_MS
    t_ttl = t0 + int(ttl_s * NS)
    state, filled_at, fill_p, escape = "LIVE", None, None, False
    at_level_vol = through_vol = 0
    cancel_reason = None
    after = [x for x in prints[trig + 1:] if x["t"] >= t_live]
    mae = mfe = 0.0
    target_credit = stop_t = first85 = first65 = None
    target_q_dep = False
    for x in after:
        if state == "LIVE":
            if x["t"] > t_ttl:
                cancel_reason = "ENTRY_TTL_EXPIRED"
                break
            if x["p"] >= C.TARGET_E4:
                cancel_reason = "TARGET_REACHED_BEFORE_ENTRY_FILL"
                first85 = x["t"]
                break
            if x["p"] <= C.c2e4(C.STOP_C):
                cancel_reason = "STOP_REACHED_BEFORE_ENTRY_FILL"
                first65 = x["t"]
                break
            if x["p"] >= 82 * E4:
                escape = True
            if x["taker"] == "no":
                if x["p"] < C.ENTRY_E4_LOW:
                    state, filled_at, fill_p = "FILLED", x["t"], C.ENTRY_E4_LOW
                    through_vol += x["h"]
                    continue
                if x["p"] <= C.ENTRY_E4_MAX:
                    at_level_vol += x["h"]
        else:
            ref = fill_p
            mae = max(mae, (ref - x["p"]) / E4)
            mfe = max(mfe, (x["p"] - ref) / E4)
            if x["p"] >= C.TARGET_E4 and first85 is None:
                first85 = x["t"]
            if x["taker"] == "yes" and x["p"] > C.TARGET_E4 and target_credit is None:
                target_credit = x["t"]
                break
            if x["taker"] == "yes" and x["p"] == C.TARGET_E4:
                target_q_dep = True
            if x["p"] <= C.c2e4(C.STOP_C):
                stop_t = x["t"]
                first65 = x["t"]
                break
    res.update({"order_resting": True, "rip_through": False, "first_85_print_ts": _fmt(first85), "first_65_print_ts": _fmt(first65),
                "mae_c": mae if filled_at else None, "mfe_c": mfe if filled_at else None,
                "at_level_sell_volume_contracts": at_level_vol / C.H_PER_CONTRACT, "escape_above_82_while_live": escape})
    # a user-supplied ACTUAL fill overrides the model
    if actual and actual.get("price_c") is not None:
        res.update({"actual_fill": True, "filled_qty": actual.get("qty"), "entry_vwap_c": actual["price_c"]})
        res["category"] = "ACTUAL_EXECUTABLE_TRADE"
        res["outcome"] = _outcome(target_credit, stop_t)
        return res
    if filled_at is not None:
        res.update({"actual_fill": False, "credible_shadow_fill": True, "fill_basis": "TRADE_THROUGH_79", "entry_vwap_c": 79.0,
                    "filled_qty": "unknown (print tape carries no queue; fill credited for the whole level)",
                    "category": "CREDIBLE_SHADOW_TRADE", "outcome": _outcome(target_credit, stop_t),
                    "target_fill": "CREDITED_BUYER_THROUGH_85" if target_credit else ("QUEUE_DEPENDENT_AT_85" if target_q_dep else "NO"),
                    "pullback_after_escape": escape})
        return res
    res.update({"actual_fill": False, "credible_shadow_fill": False, "outcome": "NO_TRADE"})
    if at_level_vol > 0:
        res.update({"category": "INSUFFICIENT_DATA", "reason": "QUEUE_UNKNOWN: sell prints at exactly 79-80c while live (a fill is possible but "
                                                               "unprovable without the queue)"})
    elif escape and cancel_reason in ("TARGET_REACHED_BEFORE_ENTRY_FILL", None, "ENTRY_TTL_EXPIRED"):
        res.update({"category": "RIP_THROUGH_NO_FILL", "rip_through": True, "reason": "no taker sell at or below 80c while the order was live; "
                                                                                   "the market left it behind"})
    elif cancel_reason == "TARGET_REACHED_BEFORE_ENTRY_FILL":
        res.update({"category": "RIP_THROUGH_NO_FILL", "rip_through": True, "reason": "85 printed before any sell-through of our bid"})
    else:
        res.update({"category": "INSUFFICIENT_DATA", "reason": f"NO_FILL_NO_ESCAPE ({cancel_reason})"})
    return res


def _outcome(target_credit, stop_t) -> str:
    return "TARGET" if target_credit else ("STOP" if stop_t else "NO_BARRIER_IN_PRINTS")


def _fmt(ns):
    if ns is None:
        return None
    from .match_engine import iso_ns
    return iso_ns(ns)


def load_prints(ticker: str, kp) -> tuple[list[dict], dict]:
    """Public REST: market info + the full print tape (oldest first)."""
    info = (kp.market(ticker) or {}).get("market") or {}
    a = info.get("open_time")
    b = info.get("settlement_ts") or info.get("close_time") or info.get("updated_time")
    start = int(_iso_ns(a) / NS) if a else 0
    end = int(_iso_ns(b) / NS) + 3600 if b else 2**31
    mf = kp.fetch_trades_for_market(ticker, start, end, settled_ts=int(_iso_ns(b) / NS) if b else None)
    return parse_prints(mf.rows), info


def run(csv_path: Path, out_dir: Path, *, kp=None, prints_for=None) -> dict:
    rows = list(csv.DictReader(open(csv_path)))
    if kp is None and prints_for is None:
        import tfx  # noqa: F401
        from momento_archive.config import ArchiveConfig
        from momento_archive.kalshi_public import KalshiPublic
        kp = KalshiPublic(ArchiveConfig())
    out, ws, ls = [], 0, 0
    for r in rows:
        tk = r["ticker"].strip()
        rec = (r.get("recorded_outcome") or "").strip().upper()[:1]
        try:
            prints, info = prints_for(tk) if prints_for else load_prints(tk, kp)
        except Exception as exc:                                   # noqa: BLE001
            prints, info = [], {"error": repr(exc)[:200]}
        actual = None
        if r.get("actual_fill_price_c"):
            actual = {"price_c": float(r["actual_fill_price_c"]), "qty": r.get("actual_fill_qty")}
        res = reconstruct(prints, actual=actual)
        res.update({"ticker": tk, "match": tk.rsplit("-", 1)[0], "player": info.get("yes_sub_title"), "recorded_outcome": rec,
                    "notes": r.get("notes")})
        res.setdefault("category", "INSUFFICIENT_DATA")
        out.append(res)
    wins = [x for x in out if x["recorded_outcome"] == "W"]
    losses = [x for x in out if x["recorded_outcome"] == "L"]
    ok = ("ACTUAL_EXECUTABLE_TRADE", "CREDIBLE_SHADOW_TRADE")
    summary = {"n": len(out), "recorded": {"wins": len(wins), "losses": len(losses)},
               "counts": {c: sum(1 for x in out if x["category"] == c) for c in CATS},
               "wins_executable": sum(1 for x in wins if x["category"] in ok), "losses_executable": sum(1 for x in losses if x["category"] in ok),
               "wins_by_category": {c: sum(1 for x in wins if x["category"] == c) for c in CATS},
               "losses_by_category": {c: sum(1 for x in losses if x["category"] == c) for c in CATS},
               "model_agrees_with_recorded_outcome": sum(1 for x in out if x.get("outcome") in ("TARGET", "STOP")
                                                         and ((x["outcome"] == "TARGET") == (x["recorded_outcome"] == "W"))),
               "rows": out, "label": "EXPLORATORY / PRE_STUDY: never merged into the prospective sample; print-tape reconstruction, no L2"}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "exploratory_reconciliation.json").write_text(json.dumps(summary, indent=1, sort_keys=True, default=str))
    cols = ["match", "ticker", "player", "trigger_ts", "first80_state", "order_resting", "actual_fill", "credible_shadow_fill", "filled_qty",
            "entry_vwap_c", "rip_through", "first_85_print_ts", "target_fill", "first_65_print_ts", "outcome", "mae_c", "mfe_c",
            "data_quality", "category", "recorded_outcome", "reason"]
    with open(out_dir / "exploratory_reconciliation.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for x in out:
            w.writerow({k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in x.items()})
    md = ["# EXPLORATORY RECONCILIATION (not a result; kept out of the prospective sample)", "", summary["label"], "",
          f"recorded: {summary['recorded']}; categories: {summary['counts']}",
          f"- recorded WINS genuinely executable: **{summary['wins_executable']} of {len(wins)}**  (by category {summary['wins_by_category']})",
          f"- recorded LOSSES genuinely executable: **{summary['losses_executable']} of {len(losses)}**  (by category {summary['losses_by_category']})", ""]
    (out_dir / "EXPLORATORY_RECONCILIATION.md").write_text("\n".join(md) + "\n")
    return summary


def main(argv=None) -> int:
    import argparse
    here = Path(__file__).resolve().parents[2] / "context"
    ap = argparse.ArgumentParser(description="Reconcile the exploratory tennis record against what was executable.")
    ap.add_argument("--csv", default=str(here / "exploratory_22.csv"))
    ap.add_argument("--out", default=str(here))
    a = ap.parse_args(argv)
    if not Path(a.csv).exists():
        print(f"no input: create {a.csv} with columns ticker,recorded_outcome[,notes]", file=sys.stderr)
        return 2
    s = run(Path(a.csv), Path(a.out))
    print(json.dumps({k: s[k] for k in ("n", "recorded", "counts", "wins_executable", "losses_executable")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
