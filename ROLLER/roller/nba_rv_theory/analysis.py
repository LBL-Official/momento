"""Post-hoc research analytics over the event store (stdlib only; deterministic).

Three reports that are never combined into one headline number:
* MODEL_CALIBRATION — fair probabilities vs settlement (Brier, log loss, reliability, by family/phase/model).
* MICROSTRUCTURE — residual lifetime by |z| bucket, survival at horizons, convergence decomposition
  (target-price vs fair-value vs mixed), dislocation mechanism classification, lead/lag between families,
  100 ms accessibility.
* EXECUTION — fills by latency, decision-vs-arrival price gap, fees, realised shadow P&L by scenario/reason.

Units are episodes and games, never ticks. Season tag (preseason/regular/postseason) comes from the ESPN
season_type recorded with every game-state observation; summaries are always split by it.
"""

from __future__ import annotations

import json
import math
import random
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable, Optional

from roller.nba_rv_theory.store import EventStore

Z_BUCKETS = ((2.0, 2.5), (2.5, 3.0), (3.0, 4.0), (4.0, math.inf))
SURVIVAL_H = (50, 100, 150, 250, 500, 1000)
LEADLAG_H = (10, 25, 50, 100, 150, 250, 500, 1000, 2000)
SEASON = {1: "preseason", 2: "regular", 3: "postseason"}

# mechanism labels
ASYNC = "ASYNC_KALSHI_REPRICING"
PERSISTENT = "PERSISTENT_STRUCTURAL_RV"
FAIR_MOVED = "FAIR_VALUE_MOVED"
FEED_ORDERING = "GAME_STATE_FEED_ORDERING"
EXTERNAL_PRIOR = "EXTERNAL_PRIOR_DRIVEN"
STALE_EXTERNAL = "STALE_EXTERNAL_ARTIFACT"
UNKNOWN = "UNKNOWN"
# convergence decomposition
TARGET_CONV = "TARGET_PRICE_CONVERGED"
FAIR_CONV = "FAIR_VALUE_CONVERGED"
MIXED_CONV = "MIXED_CONVERGENCE"
NO_CONV = "NOT_CONVERGED"


def _lock_kind(l: dict) -> str:
    """Kind by ticker identity (records written before the relabel carry BASKET for a same-contract offset)."""
    if l.get("hedge_ticker") == l.get("position_ticker"):
        return "SAME_CONTRACT_OFFSET"
    return str(l.get("kind"))


def zbucket(z: float) -> str:
    az = abs(z)
    for lo, hi in Z_BUCKETS:
        if lo <= az < hi:
            return f"{lo}-{hi if hi != math.inf else 'inf'}"
    return "<2.0"


def _q(xs: list, q: float) -> Optional[float]:
    if not xs:
        return None
    s = sorted(xs)
    return s[min(len(s) - 1, int(q * len(s)))]


def _mean(xs: list) -> Optional[float]:
    return None if not xs else sum(xs) / len(xs)


def _rate(num: int, den: int) -> Optional[float]:
    return None if not den else round(num / den, 3)


def _family(ticker: str) -> str:
    return "winner" if ticker.startswith("KXNBAGAME") else ("spread" if ticker.startswith("KXNBASPREAD") else "total")


# ----------------------------------------------------------------------------------- game loading
class GameData:
    def __init__(self, store: EventStore, day: str, game: str) -> None:
        self.day, self.game = day, game
        self.signals = [r for r in store.iter_stream(day, game, "signals") if r.get("signal_type") == "STRUCTURAL_RV"]
        self.cross = [r for r in store.iter_stream(day, game, "signals") if r.get("signal_type") == "CROSS_VENUE_DIAGNOSTIC"]
        self.episodes_open = {r["episode_id"]: r for r in store.iter_stream(day, game, "episodes") if r.get("transition") == "OPEN"}
        self.episodes_close = {r["episode_id"]: r for r in store.iter_stream(day, game, "episodes") if r.get("transition") == "CLOSE"}
        self.cf = defaultdict(list)
        for r in store.iter_stream(day, game, "counterfactual"):
            self.cf[r["signal_id"]].append(r)
        for v in self.cf.values():
            v.sort(key=lambda r: r["horizon_ms"])
        self.fills = [r for r in store.iter_stream(day, game, "shadow_fills")]
        self.orders = {r["order_id"]: r for r in store.iter_stream(day, game, "shadow_orders")}
        self.exits = [r for r in store.iter_stream(day, game, "exits") if r.get("result") != "NO_FILL"]
        self.positions = [r for r in store.iter_stream(day, game, "positions")]
        self.locks = [r for r in store.iter_stream(day, game, "locks")]
        self.states = [r for r in store.iter_stream(day, game, "norm_state")]
        self.externals = [r for r in store.iter_stream(day, game, "norm_external")]
        self.live_external = [r for r in store.iter_stream(day, game, "live_external")]
        self.settlement = next(iter(store.iter_stream(day, game, "settlement")), None)
        # fair snapshots are only needed for calibration, which needs a settlement: skip the load otherwise (memory)
        self.fair = [r for r in store.iter_stream(day, game, "fair")] if self.settlement else []
        self.fair_ablation = [r for r in store.iter_stream(day, game, "fair_ablation")] if self.settlement else []
        self.tops = [r for r in store.iter_stream(day, game, "norm_market")]
        self.season = None
        for r in store.iter_stream(day, game, "raw_espn"):
            st = (r.get("payload") or {}).get("season_type")
            if st is not None:
                self.season = SEASON.get(int(st), str(st))
                break
        self.season = self.season or "unknown"


