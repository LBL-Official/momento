"""Markdown reports rendered from ``aggregate_results.json`` (no new numbers are computed here)."""
from __future__ import annotations

import json
from pathlib import Path

HEADLINE_SPEC = ("CONCLUSION is one of: SUPPORTED | PROMISING BUT INCONCLUSIVE | NO EVIDENCE OF EDGE | "
                 "EXECUTION DESTROYS STRUCTURAL EDGE | INSUFFICIENT DATA | DATA QUALITY FAILURE (rule: PREREGISTRATION s13).")


def pct(x, nd=1):
    return "n/a" if x is None else f"{100 * x:.{nd}f}%"


def num(x, nd=2):
    return "n/a" if x is None else (f"{x:.{nd}f}" if isinstance(x, (int, float)) else str(x))


def cents(x, nd=2):
    return "n/a" if x is None else f"{x:.{nd}f}c"


def ci(p, key="ci95", nd=3):
    v = (p or {}).get(key)
    return "n/a" if not v else f"[{v[0]:.{nd}f}, {v[1]:.{nd}f}]"


def prop_s(p, show_p=False):
    if not p or not p.get("n"):
        return "n/a (n=0)"
    s = f"{p['k']}/{p['n']} = {pct(p['rate'])} (95% CP {ci(p)})"
    if show_p and p.get("p_value_one_sided_gt_p0") is not None:
        s += f"; one-sided exact p vs {p['p0']:.3f} = {p['p_value_one_sided_gt_p0']:.4f}"
    return s


def table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join("" if c is None else str(c) for c in r) + " |")
    return "\n".join(out)


def q_s(q, nd=2):
    if not q:
        return "n/a"
    return f"n={q.get('n')} p10 {num(q.get('p10'), nd)} / p25 {num(q.get('p25'), nd)} / p50 {num(q.get('p50'), nd)} / " \
           f"p75 {num(q.get('p75'), nd)} / p90 {num(q.get('p90'), nd)} / mean {num(q.get('mean'), nd)}"


