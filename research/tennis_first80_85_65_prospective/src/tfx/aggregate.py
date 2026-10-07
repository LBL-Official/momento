"""Aggregate statistics from the ledgers (pure functions over lists of row dicts; no I/O).

Sample definitions (frozen, PREREGISTRATION section 9):

* PROSPECTIVE   a match whose first book observation is at/after the study start (the freeze timestamp);
                everything earlier is PRE_STUDY_EXPLORATORY and is reported in its own table, never merged.
* SIGNAL-PRIMARY  prospective AND the canonical candidate was INPLAY_CONFIRMED with no gap at the crossing
                (``in_signal_primary``). Structural (midpoint-only) statistics use this sample.
* EXECUTION-REALISTIC  signal-primary AND the primary SHADOW lifecycle (1,250 contracts, pessimistic queue,
                250 ms latency) holds a strategy trade AND the signal carries none of ``EXCLUSION_FLAGS`` AND its P&L is
                resolved. Every other primary signal is counted under an explicit exclusion reason.

Win / loss definitions for the binomial: WIN = every filled contract exited on the resting 85 sell;
LOSS = the 65 stop fired with ZERO contracts on the target (whether or not the midpoint had touched 85 first);
PARTIAL_TARGET_THEN_STOP and settlement-resolved trades are reported separately and are NOT forced into W/L.
"""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict

from . import config as C
from . import fees as F
from . import fillaudit as FAU
from . import statsx as S

EXCLUSION_FLAGS = (
    "ENTRY_SEQUENCE_UNCERTAIN", "TARGET_SEQUENCE_UNCERTAIN", "STOP_SEQUENCE_UNCERTAIN", "ORDERBOOK_GAP", "STALE_BOOK",
    "BAD_SEQUENCE_NUMBER", "TRADE_FEED_GAP", "CLOCK/TIMESTAMP_GAP", "STRUCT_PATH_GAP", "TRADE_SIDE_MISSING",
    "SETTLEMENT_UNKNOWN", "MIDPOINT_UNAVAILABLE", "TRADE_ON_UNTRUSTED_BOOK_NOT_CREDITED", "BOOK_RECONCILE_MISMATCH",
)
LOSS_OUTCOMES = ("STOP_ALL", "TARGET_MID_REACHED_NO_FILL_THEN_STOP")
SETTLED_OUTCOMES = ("SETTLED_WIN", "SETTLED_LOSS", "PARTIAL_TARGET_THEN_SETTLED", "STOP_THEN_SETTLED")
STRUCT_T85, STRUCT_T65 = "85_BEFORE_65", "65_BEFORE_85"


def flags_of(row: dict) -> list[str]:
    v = row.get("data_quality_flags")
    if isinstance(v, list):
        return v
    try:
        return json.loads(v) if v else []
    except (TypeError, ValueError):
        return []


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def prop(k: int, n: int, p0: float | None = C.P0) -> dict:
    """Rate with exact CIs and the exact one-sided binomial p-value versus ``p0``."""
    out = {"k": k, "n": n, "rate": (k / n) if n else None}
    if n:
        out["ci90"] = list(S.clopper_pearson(k, n, 0.90))
        out["ci95"] = list(S.clopper_pearson(k, n, 0.95))
        if p0 is not None:
            out["p0"] = p0
            out["p_value_one_sided_gt_p0"] = S.binom_test_greater(k, n, p0)
    return out


# ------------------------------------------------------------------------------------------- samples


def split_samples(matches: list[dict], signals: list[dict]) -> dict:
    prosp_m = [m for m in matches if m["sample"] == "PROSPECTIVE"]
    pre_m = [m for m in matches if m["sample"] != "PROSPECTIVE"]
    prosp_s = [s for s in signals if s["sample"] == "PROSPECTIVE"]
    pre_s = [s for s in signals if s["sample"] != "PROSPECTIVE"]
    prim = [s for s in prosp_s if s.get("in_signal_primary")]
    return {"matches_prospective": prosp_m, "matches_pre_study": pre_m, "signals_prospective": prosp_s,
            "signals_pre_study": pre_s, "signals_primary": prim}


def exec_sample(primary_signals: list[dict]) -> tuple[list[dict], dict]:
    """-> (execution-realistic trade rows, exclusion counts).

    Every primary signal falls in EXACTLY ONE of: the sample, ``NO_STRATEGY_TRADE:<reason>`` (no fill / cancel-race), ``ENTRY_INDETERMINATE``
    (a data-quality fault inside the ENTRY window: whether we filled cannot be decided; decided from information available at the entry
    decision) or ``OUTCOME_CENSORED`` (a filled position whose outcome was cut off AFTER the fill: kept and BOUNDED in the fill audit, never
    silently dropped). ``DETAIL:`` counters list the underlying flags and are not summed."""
    keep, why = [], Counter()
    for s in primary_signals:
        cls = s.get("entry_class")
        if cls == "INDETERMINATE":
            why["ENTRY_INDETERMINATE"] += 1
            for f in json.loads(s.get("dq_entry_side") or "[]"):
                if f in EXCLUSION_FLAGS:
                    why["DETAIL:entry:" + f] += 1
            continue
        if not s.get("strategy_trade"):
            why["NO_STRATEGY_TRADE:" + str(s.get("no_fill_reason") or s.get("entry_outcome"))] += 1
            continue
        if s.get("outcome_censored") or s.get("net_pnl_usd") is None:
            why["OUTCOME_CENSORED"] += 1
            for f in json.loads(s.get("dq_position_side") or "[]"):
                if f in EXCLUSION_FLAGS:
                    why["DETAIL:position:" + f] += 1
            if s.get("net_pnl_usd") is None:
                why["DETAIL:position:UNRESOLVED_OR_FEE_UNVERIFIED:" + str(s.get("barrier_outcome"))] += 1
            continue
        keep.append(s)
    return keep, dict(why)


# ------------------------------------------------------------------------------------------- blocks