# ------------------------------------------------------------------------------- classification
def classify_episode(gd: GameData, ep_id: str, z_exit: float = 0.75, pre_window_ms: int = 2000) -> dict:
    """Mechanism + convergence decomposition for one episode, from its first signal's counterfactual path."""
    sigs = [s for s in gd.signals if s["episode_id"] == ep_id]
    if not sigs:
        return {"episode_id": ep_id, "mechanism": UNKNOWN, "convergence": NO_CONV, "confidence": "low", "reason": "no signal row"}
    sig = sigs[0]
    rows = [r for r in gd.cf.get(sig["signal_id"], []) if not r.get("unavailable")]
    t0 = sig["timestamp_ns"]
    out = {"episode_id": ep_id, "signal_id": sig["signal_id"], "ticker": sig["market_ticker"], "family": sig["market_family"],
           "side": sig["side"], "z": sig["z_score"], "zbucket": zbucket(sig["z_score"]), "phase": sig.get("phase"), "period": sig.get("period"),
           "prior_source": sig.get("prior_source"), "external_state": sig.get("external_state"), "n_nontarget": sig.get("n_nontarget_points")}
    if not rows:
        out.update({"mechanism": UNKNOWN, "convergence": NO_CONV, "confidence": "low", "reason": "no counterfactual rows"})
        return out
    # first horizon at which the residual is gone (|z| <= z_exit or sign flip)
    gone = next((r for r in rows if r.get("converged") or (r.get("z") is not None and r["z"] * sig["z_score"] < 0)), None)
    last = rows[-1]
    dm = (gone or last).get("market_delta") or 0.0
    df = (gone or last).get("fair_delta") or 0.0
    out.update({"delta_market": dm, "delta_fair": df, "gone_at_ms": None if gone is None else gone["horizon_ms"],
                "still_at_5s": next((r.get("signal_still_exists") for r in rows if r["horizon_ms"] == 5000), None),
                "still_at_30s": next((r.get("signal_still_exists") for r in rows if r["horizon_ms"] == 30000), None)})
    adm, adf = abs(dm), abs(df)
    if gone is not None:
        if adm >= 2 * adf and adm > 0:
            conv, conf = TARGET_CONV, "high" if adm >= 3 * adf else "medium"
        elif adf >= 2 * adm and adf > 0:
            conv, conf = FAIR_CONV, "high" if adf >= 3 * adm else "medium"
        else:
            conv, conf = MIXED_CONV, "medium"
    else:
        conv, conf = NO_CONV, "medium"
    out["convergence"] = conv
    # non-target top-of-book activity in the 2 s before the signal (same game, other tickers)
    pre_moves = sum(1 for t in gd.tops if t["ticker"] != sig["market_ticker"] and t0 - pre_window_ms * 1_000_000 <= t["wall_ns"] < t0)
    state_near = any(abs(s["wall_ns"] - t0) <= 3_000_000_000 for s in gd.states)
    out["nontarget_moves_pre2s"] = pre_moves
    out["state_change_within_3s"] = state_near
    mech, reason = UNKNOWN, "ambiguous"
    if sig.get("external_state") == "BETONLINE_STALE" and str(sig.get("prior_source", "")).startswith("BETONLINE"):
        mech, reason, conf = STALE_EXTERNAL, "signal fired while the external board was STALE and the prior is external", "medium"
    elif state_near and conv in (FAIR_CONV, MIXED_CONV):
        mech, reason, conf = FEED_ORDERING, "score/clock changed within 3 s and the fair did the converging", "medium"
    elif conv == FAIR_CONV:
        mech, reason = FAIR_MOVED, "residual disappeared because the inferred fair moved, target barely moved"
    elif conv == TARGET_CONV and pre_moves >= 2 and (gone is not None and gone["horizon_ms"] <= 5000):
        mech, reason = ASYNC, f"{pre_moves} non-target top changes in the 2 s before; target converged within {gone['horizon_ms']} ms with fair stable"
        conf = "high" if pre_moves >= 4 and gone["horizon_ms"] <= 1000 else "medium"
    elif out["still_at_5s"] and out["still_at_30s"] and adf < 0.01:
        mech, reason = PERSISTENT, "residual still present at 5 s and 30 s with a stable fair"
    elif sig.get("phase") == "pre" and str(sig.get("prior_source", "")).startswith("BETONLINE") and (sig.get("n_nontarget_points") or 0) < 6:
        mech, reason = EXTERNAL_PRIOR, "pregame signal with few non-target points: the external prior dominates the fair"
    elif conv == TARGET_CONV:
        mech, reason, conf = TARGET_CONV, "target converged without evidence of preceding non-target repricing", "medium"
    elif conv == MIXED_CONV:
        mech, reason, conf = UNKNOWN, "both target and fair moved comparably", "low"
    out.update({"mechanism": mech, "confidence": conf, "reason": reason})
    return out


