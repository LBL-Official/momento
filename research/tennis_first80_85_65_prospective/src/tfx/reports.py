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
    if p.get("uncertain"):
        b = p["bounds"]
        s += f" [+{p['uncertain']} UNCERTAIN: bounds {pct(b['lower'])}-{pct(b['upper'])}]"
    return s


def boot_s(b, nd=2, unit="c"):
    """mean (95% bootstrap interval, n) of a ``_boot_mean`` dict."""
    if not b or not b.get("n"):
        return "n/a (n=0)"
    ci_ = b.get("ci95")
    iv = f"95% bootstrap [{ci_[0]:.{nd}f}, {ci_[1]:.{nd}f}]{unit}, " if ci_ else ""
    return f"{b['mean']:.{nd}f}{unit} ({iv}n={b['n']})"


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


# ------------------------------------------------------------------------------------------------ FILL-CONDITIONING BIAS AUDIT

AUDIT_CODE_FINDINGS = """\
**Method.** Every classification or exclusion that touches the fill was traced to the information it uses and to the time that
information exists. A fillability decision may use only what is available at or before the entry decision; the only later quantity
allowed is an actual (shadow-engine) fill, which is itself decided causally.

| # | what | used later information? | finding / action |
|---|---|---|---|
| F1 | **Shadow fill** (`lifecycle.on_trade`): a resting order fills only from prints at or through its price AFTER it went live, behind its queue | no: event-time ordered; the fill uses events up to the fill | **clean.** Proved by `tests/test_fill_audit.py`: stopping the stream at the entry decision leaves every entry-side field unchanged (60 random streams with sequence faults, resnapshots and side-less prints; amendment 8 closed a same-nanosecond tie that this found); identical-prefix winner / loser fixtures get identical fills |
| F2 | Order activation, post-only check, queue ahead, cancel on 85 / 65 / TTL | no: book and mid at the decision instant | clean |
| F3 | **Pull-back fills.** The 80 bid stays live until 85 / 65 / TTL, so a market that escapes above 80 and later falls back through 80 fills it | not a bias: it is a real fill of a real resting order | **kept and now measured**: `fill_phase` = `PRE_ESCAPE` vs `POST_ESCAPE_PULLBACK` (known at the fill) so the basketball mechanism, if present, is visible instead of hidden |
| F4 | **Data-quality exclusion window** (`_signal_flags`) | **YES.** The window ended at `_t_resolved`, built from the stop time, the 85 / 65 times and the final fill = the OUTCOME time. A long loser has more exposure to a gap than a quick winner, so exclusion was outcome-dependent | **FIXED (amendment 6).** Faults inside the ENTRY window (trigger -> first fill / plan end) make the class `INDETERMINATE` (information available to the decision). Faults after the fill censor the OUTCOME only: the trade stays, bounded, and a censoring-by-outcome table is published. Old behaviour: whole window to resolution, dropped silently into one bucket |
| F5 | Structural `UNCERTAIN` label (gap before a barrier) | YES, same cause (resolution time) | **bounded** in every structural proportion (lower: uncertain as 65-first; upper: as 85-first) |
| F6 | Drop of trades with no resolved P&L | YES (long positions more often unresolved) | **censored + bounded**, counted, never dropped |
| F7 | `rip_through_flag` / `RIP_THROUGH_NO_FILL` | partition of NO-FILL signals only, by an observed event (best bid > 80 while our order was live) | acceptable: it never gates a fill; it is the definition of the class |
| F8 | **Candle-only fallback** (`candle_only_class`, `naive_candle_outcome`: 'an entry bar that also reaches 85 is unconfirmed') | **YES, by construction**: it removes only fast winners (the bar's own high >= 85 is an outcome) while keeping slow paths and losers | **never used for inclusion or inference**; reported only in AMBIGUITY_REPORT. A historical candle win rate 'with same-bar entries removed' (context/) is therefore biased DOWN and must not be read as an executable estimate |
| F9 | Live-state eligibility (`classify_time` looks at the next poll) | uses a later poll, but only about whether play had started, never price | a label, price-independent: no outcome leak |
| F10 | Match completeness gate | uses end-of-match state | outcome-independent for the headline sample (every match eventually completes); prevents the opposite bias (judging unfinished paths). It DID bias the first-N checkpoints toward short matches: see F14 |
| F11 | `PRE_ENTRY_*` fillability class (new, `fillability.py`) | **no**: only features at or before the trigger (table below) | **clean by test**; validated (never fitted) against actual fills in the calibration table |
| F12 | **Fills credited from PRINTS only** (`lifecycle.on_trade`): a displayed sell at or below our live bid (or a displayed bid at or above our live 85 sell) with no print never fills a shadow order | not look-ahead; a MODEL OMISSION found in review: a collapse with no prints gives NO FILL ($0) where one 50-lot print gives a $-236.74 loss, so the no-fill group can hide would-be losers (and an 85 sell crossed by a new bid never fills) | **primary UNCHANGED (section 8 is frozen; changing it is a VERSION decision for the owner).** Amendment 8 adds a `CROSS_AWARE` SENSITIVITY order on the same stream and diagnostic counters on every signal (section 2b) so the size of the omission is measured, not argued |
| F13 | **The adverse-selection verdict** (`no-fill minus fill`, section 2 before amendment 8) | **flawed test**: in a driftless world with NO information it printed 'EVIDENCE OF MAKER ADVERSE SELECTION' (+36.9 pp, 95% [30.4, 43.3], 262 simulated signals) because a market that escapes up never fills a bid | **REPLACED** by a null-calibrated post-fill drift (zero for any driftless midpoint), mark-outs and fill-by-latency tables. The old gap is kept, labelled as the mechanical cost of passive entry |
| F14 | **Checkpoints vs the completeness gate** | a match enters the results only when over, so a short match completes before a long one with an EARLIER candidate: a checkpoint written then over-selects short matches | **FIXED (amendment 8):** a checkpoint is written only when no unresolved signal has a candidate time at or before the N-th trade's |
| F16 | **CROSS_AWARE queue rule and the drift verdict's blind spot** (re-review of 50f8312) | the sensitivity subtracted a never-shrinking queue, so it credited nothing where the level was deep; the drift D starts 1 s after the fill and cannot see the repricing that causes a bid fill | **FIXED (amendment 9):** effective-ahead rule for the main CROSS_AWARE (stale rule kept as a stricter variant); drift renamed post-reference, immediate fill impact and entry-price mark-outs added, power and excluded fills stated. The PRIMARY queue is unchanged (frozen) and a diagnostic counts levels that emptied while it still waited |
| F15 | **Excluded-share (DATA_QUALITY_FAILURE) and conclusion censoring guard** | the share still used the old outcome-window flags; the guard compared a win-rate bound with an uncensored breakeven and protected only the positive verdict | **FIXED (amendment 8):** the share is INDETERMINATE + censored; the guard bounds NET EV and protects BOTH directions |
"""