def render_report(a: dict, meta: dict, inv: dict) -> str:
    s, cov, sig, ex = a["samples"], a["coverage"], a["signal_level"], a["execution"]
    cap = {(r["variant"], r["size_contracts"], r["latency_ms"]): r for r in a["capacity"]["rows"]}
    c1250 = cap.get(("PESSIMISTIC", 1250, 250)) or {}
    nf = a["no_fill"]
    L = []
    L.append("# REPORT - Tennis FIRST80 -> 85 / 65 (prospective, SHADOW execution)")
    L.append("")
    L.append(f"*Generated {meta.get('generated_at')} from raw tape through {meta.get('data_through')}.  "
             f"Study start (UTC) **{meta.get('study_start_utc')}**, freeze commit `{meta.get('freeze_commit') or 'see FREEZE_COMMIT.txt'}` (cut from `{meta.get('git_hash')}`), "
             f"frozen-parameter hash `{meta.get('frozen_hash', '')[:16]}`.*")
    L.append("")
    L.append("> RESEARCH / SHADOW only. No order is ever sent; every fill below is `SHADOW` (queue-model), never `ACTUAL`. "
             "PRE_STUDY_EXPLORATORY observations (including the earlier 11-0 sequence) are excluded from every number here.")
    L.append("")
    L.append(f"## CONCLUSION: **{a['conclusion']['label'].replace('_', ' ')}**")
    L.append("")
    for r in a["conclusion"]["reasons"]:
        L.append(f"- {r}")
    L.append("")
    L.append("## 1. PROSPECTIVE COVERAGE")
    full = cov["coverage_fraction_min_ticker"]
    L.append(table(["item", "count"], [
        ["markets (matches) discovered with data, prospective", s["matches_prospective"]],
        ["matches with book data", cov["with_book_data"]],
        ["matches with live-state polls", cov["with_live_state"]],
        ["matches fully captured (min-ticker book coverage >= 99%)", f"{pct(full.get('share_ge_0.99'))} of {full.get('n')}"],
        ["matches with gaps (coverage < 100%)", cov["matches_with_any_gap"]],
        ["canonical signals (any eligibility), prospective", s["signals_prospective"]],
        ["signal-primary (in-play confirmed)", s["signals_primary"]],
        ["entry FULL fills (primary shadow, 1,250)", c1250.get("full_fill", {}).get("k")],
        ["entry any fill (strategy trades)", c1250.get("any_fill", {}).get("k")],
        ["NO fills", (c1250.get("n_signals_clean", 0) - c1250.get("any_fill", {}).get("k", 0)) if c1250 else None],
    ]))
    L.append("")
    L.append("Dispositions of every prospective match: " + ", ".join(f"`{k}` {v}" for k, v in sorted(cov["dispositions"].items())))
    L.append("")
    L.append("## 2. SIGNAL-LEVEL PATH (midpoint only; NOT a fill)")
    t = sig["from_trigger"]
    L.append(f"- N primary signals: **{sig['n_signals']}**")
    L.append(f"- 85-before-65 structural rate from the trigger: {prop_s(t['p_85_before_65'], True)}; counts {t['counts']}")
    f80 = sig["from_struct_80"]
    L.append(f"- from the structural 80 (mid reached 80 in {f80['n_reached_80']} signals): {prop_s(f80['p_85_before_65'], True)}")
    L.append(f"- rip-through rate (no fill and the market escaped above 80): {prop_s(sig['rip_through_rate_of_signals'])}")
    L.append(f"- same-minute target rate (the trigger's one-minute bar also reaches mid >= 85): {prop_s(sig['same_minute_85_rate'])}")
    L.append("")
    L.append("## 3. EXECUTION-REALISTIC (primary SHADOW: 1,250 contracts, pessimistic queue, 250 ms latency)")
    L.append(f"- execution-realistic filled trades: **{ex['n_execution_realistic']}** (of {ex['n_primary_signals']} primary signals); "
             f"wins {ex['wins']}, losses {ex['losses']}, partial-target-then-stop {ex['partial_target_then_stop']}, "
             f"settlement-resolved {ex['settlement_resolved']}")
    L.append(f"- win rate (binary W/L): {prop_s(ex['win_rate'], True)}")
    L.append(f"- 90% CP {ci(ex['win_rate'], 'ci90')}; net-breakeven p = {num(ex.get('p_breakeven_net'), 4)} "
             f"(avg net winner {cents(ex.get('avg_net_winner_c'))}, avg |net loser| {cents(ex.get('avg_abs_net_loser_c'))}); "
             f"vs net breakeven: {prop_s(ex.get('win_rate_vs_p_breakeven_net'), True)}")
    L.append(f"- target (resting 85) fill rate of filled: {prop_s(ex['target_fill_rate_of_filled'])}; stop rate: {prop_s(ex['stop_rate_of_filled'])}")
    L.append(f"- P(structural 85 before 65 | filled): {prop_s(ex['p_struct_85_before_65_given_filled'], True)}")
    L.append(f"- **P(actual 85 maker fill before 65 stop | entry fill)**: {prop_s(ex['p_exec_target_fill_before_stop_given_fill'], True)}")
    p = ex["pool_all_exec_realistic"]
    L.append(f"- gross EV {num(p['gross_cents_per_contract'], 3)} c/contract, **net EV {num(p['net_cents_per_contract'], 3)} c/contract**, "
             f"return per $ deployed {num(p['return_per_dollar_deployed'], 4)}, EV per filled trade ${num(p['ev_per_filled_trade_usd'])}")
    L.append(f"- net c/contract bootstrap 95%: match-level {ex.get('net_c_per_contract_bootstrap95_match')}; "
             f"player-clustered {ex.get('net_c_per_contract_bootstrap95_player_clustered')}")
    L.append(f"- exclusions of the other primary signals: {ex['exclusion_reasons']}")
    L.append("")
    L.append("## 4. CAPACITY - 1,250 CONTRACTS (~$1,000 at 80c)")
    if c1250:
        L.append(f"- full-fill probability: {prop_s(c1250['full_fill'])}; any fill: {prop_s(c1250['any_fill'])}")
        L.append(f"- average fill fraction: all signals {pct(c1250['mean_fill_fraction_all_signals'])}, when filled {pct(c1250['mean_fill_fraction_when_filled'])}")
        L.append(f"- median order -> first fill: {num((c1250['latency_order_to_first_fill_s'] or {}).get('p50'))} s; "
                 f"order -> full fill: {num((c1250['latency_order_to_full_fill_s'] or {}).get('p50'))} s")
        L.append(f"- target (85) fill probability among resolved trades: {prop_s(c1250['target_fill_rate_of_filled'])}")
        L.append(f"- **expected net $ per requested 1,250-contract opportunity: ${num(c1250['net_usd_per_requested_opportunity'])}** "
                 f"(total ${num(c1250['net_usd_total'])} over {c1250['n_signals_clean']} clean signals); unfilled contracts earn nothing")
    else:
        L.append("- no data yet")
    L.append("")
    L.append("## 5. RIP-THROUGH / MISSED TRADES (all are NO TRADE, zero strategy P&L)")
    L.append(table(["label", "count"], [
        ["RIP_THROUGH_80_NO_FILL", nf["RIP_THROUGH_80_NO_FILL"]],
        ["TARGET_REACHED_BEFORE_ENTRY_FILL", nf["TARGET_BEFORE_ENTRY_FILL"]],
        ["MISSED_WIN_NO_FILL (no fill, then 85 before 65)", nf["MISSED_WIN_NO_FILL"]],
        ["MISSED_LOSS_NO_FILL (no fill, then 65 before 85)", nf["MISSED_LOSS_NO_FILL"]],
        ["CANCEL_RACE_NO_TRADE_FILLS (reported, excluded)", nf["CANCEL_RACE_NO_TRADE_FILLS"]],
    ]))
    L.append("")
    L.append("No-trade reasons: " + ", ".join(f"`{k}` {v}" for k, v in sorted(nf["reasons"].items(), key=lambda kv: str(kv[0]))))
    L.append("")
    L.append("## 6. TOUR BREAKDOWN (descriptive; nothing here selects a rule)")
    L.append("See `TOUR_BREAKDOWN.md`.  Tiers present: " + ", ".join(sorted(a["tour"])) if a["tour"] else "- none yet")
    L.append("")
    L.append("## 7. MICROSTRUCTURE")
    mp = a["microstructure"]
    L.append(f"- signals: {mp['n_signals']}; see `ORDERBOOK_ANALYSIS.md` (observable repricing behaviour only; no mechanism asserted).")
    sp = a["speed"]
    L.append(f"- first fill -> mid 85: {q_s(sp['first_fill_to_mid85']['quantiles_s'])}")
    L.append(f"- first fill -> resting-85 fill: {q_s(sp['first_fill_to_target_fill']['quantiles_s'])}")
    L.append("")
    L.append("## 8. CHECKPOINTS (frozen descriptively; the strategy is never altered at a checkpoint)")
    if a["checkpoints"]:
        L.append(table(["N filled", "wins", "losses", "partial", "win rate (95% CP)", "net c/contract"], [
            [k, v["wins"], v["losses"], v["partial"], prop_s(v["win_rate"]), num(v["net_cents_per_contract"], 3)]
            for k, v in a["checkpoints"].items()]))
    else:
        L.append("- no checkpoint reached (first at N = 25 execution-realistic filled trades)")
    L.append("")
    L.append("## 9. INVARIANTS (section 48, mechanically checked)")
    L.append(table(["invariant", "ok", "detail"], [[k, "PASS" if v["ok"] else "**FAIL**", v["detail"]] for k, v in inv.items()]))
    L.append("")
    L.append("## 10. PRE_STUDY_EXPLORATORY (context only)")
    pc = a["pre_study_context"]
    L.append(f"- {pc['matches']} matches / {pc['signals']} signals observed before the freeze timestamp; labels {pc['struct_labels']}. {pc['note']}.")
    L.append("")
    L.append(f"_{HEADLINE_SPEC}_")
    return "\n".join(L) + "\n"