def match_coverage(matches: list[dict]) -> dict:
    disp = Counter(m["disposition"] for m in matches)
    cov = [min(m.get("coverage_a") or 0, m.get("coverage_b") or 0) for m in matches
           if m.get("coverage_a") is not None and m.get("coverage_b") is not None]
    qc: Counter = Counter()
    for m in matches:
        try:
            qc.update(json.loads(m.get("quality_counts") or "{}"))
        except ValueError:
            pass
    return {"n_matches": len(matches), "dispositions": dict(disp),
            "with_book_data": sum(1 for m in matches if m["disposition"] != "NO_BOOK_DATA"),
            "with_live_state": sum(1 for m in matches if (m.get("n_polls") or 0) > 0),
            "coverage_fraction_min_ticker": {"n": len(cov), "median": _median(cov), "mean": _mean(cov),
                                             "share_ge_0.99": (sum(1 for c in cov if c >= 0.99) / len(cov)) if cov else None,
                                             "share_lt_0.90": (sum(1 for c in cov if c < 0.90) / len(cov)) if cov else None},
            "matches_with_any_gap": sum(1 for m in matches if (m.get("coverage_a") is not None and
                                                              min(m.get("coverage_a") or 1, m.get("coverage_b") or 1) < 1.0)),
            "quality_event_counts": dict(qc.most_common())}


def signal_level(prim: list[dict]) -> dict:
    n = len(prim)
    lab = Counter(s.get("struct_label_trigger") for s in prim)
    lab80 = Counter(s.get("struct_label_80") for s in prim if s.get("struct_label_80") is not None)
    res = lab[STRUCT_T85] + lab[STRUCT_T65]
    res80 = lab80[STRUCT_T85] + lab80[STRUCT_T65]
    return {
        "n_signals": n,
        "from_trigger": {"counts": dict(lab), "p_85_before_65": prop(lab[STRUCT_T85], res)},
        "from_struct_80": {"n_reached_80": sum(lab80.values()), "counts": dict(lab80),
                           "p_85_before_65": prop(lab80[STRUCT_T85], res80)},
        "rip_through_rate_of_signals": prop(sum(1 for s in prim if s.get("rip_through_flag")), n, None),
        "same_minute_85_rate": prop(sum(1 for s in prim if s.get("same_minute_85_flag")), n, None),
        "cross_through_rate": prop(sum(1 for s in prim if s.get("cross_through_flag")), n, None),
        "escape_above_80_rate": prop(sum(1 for s in prim if s.get("struct_escape_above_80_s") is not None), n, None),
    }


def pool(rows: list[dict]) -> dict:
    """Contract-weighted economics of resolved trades."""
    q = sum(r["filled_contracts"] for r in rows)
    gross = sum(r["gross_pnl_usd"] for r in rows if r.get("gross_pnl_usd") is not None)
    net = sum(r["net_pnl_usd"] for r in rows if r.get("net_pnl_usd") is not None)
    fees = sum(r["fees_usd"] for r in rows)
    cost = sum(r["entry_cost_usd"] for r in rows)
    return {"n_trades": len(rows), "contracts": q, "gross_usd": gross, "net_usd": net, "fees_usd": fees,
            "entry_cost_usd": cost,
            "gross_cents_per_contract": (gross * 100 / q) if q else None,
            "net_cents_per_contract": (net * 100 / q) if q else None,
            "return_per_dollar_deployed": (net / cost) if cost else None,
            "ev_per_filled_trade_usd": (net / len(rows)) if rows else None}


def execution_block(prim: list[dict], ex: list[dict], why: dict) -> dict:
    wins = [r for r in ex if r["barrier_outcome"] == "TARGET_ALL"]
    losses = [r for r in ex if r["barrier_outcome"] in LOSS_OUTCOMES]
    partial = [r for r in ex if r["barrier_outcome"] == "PARTIAL_TARGET_THEN_STOP"]
    settled = [r for r in ex if r["barrier_outcome"] in SETTLED_OUTCOMES]
    n_bin = len(wins) + len(losses)
    out = {"n_primary_signals": len(prim), "n_execution_realistic": len(ex), "exclusion_reasons": why,
           "wins": len(wins), "losses": len(losses), "partial_target_then_stop": len(partial),
           "settlement_resolved": len(settled),
           "loss_of_which_target_mid_reached_no_fill": sum(1 for r in losses if r["barrier_outcome"] ==
                                                           "TARGET_MID_REACHED_NO_FILL_THEN_STOP"),
           "win_rate": prop(len(wins), n_bin, C.P0),
           "loss_rate": (len(losses) / n_bin) if n_bin else None}
    w_net = _mean([r["net_cents_per_contract"] for r in wins])
    l_net = _mean([-r["net_cents_per_contract"] for r in losses])
    out["avg_net_winner_c"] = w_net
    out["avg_abs_net_loser_c"] = l_net
    pbe = F.net_breakeven_p(w_net, l_net) if (w_net is not None and l_net is not None) else None
    out["p_breakeven_net"] = pbe
    if pbe is not None and n_bin:
        out["win_rate_vs_p_breakeven_net"] = prop(len(wins), n_bin, pbe)
    out["pool_all_exec_realistic"] = pool(ex)
    out["pool_binary_wl_only"] = pool(wins + losses)
    qf = sum(r["filled_contracts"] for r in ex)
    out["contract_weighted_target_share"] = (sum(r["target_fill_qty"] for r in ex) / qf) if qf else None
    out["target_fill_rate_of_filled"] = prop(sum(1 for r in ex if r["target_fill_qty"] > 0), len(ex), None)
    out["stop_rate_of_filled"] = prop(sum(1 for r in ex if r["stop_fill_qty"] > 0), len(ex), None)
    # structural vs executable on the SAME filled trades
    st = Counter(r.get("struct_label_trigger") for r in ex)
    out["p_struct_85_before_65_given_filled"] = prop(st[STRUCT_T85], st[STRUCT_T85] + st[STRUCT_T65], C.P0)
    ef = Counter(r["exec_first_barrier"] for r in ex)
    out["p_exec_target_fill_before_stop_given_fill"] = prop(ef["TARGET"], ef["TARGET"] + ef["STOP"], C.P0)
    # per-match net cents/contract: bootstrap (match unit) and player-clustered
    vals = [r["net_cents_per_contract"] for r in ex if r.get("net_cents_per_contract") is not None]
    if vals:
        out["net_c_per_contract_bootstrap95_match"] = list(S.bootstrap_mean(vals, C.BOOTSTRAP_DRAWS, C.BOOTSTRAP_SEED))
        cl = [r.get("player_yes") for r in ex if r.get("net_cents_per_contract") is not None]
        out["net_c_per_contract_bootstrap95_player_clustered"] = list(
            S.bootstrap_mean(vals, C.BOOTSTRAP_DRAWS, C.BOOTSTRAP_SEED, clusters=cl))
    return out