HIGHLIGHT_NOTE = (
    "Why a pre-entry class exists at all: for historical / fallback data with no order, fillability must be judged from pre-entry "
    "evidence only. In this prospective L2 pipeline every primary signal has an actual (shadow) order, so the "
    "`PRE_ENTRY_HIGH_CONFIDENCE_FILLABLE` row is empty BY CONSTRUCTION and the pre-entry model is calibrated against fills instead."
)


def _row_cells(r: dict):
    if not r or not r.get("n"):
        return ["0", "-", "-", "-", "-", "-"]
    st = r["struct_85_before_65"]
    ex = r.get("exec_win_rate")
    tb = r.get("actual_target_before_stop")
    return [str(r["n"]), prop_s(st) + (f" [bounds {pct(r['struct_bounds']['lower'])}-{pct(r['struct_bounds']['upper'])}]" if r["struct_uncertain"] else ""),
            (prop_s(ex) + (f" [censored {r['n_censored']}, other {r.get('n_other_outcomes', 0)}: bounds {pct(r['exec_win_bounds_all']['lower'])}-{pct(r['exec_win_bounds_all']['upper'])}]"
                           if (r.get("n_censored") or r.get("n_other_outcomes")) else "")) if ex else "-",
            prop_s(tb) if tb else "-", (num(r.get("net_cents_per_contract"), 3) + " c/contract") if r.get("net_cents_per_contract") is not None else "-",
            "$" + num(r.get("net_usd_per_signal")) if r.get("net_usd_per_signal") is not None else "-"]


def render_entry_class_table(a: dict) -> str:
    tab = a["fill_audit"]["entry_class_table"]
    label = {"ALL": "All FIRST80 signals", "ACTUAL_FILL": "Actual (shadow-proven) filled", "FULL_FILL": "  Full filled",
             "PARTIAL_FILL": "  Partial filled", "RIP_THROUGH_NO_FILL": "No-fill RIP-THROUGH", "NO_FILL_OTHER": "No-fill, no escape (other)",
             "INDETERMINATE": "Indeterminate (data fault in the entry window)",
             "PRE_ENTRY_HIGH_CONFIDENCE_FILLABLE": "Pre-entry high-confidence fillable (no actual order)"}
    rows = [[label[c]] + _row_cells(tab[c]) for c in label]
    t = table(["Entry class", "N", "A/B: 85-before-65 (midpoint)", "win rate (target fully filled / stop fired)",
               "C: actual resting-85 fill before stop", "net EV", "net $ / signal"], rows)
    return t + "\n\n" + render_indeterminate_panel(a)


INDETERMINATE_HEADLINE_SHARE = 0.10