# ------------------------------------------------------------------------------------- lead/lag
def leadlag(gd: GameData, min_move_c: float = 1.0, period_filter: Optional[int] = None) -> dict:
    """P(family B has a >= min_move_c mid move within h after a >= min_move_c mid move of family A).
    ``period_filter`` restricts moves to one game period (state at the time of the move)."""
    moves = []
    last = {}
    periods = sorted(((s_["wall_ns"], s_.get("period")) for s_ in gd.states), key=lambda x: x[0]) if period_filter is not None else []
    pi = 0
    for t in gd.tops:
        if period_filter is not None:
            while pi + 1 < len(periods) and periods[pi + 1][0] <= t["wall_ns"]:
                pi += 1
            cur = periods[pi][1] if periods and periods[pi][0] <= t["wall_ns"] else None
            if cur != period_filter:
                continue
        if t.get("bid_e4") is None or t.get("ask_e4") is None:
            continue
        mid = (t["bid_e4"] + t["ask_e4"]) / 200.0
        prev = last.get(t["ticker"])
        last[t["ticker"]] = mid
        if prev is not None and abs(mid - prev) >= min_move_c:
            moves.append((t["wall_ns"], _family(t["ticker"]), t["ticker"]))
    moves.sort()
    fams = ("winner", "spread", "total")
    out = {f"{a}->{b}": {"n": 0, **{str(h): 0 for h in LEADLAG_H}} for a in fams for b in fams if a != b}
    for i, (t, fa, tk) in enumerate(moves):
        for fb in fams:
            if fb == fa:
                continue
            k = f"{fa}->{fb}"
            out[k]["n"] += 1
            for j in range(i + 1, len(moves)):
                t2, fb2, _ = moves[j]
                dt = (t2 - t) / 1e6
                if dt > LEADLAG_H[-1]:
                    break
                if fb2 == fb:
                    for h in LEADLAG_H:
                        if dt <= h:
                            out[k][str(h)] += 1
                    break
    for k, v in out.items():
        n = v["n"]
        for h in LEADLAG_H:
            v[str(h)] = _rate(v[str(h)], n)
    out["_moves"] = len(moves)
    return out


# -------------------------------------------------------------------------------- microstructure
def microstructure(games: list) -> dict:
    byz = defaultdict(lambda: {"episodes": 0, "entries": 0, "lifetime_ms": [], "surv": {str(h): [0, 0] for h in SURVIVAL_H},
                               "closed": Counter(), "conv": Counter(), "mech": Counter(), "locks": 0, "acc100": [0, 0],
                               "pnl100_accessible": [], "mark60_accessible": [], "mark60": [], "fill_prob": defaultdict(lambda: [0, 0]),
                               "gross_edge_at_fill": defaultdict(list), "net_edge_at_fill": defaultdict(list)})
    classified = []
    ll_total = None
    for gd in games:
        ep_z = {}
        for ep_id, op in gd.episodes_open.items():
            zb = zbucket(op["entry_z"])
            ep_z[ep_id] = zb
            b = byz[zb]
            b["episodes"] += 1
            cl = gd.episodes_close.get(ep_id)
            if cl:
                b["closed"][cl["state"]] += 1
                if cl.get("closed_wall_ns") and op.get("opened_wall_ns"):
                    b["lifetime_ms"].append((cl["closed_wall_ns"] - op["opened_wall_ns"]) / 1e6)
            c = classify_episode(gd, ep_id)
            c["game"] = gd.game
            c["season"] = gd.season
            classified.append(c)
            b["conv"][c["convergence"]] += 1
            b["mech"][c["mechanism"]] += 1
            if any(l.get("episode_id") == ep_id and _lock_kind(l) != "SAME_CONTRACT_OFFSET" for l in gd.locks):
                b["locks"] += 1
        for sig in gd.signals:
            zb = ep_z.get(sig["episode_id"], zbucket(sig["z_score"]))
            b = byz[zb]
            if sig.get("shadow_order_generated"):
                b["entries"] += 1
            rows = {r["horizon_ms"]: r for r in gd.cf.get(sig["signal_id"], []) if not r.get("unavailable")}
            for h in SURVIVAL_H:
                r = rows.get(h)
                if r is not None:
                    b["surv"][str(h)][1] += 1
                    if r.get("signal_still_exists"):
                        b["surv"][str(h)][0] += 1
            r100 = rows.get(100)
            if r100 is not None:
                b["acc100"][1] += 1
                if r100.get("accessible"):
                    b["acc100"][0] += 1
            r60 = rows.get(60000)
            if r60 is not None and r60.get("hypothetical_pnl_c") is not None:
                b["mark60"].append(r60["hypothetical_pnl_c"])
                if r100 is not None and r100.get("accessible"):
                    b["mark60_accessible"].append(r60["hypothetical_pnl_c"])
        for f in gd.fills:
            if f.get("purpose") != "ENTRY" or f.get("liquidity") != "TAKER":
                continue
            o = gd.orders.get(f["order_id"]) or {}
            sig = next((s for s in gd.signals if s["signal_id"] == o.get("signal_id")), None)
            if sig is None:
                continue
            zb = ep_z.get(sig["episode_id"], zbucket(sig["z_score"]))
            b = byz[zb]
            fp = b["fill_prob"][str(f["scenario_ms"])]
            fp[1] += 1
            if f.get("status") != "NO_FILL":
                fp[0] += 1
                fair_c = 100.0 * sig["fair_probability"] if sig["side"] == "YES" else 100.0 * (1 - sig["fair_probability"])
                gross = fair_c - f["avg_price_c"]
                b["gross_edge_at_fill"][str(f["scenario_ms"])].append(gross)
                b["net_edge_at_fill"][str(f["scenario_ms"])].append(gross - f["fee_c"] / max(1, f["filled_qty"]))
        for x in gd.exits:
            if x.get("scenario_ms") == 100 and x.get("realized_c") is not None:
                sig = next((s for s in gd.signals if s["episode_id"] == x["episode_id"]), None)
                if sig is None:
                    continue
                zb = ep_z.get(x["episode_id"], zbucket(sig["z_score"]))
                r100 = next((r for r in gd.cf.get(sig["signal_id"], []) if r["horizon_ms"] == 100), None)
                if r100 is not None and r100.get("accessible"):
                    byz[zb]["pnl100_accessible"].append(x["realized_c"])
        ll = leadlag(gd)
        if ll_total is None:
            ll_total = {k: (dict(v) if isinstance(v, dict) else v) for k, v in ll.items()}
            for k, v in ll_total.items():
                if isinstance(v, dict):
                    v["_games"] = [(gd.game, ll[k]["n"])]
        else:
            for k, v in ll.items():
                if isinstance(v, dict):
                    agg = ll_total[k]
                    n0, n1 = agg["n"], v["n"]
                    for h in LEADLAG_H:
                        a0, a1 = agg[str(h)] or 0.0, v[str(h)] or 0.0
                        agg[str(h)] = None if n0 + n1 == 0 else round((a0 * n0 + a1 * n1) / (n0 + n1), 3)
                    agg["n"] = n0 + n1
                    agg["_games"].append((gd.game, n1))
                else:
                    ll_total[k] += v
    table = {}
    for zb, b in sorted(byz.items()):
        table[zb] = {
            "episodes": b["episodes"], "entries": b["entries"],
            "lifetime_ms": {"n": len(b["lifetime_ms"]), "median": _q(b["lifetime_ms"], 0.5), "p25": _q(b["lifetime_ms"], 0.25), "p75": _q(b["lifetime_ms"], 0.75)},
            "survival": {h: _rate(v[0], v[1]) for h, v in b["surv"].items()},
            "convergence_pct": _rate(b["closed"].get("CONVERGED", 0), sum(b["closed"].values())),
            "invalidation_pct": _rate(b["closed"].get("INVALIDATED", 0), sum(b["closed"].values())),
            "target_price_converged_pct": _rate(b["conv"].get(TARGET_CONV, 0), b["episodes"]),
            "fair_value_moved_pct": _rate(b["conv"].get(FAIR_CONV, 0), b["episodes"]),
            "mixed_pct": _rate(b["conv"].get(MIXED_CONV, 0), b["episodes"]),
            "lock_pct": _rate(b["locks"], b["episodes"]),
            "mechanisms": dict(b["mech"]),
            "accessible_100ms": _rate(b["acc100"][0], b["acc100"][1]),
            "fill_probability": {k: _rate(v[0], v[1]) for k, v in sorted(b["fill_prob"].items(), key=lambda kv: int(kv[0]))},
            "gross_edge_at_fill_c": {k: round(_mean(v), 2) for k, v in sorted(b["gross_edge_at_fill"].items(), key=lambda kv: int(kv[0])) if v},
            "net_edge_at_fill_c": {k: round(_mean(v), 2) for k, v in sorted(b["net_edge_at_fill"].items(), key=lambda kv: int(kv[0])) if v},
            "realized_100ms_given_accessible_c": {"n": len(b["pnl100_accessible"]), "mean": None if not b["pnl100_accessible"] else round(_mean(b["pnl100_accessible"]), 2)},
            "mark60s_c": {"n": len(b["mark60"]), "median": _q(b["mark60"], 0.5)},
        }
    mech_counts = Counter(c["mechanism"] for c in classified)
    conv_counts = Counter(c["convergence"] for c in classified)
    ll_by_period = {}
    for per in (1, 2, 3, 4):
        acc = None
        for gd in games:
            ll = leadlag(gd, period_filter=per)
            if acc is None:
                acc = {k: (dict(v) if isinstance(v, dict) else v) for k, v in ll.items()}
            else:
                for k, v in ll.items():
                    if isinstance(v, dict):
                        a0 = acc[k]
                        n0, n1 = a0["n"], v["n"]
                        for h in LEADLAG_H:
                            x0, x1 = a0[str(h)] or 0.0, v[str(h)] or 0.0
                            a0[str(h)] = None if n0 + n1 == 0 else round((x0 * n0 + x1 * n1) / (n0 + n1), 3)
                        a0["n"] = n0 + n1
                    else:
                        acc[k] += v
        if acc:
            ll_by_period[f"P{per}"] = {k: v for k, v in acc.items() if isinstance(v, dict) and v["n"]}
    return {"by_z_bucket": table, "mechanisms": dict(mech_counts), "convergence_decomposition": dict(conv_counts),
            "episodes_classified": classified, "leadlag": ll_total or {}, "leadlag_by_period": ll_by_period}