def fill_classes(prim: list[dict]) -> dict:
    """Adverse-selection table: P(target before stop | ...) across fill classes (structural label for every class,
    executable label where a position exists)."""
    def struct(rows):
        c = Counter(r.get("struct_label_trigger") for r in rows)
        return prop(c[STRUCT_T85], c[STRUCT_T85] + c[STRUCT_T65], C.P0) | {"n_rows": len(rows),
                                                                          "uncertain_or_neither": len(rows) - c[STRUCT_T85] - c[STRUCT_T65]}

    def execp(rows):
        c = Counter(r["exec_first_barrier"] for r in rows)
        return prop(c["TARGET"], c["TARGET"] + c["STOP"], C.P0)

    filled = [r for r in prim if r.get("strategy_trade")]
    full = [r for r in filled if r.get("entry_outcome") == "FULL_FILL"]
    part = [r for r in filled if r.get("entry_outcome") == "PARTIAL_FILL"]
    nofill = [r for r in prim if not r.get("strategy_trade")]
    return {"signal_universe": struct(prim), "filled": {"structural": struct(filled), "executable": execp(filled)},
            "full_fill": {"structural": struct(full), "executable": execp(full)},
            "partial_fill": {"structural": struct(part), "executable": execp(part)},
            "no_fill": {"structural": struct(nofill)}}


def no_fill_block(prim: list[dict]) -> dict:
    nf = [r for r in prim if not r.get("strategy_trade")]
    reasons = Counter(r.get("no_fill_reason") for r in nf)
    return {"n_no_trade": len(nf), "reasons": dict(reasons),
            "RIP_THROUGH_80_NO_FILL": sum(1 for r in nf if r.get("rip_through_flag")),
            "TARGET_BEFORE_ENTRY_FILL": reasons.get("TARGET_REACHED_BEFORE_ENTRY_FILL", 0),
            "MISSED_WIN_NO_FILL": sum(1 for r in nf if r.get("missed_win_no_fill")),
            "MISSED_LOSS_NO_FILL": sum(1 for r in nf if r.get("missed_loss_no_fill")),
            "CANCEL_RACE_NO_TRADE_FILLS": sum(1 for r in prim if r.get("barrier_outcome") == "CANCEL_RACE_NO_TRADE_FILL")}


def mae_block(ex: list[dict]) -> dict:
    n = len(ex)
    out = {"n": n, "touch_rate": {}, "target_fill_before_touch": {}, "target_fill_before_touch_among_winners": {}}
    wins = [r for r in ex if r["barrier_outcome"] == "TARGET_ALL"]
    for lvl in C.MAE_LEVELS_C:
        touched = 0
        tgt_before = 0
        w_before = 0
        for r in ex:
            t = json.loads(r.get("mae_touch_s") or "{}")
            has = t.get(str(lvl)) is not None
            touched += has
            if r["target_fill_qty"] > 0 and not has:
                tgt_before += 1
        for r in wins:
            t = json.loads(r.get("mae_touch_s") or "{}")
            if t.get(str(lvl)) is None:
                w_before += 1
        out["touch_rate"][str(lvl)] = prop(touched, n, None)
        out["target_fill_before_touch"][str(lvl)] = prop(tgt_before, n, None)
        out["target_fill_before_touch_among_winners"][str(lvl)] = prop(w_before, len(wins), None)
    return out


def speed_block(ex: list[dict]) -> dict:
    def block(key, label):
        vals = [r[key] for r in ex if r.get(key) is not None]
        q = S.quantiles(vals)
        buckets = {f"<={b}s": prop(sum(1 for r in ex if r.get(key) is not None and r[key] <= b), len(ex), None)
                   for b in C.SPEED_BUCKETS_S}
        return {"label": label, "quantiles_s": q, "completed_within": buckets, "n_filled": len(ex)}
    return {"first_fill_to_mid85": block("t_first_fill_to_mid85_s", "first fill -> first midpoint >= 85"),
            "first_fill_to_target_fill": block("t_first_fill_to_target_fill_s", "first fill -> first resting-85 fill")}


def entry_latency_block(prim: list[dict]) -> dict:
    filled = [r for r in prim if r.get("strategy_trade")]
    out = {}
    for k in ("t_first_79_to_first_order_s", "t_order_to_first_fill_s", "t_fill25_s", "t_fill50_s", "t_fill75_s",
              "t_fill100_s", "t_first_fill_to_mid85_s", "t_first_fill_to_target_fill_s", "target_activation_latency_s"):
        out[k] = S.quantiles([r[k] for r in filled if r.get(k) is not None])
    out["queue_ahead_contracts_at_ack"] = S.quantiles([r.get("entry_queue_ahead_contracts") for r in prim
                                                        if r.get("entry_queue_ahead_contracts") is not None])
    return out