def render_indeterminate_panel(a: dict) -> str:
    """INDETERMINATE exposure beside the entry-class table, so the duration gradient is seen BEFORE the win rates: a data fault anywhere in the
    entry window makes a signal INDETERMINATE, so a 600 s no-fill window is far more exposed than a fill that lands in seconds (gaps arrive in
    bursts on the shared subscription). Above 10% of primary signals the class-share bounds become the headline: every class row above is then
    conditional on the non-INDETERMINATE subset, and the bounds say how far its share could move."""
    ie = a["fill_audit"]["indeterminate_exposure"]
    n, k = ie["n_signals"], ie["n_indeterminate"]
    if not n:
        return "_INDETERMINATE exposure: no primary signals yet._"
    share = ie["share"] or 0.0
    big = share > INDETERMINATE_HEADLINE_SHARE
    L = [("**WARNING: INDETERMINATE is {:.1%} of primary signals ({} of {}), above {:.0%}. Read every row above as conditional on the "
          "non-INDETERMINATE subset; the bounds below are the headline.**" if big else
          "INDETERMINATE exposure: {:.1%} of primary signals ({} of {}); it stays an appendix below {:.0%}.").format(
              share, k, n, INDETERMINATE_HEADLINE_SHARE), "",
         "INDETERMINATE share by entry-window length (trigger -> first fill / plan end; the duration gradient):", "",
         table(["entry window", "signals", "INDETERMINATE share"],
               [[b, v["n"], prop_s(v["share_indeterminate"]) if v["n"] else "-"] for b, v in ie["by_entry_window"].items()])]
    if big:
        L += ["", "Class share if NO INDETERMINATE signal belongs to the class vs if ALL do:", "",
              table(["class", "share (lower)", "share (upper)"],
                    [[c, pct(v["share_lower"]), pct(v["share_upper"])] for c, v in ie["class_share_bounds"].items()])]
    return "\n".join(L)


def _econ_cells(e: dict) -> list:
    wr = prop_s(e["win_rate"]) if e.get("win_rate") else "-"
    return [e["n_fills"], f"{e['wins']}W / {e['losses']}L" + (f" (+{e['n_other']} other, {e['n_censored']} censored)" if (e["n_other"] or e["n_censored"]) else ""),
            wr, num(e.get("net_cents_per_contract"), 3), "$" + num(e["net_usd"])]


def render_cross_block(cb: dict, title: str = "PRIMARY beside the CROSS_AWARE sensitivities") -> str:
    """The owner's checkpoint panel: primary print-only vs cross-aware N / win rate / net EV, the extra trades credited only by quote crosses and
    their outcomes, the EV change, and entry vs target credit separately. The CROSS variants are sensitivities and are never part of the primary."""
    if not cb or not cb.get("n"):
        return "- no signals with sensitivity data yet."
    L = [f"**{title}** ({cb['n_signals']} signals)", "", f"_{cb['note']}_", ""]
    L.append(table(["variant", "fills", "W / L", "win rate (95% CP)", "net c/contract", "net $"],
                   [[name] + _econ_cells(e) for name, e in cb["variants"].items()]))
    L += ["", "**EV change versus the PRIMARY** (the entry and the target credit separately):", ""]
    L.append(table(["variant", "fills", "net $", "net c/contract"],
                   [[name, f"{v['n_fills_delta']:+d}", f"{v['net_usd_delta']:+.2f}",
                     (f"{v['net_cents_per_contract_delta']:+.3f}" if v["net_cents_per_contract_delta"] is not None else "-")] for name, v in cb["ev_change"].items()]))
    et = cb["entry_vs_target_usd"]
    L += ["", f"- net $ change: entry credit only {et['entry_credit_only']:+.2f}, target credit only {et['target_credit_only']:+.2f}, both {et['both']:+.2f} "
          f"(interaction {et['interaction']:+.2f})", ""]
    L.append("**Additional trades credited ONLY by quote crosses (the primary has no fill):**")
    L.append("")
    L.append(table(["variant", "extra trades", "outcomes", "censored", "net $", "net c/contract"],
                   [[name, v["n"], v["outcomes"] or "-", v["n_censored"], num(v["net_usd"]), num(v["net_cents_per_contract"], 3)]
                    for name, v in cb["additional_entry_trades"].items()]))
    L += ["", "**Target credit (the primary filled, its resting 85 did not, a quote cross through the 85 would have):**", ""]
    L.append(table(["variant", "trades", "resolved in both", "outcome changes", "net $ change"],
                   [[name, v["n"], v["n_resolved_both"], v["outcome_changes"] or "-", f"{v['net_usd_delta']:+.2f}"] for name, v in cb["target_credit"].items()]))
    L += ["", "**Entry evidence class** (one per signal; PRIMARY outcomes for the filled classes, the CROSS_AWARE counterfactual beside them):", ""]
    L.append(table(["evidence class", "signals", "PRIMARY fills", "PRIMARY W/L", "PRIMARY net c/contract", "CROSS_AWARE fills", "CROSS_AWARE W/L", "CROSS_AWARE net c/contract"],
                   [[c, v["n"], v["primary"]["n_fills"], f"{v['primary']['wins']}/{v['primary']['losses']}", num(v["primary"]["net_cents_per_contract"], 3),
                     v["cross_aware"]["n_fills"], f"{v['cross_aware']['wins']}/{v['cross_aware']['losses']}", num(v["cross_aware"]["net_cents_per_contract"], 3)]
                    for c, v in cb["evidence_classes"].items()]))
    d = cb["diag"]
    L += ["", f"- diagnostics: {d['signals_with_entry_cross_event']} signals saw displayed sell volume through our live bid; {d['signals_with_target_cross_event']} saw displayed buy "
          f"volume through our live 85 sell ({d['filled_signals_whose_target_saw_a_cross_but_stayed_unfilled']} of those filled signals kept an unfilled target); "
          f"{d['crossed_states_after_resyncs_never_credited']} crossed STATES after resyncs (never credited); **{d['replica_crossed_events']} events where the displayed "
          f"replica itself was crossed** (the effective-queue rule assumes none); {d['signals_with_stale_queue_event']} signals where a level we queue at emptied while "
          f"the frozen PESSIMISTIC queue still counted it ahead of us"]
    return "\n".join(L)