# ------------------------------------------------------------------------------- calibration
def model_calibration(games: list, seed: int = 7, source: str = "fair", model_id: Optional[str] = None) -> dict:
    rows = []
    for gd in games:
        if not gd.settlement:
            continue
        labels = gd.settlement.get("labels") or {}
        for r in (gd.fair if source == "fair" else gd.fair_ablation):
            if model_id is not None and r.get("model_id") != model_id:
                continue
            lab = labels.get(r["ticker"])
            if lab is None:
                continue
            rows.append((gd.game, r.get("model_version"), r["family"], r.get("phase"), float(r["p_fair"]), float(r.get("p_lcb") or 0), float(r.get("p_ucb") or 1), 1.0 if lab else 0.0, gd.season))
    if not rows:
        return {"n_rows": 0, "n_games": 0, "note": "no settled games with fair snapshots yet"}
    def metrics(sub):
        n = len(sub)
        brier = sum((p - y) ** 2 for _, _, _, _, p, _, _, y, _ in sub) / n
        ll = -sum(y * math.log(max(p, 1e-6)) + (1 - y) * math.log(max(1 - p, 1e-6)) for _, _, _, _, p, _, _, y, _ in sub) / n
        bins = defaultdict(lambda: [0, 0.0, 0.0])
        for _, _, _, _, p, _, _, y, _ in sub:
            k = min(9, int(p * 10))
            bins[k][0] += 1
            bins[k][1] += p
            bins[k][2] += y
        rel = {f"{k / 10:.1f}-{(k + 1) / 10:.1f}": {"n": v[0], "mean_p": round(v[1] / v[0], 3), "freq": round(v[2] / v[0], 3)} for k, v in sorted(bins.items())}
        # interval coverage: outcome frequency inside [lcb, ucb] per bin (reported as a rough check only)
        cov = sum(1 for _, _, _, _, p, lo, hi, y, _ in sub if (lo <= y <= hi) or (y == 1.0 and hi >= 0.5) or (y == 0.0 and lo <= 0.5)) / n
        return {"n_rows": n, "brier": round(brier, 4), "log_loss": round(ll, 4), "reliability": rel, "rough_coverage": round(cov, 3)}
    out = {"all": metrics(rows), "n_games": len({r[0] for r in rows})}
    for key, idx in (("by_family", 2), ("by_phase", 3), ("by_model", 1), ("by_season", 8)):
        out[key] = {}
        for val in sorted({r[idx] for r in rows}, key=str):
            out[key][str(val)] = metrics([r for r in rows if r[idx] == val])
    # game-block bootstrap of the Brier score (deterministic seed)
    by_game = defaultdict(list)
    for r in rows:
        by_game[r[0]].append(r)
    games_list = sorted(by_game)
    rng = random.Random(seed)
    briers = []
    for _ in range(200):
        pick = [games_list[rng.randrange(len(games_list))] for _ in games_list]
        sub = [r for g in pick for r in by_game[g]]
        briers.append(sum((p - y) ** 2 for _, _, _, _, p, _, _, y, _ in sub) / len(sub))
    out["brier_game_bootstrap_95"] = [round(_q(briers, 0.025), 4), round(_q(briers, 0.975), 4)]
    out["note"] = "fair snapshots are autocorrelated within a game; the game-block bootstrap is the honest interval"
    return out