def stop_block(ex: list[dict]) -> dict:
    stops = [r for r in ex if r["stop_fill_qty"] > 0]
    sl = [r["stop_slippage_c"] for r in stops if r.get("stop_slippage_c") is not None]
    out = {"n_stops": len(stops),
           "vwap_c": S.quantiles([r["stop_fill_vwap_c"] for r in stops if r.get("stop_fill_vwap_c") is not None]),
           "worst_fill_c": S.quantiles([r["stop_fill_worst_c"] for r in stops if r.get("stop_fill_worst_c") is not None]),
           "slippage_c": S.quantiles(sl), "latency_s": S.quantiles([r["stop_latency_s"] for r in stops if r.get("stop_latency_s") is not None]),
           "best_bid_at_trigger_c": S.quantiles([r["stop_best_bid_at_trigger_c"] for r in stops if r.get("stop_best_bid_at_trigger_c")]),
           "bid_qty_at_trigger": S.quantiles([r["stop_bid_qty_at_trigger"] for r in stops]),
           "depth3_at_trigger": S.quantiles([r["stop_depth3_at_trigger"] for r in stops]),
           "stops_at_exactly_65": sum(1 for r in stops if r.get("stop_fill_vwap_c") == 65.0)}
    return out


def stop_sensitivity(ex: list[dict]) -> dict:
    """Net EV if EVERY stop had executed at a flat price (diagnostic only; actual outcomes are never changed)."""
    rows = []
    for flat in C.STOP_SENSITIVITY_C:
        tot_net = 0.0
        tot_q = 0.0
        ok = True
        for r in ex:
            q = r["filled_contracts"]
            ft, mult = r.get("fee_type"), r.get("fee_multiplier_milli") or 1000
            e = r.get("entry_vwap_c")
            if e is None or ft not in F.SUPPORTED:
                ok = False
                continue
            if r["barrier_outcome"] in LOSS_OUTCOMES:
                net_c = (flat - e) - F.per_contract_fee_c(F.MAKER, e, ft, mult) - F.per_contract_fee_c(F.TAKER, flat, ft, mult)
                tot_net += net_c * q / 100.0
            else:
                tot_net += (r["net_pnl_usd"] or 0.0)
            tot_q += q
        rows.append({"flat_stop_exit_c": flat, "net_usd": tot_net, "net_cents_per_contract": (tot_net * 100 / tot_q) if tot_q else None,
                     "complete": ok})
    return {"note": "diagnostic: losers re-priced at a flat exit; winners and partial/settled trades unchanged", "rows": rows}


def capacity_block(cap_rows: list[dict], n_primary: int) -> dict:
    """cap_rows: capacity-ledger rows of PRIMARY signals. One entry per (variant, size, latency)."""
    by = defaultdict(list)
    for r in cap_rows:
        by[(r["variant"], r["size_contracts"], r["latency_ms"])].append(r)
    out = []
    for (variant, size, lat), rows in sorted(by.items()):
        clean = [r for r in rows if r.get("entry_class") != "INDETERMINATE"]
        fills = [r for r in clean if r.get("strategy_trade")]
        resolved = [r for r in fills if r.get("net_pnl_usd") is not None and not r.get("outcome_censored")]
        full = [r for r in fills if r["entry_outcome"] == "FULL_FILL"]
        netsum = sum(r["net_pnl_usd"] for r in resolved)
        n_clean = len(clean)
        qf = sum(r["filled_contracts"] for r in resolved)
        out.append({
            "variant": variant, "size_contracts": size, "latency_ms": lat, "n_signals_clean": n_clean,
            "any_fill": prop(len(fills), n_clean, None), "full_fill": prop(len(full), n_clean, None),
            "mean_fill_fraction_all_signals": _mean([r["fill_fraction"] if r.get("strategy_trade") else 0.0 for r in clean]),
            "mean_fill_fraction_when_filled": _mean([r["fill_fraction"] for r in fills]),
            "latency_order_to_first_fill_s": S.quantiles([r["t_order_to_first_fill_s"] for r in fills if r.get("t_order_to_first_fill_s") is not None]),
            "latency_order_to_full_fill_s": S.quantiles([r["t_fill100_s"] for r in full if r.get("t_fill100_s") is not None]),
            "target_fill_rate_of_filled": prop(sum(1 for r in resolved if r["target_fill_qty"] > 0), len(resolved), None),
            "n_resolved_trades": len(resolved), "n_censored_trades": sum(1 for r in fills if r.get("outcome_censored")),
            "net_usd_total": netsum,
            "net_usd_per_requested_opportunity": (netsum / n_clean) if n_clean else None,
            "net_cents_per_contract": (netsum * 100 / qf) if qf else None,
            "requested_contracts": size, "expected_net_usd_per_opportunity_at_size": (netsum / n_clean) if n_clean else None,
        })
    return {"rows": out, "n_primary_signals": n_primary}


def ambiguity_block(prim: list[dict]) -> dict:
    cross = Counter()
    for r in prim:
        ex = r.get("barrier_outcome") if r.get("strategy_trade") else "NO_TRADE"
        cross[(r.get("naive_candle_outcome"), ex)] += 1
    naive_w = [r for r in prim if r.get("naive_candle_outcome") == "NAIVE_WIN"]
    naive_w_notrade = [r for r in naive_w if not r.get("strategy_trade")]
    naive_w_trade_win = [r for r in naive_w if r.get("strategy_trade") and r.get("barrier_outcome") == "TARGET_ALL"]
    naive_l = [r for r in prim if r.get("naive_candle_outcome") == "NAIVE_LOSS"]
    reasons = Counter(r.get("no_fill_reason") for r in naive_w_notrade)
    return {
        "n_primary": len(prim),
        "naive_candle_outcome_counts": dict(Counter(r.get("naive_candle_outcome") for r in prim)),
        "candle_only_class_counts": dict(Counter(r.get("candle_only_class") for r in prim)),
        "crosstab_naive_vs_execution": {f"{a}|{b}": v for (a, b), v in sorted(cross.items(), key=lambda kv: str(kv[0]))},
        "naive_winners": len(naive_w), "naive_winners_that_are_NO_TRADE": len(naive_w_notrade),
        "naive_winners_no_trade_reasons": dict(reasons),
        "naive_winners_that_are_executed_wins": len(naive_w_trade_win),
        "naive_win_rate_of_decided": prop(len(naive_w), len(naive_w) + len(naive_l), C.P0),
        "false_win_share_of_naive_winners": (len(naive_w_notrade) / len(naive_w)) if naive_w else None,
        "same_minute_85_flag": sum(1 for r in prim if r.get("same_minute_85_flag")),
        "same_minute_85_and_executed_trade": sum(1 for r in prim if r.get("same_minute_85_flag") and r.get("strategy_trade")),
    }