def render_fill_audit(a: dict, meta: dict) -> str:
    fa = a["fill_audit"]
    ad, br, cs = fa["adverse_selection"], fa["breakeven"], fa["censoring"]
    eb, ie = fa["ev_bounds"], fa["indeterminate_exposure"]
    L = ["## FILL-CONDITIONING BIAS AUDIT", "",
         "> **No strategy verdict is issued by this section.** The conclusion is set only by the preregistered rule (REPORT.md) and stays `INSUFFICIENT_DATA` until "
         "the preregistered checkpoint has enough resolved PRIMARY trades. Everything below is diagnostic.", "",
         "Question: does conditioning on 'we were filled at 80' select weak paths and losers (the basketball pattern: no-fill rip-throughs "
         "win ~99%, retrospectively 'high-confidence 80 fills' win 60-64%)? Three probabilities are kept apart: **A** P(85 before 65 | signal), "
         "**B** P(85 before 65 | actual fill), **C** P(resting 85 FILLS before the stop | actual fill). **C is the deployable one.**", "",
         "### Entry classes (decided from information available at the entry decision only)", "", render_entry_class_table(a), "",
         f"_{HIGHLIGHT_NOTE}_", "",
         "### 1. Did the fill classifier use future information?", "", AUDIT_CODE_FINDINGS, "",
         "Feature table for the pre-entry classifier:", "",
         table(["FEATURE", "TIMESTAMP", "AVAILABLE BEFORE/AT ENTRY?"], [[n, w, "YES" if ok else "**NO (never used)**"] for n, w, ok in _FEATURE_TABLE()]), "",
         "### 2. Maker adverse selection", "",
         "The old test (P(85 first | no fill) - P(85 first | fill)) is **not** evidence of adverse selection: a driftless world with no information at all "
         "produces it (the up-escapes are the no-fills by construction). Two things are measured instead. **Post-reference drift D** is calibrated against that null: "
         "**E[mid at the first 85/65 barrier - mid displayed 1 s after the fill] = 0 for any driftless midpoint, whatever the selection into fills**. "
         "It is blind to the first second, so the **immediate fill impact** is shown separately (its null is NOT zero: it is the selection into fills). "
         "The verdict is descriptive and re-evaluated at every run: read it at the checkpoints (25 / 50 / 100 / 200 fills), not as a hypothesis test with a preserved error rate.", "",
         f"- **Verdict: {ad['verdict']}**",
         f"- post-reference drift D: {boot_s(ad['null_calibrated']['drift_c'])}; fills used {ad['null_calibrated']['n_with_reference_and_barrier']} of {ad['null_calibrated']['n_fills']} "
         f"(no reference {ad['null_calibrated']['n_without_reference']}; reference but no observed barrier {ad['null_calibrated']['n_without_barrier']}, "
         f"whose last mid sits {num(ad['null_calibrated']['without_barrier_mean_final_minus_ref_c'], 2)}c from their reference on average; "
         f"barrier already reached at the reference, counted as exactly 0: {ad['null_calibrated']['n_barrier_already_at_reference']})",
         f"- power: sd {num(ad['null_calibrated']['sd_c'], 2)}c, se {num(ad['null_calibrated']['se_c'], 2)}c, minimum detectable drift at 80% power {num(ad['null_calibrated']['min_detectable_effect_80pct_c'], 2)}c "
         f"(the decisive range is about +/-1c: D cannot adjudicate before roughly 1,000 fills)",
         f"  - fill before the market ever left our bid: {boot_s(ad['null_calibrated']['PRE_ESCAPE']['drift_c'])}",
         f"  - pull-back fill after an escape above 80: {boot_s(ad['null_calibrated']['POST_ESCAPE_PULLBACK']['drift_c'])}",
         f"- **immediate fill impact** = reference mid (1 s after the fill) minus our entry price: {boot_s(ad['immediate_impact']['reference_mid_minus_entry_c'])}, against half the displayed spread "
         f"{boot_s(ad['immediate_impact']['half_spread_at_reference_c'])} ({ad['immediate_impact']['note']}); net EV, not this, carries the economic verdict",
         f"- win-rate excess vs the continuous benchmark (ref - 65)/20 (approximate, ignores overshoot): {boot_s(ad['null_calibrated']['win_excess_vs_continuous_benchmark'], 3, '')}",
         f"- P(85 before 65 | actual fill) {prop_s(ad['fills']['struct'])}; | no fill {prop_s(ad['no_fill']['struct'])}; | rip-through {prop_s(ad['rip_through']['struct'])}"]
    sb = ad["signal_benchmark"]
    if sb.get("n"):
        L.append(f"- **A against its null benchmark**: observed {pct(sb['observed_A'])} vs {pct(sb['null_benchmark_A'])} expected from a driftless midpoint "
                 f"at these trigger prices (not the fixed {pct(sb['fixed_p0'])}); excess {boot_s(sb['excess_vs_null'], 3, '')} (approximate)")
    if ad.get("mechanical_gap"):
        d = ad["mechanical_gap"]
        L.append(f"- no-fill minus fill, **the mechanical cost of passive entry, NOT a test**: {d['no_fill_minus_fill_pp']:.1f} pp, 95% bootstrap {d['bootstrap95_pp']}")
    fg = ad["fill_given_outcome"]
    L.append("- fill probability by where the signal went (descriptive, mechanical: a 65-first path must trade down through 80): "
             + "; ".join(f"{k} = {prop_s(v)}" for k, v in fg.items()))
    L += ["", "Post-fill mark-outs (mid at fill + h minus a baseline; negative = the market moved against the maker). Baseline 1: **our entry price** (net of the "
          "spread the maker captured). Baseline 2: the mid displayed 1 s after the fill (impact complete; zero in expectation for a driftless world). The mid AT the "
          "fill event is not used: whether the consumed level's delta precedes or follows the trade frame is unknown. **Descriptive: about twenty intervals are shown, none "
          "corrected for multiplicity, so about one in twenty can exclude 0 by chance; the fixed-horizon marks are the better-powered selection check (sd 1-2c), "
          "the net-EV bootstrap the economic one.**", ""]
    mt = []
    for ref, rows_ in (("entry price", ad["markouts"]["vs_entry_price"]), ("reference mid (+1 s)", ad["markouts"]["vs_reference_mid"])):
        for hz, v in rows_.items():
            mt.append([ref, hz, boot_s(v["all"]), boot_s(v["PRE_ESCAPE"]), boot_s(v["POST_ESCAPE_PULLBACK"])])
    L.append(table(["vs", "horizon", "all fills", "fill before escape", "pull-back fill"], mt))
    L += ["", "Fills by latency after the trigger (the 600 s TTL is frozen and unchanged; this shows how much comes from late pull-back fills):", ""]
    lb = []
    for lab, v in ad["latency_buckets"].items():
        if not v.get("n"):
            lb.append([lab, 0, "-", "-", "-", "-"])
            continue
        lb.append([lab, v["n"], prop_s(v["exec_win_rate"]) if v.get("exec_win_rate") else "-", num(v.get("net_cents_per_contract"), 2),
                   boot_s(v["drift_c"]), boot_s(v["markout_ref_30s_c"])])
    L.append(table(["fill latency", "fills", "win rate", "net c/contract", "post-reference drift D", "30 s mark-out (vs +1 s)"], lb))
    L += ["", "Path metrics measured from the TRIGGER with identical definitions in every group:", ""]
    pm = []
    for g, k in (("actual fills", "fills"), ("no-fill (all)", "no_fill"), ("rip-through", "rip_through")):
        m = ad[k]
        pm.append([g, m["n"], q_s(m["mfe_from_trigger_c"], 1), q_s(m["mae_from_trigger_c"], 1), q_s(m["time_to_85_s"], 1), q_s(m["time_to_65_s"], 1)])
    L.append(table(["group", "n", "MFE from trigger (c)", "MAE from trigger (c)", "time to 85 (s)", "time to 65 (s)"], pm))
    L += ["", "**Pull-back mechanism** (fills before the market ever left our bid vs fills after it escaped above 80 and fell back through):", ""]
    L.append(table(["fill phase", "N", "A/B 85-before-65", "win rate", "C: target before stop", "net EV", "net $/signal"],
                   [[k] + _row_cells(v) for k, v in ad["fill_phase"].items()]))
    L += ["", "### 2b. Print-only PRIMARY beside the quote-cross sensitivities (the primary is frozen and unchanged)", "",
          "The primary credits a resting order from PRINTS only. A quote crossing our price is evidence that the market repriced through the level, not proof that our "
          "order was filled, so the CROSS variants are prespecified sensitivities on the SAME raw stream and are never merged into the primary. Actual exchange fill "
          "acknowledgements would supersede both inferences; no order is sent in this study, so none exist.", "",
          render_cross_block(fa["cross_sensitivity"], "All primary signals so far")]
    if fa.get("queue_variants"):
        L += ["", "Fills by queue / sensitivity variant at 1,250 contracts and 250 ms (the PESSIMISTIC queue is the frozen primary):", ""]
        L.append(table(["variant", "signals", "fills", "W / L", "win rate (95% CP)", "net c/contract", "net $"],
                       [[v["variant"], v["n_signals"]] + _econ_cells(v) for v in fa["queue_variants"]]))
    L += ["", "### 3. Entry velocity: attractive-and-fillable, or attractive because it escapes?", "",
          "Decided signals only. `p_fill` = ACTUAL_FILL share; `p_rip` = RIP_THROUGH share. If fast approaches have a low `p_fill` and a high "
          "structural rate, the effect is the escape itself (B); if `p_fill` stays high and fills keep the rate, it is fillable (A).", ""]
    for var, rows in fa["velocity"].items():
        L.append(f"**{var}**")
        L.append(table(["bucket", "n", "p_fill", "p_rip", "85-before-65 (all)", "85-before-65 (fills)", "win rate (fills)", "net c/contract (fills)"],
                       [[b, v["n"], prop_s(v.get("p_fill")) if v["n"] else "-", prop_s(v.get("p_rip_through")) if v["n"] else "-",
                         prop_s(v.get("struct_85_before_65_all")) if v["n"] else "-", prop_s(v.get("struct_85_before_65_fills")) if v["n"] else "-",
                         prop_s(v.get("exec_win_rate_fills")) if v.get("exec_win_rate_fills") else "-", num(v.get("net_cents_per_contract"), 2) if v["n"] else "-"]
                        for b, v in rows.items()]))
        L.append("")
    L += ["### 4. Fast-candle audit (signals whose trigger minute also reaches 85 / 87 / 90)", "",
          fa["fast_candles"]["note"], ""]
    fcr = []
    for k in ("high_ge_85", "high_ge_87", "high_ge_90"):
        v = fa["fast_candles"][k]
        fcr.append([k.replace("high_ge_", "bar high >= "), v["n"], v["order_live_before_mid85"], v["filled_before_mid85"], v["full_fill"],
                    v["partial_fill"], v["no_fill"], v["indeterminate"], v["target_filled_after_valid_entry"], prop_s(v["valid_entry_executable_win"])])
    L.append(table(["bar", "signals", "order live before mid 85", "filled before mid 85", "full", "partial", "no fill", "indeterminate",
                    "target filled", "executable win | valid entry"], fcr))
    ex = [e for k in ("high_ge_85", "high_ge_87", "high_ge_90") for e in fa["fast_candles"][k]["examples"]][:6]
    if ex:
        L.append("")
        L += [f"- `{e['market']}` {e['class']}: `{e['replay']}`" for e in ex]
    pc = fa["pre_entry_calibration"]
    L += ["", "### 5. Pre-entry classifier calibration (validated against ACTUAL fills; never fitted)", "",
          table(["pre-entry class", "n", "P(actual fill)", "85-before-65"],
                [[k, pc[k]["n"], prop_s(pc[k]["p_actual_fill"]), prop_s(pc[k]["struct_85_before_65"])] for k in (_HIGH_NAME, _LOW_NAME, "INDETERMINATE")]),
          f"- fill-rate difference HIGH - LOW: {num(pc['fill_rate_high_minus_low_pp'], 1)} pp", "",
          "### 6. Censoring (outcomes hidden after the fill are bounded, never dropped)", "",
          f"- actual fills {cs['n_actual_fills']}, censored {cs['n_censored']} ({pct(cs['share'])}); censored by structural label {cs['censored_by_struct_label']} vs uncensored {cs['uncensored_by_struct_label']}",
          f"- {cs['note']}",
          f"- **net EV per contract with every censored outcome bounded**: resolved only {num(eb['ev_c_per_contract_resolved_only'], 3)}c; "
          f"worst case {num(eb['ev_c_per_contract_lower'], 3)}c .. best case {num(eb['ev_c_per_contract_upper'], 3)}c ({eb['n_resolved']} resolved, {eb['n_censored']} censored). {eb['note']}", "",
          "**INDETERMINATE exposure** (an entry-window data fault; duration-dependent, so its share is shown by structural label and by entry-window length, "
          "and every class share is bounded by treating all INDETERMINATE signals as in / out of the class):", "",
          f"- INDETERMINATE {ie['n_indeterminate']} of {ie['n_signals']} signals ({pct(ie['share'])})", ""]
    L.append(table(["structural label", "signals", "INDETERMINATE", "share"],
                   [[k, v["n"], v["indeterminate"], prop_s(v["share"]) if v["n"] else "-"] for k, v in ie["by_struct_label"].items()]))
    L.append("")
    L.append(table(["entry window (trigger -> first fill / plan end)", "signals", "share INDETERMINATE"],
                   [[k, v["n"], prop_s(v["share_indeterminate"]) if v["n"] else "-"] for k, v in ie["by_entry_window"].items()]))
    L.append("")
    L.append(table(["class", "share if no INDETERMINATE belongs to it", "share if all do"],
                   [[k, pct(v["share_lower"]), pct(v["share_upper"])] for k, v in ie["class_share_bounds"].items()]))
    cl = br.get("vs_contract_level_breakeven")
    L += ["", "### 7. Net breakeven (observed economics: entry + target + taker-stop fees, actual slippage, partial fills)", "",
          f"- trade level: avg net winner {cents(br['trade_level']['avg_net_winner_c'])}, avg |net loser| {cents(br['trade_level']['avg_abs_net_loser_c'])}, "
          f"**p_BE_net = {num(br['trade_level']['p_breakeven_net'], 4)}**",
          f"- contract level (counts partial exits): {cents(br['contract_level']['avg_net_c_per_contract_exited_on_target'])} per contract exited on the target, "
          f"{cents(br['contract_level']['avg_abs_net_c_per_contract_exited_on_stop'])} per contract exited on the stop, **p_BE_net = {num(br['contract_level']['p_breakeven_net'], 4)}**",
          f"- ACTUAL-fill win rate (trade count, clean wins / clean losses; {br['n_other_outcomes_not_in_wl']} other resolved trades are outside it and bounded in the tables above) {prop_s(br['actual_fill_win_rate'], True)}",
          f"- vs the TRADE-level breakeven: {prop_s(br.get('vs_trade_level_breakeven'), True) if br.get('vs_trade_level_breakeven') else 'n/a'}",
          (f"- vs the CONTRACT-level breakeven: contract share exited on target {pct(cl['contract_share_exited_on_target'])} "
           f"(trade-clustered bootstrap 95% {cl['bootstrap95']}; one-sided bootstrap p that the share is at or below p_BE {cl['bootstrap_p_share_le_breakeven']}). "
           f"{cl['note']}") if cl else "- vs the CONTRACT-level breakeven: n/a", ""]
    L += [_exploratory_section(meta), "", render_audit_answers(a, meta)]
    return "\n".join(L) + "\n"