def render_data_coverage(a: dict, meta: dict, extra: dict | None = None) -> str:
    cov = a["coverage"]
    L = ["# DATA COVERAGE REPORT", "",
         "A prospective result is invalid if missing data selectively removes losing periods. This report states what was "
         "captured, what was missed, and whether the exclusions look selective.", ""]
    L.append(f"- matches (prospective): **{cov['n_matches']}**; with book data {cov['with_book_data']}; with live-state polls {cov['with_live_state']}")
    full = cov["coverage_fraction_min_ticker"]
    L.append(f"- book coverage (trusted time / observed time, min of the two tickers): median {pct(full.get('median'), 2)}, mean {pct(full.get('mean'), 2)}, "
             f">=99%: {pct(full.get('share_ge_0.99'))}, <90%: {pct(full.get('share_lt_0.90'))}")
    L.append("")
    L.append("## Dispositions")
    L.append(table(["disposition", "matches"], sorted(([k, v] for k, v in cov["dispositions"].items()), key=lambda r: -r[1])))
    L.append("")
    L.append("## Data-quality events (tape + replay, counted, never silently dropped)")
    L.append(table(["event", "count"], [[k, v] for k, v in cov["quality_event_counts"].items()]) if cov["quality_event_counts"] else "- none")
    L.append("")
    m = a["missingness"]
    L.append("## Selective-missingness diagnostic")
    L.append(table(["group", "n", "85 before 65", "65 before 85", "p(85 before 65)"], [
        ["clean", m["clean"]["n"], m["clean"]["85_before_65"], m["clean"]["65_before_85"], num(m["clean"]["p_85_before_65"], 3)],
        ["excluded for data quality", m["excluded_for_data_quality"]["n"], m["excluded_for_data_quality"]["85_before_65"],
         m["excluded_for_data_quality"]["65_before_85"], num(m["excluded_for_data_quality"]["p_85_before_65"], 3)]]))
    L.append(f"\nexcluded share of primary signals: {pct(m['excluded_share'])}. {m['interpretation']}.")
    if extra:
        L.append("")
        L.append("## Discovery audit (events Kalshi lists but the collector never registered)")
        L.append(f"```\n{json.dumps(extra, indent=1, sort_keys=True)[:4000]}\n```")
    return "\n".join(L) + "\n"