def tour_block(prim: list[dict], ex: list[dict]) -> dict:
    out = {}
    tiers = sorted({r["tier"] for r in prim})
    ex_ids = {id(r) for r in ex}
    for tier in tiers:
        rows = [r for r in prim if r["tier"] == tier]
        exr = [r for r in ex if r["tier"] == tier]
        filled = [r for r in rows if r.get("strategy_trade")]
        full = [r for r in filled if r["entry_outcome"] == "FULL_FILL"]
        part = [r for r in filled if r["entry_outcome"] == "PARTIAL_FILL"]
        nf = [r for r in rows if not r.get("strategy_trade")]
        wins = [r for r in exr if r["barrier_outcome"] == "TARGET_ALL"]
        losses = [r for r in exr if r["barrier_outcome"] in LOSS_OUTCOMES]
        clean = [r for r in rows if r.get("entry_class") != "INDETERMINATE"]
        net = sum(r["net_pnl_usd"] for r in exr)
        qf = sum(r["filled_contracts"] for r in exr)
        out[tier] = {
            "signals": len(rows), "fills": len(filled),
            "full_fill_rate": (len(full) / len(rows)) if rows else None,
            "partial_fill_rate": (len(part) / len(rows)) if rows else None,
            "no_fill_rate": (len(nf) / len(rows)) if rows else None,
            "rip_through_rate": (sum(1 for r in rows if r.get("rip_through_flag")) / len(rows)) if rows else None,
            "target_fill_rate_of_filled": (sum(1 for r in exr if r["target_fill_qty"] > 0) / len(exr)) if exr else None,
            "stop_rate_of_filled": (sum(1 for r in exr if r["stop_fill_qty"] > 0) / len(exr)) if exr else None,
            "exec_realistic_trades": len(exr), "wins": len(wins), "losses": len(losses),
            "net_cents_per_contract": (net * 100 / qf) if qf else None,
            "net_usd_per_clean_signal": (net / len(clean)) if clean else None,
            "median_spread_at_trigger_c": _median([r.get("spread_at_trigger_c") for r in rows]),
            "median_depth3_bid_at_trigger": _median([r.get("depth3_bid_at_trigger") for r in rows]),
            "median_depth_at_79_at_trigger": _median([r.get("depth_at_79_at_trigger") for r in rows]),
            "median_entry_latency_s": _median([r.get("t_order_to_first_fill_s") for r in filled]),
            "median_target_latency_s": _median([r.get("t_first_fill_to_target_fill_s") for r in filled]),
            "struct_85_before_65": prop(sum(1 for r in rows if r.get("struct_label_trigger") == STRUCT_T85),
                                        sum(1 for r in rows if r.get("struct_label_trigger") in (STRUCT_T85, STRUCT_T65)), C.P0),
        }
    return out


def player_block(prim: list[dict]) -> dict:
    cnt = Counter(r.get("player_yes") for r in prim)
    n = sum(cnt.values())
    hhi = sum((v / n) ** 2 for v in cnt.values()) if n else None
    return {"n_signals": n, "distinct_players": len(cnt), "top10": cnt.most_common(10),
            "max_share": (max(cnt.values()) / n) if n else None, "hhi": hhi,
            "note": "primary unit is the match; repeated players are acknowledged via the player-clustered bootstrap"}


def micro_block(prim: list[dict]) -> dict:
    """Median / mean of the per-signal microstructure windows (observable behaviour only)."""
    acc: dict = {"pre": defaultdict(list), "post": defaultdict(list)}
    lvls: dict = {"pre": defaultdict(lambda: defaultdict(list)), "post": defaultdict(lambda: defaultdict(list))}
    for r in prim:
        try:
            m = json.loads(r.get("micro_json") or "{}")
        except ValueError:
            continue
        for ph in ("pre", "post"):
            w = m.get(ph) or {}
            for k in ("n_events", "n_top_changes", "top_changes_per_s", "taker_buy_yes_h", "taker_sell_yes_h",
                      "spread_mean_e4", "depth_imbalance_mean", "n_major_reprices", "major_reprice_gap_s_mean"):
                if w.get(k) is not None:
                    acc[ph][k].append(w[k])
            for kind in ("qty_added_h", "qty_removed_h", "qty_cancelled_h", "qty_printed_h"):
                for lvl, v in (w.get(kind) or {}).items():
                    lvls[ph][kind][lvl].append(v / C.H_PER_CONTRACT)
    out = {"n_signals": len(prim)}
    for ph in ("pre", "post"):
        out[ph] = {k: S.quantiles(v) for k, v in acc[ph].items()}
        out[ph]["levels_contracts"] = {kind: {lvl: {"median": _median(v), "mean": _mean(v), "n": len(v)}
                                              for lvl, v in sorted(d.items())} for kind, d in lvls[ph].items()}
    out["note"] = "descriptive; no mechanism is asserted. Compare pre vs post windows only as observed behaviour."
    return out