_HIGH_NAME = "PRE_ENTRY_HIGH_CONFIDENCE_FILLABLE"
_LOW_NAME = "PRE_ENTRY_LOW_CONFIDENCE"


def _FEATURE_TABLE():
    from . import fillability as FA
    return FA.FEATURE_TABLE


def _exploratory_section(meta: dict) -> str:
    p = Path(__file__).resolve().parents[2] / "context" / "exploratory_reconciliation.json"
    L = ["### 8. Reconciliation of the exploratory 19-3 sample (kept OUT of every number above)", ""]
    if not p.exists():
        L += ["**INSUFFICIENT_DATA.** The 22 exploratory observations are not in the repository (searched the repo, ROLLER reports, logs and "
              "earlier session transcripts) and the tennis tape starts 2026-10-07 03:50Z. To audit them I need the 22 records: ticker (or match + date) "
              "and the recorded outcome. Put them in `context/exploratory_22.csv` (`ticker,recorded_outcome[,notes]`) and run "
              "`python -m tfx.reconcile_exploratory`, which rebuilds each one from Kalshi's public print tape with the SAME causal rules as the engine and "
              "classifies it ACTUAL_EXECUTABLE_TRADE / CREDIBLE_SHADOW_TRADE / RIP_THROUGH_NO_FILL / INSUFFICIENT_DATA (prints carry no queue, so a fill "
              "can only be credited when a sell print traded THROUGH our price, which is queue-independent)."]
        return "\n".join(L)
    d = json.loads(p.read_text())
    c = d["counts"]
    L += [f"Records audited: {d['n']}. Categories: {c}.", "",
          f"- recorded wins {d['recorded']['wins']}, recorded losses {d['recorded']['losses']}",
          f"- of the recorded WINS, genuinely executable (actual / credible shadow): {d['wins_executable']} of {d['recorded']['wins']}",
          f"- of the recorded LOSSES, genuinely executable: {d['losses_executable']} of {d['recorded']['losses']}", ""]
    return "\n".join(L)