def render_execution_quality(a: dict) -> str:
    ex, st = a["execution"], a["stop"]
    L = ["# EXECUTION QUALITY (SHADOW)", ""]
    L.append("## Entry")
    for k, v in a["entry_latency"].items():
        L.append(f"- `{k}`: {q_s(v)}")
    L.append("")
    L.append("## Fill classes and adverse selection")
    fc = a["adverse_selection"]
    L.append(table(["class", "structural 85-before-65", "executable target-before-stop"], [
        ["all signals", prop_s(fc["signal_universe"]), "-"],
        ["filled", prop_s(fc["filled"]["structural"]), prop_s(fc["filled"]["executable"])],
        ["full fill", prop_s(fc["full_fill"]["structural"]), prop_s(fc["full_fill"]["executable"])],
        ["partial fill", prop_s(fc["partial_fill"]["structural"]), prop_s(fc["partial_fill"]["executable"])],
        ["no fill", prop_s(fc["no_fill"]["structural"]), "-"]]))
    L.append("")
    L.append("## Stop execution (65 midpoint trigger, taker walk of the displayed bids, no floor)")
    L.append(f"- stops: {st['n_stops']}; stops whose VWAP is exactly 65.0: {st['stops_at_exactly_65']}")
    for k in ("vwap_c", "worst_fill_c", "slippage_c", "latency_s", "best_bid_at_trigger_c", "bid_qty_at_trigger", "depth3_at_trigger"):
        L.append(f"- `{k}`: {q_s(st[k])}")
    L.append("")
    L.append("## Stop-price sensitivity (diagnostic only; actual outcomes are never changed)")
    L.append(table(["flat stop exit (c)", "net $ total", "net c/contract"], [
        [r["flat_stop_exit_c"], num(r["net_usd"]), num(r["net_cents_per_contract"], 3)] for r in a["stop_sensitivity"]["rows"]]))
    L.append("")
    L.append("## Maximum adverse excursion after fill (diagnostic; NOT optimized stops)")
    mae = a["mae"]
    L.append(table(["level (c)", "midpoint touched", "85 target fill BEFORE touch (all filled)", "85 target fill before touch (winners)"], [
        [lvl, prop_s(mae["touch_rate"][lvl]), prop_s(mae["target_fill_before_touch"][lvl]), prop_s(mae["target_fill_before_touch_among_winners"][lvl])]
        for lvl in mae["touch_rate"]]))
    L.append("")
    L.append("## Speed / repricing after fill")
    for key in ("first_fill_to_mid85", "first_fill_to_target_fill"):
        b = a["speed"][key]
        L.append(f"### {b['label']}")
        L.append(f"- {q_s(b['quantiles_s'])}")
        L.append(table(["completed within", "share of filled trades"], [[k, prop_s(v)] for k, v in b["completed_within"].items()]))
        L.append("")
    return "\n".join(L) + "\n"