def missingness_block(prim: list[dict]) -> dict:
    """Selective-missingness diagnostic: do data-quality exclusions remove a different kind of outcome?

    Amendment 8: the exclusion is the one that is FREE of the outcome clock - INDETERMINATE (a fault inside the ENTRY window) or a
    censored outcome (a fault after the fill) - not the old window that ran to the resolution time (an outcome)."""
    def split(rows):
        c = Counter(r.get("struct_label_trigger") for r in rows)
        return {"n": len(rows), "85_before_65": c[STRUCT_T85], "65_before_85": c[STRUCT_T65],
                "p_85_before_65": (c[STRUCT_T85] / (c[STRUCT_T85] + c[STRUCT_T65])) if (c[STRUCT_T85] + c[STRUCT_T65]) else None}
    ind = [r for r in prim if r.get("entry_class") == "INDETERMINATE"]
    cens = [r for r in prim if r.get("entry_class") != "INDETERMINATE" and r.get("outcome_censored")]
    ids = {id(r) for r in ind} | {id(r) for r in cens}
    clean = [r for r in prim if id(r) not in ids]
    dirty = ind + cens
    legacy = [r for r in prim if [f for f in flags_of(r) if f in EXCLUSION_FLAGS]]
    return {"clean": split(clean), "excluded_for_data_quality": split(dirty), "entry_indeterminate": split(ind),
            "outcome_censored": split(cens),
            "excluded_share": (len(dirty) / len(prim)) if prim else None,
            "legacy_outcome_window_share_NOT_USED": (len(legacy) / len(prim)) if prim else None,
            "interpretation": "if the excluded group's structural outcome mix differs materially, missing data is selective. The legacy "
                              "share is shown only to document the change: its window ended at the outcome time."}


# ------------------------------------------------------------------------------------------- conclusion


def conclude(sig: dict, exe: dict, miss: dict, cov: dict, fa: dict | None = None) -> dict:
    """Preregistered rule (PREREGISTRATION section 13). Evaluated in this order; first match wins."""
    n_ex = exe["n_execution_realistic"]
    n_sig = sig["n_signals"]
    reasons = []
    if n_ex < C.CHECKPOINTS[0] and n_sig < 100:
        return {"label": "INSUFFICIENT_DATA", "reasons": [f"{n_ex} execution-realistic trades (< {C.CHECKPOINTS[0]}) and "
                                                          f"{n_sig} primary signals (< 100)"]}
    ex_share = miss.get("excluded_share")
    cmed = (cov.get("coverage_fraction_min_ticker") or {}).get("median")
    if (ex_share is not None and ex_share > 0.25) or (cmed is not None and cmed < 0.90):
        return {"label": "DATA_QUALITY_FAILURE",
                "reasons": [f"data-quality exclusion share {ex_share}", f"median book coverage {cmed}"]}
    wr = exe.get("win_rate", {})
    pbe = exe.get("p_breakeven_net")
    net = exe["pool_all_exec_realistic"].get("net_cents_per_contract")
    boot = exe.get("net_c_per_contract_bootstrap95_match")
    pv = (exe.get("win_rate_vs_p_breakeven_net") or {}).get("p_value_one_sided_gt_p0")
    st_ci = sig["from_trigger"]["p_85_before_65"].get("ci90")
    struct_edge = bool(st_ci and st_ci[0] > C.P0)
    exec_ok = bool(n_ex >= 100 and net is not None and net > 0 and pv is not None and pv < 0.05 and boot and boot[0] > 0)
    # amendment 6 / 8: outcome censoring must not be able to flip the verdict IN EITHER DIRECTION. When more than 10% of the actual fills have
    # a censored outcome, a positive verdict needs the WORST-CASE net EV (every censored position expires worthless) to be positive and a
    # negative verdict needs the BEST-CASE net EV (every one settles at 100) to be non-positive. Net EV is bounded, not a win rate.
    evb = (fa or {}).get("ev_bounds") or {}
    cs = evb.get("censored_share_of_fills")
    lo_ev, hi_ev = evb.get("ev_c_per_contract_lower"), evb.get("ev_c_per_contract_upper")
    censoring_material = cs is not None and cs > 0.10
    if exec_ok and censoring_material and not (lo_ev is not None and lo_ev > 0):
        return {"label": "PROMISING_BUT_INCONCLUSIVE",
                "reasons": [f"tests pass on uncensored trades but {cs:.1%} of actual fills have censored outcomes and the worst-case net EV "
                            f"{lo_ev} c/contract (every censored position expires worthless) is not positive"]}
    if exec_ok:
        return {"label": "SUPPORTED", "reasons": [f"N={n_ex}", f"net {net:.3f}c/contract", f"p vs net breakeven {pv:.4f}",
                                                  f"bootstrap95 {boot}"]}
    negative = None
    if struct_edge and (net is None or net <= 0 or (pv is not None and pv >= 0.5)):
        negative = {"label": "EXECUTION_DESTROYS_STRUCTURAL_EDGE",
                    "reasons": [f"structural lower 90% CP {st_ci[0]:.3f} > 0.75", f"executable net {net}c/contract"]}
    else:
        pt = sig["from_trigger"]["p_85_before_65"].get("rate")
        if pt is not None and pt <= C.P0 and (net is None or net <= 0):
            negative = {"label": "NO_EVIDENCE_OF_EDGE", "reasons": [f"structural point estimate {pt:.3f} <= 0.75", f"net {net}c/contract"]}
    if negative is not None:
        if censoring_material and hi_ev is not None and hi_ev > 0:
            return {"label": "PROMISING_BUT_INCONCLUSIVE",
                    "reasons": [f"{negative['label']} on uncensored trades, but {cs:.1%} of actual fills have censored outcomes and the "
                                f"best-case net EV {hi_ev:.2f} c/contract (every censored position settles at 100) is positive"]}
        return negative
    pt = sig["from_trigger"]["p_85_before_65"].get("rate")
    return {"label": "PROMISING_BUT_INCONCLUSIVE",
            "reasons": [f"structural {pt}", f"net {net}c/contract", f"p vs net breakeven {pv}", f"N={n_ex}"]}


# ------------------------------------------------------------------------------------------- checkpoints