def render_audit_answers(a: dict, meta: dict) -> str:
    fa, ex = a["fill_audit"], a["execution"]
    tab = fa["entry_class_table"]
    af = tab["ACTUAL_FILL"]
    n_af = af["n"]
    pool = ex["pool_all_exec_realistic"]
    p = Path(__file__).resolve().parents[2] / "context" / "exploratory_reconciliation.json"
    if p.exists():
        d = json.loads(p.read_text())
        q1 = f"{d['wins_executable']} of the {d['recorded']['wins']} recorded wins and {d['losses_executable']} of the {d['recorded']['losses']} recorded losses are executable (see section 8)."
    else:
        q1 = "UNANSWERED: the 22 records are not available (section 8)."
    st = af["struct_85_before_65"]
    q2 = (f"INSUFFICIENT DATA (only {n_af} actual fills; a verdict needs >= 25)." if n_af < 25 else
          f"P(85 before 65 | actual fill) = {prop_s(st)}; all signals {prop_s(tab['ALL']['struct_85_before_65'])}. "
          + ("Preserved." if st["rate"] is not None and st["rate"] > C_P0 else "NOT preserved above 75%."))
    q3 = fa["adverse_selection"]["verdict"]
    nc = pool["net_cents_per_contract"]
    q4 = ("INSUFFICIENT DATA (no resolved actual fills)." if not pool["n_trades"] else
          f"net EV {num(nc, 3)} c/contract over {pool['n_trades']} resolved fills (match bootstrap 95% {ex.get('net_c_per_contract_bootstrap95_match')}); "
          f"win rate vs net breakeven: {prop_s(ex.get('win_rate_vs_p_breakeven_net'), True) if ex.get('win_rate_vs_p_breakeven_net') else 'n/a'}.")
    q5 = ("**Fill DETERMINATION: yes, free of retrospective fill-selection bias** (causal print-driven fills; the entry classification is unchanged "
          "when every later event is removed; identical-prefix winners and losers get identical classes). **Sample EXCLUSION was NOT free of it before "
          "amendment 6** (the data-quality window ended at the outcome time); it is now split into entry-side (decides fillability) and position-side "
          "(censors the outcome, bounded), and amendment 8 moved the excluded-share and the conclusion guard onto the same outcome-free clock. "
          "Candle-only fallbacks are biased by construction and are not used for inference. **Two known model limits remain and are measured, not "
          "hidden:** the primary fill model credits prints only (a quote-driven cross is not a fill in it; section 2b sizes the omission with a "
          "CROSS_AWARE sensitivity, and changing the primary is a version decision), and the pull-back fills are real and are reported by latency.")
    return "\n".join(["### Conclusions (the five questions)", "",
                       f"1. **Is the 19-3 observation mostly genuine executable trades?** {q1}",
                       f"2. **Do actual 80 fills preserve the FIRST80 continuation effect?** {q2}",
                       f"3. **Does maker adverse selection materially reduce the signal?** {q3}",
                       f"4. **Does the strategy remain positive EV after actual fees and slippage?** {q4}",
                       f"5. **Is the prospective methodology free of retrospective fill-selection bias?** {q5}", "",
                       "_This audit tries to kill the strategy: no number above is used to change 80 / 85 / 65, the order type, or the target / stop logic._"])