# --------------------------------------------------------------------------------- execution
def execution(games: list) -> dict:
    by_lat = defaultdict(lambda: {"filled": 0, "nofill": 0, "partial": 0, "slip": [], "gap_decision_vs_arrival": [], "fees_c": 0.0})
    pnl = defaultdict(list)
    by_reason = defaultdict(list)
    depth_at_decision = []
    for gd in games:
        for f in gd.fills:
            if f.get("purpose") != "ENTRY" or f.get("liquidity") != "TAKER":
                continue
            b = by_lat[str(f["scenario_ms"])]
            if f.get("status") == "NO_FILL":
                b["nofill"] += 1
                continue
            b["filled" if f["status"] == "FILLED" else "partial"] += 1
            if f.get("slippage_c") is not None:
                b["slip"].append(f["slippage_c"])
            o = gd.orders.get(f["order_id"]) or {}
            if o.get("decision_price_c") is not None:
                b["gap_decision_vs_arrival"].append(f["avg_price_c"] - o["decision_price_c"])
            b["fees_c"] += f.get("fee_c") or 0.0
        for x in gd.exits:
            if x.get("realized_c") is not None:
                pnl[str(x["scenario_ms"])].append(x["realized_c"])
                by_reason[x["reason"]].append(x["realized_c"])
        for s in gd.signals:
            if s.get("shadow_order_generated"):
                depth_at_decision.append((s.get("depth_ask_h") if s["side"] == "YES" else s.get("depth_bid_h")) or 0)
    return {
        "fills_by_latency_ms": {k: {"fill_rate": _rate(v["filled"] + v["partial"], v["filled"] + v["partial"] + v["nofill"]), "filled": v["filled"], "partial": v["partial"],
                                    "nofill": v["nofill"], "median_slip_c": _q(v["slip"], 0.5), "mean_gap_decision_vs_arrival_c": None if not v["gap_decision_vs_arrival"] else round(_mean(v["gap_decision_vs_arrival"]), 3),
                                    "fees_c": round(v["fees_c"], 2)} for k, v in sorted(by_lat.items(), key=lambda kv: int(kv[0]))},
        "realized_c_by_scenario": {k: {"n": len(v), "sum": round(sum(v), 2), "mean": round(_mean(v), 2)} for k, v in sorted(pnl.items(), key=lambda kv: int(kv[0]))},
        "realized_c_by_exit_reason": {k: {"n": len(v), "sum": round(sum(v), 2)} for k, v in by_reason.items()},
        "depth_at_decision_contracts": {"n": len(depth_at_decision), "median": None if not depth_at_decision else _q(depth_at_decision, 0.5) / 100.0},
        "maker_fills": sum(1 for gd in games for f in gd.fills if f.get("liquidity") == "MAKER"),
    }