def checkpoint_stats(ex_sorted: list[dict], pending_candidate_ns: list[int] | None = None, prim: list[dict] | None = None) -> dict:
    """First-N-trades checkpoints, ordered by CANDIDATE time (an outcome-independent clock). Matches enter the results only when over, so
    a short match completes before a long one with an EARLIER candidate: a checkpoint written now would then over-select short matches
    and change later. Amendment 8: a checkpoint is written only when no unresolved signal has a candidate time at or before the N-th
    trade's, so the set is final the moment it is written. Otherwise it is reported NOT_YET_VALID (with how many earlier ones are open)."""
    pend = sorted(pending_candidate_ns or [])
    out = {}
    for n in C.CHECKPOINTS:
        if len(ex_sorted) >= n:
            first = ex_sorted[:n]
            t_n = first[-1].get("candidate_ns")
            open_earlier = sum(1 for t in pend if t_n is None or t <= t_n)
            if open_earlier:
                out[str(n)] = {"status": "NOT_YET_VALID", "n_filled_trades": n, "unresolved_earlier_candidates": open_earlier,
                               "note": "an earlier-candidate signal is still unresolved; writing this checkpoint now would over-select "
                                       "short matches"}
                continue
            w = sum(1 for r in first if r["barrier_outcome"] == "TARGET_ALL")
            l = sum(1 for r in first if r["barrier_outcome"] in LOSS_OUTCOMES)
            pl = pool(first)
            # the signals up to the cutoff (final: no earlier-candidate signal is unresolved): PRIMARY beside the CROSS_AWARE sensitivities
            cross = FAU.cross_block([r for r in (prim or []) if (r.get("candidate_ns") or 0) <= (t_n or 0)]) if prim else None
            out[str(n)] = {"status": "VALID", "cross": cross, "n_filled_trades": n, "wins": w, "losses": l,
                           "partial": sum(1 for r in first if r["barrier_outcome"] == "PARTIAL_TARGET_THEN_STOP"),
                           "win_rate": prop(w, w + l, C.P0), "net_cents_per_contract": pl["net_cents_per_contract"],
                           "gross_cents_per_contract": pl["gross_cents_per_contract"],
                           "last_candidate_ts": first[-1]["candidate_ts"]}
    return out


# ------------------------------------------------------------------------------------------- driver


def aggregate(matches: list[dict], signals: list[dict], capacity: list[dict]) -> dict:
    sm = split_samples(matches, signals)
    prim = sm["signals_primary"]
    ex, why = exec_sample(prim)
    ex_sorted = sorted(ex, key=lambda r: r["candidate_ts"])
    prim_ids = {(r["match_id"]) for r in prim}
    cap_prim = [r for r in capacity if r["match_id"] in prim_ids]
    cov = match_coverage(sm["matches_prospective"])
    sig = signal_level(prim)
    exe = execution_block(prim, ex, why)
    miss = missingness_block(prim)
    fa = FAU.fill_audit_block(prim, cap_prim)
    res = {
        "samples": {"matches_total": len(matches), "matches_prospective": len(sm["matches_prospective"]),
                    "matches_pre_study": len(sm["matches_pre_study"]), "signals_total": len(signals),
                    "signals_prospective": len(sm["signals_prospective"]), "signals_pre_study": len(sm["signals_pre_study"]),
                    "signals_primary": len(prim), "execution_realistic": len(ex),
                    "signal_eligibility_counts_prospective": dict(Counter(s["eligibility"] for s in sm["signals_prospective"]))},
        "coverage": cov, "signal_level": sig, "execution": exe,
        "adverse_selection": fill_classes(prim), "no_fill": no_fill_block(prim), "mae": mae_block(ex),
        "speed": speed_block(ex), "entry_latency": entry_latency_block(prim), "stop": stop_block(ex),
        "stop_sensitivity": stop_sensitivity(ex), "capacity": capacity_block(cap_prim, len(prim)),
        "ambiguity": ambiguity_block(prim), "tour": tour_block(prim, ex), "players": player_block(prim),
        "microstructure": micro_block(prim), "missingness": miss,
        "checkpoints": checkpoint_stats(ex_sorted, [s["candidate_ns"] for s in signals if s["sample"] == "PROSPECTIVE"
                                                    and not s.get("complete") and s.get("candidate_ns") is not None
                                                    and s.get("eligibility") in ("ELIGIBLE", "PENDING_PHASE")], prim),
        "fill_audit": fa,
        "conclusion": conclude(sig, exe, miss, cov, fa),
        "pre_study_context": {"matches": len(sm["matches_pre_study"]), "signals": len(sm["signals_pre_study"]),
                              "note": "PRE_STUDY_EXPLORATORY: shown for context only, never merged into any inference",
                              "struct_labels": dict(Counter(s.get("struct_label_trigger") for s in sm["signals_pre_study"]))},
    }
    return res


# ------------------------------------------------------------------------------------------- invariants


