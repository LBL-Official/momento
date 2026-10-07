"""Prospective-results summary over an EventStore (stdlib only, so it also runs on the host).

Statistics are reported at several clustering levels (signal, episode, game, day). Nothing here
claims significance; it counts and buckets. Counterfactual lifetime curves are aggregated per
horizon; shadow P&L is reported per latency scenario and per exit reason, STRUCTURAL_RV only.
"""

from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Optional


def _iter(path: Path):
    if not path.exists():
        return
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def _q(xs: list, q: float) -> Optional[float]:
    if not xs:
        return None
    s = sorted(xs)
    return s[min(len(s) - 1, int(q * len(s)))]


def summarize(root: str, days: Optional[list] = None) -> dict:
    rootp = Path(root)
    all_days = sorted(p.name for p in rootp.iterdir() if p.is_dir() and len(p.name) == 10) if rootp.is_dir() else []
    days = days or all_days
    out = {"root": str(rootp), "days": days, "games": {}, "signals": 0, "episodes": 0, "entries": 0, "rejects": Counter(),
           "z_abs": [], "safe_edge": [], "by_family": Counter(), "by_side": Counter(), "by_phase": Counter(),
           "lifetime": defaultdict(lambda: {"n": 0, "still": 0, "converged": 0, "fair_moved": 0, "pnl": []}),
           "fills": defaultdict(lambda: {"filled": 0, "nofill": 0, "slip": []}), "exits": Counter(), "pnl_by_scenario": defaultdict(list),
           "locks": 0, "cross_venue": 0, "episode_states": Counter(), "episode_max_abs_z": [], "episode_hold_ms": []}
    for day in days:
        d = rootp / day
        for g in sorted(p.name for p in d.iterdir() if p.is_dir() and p.name != "_global"):
            gd = d / g
            gstat = {"signals": 0, "episodes": 0, "entries": 0, "settled": False, "candidates_residuals": 0}
            for s in _iter(gd / "signals.jsonl"):
                if s.get("signal_type") == "CROSS_VENUE_DIAGNOSTIC":
                    out["cross_venue"] += 1
                    continue
                out["signals"] += 1
                gstat["signals"] += 1
                out["z_abs"].append(abs(s.get("z_score", 0.0)))
                out["safe_edge"].append(s.get("safe_edge", 0.0))
                out["by_family"][s.get("market_family")] += 1
                out["by_side"][s.get("side")] += 1
                out["by_phase"][f"{s.get('phase')}/P{s.get('period')}"] += 1
                if s.get("shadow_order_generated"):
                    out["entries"] += 1
                    gstat["entries"] += 1
                for r in s.get("reject_reason") or []:
                    out["rejects"][r] += 1
            for e in _iter(gd / "episodes.jsonl"):
                if e.get("transition") == "OPEN":
                    out["episodes"] += 1
                    gstat["episodes"] += 1
                elif e.get("transition") == "CLOSE":
                    out["episode_states"][e.get("state")] += 1
                    out["episode_max_abs_z"].append(e.get("max_abs_z", 0.0))
                    if e.get("closed_wall_ns") and e.get("opened_wall_ns"):
                        out["episode_hold_ms"].append((e["closed_wall_ns"] - e["opened_wall_ns"]) / 1e6)
            for c in _iter(gd / "counterfactual.jsonl"):
                h = out["lifetime"][int(c.get("horizon_ms", 0))]
                h["n"] += 1
                if c.get("signal_still_exists"):
                    h["still"] += 1
                if c.get("converged"):
                    h["converged"] += 1
                if c.get("fair_moved_more_than_market"):
                    h["fair_moved"] += 1
                if c.get("hypothetical_pnl_c") is not None:
                    h["pnl"].append(c["hypothetical_pnl_c"])
            for f in _iter(gd / "shadow_fills.jsonl"):
                if f.get("purpose") != "ENTRY" or f.get("liquidity") != "TAKER":
                    continue
                b = out["fills"][int(f.get("scenario_ms", -1))]
                if f.get("status") == "NO_FILL":
                    b["nofill"] += 1
                else:
                    b["filled"] += 1
                    if f.get("slippage_c") is not None:
                        b["slip"].append(f["slippage_c"])
            for x in _iter(gd / "exits.jsonl"):
                if x.get("result") == "NO_FILL":
                    continue
                out["exits"][x.get("reason")] += 1
                if x.get("realized_c") is not None:
                    out["pnl_by_scenario"][int(x.get("scenario_ms", -1))].append(x["realized_c"])
            for _ in _iter(gd / "locks.jsonl"):
                out["locks"] += 1
            if (gd / "settlement.jsonl").exists():
                gstat["settled"] = True
            out["games"][f"{day}/{g}"] = gstat
    z = out["z_abs"]
    rep = {
        "root": out["root"], "days": days, "games_observed": len(out["games"]), "games_with_signals": sum(1 for g in out["games"].values() if g["signals"]),
        "candidate_signals": out["signals"], "unique_episodes": out["episodes"], "hypothetical_entries": out["entries"],
        "cross_venue_diagnostic_rows": out["cross_venue"], "lock_opportunities": out["locks"],
        "rejects": dict(out["rejects"].most_common()), "by_family": dict(out["by_family"]), "by_side": dict(out["by_side"]), "by_phase": dict(out["by_phase"]),
        "abs_z": {"n": len(z), "median": _q(z, 0.5), "p90": _q(z, 0.9), "max": max(z) if z else None},
        "safe_edge_c": {"median": _q(out["safe_edge"], 0.5), "p90": _q(out["safe_edge"], 0.9)},
        "episode_close_states": dict(out["episode_states"]),
        "episode_lifetime_ms": {"n": len(out["episode_hold_ms"]), "median": _q(out["episode_hold_ms"], 0.5), "p10": _q(out["episode_hold_ms"], 0.1), "p90": _q(out["episode_hold_ms"], 0.9)},
        "residual_lifetime_curve": {str(h): {"n": v["n"], "still_exists_rate": None if not v["n"] else round(v["still"] / v["n"], 3),
                                             "converged_rate": None if not v["n"] else round(v["converged"] / v["n"], 3),
                                             "fair_moved_rate": None if not v["n"] else round(v["fair_moved"] / v["n"], 3),
                                             "median_hyp_pnl_c": _q(v["pnl"], 0.5)} for h, v in sorted(out["lifetime"].items())},
        "entry_fills_by_latency_ms": {str(k): {"filled": v["filled"], "nofill": v["nofill"], "median_slip_c": _q(v["slip"], 0.5)} for k, v in sorted(out["fills"].items())},
        "exits_by_reason": dict(out["exits"]),
        "shadow_pnl_c_by_scenario": {str(k): {"n": len(v), "sum": round(sum(v), 2), "mean": round(statistics.mean(v), 2) if v else None} for k, v in sorted(out["pnl_by_scenario"].items())},
        "per_game": out["games"],
        "note": "Counts only. No significance is claimed; episodes/games are the experimental units, ticks are not.",
    }
    return rep