def render_orderbook(a: dict) -> str:
    m = a["microstructure"]
    L = ["# ORDERBOOK ANALYSIS", "",
         "Window: 60 s before the trigger through 120 s after. Quantities in contracts. This reports what the book did; it does not "
         "claim that market makers reprice together or any other mechanism.", "", f"Signals: {m['n_signals']}", ""]
    for ph in ("pre", "post"):
        L.append(f"## {ph.upper()} window")
        for k, v in m[ph].items():
            if k == "levels_contracts":
                continue
            L.append(f"- `{k}`: {q_s(v, 3)}")
        lv = m[ph].get("levels_contracts", {})
        for kind, d in lv.items():
            if d:
                L.append(f"\n**{kind}** (per signal, signals with activity at the level)")
                L.append(table(["level", "median", "mean", "n"], [[lvl, num(x["median"], 1), num(x["mean"], 1), x["n"]] for lvl, x in d.items()]))
        L.append("")
    return "\n".join(L) + "\n"


def render_ambiguity(a: dict) -> str:
    z = a["ambiguity"]
    L = ["# AMBIGUITY REPORT - candle illusion vs execution", "",
         "A naive one-minute-candle backtest enters at 80 in the first bar whose high reaches 80 and counts 85 from the same bar "
         "inclusive. The execution-realistic engine requires a proven fill BEFORE the escape. The difference is the false result "
         "this study exists to prevent.", ""]
    L.append(f"- primary signals: {z['n_primary']}")
    L.append(f"- naive candle outcomes: {z['naive_candle_outcome_counts']}")
    L.append(f"- candle-only classification (section 8 rule): {z['candle_only_class_counts']}")
    L.append(f"- naive winners: **{z['naive_winners']}**; of which NO TRADE under execution realism: **{z['naive_winners_that_are_NO_TRADE']}** "
             f"({pct(z['false_win_share_of_naive_winners'])}); executed wins: {z['naive_winners_that_are_executed_wins']}")
    L.append(f"- naive win rate of decided: {prop_s(z['naive_win_rate_of_decided'], True)}")
    L.append(f"- why naive winners are no-trade: {z['naive_winners_no_trade_reasons']}")
    L.append(f"- same-minute 80+85 signals: {z['same_minute_85_flag']} (executed as trades with proven fill chronology: {z['same_minute_85_and_executed_trade']})")
    L.append("")
    L.append("## Cross-tab: naive candle outcome x execution outcome")
    rows = [[k.split("|")[0], k.split("|")[1], v] for k, v in z["crosstab_naive_vs_execution"].items()]
    L.append(table(["naive candle", "execution", "signals"], rows))
    return "\n".join(L) + "\n"