def check_invariants(matches: list[dict], signals: list[dict], capacity: list[dict], agg: dict) -> dict:
    """Section 48, evaluated mechanically on the ledgers. Each entry is {ok, detail}."""
    inv: dict = {}

    def put(name, ok, detail=""):
        inv[name] = {"ok": bool(ok), "detail": detail}

    prim = [s for s in signals if s.get("in_signal_primary")]
    put("no_pre_study_row_in_primary_sample", all(s["sample"] == "PROSPECTIVE" for s in prim),
        f"{sum(1 for s in prim if s['sample'] != 'PROSPECTIVE')} violations")
    put("one_canonical_signal_per_match", len({s["match_id"] for s in signals}) == len(signals),
        f"{len(signals)} signals / {len({s['match_id'] for s in signals})} matches")
    trades = [s for s in signals if s.get("strategy_trade")]
    bad_seq = []
    for s in trades:
        if s.get("struct_t85_s") is not None and s.get("first_fill_ts"):
            # entry fill must not come AFTER the target was already reached in the midpoint (that is a cancel-race
            # no-trade, excluded from strategy trades) -- compare on candidate-relative seconds
            from .match_engine import iso_ns  # noqa: F401
            fill_s = _iso_delta_s(s["candidate_ts"], s["first_fill_ts"])
            if fill_s is not None and fill_s > s["struct_t85_s"] + 1e-6 and s.get("target_fill_qty", 0) == 0 and \
                    s.get("entry_end_reason") in ("TARGET_REACHED_BEFORE_ENTRY_FILL",):
                bad_seq.append(s["match_id"])
    put("no_trade_created_after_target_reached_before_fill", not bad_seq, f"{len(bad_seq)} violations")
    put("target_reached_before_fill_is_no_trade",
        all(not s.get("strategy_trade") for s in signals if s.get("entry_end_reason") == "TARGET_REACHED_BEFORE_ENTRY_FILL"),
        "")
    put("unfilled_quantity_never_generates_pnl",
        all((s.get("gross_pnl_usd") in (0, 0.0, None)) for s in signals if (s.get("filled_contracts") or 0) == 0
            and s.get("entry_outcome") not in (None, "NOT_SIMULATED")), "")
    put("exits_never_exceed_filled_quantity",
        all((s.get("target_fill_qty", 0) + s.get("stop_fill_qty", 0)) <= (s.get("filled_contracts") or 0) + 1e-9 for s in trades), "")
    put("midpoint_85_not_treated_as_target_fill",
        all(s.get("target_fill_qty", 0) == 0 for s in trades if s["barrier_outcome"] == "TARGET_MID_REACHED_NO_FILL_THEN_STOP"), "")
    stops = [s for s in trades if (s.get("stop_fill_qty") or 0) > 0]
    put("stop_not_assumed_at_65", all(s.get("stop_fill_vwap_c") is not None for s in stops),
        f"{sum(1 for s in stops if s.get('stop_fill_vwap_c') == 65.0)} of {len(stops)} stops fill exactly at 65 (book-derived)")
    put("shadow_labelled_not_actual", all(str(s.get("shadow_basis", "")).startswith("SHADOW") for s in trades), "")
    put("pre_study_not_merged", agg["pre_study_context"]["matches"] == agg["samples"]["matches_pre_study"], "")
    disp_total = sum(agg["coverage"]["dispositions"].values()) if agg["coverage"]["dispositions"] else 0
    put("coverage_dispositions_reconcile",
        disp_total == agg["samples"]["matches_prospective"], f"{disp_total} vs {agg['samples']['matches_prospective']}")
    why = agg["execution"]["exclusion_reasons"]
    put("exec_sample_reconciles_with_ledger",
        agg["samples"]["execution_realistic"] + sum(v for k, v in why.items() if not k.startswith("DETAIL:")) == len(prim),
        f"{agg['samples']['execution_realistic']} + exclusions == {len(prim)} primary signals")
    tab = agg["fill_audit"]["entry_class_table"]
    parts = sum(tab[c]["n"] for c in ("ACTUAL_FILL", "RIP_THROUGH_NO_FILL", "NO_FILL_OTHER", "INDETERMINATE",
                                      "PRE_ENTRY_HIGH_CONFIDENCE_FILLABLE"))
    put("entry_classes_are_exhaustive_and_exclusive", parts == tab["ALL"]["n"], f"{parts} vs {tab['ALL']['n']}")
    ev = agg["fill_audit"]["cross_sensitivity"].get("evidence_classes") or FAU.evidence_class_table(prim)
    put("fill_evidence_classes_are_exhaustive_and_exclusive", sum(v["n"] for v in ev.values()) == len(prim),
        f"{sum(v['n'] for v in ev.values())} vs {len(prim)} primary signals")
    cs = agg["fill_audit"]["censoring"]
    put("censored_outcomes_are_bounded_not_dropped",
        cs["n_actual_fills"] == agg["samples"]["execution_realistic"] + cs["n_censored"],
        f"{cs['n_actual_fills']} actual fills = {agg['samples']['execution_realistic']} resolved + {cs['n_censored']} censored")
    # computed here: the class is internally consistent with the fields it is built from
    # INDETERMINATE takes precedence (an entry-window fault makes the fill undecidable whatever the engine did), so ACTUAL_FILL <=>
    # strategy_trade is required of every other class
    bad_cls = [s["match_id"] for s in prim if s.get("entry_class") is not None and not (
        (s["entry_class"] == "INDETERMINATE" and any(f in EXCLUSION_FLAGS for f in json.loads(s.get("dq_entry_side") or "[]")))
        or ((s["entry_class"] == "ACTUAL_FILL") == bool(s.get("strategy_trade"))
            and (s["entry_class"] != "RIP_THROUGH_NO_FILL" or not s.get("strategy_trade"))
            and not any(f in EXCLUSION_FLAGS for f in json.loads(s.get("dq_entry_side") or "[]"))))]
    put("entry_class_consistent_with_its_fields", not bad_cls, f"{len(bad_cls)} inconsistent rows")
    # NOT computed here: it is a property of the code, established by the tests, and is labelled as such
    put("entry_class_uses_no_future_information_ASSERTED_BY_TESTS", True,
        "ASSERTED, not computed from these ledgers: established by tests/test_fill_audit.py (stream truncated at the entry decision leaves "
        "every entry-side field unchanged on 40 random streams that include faults, resnapshots and side-less prints; identical-prefix "
        "winner / loser fixtures get identical classes). Re-run `tools/run_all.sh` (it runs the tests first) to re-establish it.")
    return inv


def _iso_delta_s(a: str, b: str) -> float | None:
    from datetime import datetime
    try:
        fa = datetime.strptime(a[:26], "%Y-%m-%dT%H:%M:%S.%f")
        fb = datetime.strptime(b[:26], "%Y-%m-%dT%H:%M:%S.%f")
    except (TypeError, ValueError):
        return None
    return (fb - fa).total_seconds()