# ---------------------------------------------------------------------------------- breakdowns
def breakdowns(games: list) -> dict:
    """Episodes and 100 ms edge by family, game period, liquidity regime, mechanism and season (section 31)."""
    rows = []
    for gd in games:
        cls = {c["episode_id"]: c for c in (classify_episode(gd, ep) for ep in gd.episodes_open)}
        exits100 = {x["episode_id"]: x for x in gd.exits if x.get("scenario_ms") == 100 and x.get("realized_c") is not None}
        for sig in gd.signals:
            r100 = next((r for r in gd.cf.get(sig["signal_id"], []) if r["horizon_ms"] == 100), None)
            depth = (sig.get("depth_ask_h") if sig["side"] == "YES" else sig.get("depth_bid_h")) or 0
            rows.append({"family": sig["market_family"], "period": f"P{sig.get('period')}" if sig.get("phase") == "in" else "pre",
                         "depth_contracts": depth / 100.0, "mechanism": cls.get(sig["episode_id"], {}).get("mechanism", UNKNOWN),
                         "convergence": cls.get(sig["episode_id"], {}).get("convergence", NO_CONV), "season": gd.season, "game": gd.game,
                         "zb": zbucket(sig["z_score"]), "accessible100": bool(r100 and r100.get("accessible")),
                         "realized100": exits100.get(sig["episode_id"], {}).get("realized_c"), "entry": bool(sig.get("shadow_order_generated"))})
    if not rows:
        return {"n": 0}
    depths = sorted(r["depth_contracts"] for r in rows)
    t1, t2 = _q(depths, 1 / 3), _q(depths, 2 / 3)
    for r in rows:
        r["liquidity"] = "thin" if r["depth_contracts"] <= t1 else ("mid" if r["depth_contracts"] <= t2 else "deep")
    def agg(key):
        out = {}
        for val in sorted({r[key] for r in rows}, key=str):
            sub = [r for r in rows if r[key] == val]
            real = [r["realized100"] for r in sub if r["realized100"] is not None]
            out[str(val)] = {"signals": len(sub), "entries": sum(1 for r in sub if r["entry"]), "games": len({r["game"] for r in sub}),
                             "accessible_100ms": _rate(sum(1 for r in sub if r["accessible100"]), len(sub)),
                             "target_price_converged": _rate(sum(1 for r in sub if r["convergence"] == TARGET_CONV), len(sub)),
                             "realized_100ms_c": {"n": len(real), "mean": None if not real else round(_mean(real), 2)}}
        return out
    return {"n": len(rows), "liquidity_terciles_contracts": [t1, t2], "by_family": agg("family"), "by_period": agg("period"),
            "by_liquidity": agg("liquidity"), "by_mechanism": agg("mechanism"), "by_season": agg("season"), "by_z": agg("zb"),
            "episodes_per_game": round(sum(len(g.episodes_open) for g in games) / max(1, len(games)), 2)}


# -------------------------------------------------------------------------------- feed health
def betonline_movements(store: EventStore, days: list, games: list) -> dict:
    """Every detected BetOnline line movement with the polling context that bounds its observation latency."""
    polls = sorted((r for d in days for r in store.iter_stream(d, None, "betonline_polls") if not r.get("skipped")), key=lambda r: r["wall_ns"])
    moves = []
    for gd in games:
        prev = None
        for e in gd.externals:
            if e.get("status") != "open":
                prev = e
                continue
            if prev is not None and prev.get("status") == "open" and (e.get("spread_home_line"), e.get("total_line"), e.get("ml_home_american"),
                                                                       e.get("spread_home_american"), e.get("total_over_american")) != \
                    (prev.get("spread_home_line"), prev.get("total_line"), prev.get("ml_home_american"), prev.get("spread_home_american"), prev.get("total_over_american")):
                t = e["wall_ns"]
                p_prev = max((p for p in polls if p["wall_ns"] < t), key=lambda p: p["wall_ns"], default=None)
                interval_ms = None if p_prev is None else (t - p_prev["wall_ns"]) / 1e6
                req_ms = None if not (e.get("request_start_ns") and e.get("response_end_ns")) else (e["response_end_ns"] - e["request_start_ns"]) / 1e6
                kalshi_before = sum(1 for m in gd.tops if t - 2_000_000_000 <= m["wall_ns"] < t)
                kalshi_after = sum(1 for m in gd.tops if t <= m["wall_ns"] < t + 2_000_000_000)
                espn_near = any(abs(s_["wall_ns"] - t) <= 5_000_000_000 for s_ in gd.states)
                moves.append({"game": gd.game, "wall_ns": t, "post_tip": e.get("post_tip"), "prev": {"spread": prev.get("spread_home_line"), "total": prev.get("total_line"), "ml": prev.get("ml_home_american")},
                              "new": {"spread": e.get("spread_home_line"), "total": e.get("total_line"), "ml": e.get("ml_home_american")},
                              "poll_interval_ms": interval_ms, "request_duration_ms": req_ms, "kalshi_top_changes_2s_before": kalshi_before,
                              "kalshi_top_changes_2s_after": kalshi_after, "espn_state_change_within_5s": espn_near,
                              "observation_latency_upper_bound_ms": None if interval_ms is None or req_ms is None else interval_ms + req_ms})
            prev = e
    ub = [m["observation_latency_upper_bound_ms"] for m in moves if m["observation_latency_upper_bound_ms"] is not None]
    return {"n_movements": len(moves), "post_tip_movements": sum(1 for m in moves if m["post_tip"]),
            "observation_latency_upper_bound_ms": {"median": _q(ub, 0.5), "p90": _q(ub, 0.9)},
            "kalshi_moved_before_share": _rate(sum(1 for m in moves if m["kalshi_top_changes_2s_before"]), len(moves)),
            "kalshi_moved_after_share": _rate(sum(1 for m in moves if m["kalshi_top_changes_2s_after"]), len(moves)),
            "movements": moves[-200:], "note": "latency is bounded by poll interval + request duration; no sub-second claim from a 5-60 s poll"}