C_P0 = 0.75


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
    L.append("## ENTRY CLASS TABLE (the critical diagnostic; fills decided from information available at the entry decision only)")
    L.append("")
    L.append(render_entry_class_table(a))
    L.append("")
    L.append("Full audit: see `FILL-CONDITIONING BIAS AUDIT` below and `FILL_CONDITIONING_AUDIT.md`.")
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
        L.append(table(["N filled", "status", "wins", "losses", "partial", "win rate (95% CP)", "net c/contract"], [
            [k, v.get("status"), v.get("wins", "-"), v.get("losses", "-"), v.get("partial", "-"),
             prop_s(v["win_rate"]) if v.get("win_rate") else f"not yet valid: {v.get('unresolved_earlier_candidates')} earlier-candidate signals unresolved",
             num(v.get("net_cents_per_contract"), 3) if v.get("status") == "VALID" else "-"]
            for k, v in a["checkpoints"].items()]))
        for k, v in a["checkpoints"].items():
            if v.get("status") == "VALID" and v.get("cross"):
                L += ["", f"### Checkpoint N = {k}: print-only PRIMARY beside CROSS_AWARE (the signals up to the {k}th trade)", "", render_cross_block(v["cross"], f"N = {k}")]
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
    L.append("")
    L.append(render_fill_audit(a, meta))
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
    (out_dir / "FILL_CONDITIONING_AUDIT.md").write_text("# FILL-CONDITIONING BIAS AUDIT\n\n" + render_fill_audit(a, meta))
    (out_dir / "REPORT.md").write_text(render_report(a, meta, inv))
    (out_dir / "DATA_COVERAGE.md").write_text(render_data_coverage(a, meta, extra_cov))
    (out_dir / "EXECUTION_QUALITY.md").write_text(render_execution_quality(a))
    (out_dir / "ORDERBOOK_ANALYSIS.md").write_text(render_orderbook(a))
    (out_dir / "AMBIGUITY_REPORT.md").write_text(render_ambiguity(a))
    (out_dir / "CAPACITY_REPORT.md").write_text(render_capacity(a))
    (out_dir / "TOUR_BREAKDOWN.md").write_text(render_tour(a))