def render_capacity(a: dict) -> str:
    c = a["capacity"]
    L = ["# CAPACITY REPORT", "",
         "Each size is an independent SHADOW order set replayed on the same captured book and trade tape (no extrapolation from "
         "headline volume). `net $ / requested opportunity` includes no-fills at zero.", ""]
    rows = sorted(c["rows"], key=lambda r: (r["variant"], r["latency_ms"], r["size_contracts"]))
    L.append("## By size (pessimistic queue, 250 ms)")
    L.append(table(["contracts", "clean signals", "any fill", "full fill", "mean fill frac (all)", "order->first fill p50 s",
                    "target-fill rate", "net $ total", "net $/opportunity", "net c/contract"], [
        [r["size_contracts"], r["n_signals_clean"], prop_s(r["any_fill"]), prop_s(r["full_fill"]),
         pct(r["mean_fill_fraction_all_signals"]), num((r["latency_order_to_first_fill_s"] or {}).get("p50")),
         prop_s(r["target_fill_rate_of_filled"]), num(r["net_usd_total"]), num(r["net_usd_per_requested_opportunity"]),
         num(r["net_cents_per_contract"], 3)] for r in rows if r["variant"] == "PESSIMISTIC" and r["latency_ms"] == 250]))
    L.append("")
    L.append("## Queue-model variants at 1,250 contracts (bounds on the unknowable cancel placement)")
    L.append(table(["variant", "any fill", "full fill", "net $/opportunity", "net c/contract"], [
        [r["variant"], prop_s(r["any_fill"]), prop_s(r["full_fill"]), num(r["net_usd_per_requested_opportunity"]), num(r["net_cents_per_contract"], 3)]
        for r in rows if r["size_contracts"] == 1250 and r["latency_ms"] == 250]))
    L.append("")
    L.append("## Latency sensitivity at 1,250 contracts (pessimistic queue)")
    L.append(table(["submit/cancel ms", "any fill", "full fill", "net $/opportunity", "net c/contract"], [
        [r["latency_ms"], prop_s(r["any_fill"]), prop_s(r["full_fill"]), num(r["net_usd_per_requested_opportunity"]), num(r["net_cents_per_contract"], 3)]
        for r in rows if r["size_contracts"] == 1250 and r["variant"] == "PESSIMISTIC"]))
    return "\n".join(L) + "\n"


def render_tour(a: dict) -> str:
    t = a["tour"]
    L = ["# TOUR BREAKDOWN", "",
         "Descriptive only. The strongest tier is NOT promoted into the primary strategy (PREREGISTRATION s14). Tier labels are derived at "
         "report time from Kalshi's raw `tournament_name` / `tour` (mapping version in `aggregate_results.json`).", ""]
    if not t:
        return "\n".join(L + ["- no primary signals yet"]) + "\n"
    cols = ["tier", "signals", "fills", "full-fill", "partial", "no-fill", "rip-through", "target-fill", "stop", "exec trades", "net c/contr",
            "net $/clean sig", "med spread c", "med depth3 bid", "med entry lat s", "med target lat s", "struct 85<65"]
    rows = []
    for k, v in sorted(t.items()):
        rows.append([k, v["signals"], v["fills"], pct(v["full_fill_rate"]), pct(v["partial_fill_rate"]), pct(v["no_fill_rate"]),
                     pct(v["rip_through_rate"]), pct(v["target_fill_rate_of_filled"]), pct(v["stop_rate_of_filled"]),
                     v["exec_realistic_trades"], num(v["net_cents_per_contract"], 3), num(v["net_usd_per_clean_signal"]),
                     num(v["median_spread_at_trigger_c"]), num(v["median_depth3_bid_at_trigger"], 0),
                     num(v["median_entry_latency_s"]), num(v["median_target_latency_s"]), prop_s(v["struct_85_before_65"])])
    L.append(table(cols, rows))
    pl = a["players"]
    L += ["", "## Player concentration", f"- {pl['distinct_players']} players over {pl['n_signals']} signals; max share {pct(pl['max_share'])}; HHI {num(pl['hhi'], 4)}", f"- top: {pl['top10']}"]
    return "\n".join(L) + "\n"


def write_all(out_dir: Path, a: dict, meta: dict, inv: dict, extra_cov: dict | None = None) -> None:
    out_dir = Path(out_dir)
    (out_dir / "REPORT.md").write_text(render_report(a, meta, inv))
    (out_dir / "DATA_COVERAGE.md").write_text(render_data_coverage(a, meta, extra_cov))
    (out_dir / "EXECUTION_QUALITY.md").write_text(render_execution_quality(a))
    (out_dir / "ORDERBOOK_ANALYSIS.md").write_text(render_orderbook(a))
    (out_dir / "AMBIGUITY_REPORT.md").write_text(render_ambiguity(a))
    (out_dir / "CAPACITY_REPORT.md").write_text(render_capacity(a))
    (out_dir / "TOUR_BREAKDOWN.md").write_text(render_tour(a))