def feed_health(store: EventStore, days: list, games: list) -> dict:
    polls = [r for d in days for r in store.iter_stream(d, None, "betonline_polls")]
    ok = [r for r in polls if not r.get("skipped")]
    lat = [(r["league_end_ns"] - r["request_start_ns"]) / 1e6 for r in ok if r.get("league_end_ns") and r.get("request_start_ns")]
    conns = [r for d in days for r in store.iter_stream(d, None, "raw_conn")]
    gaps = sum(1 for r in conns if (r.get("payload") or {}).get("state") == "gap")
    reconnects = sum(1 for r in conns if (r.get("payload") or {}).get("state") == "disconnected")
    ext_states = Counter(e.get("state") for gd in games for e in gd.externals)
    changes = sum(1 for gd in games for i, e in enumerate(gd.externals[1:], 1) if e.get("change_count", 0) > gd.externals[i - 1].get("change_count", 0))
    post_tip = sum(1 for gd in games for e in gd.live_external)
    anomalies = sum(1 for gd in games for s in gd.states if s.get("anomaly"))
    return {"betonline_polls": len(polls), "successful_polls": len(ok), "failed_or_skipped": len(polls) - len(ok),
            "poll_latency_ms": {"median": _q(lat, 0.5), "p90": _q(lat, 0.9)}, "changes_detected": changes, "post_tip_observations": post_tip,
            "external_states": dict(ext_states), "kalshi_gaps": gaps, "kalshi_reconnects": reconnects, "espn_anomalies": anomalies}


# ----------------------------------------------------------------------------------- reports
def build_report(root: str, days: Optional[list] = None, label: str = "daily") -> dict:
    store = EventStore(root, read_only=True)
    days = days or store.days()
    games = [GameData(store, d, g) for d in days for g in store.games(d)]
    with_signals = [g for g in games if g.signals]
    seasons = Counter(g.season for g in games)
    micro = microstructure(games)
    rep = {
        "label": label, "days": days, "root": str(store.root),
        "feed_health": feed_health(store, days, games),
        "BETONLINE_LATENCY": betonline_movements(store, days, games),
        "games": {"monitored": len(games), "with_signals": len(with_signals), "settled": sum(1 for g in games if g.settlement),
                  "by_season": dict(seasons), "mapping": {g.game: {"betonline": any(e.get("status") == "open" for e in g.externals)} for g in games}},
        "sample": {"ticks_norm_market": sum(len(g.tops) for g in games), "signals": sum(len(g.signals) for g in games),
                   "cross_venue_rows": sum(len(g.cross) for g in games), "unique_episodes": sum(len(g.episodes_open) for g in games),
                   "entries": sum(1 for g in games for s in g.signals if s.get("shadow_order_generated")), "unique_games_with_episodes": len(with_signals)},
        "by_season": {},
        "MICROSTRUCTURE": {k: v for k, v in micro.items() if k != "episodes_classified"},
        "MODEL_CALIBRATION": model_calibration(games),
        "MODEL_CALIBRATION_ABLATION_PRIOR_ONLY": model_calibration(games, source="fair_ablation", model_id="PRIOR_ONLY"),
        "MODEL_CALIBRATION_ABLATION_NO_SAME_FAMILY": model_calibration(games, source="fair_ablation", model_id="NO_SAME_FAMILY"),
        "BREAKDOWNS": breakdowns(games),
        "EXECUTION": execution(games),
        "locks": {"cross_contract_opportunities": sum(1 for g in games for l in g.locks if _lock_kind(l) != "SAME_CONTRACT_OFFSET"),
                  "by_kind": dict(Counter(_lock_kind(l) for g in games for l in g.locks)),
                  "same_contract_offsets": sum(1 for g in games for l in g.locks if _lock_kind(l) == "SAME_CONTRACT_OFFSET"),
                  "guaranteed_profit_c_cross_contract": round(sum(l.get("profit_c", 0) for g in games for l in g.locks if _lock_kind(l) != "SAME_CONTRACT_OFFSET"), 2),
                  "guaranteed_profit_c_offsets": round(sum(l.get("profit_c", 0) for g in games for l in g.locks if _lock_kind(l) == "SAME_CONTRACT_OFFSET"), 2)},
        "warnings": [],
        "note": "Counts and rates only. Episodes/games are the units; no significance is claimed from a small N.",
    }
    for season in sorted(seasons):
        sub = [g for g in games if g.season == season]
        m = microstructure(sub)
        rep["by_season"][season] = {"games": len(sub), "episodes": sum(len(g.episodes_open) for g in sub),
                                    "by_z_bucket": m["by_z_bucket"], "mechanisms": m["mechanisms"], "convergence_decomposition": m["convergence_decomposition"]}
    rep["episodes_classified"] = micro["episodes_classified"]
    fh = rep["feed_health"]
    if fh["external_states"].get("BETONLINE_STALE"):
        rep["warnings"].append("BETONLINE_STALE periods observed")
    if fh["kalshi_gaps"] or fh["kalshi_reconnects"]:
        rep["warnings"].append("Kalshi gaps/reconnects observed")
    rep["warnings"].append("FEE_UNVERIFIED for KXNBASPREAD/KXNBATOTAL (metadata only)")
    if rep["sample"]["unique_episodes"] < 30:
        rep["warnings"].append(f"small N: {rep['sample']['unique_episodes']} episodes")
    if (rep["MODEL_CALIBRATION"].get("all") or {}).get("n_rows", rep["MODEL_CALIBRATION"].get("n_rows", 0)) == 0:
        rep["warnings"].append("model calibration: no settled games with fair snapshots")
    return rep


def render_markdown(rep: dict) -> str:
    L = [f"# NBA RV Theory {rep['label']} report — {', '.join(rep['days'])}", "", f"Store: `{rep['root']}`", ""]
    fh = rep["feed_health"]
    L += ["## Feed health", f"- BetOnline polls {fh['betonline_polls']} (ok {fh['successful_polls']}, failed/skipped {fh['failed_or_skipped']}), latency median {fh['poll_latency_ms']['median']} ms, changes {fh['changes_detected']}, post-tip observations {fh['post_tip_observations']}",
          f"- external states: {fh['external_states']}", f"- Kalshi gaps {fh['kalshi_gaps']}, reconnects {fh['kalshi_reconnects']}; ESPN anomalies {fh['espn_anomalies']}", ""]
    g = rep["games"]
    bl = rep.get("BETONLINE_LATENCY", {})
    L += ["## BetOnline movements", f"- movements {bl.get('n_movements')} (post-tip {bl.get('post_tip_movements')}), observation latency upper bound median {bl.get('observation_latency_upper_bound_ms', {}).get('median')} ms, Kalshi moved within 2 s before {bl.get('kalshi_moved_before_share')} / after {bl.get('kalshi_moved_after_share')}", ""]
    L += ["## Games", f"- monitored {g['monitored']}, with signals {g['with_signals']}, settled {g['settled']}, by season {g['by_season']}", ""]
    s = rep["sample"]
    L += ["## Sample (units)", f"- ticks (top-of-book changes) {s['ticks_norm_market']}; signals {s['signals']}; unique episodes {s['unique_episodes']}; entries {s['entries']}; games with episodes {s['unique_games_with_episodes']}; cross-venue rows {s['cross_venue_rows']}", ""]
    m = rep["MICROSTRUCTURE"]
    L += ["## MICROSTRUCTURE", f"- mechanisms: {m['mechanisms']}", f"- convergence decomposition: {m['convergence_decomposition']}", "",
          "| z bucket | episodes | entries | median life ms | surv 50 | surv 100 | surv 150 | surv 250 | surv 500 | surv 1s | conv % | inval % | target-conv % | fair-moved % | lock % | acc 100ms | fill 100ms | net edge@100 |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for zb, b in m["by_z_bucket"].items():
        sv = b["survival"]
        L.append(f"| {zb} | {b['episodes']} | {b['entries']} | {b['lifetime_ms']['median']} | {sv.get('50')} | {sv.get('100')} | {sv.get('150')} | {sv.get('250')} | {sv.get('500')} | {sv.get('1000')} | {b['convergence_pct']} | {b['invalidation_pct']} | {b['target_price_converged_pct']} | {b['fair_value_moved_pct']} | {b['lock_pct']} | {b['accessible_100ms']} | {b['fill_probability'].get('100')} | {b['net_edge_at_fill_c'].get('100')} |")
    L += ["", "Lead/lag P(B moves within h after A moves):"]
    for k, v in m["leadlag"].items():
        if isinstance(v, dict):
            L.append(f"- {k}: n={v['n']} " + " ".join(f"{h}ms={v[str(h)]}" for h in LEADLAG_H))
    bd = rep.get("BREAKDOWNS", {})
    if bd.get("n"):
        L += ["", "Breakdowns (signals / entries / accessible 100 ms / target-price converged / realised 100 ms mean c):"]
        for key in ("by_family", "by_period", "by_liquidity", "by_mechanism", "by_season"):
            L.append(f"- {key}: " + "; ".join(f"{k}: {v['signals']}/{v['entries']}/{v['accessible_100ms']}/{v['target_price_converged']}/{v['realized_100ms_c']['mean']}" for k, v in bd[key].items()))
        L.append(f"- episodes per game {bd['episodes_per_game']}, liquidity terciles (contracts at decision) {bd['liquidity_terciles_contracts']}")
    c = rep["MODEL_CALIBRATION"]
    L += ["", "## MODEL_CALIBRATION", f"- {json.dumps({k: c[k] for k in c if k in ('n_rows', 'n_games', 'all', 'brier_game_bootstrap_95', 'note')}, default=str)[:1500]}"]
    for abl in ("MODEL_CALIBRATION_ABLATION_PRIOR_ONLY", "MODEL_CALIBRATION_ABLATION_NO_SAME_FAMILY"):
        a = rep.get(abl) or {}
        L.append(f"- {abl}: brier {(a.get('all') or {}).get('brier')} log_loss {(a.get('all') or {}).get('log_loss')} rows {(a.get('all') or {}).get('n_rows', a.get('n_rows'))}")
    L.append("")
    e = rep["EXECUTION"]
    L += ["## EXECUTION", f"- fills by latency: {e['fills_by_latency_ms']}", f"- realized by scenario: {e['realized_c_by_scenario']}", f"- by exit reason: {e['realized_c_by_exit_reason']}", f"- depth at decision (contracts): {e['depth_at_decision_contracts']}", ""]
    L += ["## Locks", f"- {rep['locks']}", "", "## Warnings"] + [f"- {w}" for w in rep["warnings"]] + ["", rep["note"], ""]
    return "\n".join(L)


def write_report(root: str, out_dir: str, days: Optional[list] = None, label: str = "daily") -> dict:
    rep = build_report(root, days, label)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = label if label != "daily" else "-".join(rep["days"]) or "empty"
    (out / f"{stem}.json").write_text(json.dumps(rep, indent=1, default=str))
    (out / f"{stem}.md").write_text(render_markdown(rep))
    summary = {k: rep[k] for k in ("label", "days", "games", "sample", "warnings", "locks")}
    summary["mechanisms"] = rep["MICROSTRUCTURE"]["mechanisms"]
    summary["by_z_bucket"] = {zb: {k: b[k] for k in ("episodes", "entries", "accessible_100ms", "target_price_converged_pct", "fair_value_moved_pct")} for zb, b in rep["MICROSTRUCTURE"]["by_z_bucket"].items()}
    summary["calibration"] = {k: rep["MODEL_CALIBRATION"].get(k) for k in ("n_rows", "n_games", "brier_game_bootstrap_95")}
    summary["calibration"]["all"] = {k: v for k, v in (rep["MODEL_CALIBRATION"].get("all") or {}).items() if k in ("brier", "log_loss", "n_rows")}
    return {"json": str(out / f"{stem}.json"), "md": str(out / f"{stem}.md"), "summary": summary}
