"""FILL-CONDITIONING BIAS AUDIT analysis (pure functions over signal-ledger rows; PREREGISTRATION amendment 6).

Three probabilities are estimated independently and never conflated:

  A  SIGNAL PATH       P(85 midpoint before 65 midpoint | canonical FIRST80 signal)               (struct_label_trigger, all primary)
  B  REAL FILL PATH    P(85 midpoint before 65 midpoint | the shadow 80 entry actually filled)    (struct label, ACTUAL_FILL rows)
  C  REAL EXECUTION    P(resting 85 maker target FILLS before the 65 stop | actual entry fill)    (exec_first_barrier TARGET vs STOP)

Entry classes (exactly one per canonical signal; decided only from information available at the entry decision, see
``fillability.py`` and ``match_engine._exec_fields``):

  ACTUAL_FILL                          the shadow engine proves our resting order filled (a causal, print-driven fill)
  PRE_ENTRY_HIGH_CONFIDENCE_FILLABLE   NO order existed (fallback / historical data) but pre-entry-only evidence supports
                                       fillability. EMPTY by construction in the prospective L2 pipeline: every primary signal has an
                                       actual (shadow) order, so the pre-entry model is CALIBRATED against fills, never substituted
  RIP_THROUGH_NO_FILL                  the market left our live maximum-80 bid behind (best bid > 80 while live) or reached 85 / 65
                                       before the first fill: NO TRADE
  NO_FILL_OTHER                        no fill and no escape (a fifth, determinate no-fill class the brief did not name: TTL expiry,
                                       stop reached before a fill, post-only rejection, market close)
  INDETERMINATE                        a data-quality fault inside the ENTRY window means fillability cannot be decided

Outcomes whose OBSERVATION was cut off after the fill (a gap in the position window, an unresolved settlement) are CENSORED, not
dropped: every proportion is reported with bounds (censored counted as losses / as wins).
"""
from __future__ import annotations

import json
from collections import Counter

from . import config as C
from . import statsx as S

LOSS_OUTCOMES = ("STOP_ALL", "TARGET_MID_REACHED_NO_FILL_THEN_STOP")
WIN_OUTCOMES = ("TARGET_ALL",)
T85, T65 = "85_BEFORE_65", "65_BEFORE_85"
LATENCY_BUCKETS = ((0, 10, "<=10 s"), (10, 30, "10-30 s"), (30, 60, "30-60 s"), (60, 120, "60-120 s"), (120, 1e9, "120-600 s (TTL)"))
WINDOW_BUCKETS = ((0, 10, "<=10 s"), (10, 60, "10-60 s"), (60, 300, "60-300 s"), (300, 1e9, ">300 s"))
CLASS_ORDER = ("ALL", "ACTUAL_FILL", "FULL_FILL", "PARTIAL_FILL", "RIP_THROUGH_NO_FILL", "NO_FILL_OTHER", "INDETERMINATE",
               "PRE_ENTRY_HIGH_CONFIDENCE_FILLABLE")


def _p(k: int, n: int, p0: float | None = None) -> dict:
    out = {"k": k, "n": n, "rate": (k / n) if n else None}
    if n:
        out["ci95"] = list(S.clopper_pearson(k, n, 0.95))
        if p0 is not None:
            out["p0"] = p0
            out["p_value_one_sided_gt_p0"] = S.binom_test_greater(k, n, p0)
    return out


def _bounds(k: int, n: int, censored: int) -> dict:
    """Manski bounds: censored observations counted as failures (lower) and as successes (upper)."""
    tot = n + censored
    return {"lower": (k / tot) if tot else None, "upper": ((k + censored) / tot) if tot else None, "censored": censored,
            "n_total": tot}


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _struct_cell(rows: list[dict], p0: float | None = None) -> dict:
    """Structural 85-before-65 proportion over DECIDED signals, with the UNCERTAIN labels (a sequence gap before a barrier) carried as
    Manski bounds instead of being dropped, and NEITHER (data ended with no barrier) counted separately."""
    st = Counter(r.get("struct_label_trigger") for r in rows)
    dec = st[T85] + st[T65]
    out = _p(st[T85], dec, p0)
    out.update({"uncertain": st["UNCERTAIN"], "neither": st["NEITHER"], "bounds": _bounds(st[T85], dec, st["UNCERTAIN"])})
    return out


def _boot_mean(xs: list[float]) -> dict:
    xs = [x for x in xs if x is not None]
    if not xs:
        return {"n": 0, "mean": None, "ci95": None}
    ci = S.bootstrap_mean(xs, C.BOOTSTRAP_DRAWS, C.BOOTSTRAP_SEED) if len(xs) >= 3 else None
    return {"n": len(xs), "mean": sum(xs) / len(xs), "ci95": list(ci) if ci else None,
            "median": S.quantiles(xs).get("p50")}


def _filled(r) -> bool:
    return bool(r.get("strategy_trade"))


def entry_class_of(r: dict) -> str:
    return r.get("entry_class") or "NOT_SIMULATED"


def subset(prim: list[dict], name: str) -> list[dict]:
    if name == "ALL":
        return list(prim)
    if name == "FULL_FILL":
        return [r for r in prim if entry_class_of(r) == "ACTUAL_FILL" and r.get("entry_outcome") == "FULL_FILL"]
    if name == "PARTIAL_FILL":
        return [r for r in prim if entry_class_of(r) == "ACTUAL_FILL" and r.get("entry_outcome") == "PARTIAL_FILL"]
    if name == "PRE_ENTRY_HIGH_CONFIDENCE_FILLABLE":
        return [r for r in prim if entry_class_of(r) == name]
    return [r for r in prim if entry_class_of(r) == name]


def class_row(rows: list[dict], p0: float = C.P0) -> dict:
    n = len(rows)
    st = Counter(r.get("struct_label_trigger") for r in rows)
    dec = st[T85] + st[T65]
    filled = [r for r in rows if _filled(r)]
    wins = [r for r in filled if r.get("barrier_outcome") == "TARGET_ALL" and not r.get("outcome_censored")]
    losses = [r for r in filled if r.get("barrier_outcome") in LOSS_OUTCOMES and not r.get("outcome_censored")]
    cens = [r for r in filled if r.get("outcome_censored")]
    # every resolved trade that is neither a clean win nor a clean loss (partial target then stop, settlement-resolved ...) is kept in the
    # bounds instead of silently leaving the W/L denominator
    other = [r for r in filled if not r.get("outcome_censored") and r.get("barrier_outcome") not in WIN_OUTCOMES + LOSS_OUTCOMES]
    ef = Counter(r.get("exec_first_barrier") for r in filled if not r.get("outcome_censored"))
    resolved = [r for r in filled if not r.get("outcome_censored") and r.get("net_pnl_usd") is not None]
    q = sum(r["filled_contracts"] for r in resolved)
    net = sum(r["net_pnl_usd"] for r in resolved)
    out = {"n": n, "struct_85_before_65": _p(st[T85], dec, p0), "struct_uncertain": st["UNCERTAIN"],
           "struct_bounds": _bounds(st[T85], dec, st["UNCERTAIN"]), "struct_neither": st["NEITHER"], "n_filled": len(filled)}
    if filled:
        nb = len(wins) + len(losses)
        out["exec_win_rate"] = _p(len(wins), nb, p0)
        out["exec_win_bounds"] = _bounds(len(wins), nb, len(cens))
        out["n_other_outcomes"] = len(other)
        out["other_outcomes"] = dict(Counter(r.get("barrier_outcome") for r in other))
        out["exec_win_bounds_all"] = _bounds(len(wins), nb, len(cens) + len(other))
        out["actual_target_before_stop"] = _p(ef["TARGET"], ef["TARGET"] + ef["STOP"], p0)
        out["n_censored"] = len(cens)
        out["net_cents_per_contract"] = (net * 100 / q) if q else None
        out["net_usd_total"] = net
    out["net_usd_per_signal"] = (net / n) if n and filled else (0.0 if n else None)
    return out


def entry_class_table(prim: list[dict]) -> dict:
    return {name: class_row(subset(prim, name)) for name in CLASS_ORDER}


# ------------------------------------------------------------------------------------------------ adverse selection


def _group_struct(rows):
    st = Counter(r.get("struct_label_trigger") for r in rows)
    return st[T85], st[T85] + st[T65]


def _quant(xs):
    return S.quantiles([x for x in xs if x is not None])


def path_metrics(rows: list[dict]) -> dict:
    """Identical definitions for every group, measured from the TRIGGER (not from the fill): MFE / MAE of the midpoint, time to 85
    and to 65 among signals that reached them, and the share that did."""
    n = len(rows)
    trig = [r.get("trigger_mid_c") for r in rows]
    mfe = [r["struct_max_mid_c"] - t for r, t in zip(rows, trig) if r.get("struct_max_mid_c") is not None and t is not None]
    mae = [t - r["struct_min_mid_c"] for r, t in zip(rows, trig) if r.get("struct_min_mid_c") is not None and t is not None]
    t85 = [r.get("struct_t85_s") for r in rows if r.get("struct_t85_s") is not None]
    t65 = [r.get("struct_t65_s") for r in rows if r.get("struct_t65_s") is not None]
    return {"n": n, "mfe_from_trigger_c": _quant(mfe), "mae_from_trigger_c": _quant(mae), "time_to_85_s": _quant(t85),
            "time_to_65_s": _quant(t65), "share_reaching_85": _p(len(t85), n), "share_reaching_65": _p(len(t65), n)}


def _boot_diff(a_rows, b_rows, draws=C.BOOTSTRAP_DRAWS, seed=C.BOOTSTRAP_SEED) -> list | None:
    """95% bootstrap interval of rate(b) - rate(a), resampling signals within each group (decided signals only)."""
    import random
    va = [1 if r.get("struct_label_trigger") == T85 else 0 for r in a_rows if r.get("struct_label_trigger") in (T85, T65)]
    vb = [1 if r.get("struct_label_trigger") == T85 else 0 for r in b_rows if r.get("struct_label_trigger") in (T85, T65)]
    if len(va) < 3 or len(vb) < 3:
        return None
    rnd = random.Random(seed)
    ds = []
    for _ in range(draws):
        ra = sum(va[rnd.randrange(len(va))] for _ in va) / len(va)
        rb = sum(vb[rnd.randrange(len(vb))] for _ in vb) / len(vb)
        ds.append(rb - ra)
    ds.sort()
    return [ds[int(0.025 * draws)], ds[min(draws - 1, int(0.975 * draws))]]


def adverse_selection(prim: list[dict]) -> dict:
    """Maker adverse selection, measured WITHOUT a mechanical artefact.

    The gap 'P(85 first | no fill) - P(85 first | fill)' is NOT a test: it is positive in a world with no information at all (a driftless
    midpoint) because a market that escapes upward never trades back through our bid, so the no-fill group is the up-movers by
    construction. It is kept, labelled as the mechanical cost of passive entry. The test is the NULL-CALIBRATED drift after the fill:
    under a martingale midpoint E[mid at the first barrier - mid just after the fill] = 0 whatever the selection, so a negative mean
    means the market moved against fills beyond what a driftless world produces (tests/test_fill_audit.py simulates that null world)."""
    fills = subset(prim, "ACTUAL_FILL")
    nof = [r for r in prim if entry_class_of(r) in ("RIP_THROUGH_NO_FILL", "NO_FILL_OTHER")]
    rip = subset(prim, "RIP_THROUGH_NO_FILL")
    kf, nf_ = _group_struct(fills)
    kn, nn_ = _group_struct(nof)
    out = {"fills": {"struct": _struct_cell(fills), **path_metrics(fills)}, "no_fill": {"struct": _struct_cell(nof), **path_metrics(nof)},
           "rip_through": {"struct": _struct_cell(rip), **path_metrics(rip)}}
    gap = None
    if nf_ and nn_:
        gap = {"no_fill_minus_fill_pp": 100 * (kn / nn_ - kf / nf_), "bootstrap95_pp": None}
        ci = _boot_diff(fills, nof)
        if ci:
            gap["bootstrap95_pp"] = [100 * ci[0], 100 * ci[1]]
    out["mechanical_gap"] = gap
    out["mechanical_gap_note"] = ("MECHANICAL COST OF PASSIVE ENTRY, not evidence of adverse selection: it is positive with no information "
                                  "at all (an up-escape never fills a bid). Do not read it as a test.")
    pre = [r for r in fills if r.get("fill_phase") == "PRE_ESCAPE"]
    post = [r for r in fills if r.get("fill_phase") == "POST_ESCAPE_PULLBACK"]
    out["fill_phase"] = {"PRE_ESCAPE": class_row(pre), "POST_ESCAPE_PULLBACK": class_row(post)}
    out["null_calibrated"] = null_calibrated(fills)
    out["immediate_impact"] = immediate_impact(fills)
    out["markouts"] = markouts(fills)
    out["fill_given_outcome"] = fill_given_outcome(prim)
    out["latency_buckets"] = latency_buckets(fills)
    out["signal_benchmark"] = signal_benchmark(prim)
    out["verdict"] = _verdict(out["null_calibrated"], out["immediate_impact"])
    return out


def _ref_rows(fills: list[dict]) -> list[dict]:
    """Fills with a post-fill reference mid and an observed first barrier (the start of the null-calibrated comparison)."""
    return [r for r in fills if r.get("ref_mid_c") is not None and r.get("ref_barrier") in ("85", "65")
            and r.get("ref_drift_c") is not None]


def null_calibrated(fills: list[dict]) -> dict:
    """POST-REFERENCE DRIFT D = mean over actual fills of (mid at the first 85 / 65 barrier observed after the reference - reference mid), the
    reference being the mid displayed 1 s after the fill. Optional stopping makes E[D] = 0 for ANY driftless midpoint, with or without selection
    into fills; a negative D is a drift against the maker AFTER the first second.

    LIMITS (re-review of 50f8312): D is blind to anything inside [fill, fill + 1 s], where the repricing that causes a bid fill usually
    completes (see ``immediate_impact``), and a fill whose barrier is already reached at the reference contributes exactly 0. Its power is low:
    sd about 9c, so the minimum detectable effect at 80% power is about 2.8 x sd / sqrt(N). It is a consistency check; the powered tests are the
    fixed-horizon mark-outs and the net-EV bootstrap. Fills without a reference or without an observed barrier are excluded from D and counted,
    with the direction of their last mid (optional stopping needs a finite stopping time)."""
    rr = _ref_rows(fills)
    drift = [r["ref_drift_c"] for r in rr]
    excess = [(1.0 if r["ref_barrier"] == "85" else 0.0) - min(1.0, max(0.0, (r["ref_mid_c"] - 65.0) / 20.0)) for r in rr]
    no_ref = [r for r in fills if r.get("ref_mid_c") is None]
    no_bar = [r for r in fills if r.get("ref_mid_c") is not None and r.get("ref_barrier") not in ("85", "65")]
    dm = _boot_mean(drift)
    sd = (sum((x - dm["mean"]) ** 2 for x in drift) / (len(drift) - 1)) ** 0.5 if len(drift) >= 2 else None
    se = (sd / len(drift) ** 0.5) if sd is not None else None
    out = {"n_fills": len(fills), "n_with_reference_and_barrier": len(rr), "n_without": len(fills) - len(rr),
           "n_without_reference": len(no_ref), "n_without_barrier": len(no_bar),
           "without_barrier_mean_final_minus_ref_c": _mean([r["final_mid_c"] - r["ref_mid_c"] for r in no_bar if r.get("final_mid_c") is not None]),
           "n_barrier_already_at_reference": sum(1 for r in rr if r["ref_drift_c"] == 0.0),
           "drift_c": dm, "sd_c": sd, "se_c": se, "min_detectable_effect_80pct_c": (2.8 * se) if se is not None else None,
           "win_excess_vs_continuous_benchmark": _boot_mean(excess)}
    for ph in ("PRE_ESCAPE", "POST_ESCAPE_PULLBACK"):
        g = [r for r in rr if r.get("fill_phase") == ph]
        out[ph] = {"drift_c": _boot_mean([r["ref_drift_c"] for r in g])}
    return out


def immediate_impact(fills: list[dict]) -> dict:
    """What a fill costs the maker in the FIRST second: mean(reference mid - our entry price) against half the displayed spread at the reference.
    This is the dominant adverse-selection channel for a bid that fills because the market repriced through it. Its null is NOT zero (it is
    selection into fills), so a driftless world cannot calibrate it: it is descriptive, and net EV carries the verdict."""
    imp = [r["immediate_impact_c"] for r in fills if r.get("immediate_impact_c") is not None]
    hs = [r["ref_spread_c"] / 2.0 for r in fills if r.get("ref_spread_c") is not None]
    return {"reference_mid_minus_entry_c": _boot_mean(imp), "half_spread_at_reference_c": _boot_mean(hs),
            "note": "negative = the mid already sits below our entry price one second after the fill"}


def markouts(fills: list[dict]) -> dict:
    """Mid at fill + h minus (a) our ENTRY PRICE, (b) the reference mid 1 s after the fill (zero for a driftless world). The mid at the fill EVENT is
    NOT used as a baseline any more: whether the consumed level's delta precedes or follows the trade frame is unknown, so that baseline is
    ambiguous by up to the impact. Fills whose data does not extend to fill + h are not counted for that horizon (n shown)."""
    out = {"vs_entry_price": {}, "vs_reference_mid": {}}
    for hz in (1, 5, 30, 60):
        out["vs_entry_price"][f"{hz}s"] = {"all": _boot_mean([r.get(f"markout_entry_{hz}s_c") for r in fills])}
        for ph in ("PRE_ESCAPE", "POST_ESCAPE_PULLBACK"):
            out["vs_entry_price"][f"{hz}s"][ph] = _boot_mean([r.get(f"markout_entry_{hz}s_c") for r in fills if r.get("fill_phase") == ph])
    for hz in (5, 30, 60):
        out["vs_reference_mid"][f"{hz}s"] = {"all": _boot_mean([r.get(f"markout_ref_{hz}s_c") for r in fills])}
        for ph in ("PRE_ESCAPE", "POST_ESCAPE_PULLBACK"):
            out["vs_reference_mid"][f"{hz}s"][ph] = _boot_mean([r.get(f"markout_ref_{hz}s_c") for r in fills if r.get("fill_phase") == ph])
    return out


def fill_given_outcome(prim: list[dict]) -> dict:
    """P(fill | the signal went on to 85 first) vs P(fill | 65 first), decided signals. Descriptive and MECHANICAL: a 65-first path must
    trade down through 80 (so it fills), an 85-first path need not. It shows where the fills come from, it is not a test."""
    dec = [r for r in prim if entry_class_of(r) in ("ACTUAL_FILL", "RIP_THROUGH_NO_FILL", "NO_FILL_OTHER")]
    out = {}
    for lab in (T85, T65):
        g = [r for r in dec if r.get("struct_label_trigger") == lab]
        out[f"P(fill | {lab})"] = _p(sum(1 for r in g if entry_class_of(r) == "ACTUAL_FILL"), len(g))
    return out


def _in_bucket(v, lo, hi) -> bool:
    """lo < v <= hi, with the first bucket closed at 0."""
    return v is not None and ((lo < v <= hi) or (lo == 0 and v == 0))


def latency_buckets(fills: list[dict]) -> dict:
    """Fills grouped by how long after the trigger they happened. The 600 s TTL is frozen and is NOT changed: this shows how much of the
    result comes from late pull-back fills."""
    out = {}
    for lo, hi, label in LATENCY_BUCKETS:
        g = [r for r in fills if _in_bucket(r.get("fill_latency_from_trigger_s"), lo, hi)]
        if not g:
            out[label] = {"n": 0}
            continue
        cr = class_row(g)
        out[label] = {"n": len(g), "exec_win_rate": cr.get("exec_win_rate"), "exec_win_bounds_all": cr.get("exec_win_bounds_all"),
                      "net_cents_per_contract": cr.get("net_cents_per_contract"),
                      "drift_c": _boot_mean([r["ref_drift_c"] for r in _ref_rows(g)]),
                      "markout_ref_30s_c": _boot_mean([r.get("markout_ref_30s_c") for r in g]),
                      "markout_event_5s_c": _boot_mean([r.get("markout_event_5s_c") for r in g])}
    return out


def signal_benchmark(prim: list[dict]) -> dict:
    """Probability A against its NULL benchmark. A structural edge 'above 75%' can appear with no information at all because the trigger
    mid is above 79: a driftless mid reaches 85 before 65 with probability (trigger - 65) / 20. Approximate (ignores overshoot)."""
    dec = [r for r in prim if r.get("struct_label_trigger") in (T85, T65) and r.get("trigger_mid_c") is not None]
    if not dec:
        return {"n": 0}
    exp = [min(1.0, max(0.0, (r["trigger_mid_c"] - 65.0) / 20.0)) for r in dec]
    win = [1.0 if r["struct_label_trigger"] == T85 else 0.0 for r in dec]
    return {"n": len(dec), "observed_A": sum(win) / len(win), "null_benchmark_A": sum(exp) / len(exp),
            "excess_vs_null": _boot_mean([w - e for w, e in zip(win, exp)]), "fixed_p0": C.P0}


def _verdict(nc: dict, imp: dict | None = None) -> str:
    d = nc["drift_c"]
    if d["n"] < 10:
        return f"INSUFFICIENT_DATA (needs >= 10 actual fills with a post-fill reference and an observed barrier; have {d['n']})"
    ci = d.get("ci95")
    mde = nc.get("min_detectable_effect_80pct_c")
    caveat = (f" This statistic starts 1 s after the fill, so it is blind to the immediate fill impact (separate line); with these {d['n']} fills it can "
              f"only detect a drift of about {mde:.1f}c at 80% power. Net EV, not this, carries the economic verdict." if mde is not None else "")
    if ci and ci[1] < 0:
        return (f"ADVERSE POST-REFERENCE DRIFT: after the first second the midpoint drifts {d['mean']:.2f}c (95% bootstrap [{ci[0]:.2f}, {ci[1]:.2f}]c, "
                f"entirely below 0) from the barrier-stopped value, which is zero for any driftless midpoint." + caveat)
    if ci and ci[0] > 0:
        return (f"FAVOURABLE POST-REFERENCE DRIFT: {d['mean']:.2f}c (95% bootstrap [{ci[0]:.2f}, {ci[1]:.2f}]c, entirely above 0)." + caveat)
    if not ci:
        return "INSUFFICIENT_DATA (no interval)"
    return (f"NO CLEAR POST-REFERENCE DRIFT: {d['mean']:.2f}c (95% bootstrap [{ci[0]:.2f}, {ci[1]:.2f}]c includes 0, the driftless-world value)." + caveat)


# ------------------------------------------------------------------------------------------------ velocity


def _bucket(v, edges):
    for lo, hi, label in edges:
        if v >= lo and v < hi:
            return label
    return None


VELOCITY_VARS = {
    "pre_t_since_le75_s": ((0, 10, "<10 s (jump from <=75)"), (10, 30, "10-30 s"), (30, 120, "30-120 s"), (120, 1e9, ">=120 s (slow / never <=75 in 300 s)")),
    "pre_t_since_le78_s": ((0, 5, "<5 s"), (5, 15, "5-15 s"), (15, 60, "15-60 s"), (60, 1e9, ">=60 s")),
    "pre_n_quote_updates_30s": ((0, 10, "0-9 updates"), (10, 30, "10-29"), (30, 1e9, ">=30")),
    "pre_sell_through_30s": ((0, 1, "0 contracts"), (1, 625, "1-624"), (625, 1e12, ">=625 (half the size)")),
    "struct_t80_s": ((-1, 0.0001, "mid >=80 at once"), (0.0001, 5, "<5 s"), (5, 30, "5-30 s"), (30, 1e12, ">=30 s")),
}


def velocity(prim: list[dict]) -> dict:
    """Is a fast approach attractive AND still fillable (A), or attractive BECAUSE it escapes before a maker fills (B)?
    Bucket edges are fixed here, before any outcome exists. Decided signals only (INDETERMINATE and not-simulated excluded)."""
    dec = [r for r in prim if entry_class_of(r) in ("ACTUAL_FILL", "RIP_THROUGH_NO_FILL", "NO_FILL_OTHER")]
    out = {}
    for var, edges in VELOCITY_VARS.items():
        rows = {}
        for lo, hi, label in edges:
            g = [r for r in dec if r.get(var) is not None and _bucket(r[var], edges) == label]
            if not g:
                rows[label] = {"n": 0}
                continue
            fl = [r for r in g if entry_class_of(r) == "ACTUAL_FILL"]
            rip = [r for r in g if entry_class_of(r) == "RIP_THROUGH_NO_FILL"]
            cr = class_row(fl)
            rows[label] = {"n": len(g), "p_fill": _p(len(fl), len(g)), "p_rip_through": _p(len(rip), len(g)),
                           "struct_85_before_65_all": _struct_cell(g),
                           "struct_85_before_65_fills": _struct_cell(fl),
                           "exec_win_rate_fills": cr.get("exec_win_rate"), "net_cents_per_contract": cr.get("net_cents_per_contract")}
        out[var] = rows
    return out


# ------------------------------------------------------------------------------------------------ fast candles


def fast_candles(prim: list[dict]) -> dict:
    out = {}
    for lvl in (85, 87, 90):
        g = [r for r in prim if r.get(f"trigger_bar_high_ge{lvl}")]
        valid = [r for r in g if entry_class_of(r) == "ACTUAL_FILL"]
        out[f"high_ge_{lvl}"] = {
            "n": len(g), "order_live_before_mid85": sum(1 for r in g if r.get("order_live_before_mid85")),
            "filled_before_mid85": sum(1 for r in g if r.get("fill_before_mid85") and r.get("strategy_trade")),
            "full_fill": sum(1 for r in valid if r.get("entry_outcome") == "FULL_FILL"),
            "partial_fill": sum(1 for r in valid if r.get("entry_outcome") == "PARTIAL_FILL"),
            "no_fill": sum(1 for r in g if entry_class_of(r) in ("RIP_THROUGH_NO_FILL", "NO_FILL_OTHER")),
            "indeterminate": sum(1 for r in g if entry_class_of(r) == "INDETERMINATE"),
            "target_filled_after_valid_entry": sum(1 for r in valid if (r.get("target_fill_qty") or 0) > 0),
            "valid_entry_executable_win": _p(sum(1 for r in valid if r.get("barrier_outcome") == "TARGET_ALL"), len(valid)),
            "struct_85_before_65": _struct_cell(g),
            "examples": [{"market": r["ticker"], "class": entry_class_of(r),
                          "replay": f"research/replay_tennis_first80 --market {r['ticker']}"} for r in g[:5]]}
    out["note"] = ("A high-90 candle is NOT rejected and NOT accepted by itself: the engine's event chronology decides. 'valid entry' = "
                   "ACTUAL_FILL (order live before the move AND a proven fill before it left).")
    return out


# ------------------------------------------------------------------------------------------------ pre-entry calibration


def pre_entry_calibration(prim: list[dict]) -> dict:
    """Does the pre-entry-only classifier predict ACTUAL fills? Validation only: it is never fitted and never gates a trade."""
    dec = [r for r in prim if entry_class_of(r) in ("ACTUAL_FILL", "RIP_THROUGH_NO_FILL", "NO_FILL_OTHER")]
    out = {}
    for cls in (_HIGH, _LOW, "INDETERMINATE"):
        g = [r for r in dec if r.get("pre_entry_fillability") == cls]
        fl = [r for r in g if entry_class_of(r) == "ACTUAL_FILL"]
        out[cls] = {"n": len(g), "p_actual_fill": _p(len(fl), len(g)), "struct_85_before_65": _struct_cell(g)}
    h, l = out[_HIGH]["p_actual_fill"], out[_LOW]["p_actual_fill"]
    out["fill_rate_high_minus_low_pp"] = (100 * (h["rate"] - l["rate"])) if (h.get("rate") is not None and l.get("rate") is not None) else None
    return out


_HIGH = "PRE_ENTRY_HIGH_CONFIDENCE_FILLABLE"
_LOW = "PRE_ENTRY_LOW_CONFIDENCE"


# ------------------------------------------------------------------------------------------------ censoring + breakeven


def censoring(prim: list[dict]) -> dict:
    fills = subset(prim, "ACTUAL_FILL")
    cens = [r for r in fills if r.get("outcome_censored")]
    by = Counter(r.get("struct_label_trigger") for r in cens)
    ok = Counter(r.get("struct_label_trigger") for r in fills if not r.get("outcome_censored"))
    return {"n_actual_fills": len(fills), "n_censored": len(cens), "share": (len(cens) / len(fills)) if fills else None,
            "censored_by_struct_label": dict(by), "uncensored_by_struct_label": dict(ok),
            "note": ("A gap or an unresolved settlement AFTER the fill hides the outcome; such trades are kept and bounded, never dropped. "
                     "If the censored share differs by outcome, exclusion would have been outcome-dependent (this table shows it).")}


def breakeven(prim: list[dict]) -> dict:
    """Net breakeven from observed economics (entry + target + taker-stop fees, actual slippage, partial fills).

    TRADE level: p = L/(W+L) from whole-trade net cents, tested (exact binomial) against the TRADE win proportion wins/(wins+losses).
    CONTRACT level: p = L_c/(W_c+L_c) from the per-contract attribution, compared with the CONTRACT share
    contracts_target / (contracts_target + contracts_stop) - never with the trade-count rate - with a trade-clustered bootstrap
    (contracts of one trade are not independent)."""
    fills = [r for r in subset(prim, "ACTUAL_FILL") if not r.get("outcome_censored") and r.get("net_pnl_usd") is not None]
    wins = [r for r in fills if r.get("barrier_outcome") == "TARGET_ALL"]
    losses = [r for r in fills if r.get("barrier_outcome") in LOSS_OUTCOMES]
    other = [r for r in fills if r.get("barrier_outcome") not in WIN_OUTCOMES + LOSS_OUTCOMES]
    w_t = _mean([r["net_cents_per_contract"] for r in wins])
    l_t = _mean([-r["net_cents_per_contract"] for r in losses])
    tq = sum(r.get("ca_target_qty_h", 0) for r in fills)
    sq = sum(r.get("ca_stop_qty_h", 0) for r in fills)
    stq = sum(r.get("ca_settle_qty_h", 0) for r in fills)
    w_c = (sum(r.get("ca_net_target_micro", 0) for r in fills) / tq / 100.0) if tq else None
    l_c = (-sum(r.get("ca_net_stop_micro", 0) for r in fills) / sq / 100.0) if sq else None

    def be(w, l):
        return (l / (w + l)) if (w is not None and l is not None and (w + l) > 0) else None
    nb = len(wins) + len(losses)
    pbe_t, pbe_c = be(w_t, l_t), be(w_c, l_c)
    out = {"trade_level": {"avg_net_winner_c": w_t, "avg_abs_net_loser_c": l_t, "p_breakeven_net": pbe_t},
           "contract_level": {"avg_net_c_per_contract_exited_on_target": w_c, "avg_abs_net_c_per_contract_exited_on_stop": l_c,
                              "contracts_target": tq / 100.0, "contracts_stop": sq / 100.0, "contracts_settled": stq / 100.0,
                              "p_breakeven_net": pbe_c},
           "actual_fill_win_rate": _p(len(wins), nb, C.P0), "n_other_outcomes_not_in_wl": len(other)}
    if pbe_t is not None and nb:
        out["vs_trade_level_breakeven"] = _p(len(wins), nb, pbe_t)
    if pbe_c is not None and (tq + sq) > 0 and fills:
        share = tq / (tq + sq)
        import random
        rnd = random.Random(C.BOOTSTRAP_SEED)
        T = [r.get("ca_target_qty_h", 0) for r in fills]
        Sx = [r.get("ca_stop_qty_h", 0) for r in fills]
        n = len(fills)
        sh = []
        for _ in range(C.BOOTSTRAP_DRAWS):
            idx = [rnd.randrange(n) for _ in range(n)]
            t_ = sum(T[i] for i in idx)
            s_ = sum(Sx[i] for i in idx)
            if t_ + s_ > 0:
                sh.append(t_ / (t_ + s_))
        sh.sort()
        out["vs_contract_level_breakeven"] = {
            "contract_share_exited_on_target": share, "p_breakeven_net": pbe_c, "n_trades": n,
            "bootstrap95": [sh[int(0.025 * len(sh))], sh[min(len(sh) - 1, int(0.975 * len(sh)))]] if sh else None,
            "bootstrap_p_share_le_breakeven": (sum(1 for x in sh if x <= pbe_c) / len(sh)) if sh else None,
            "note": "contract share with a trade-clustered bootstrap; the exact binomial is not valid for contracts inside one trade"}
    return out


def ev_bounds(prim: list[dict]) -> dict:
    """Net EV per contract of the actual fills with every CENSORED outcome bounded by the worst and best economically possible result for
    that position: it expires worthless (lose the entry cost and the fees already paid) or settles at 100 (gain 100 - entry less the
    fees already paid). No assumption about what the unobserved path did."""
    fills = subset(prim, "ACTUAL_FILL")
    res = [r for r in fills if not r.get("outcome_censored") and r.get("net_pnl_usd") is not None]
    cen = [r for r in fills if r.get("outcome_censored") or r.get("net_pnl_usd") is None]
    q_res = sum(r["filled_contracts"] for r in res)
    q_cen = sum(r["filled_contracts"] for r in cen)
    net_res = sum(r["net_pnl_usd"] for r in res)
    lo = sum(-(r.get("entry_cost_usd") or 0.0) - (r.get("fees_usd") or 0.0) for r in cen)
    hi = sum(r["filled_contracts"] * (1.0 - (r.get("entry_vwap_c") or 100.0) / 100.0) - (r.get("fees_usd") or 0.0) for r in cen)
    q = q_res + q_cen
    return {"n_resolved": len(res), "n_censored": len(cen), "censored_share_of_fills": (len(cen) / len(fills)) if fills else None,
            "ev_c_per_contract_resolved_only": (100 * net_res / q_res) if q_res else None,
            "ev_c_per_contract_lower": (100 * (net_res + lo) / q) if q else None,
            "ev_c_per_contract_upper": (100 * (net_res + hi) / q) if q else None,
            "note": ("lower = every censored position expires worthless; upper = every censored position settles at 100; fees already "
                     "paid are charged in both. A conclusion that a censored outcome could flip is not drawn.")}


def indeterminate_exposure(prim: list[dict]) -> dict:
    """INDETERMINATE (an entry-window data fault) exposure is duration-dependent: a long entry window has more chance of a fault, and
    no-fill windows run to the TTL while fills end at the fill. Its share by structural label and by entry-window length, and
    class-level bounds that treat every INDETERMINATE signal as belonging / not belonging to each class."""
    n = len(prim)
    ind = [r for r in prim if entry_class_of(r) == "INDETERMINATE"]
    by_label = {}
    for lab in (T85, T65, "UNCERTAIN", "NEITHER"):
        g = [r for r in prim if r.get("struct_label_trigger") == lab]
        by_label[lab] = {"n": len(g), "indeterminate": sum(1 for r in g if entry_class_of(r) == "INDETERMINATE"),
                         "share": _p(sum(1 for r in g if entry_class_of(r) == "INDETERMINATE"), len(g))}
    by_win = {}
    for lo, hi, label in WINDOW_BUCKETS:
        g = [r for r in prim if _in_bucket(r.get("entry_window_s"), lo, hi)]
        by_win[label] = {"n": len(g), "share_indeterminate": _p(sum(1 for r in g if entry_class_of(r) == "INDETERMINATE"), len(g))}
    bounds = {}
    for cls in ("ACTUAL_FILL", "RIP_THROUGH_NO_FILL", "NO_FILL_OTHER"):
        k = sum(1 for r in prim if entry_class_of(r) == cls)
        bounds[cls] = {"share_lower": (k / n) if n else None, "share_upper": ((k + len(ind)) / n) if n else None}
    return {"n_signals": n, "n_indeterminate": len(ind), "share": (len(ind) / n) if n else None, "by_struct_label": by_label,
            "by_entry_window": by_win, "class_share_bounds": bounds}


EVIDENCE_CLASSES = ("PRINT_CONFIRMED_FILL", "QUOTE_CROSS_WITH_PRINT", "QUOTE_CROSS_NO_PRINT", "NO_CROSS_NO_FILL", "INDETERMINATE")
# the sensitivity variants as (display name, signal-row prefix); "" is the frozen PRIMARY (prints only)
VARIANTS = (("PRIMARY (prints only)", ""), ("CROSS_AWARE (entry + target)", "xa_"), ("CROSS_ENTRY (entry credit only)", "xe_"),
            ("CROSS_TARGET (target credit only)", "xt_"), ("CROSS_AWARE_STALE_QUEUE (stricter)", "xs_"))


def _g(r: dict, pre: str, key: str):
    return r.get(pre + key)


def _econ(rows: list[dict], pre: str) -> dict:
    """Economics of one variant over ``rows``: its actual fills, W / L on resolved outcomes, net, with the other / censored counts shown."""
    fl = [r for r in rows if _g(r, pre, "entry_class") == "ACTUAL_FILL"]
    ok = [r for r in fl if not _g(r, pre, "outcome_censored") and _g(r, pre, "net_pnl_usd") is not None]
    w = sum(1 for r in ok if _g(r, pre, "barrier_outcome") == "TARGET_ALL")
    l = sum(1 for r in ok if _g(r, pre, "barrier_outcome") in LOSS_OUTCOMES)
    q = sum(_g(r, pre, "filled_contracts") for r in ok)
    net = sum(_g(r, pre, "net_pnl_usd") for r in ok)
    return {"n_fills": len(fl), "n_resolved": len(ok), "n_censored": len(fl) - len(ok), "wins": w, "losses": l,
            "n_other": len(ok) - w - l, "win_rate": _p(w, w + l) if (w + l) else None,
            "net_usd": net, "net_cents_per_contract": (100 * net / q) if q else None}


def evidence_class_table(rows: list[dict]) -> dict:
    """The five-way ENTRY EVIDENCE class (owner's instruction, amendment 9), exactly one per signal: what kind of evidence about our resting bid the
    raw L2 / print stream holds. PRIMARY outcomes are shown for the filled classes; for QUOTE_CROSS_NO_PRINT the CROSS_AWARE counterfactual is shown
    and is NEVER part of the primary."""
    out = {}
    for c in EVIDENCE_CLASSES:
        g = [r for r in rows if r.get("fill_evidence_class") == c]
        out[c] = {"n": len(g), "primary": _econ(g, ""), "cross_aware": _econ(g, "xa_")}
    return out


def cross_block(rows: list[dict]) -> dict:
    """PRIMARY (frozen, prints only) beside the CROSS_AWARE sensitivities on the SAME raw event stream, for one set of signals (all primary signals,
    or the signals up to a checkpoint's cutoff). Quote-cross credit changes a fill only as a counterfactual; the primary is never altered.

    effective-queue rule (amendment 9): a newly displayed sell at or below our bid is credited min(remaining, volume not needed by the queue still
    DISPLAYED ahead of us); the stale-queue variant is the stricter amendment-8 rule."""
    n = len(rows)
    if not n or not any("xa_entry_class" in r for r in rows):
        return {"n_signals": n, "n": 0}
    variants = {name: _econ(rows, pre) for name, pre in VARIANTS}
    base = variants[VARIANTS[0][0]]

    def delta(v):
        return {"n_fills_delta": v["n_fills"] - base["n_fills"], "net_usd_delta": v["net_usd"] - base["net_usd"],
                "net_cents_per_contract_delta": (v["net_cents_per_contract"] - base["net_cents_per_contract"])
                if (v["net_cents_per_contract"] is not None and base["net_cents_per_contract"] is not None) else None}
    ev_change = {name: delta(variants[name]) for name, pre in VARIANTS[1:]}
    extra_entry, target_credit = {}, {}
    for name, pre in VARIANTS[1:]:
        # ENTRY credit: signals the primary did not fill but this variant did
        add = [r for r in rows if r.get("entry_class") != "ACTUAL_FILL" and _g(r, pre, "entry_class") == "ACTUAL_FILL"]
        okk = [r for r in add if not _g(r, pre, "outcome_censored") and _g(r, pre, "net_pnl_usd") is not None]
        q = sum(_g(r, pre, "filled_contracts") for r in okk)
        extra_entry[name] = {"n": len(add), "outcomes": dict(Counter(_g(r, pre, "barrier_outcome") for r in add)), "n_censored": len(add) - len(okk),
                             "net_usd": sum(_g(r, pre, "net_pnl_usd") for r in okk),
                             "net_cents_per_contract": (100 * sum(_g(r, pre, "net_pnl_usd") for r in okk) / q) if q else None}
        # TARGET credit: both filled the entry, and the variant's resting 85 filled MORE than the primary's
        tc = [r for r in rows if r.get("entry_class") == "ACTUAL_FILL" and _g(r, pre, "entry_class") == "ACTUAL_FILL"
              and (_g(r, pre, "target_fill_qty") or 0) > (r.get("target_fill_qty") or 0)]
        both_ok = [r for r in tc if not r.get("outcome_censored") and not _g(r, pre, "outcome_censored")
                   and r.get("net_pnl_usd") is not None and _g(r, pre, "net_pnl_usd") is not None]
        target_credit[name] = {"n": len(tc), "n_resolved_both": len(both_ok),
                               "outcome_changes": dict(Counter(f"{r.get('barrier_outcome')} -> {_g(r, pre, 'barrier_outcome')}" for r in tc)),
                               "net_usd_delta": sum(_g(r, pre, "net_pnl_usd") - r["net_pnl_usd"] for r in both_ok)}
    ent, tgt, both = (ev_change["CROSS_ENTRY (entry credit only)"]["net_usd_delta"], ev_change["CROSS_TARGET (target credit only)"]["net_usd_delta"],
                      ev_change["CROSS_AWARE (entry + target)"]["net_usd_delta"])
    return {"n": n, "n_signals": n, "evidence_classes": evidence_class_table(rows), "variants": variants, "ev_change": ev_change,
            "additional_entry_trades": extra_entry, "target_credit": target_credit,
            "entry_vs_target_usd": {"entry_credit_only": ent, "target_credit_only": tgt, "both": both, "interaction": both - ent - tgt},
            "diag": {"signals_with_entry_cross_event": sum(1 for r in rows if (r.get("diag_cross_entry_events") or 0) > 0),
                     "signals_with_target_cross_event": sum(1 for r in rows if (r.get("diag_cross_target_events") or 0) > 0),
                     "filled_signals_whose_target_saw_a_cross_but_stayed_unfilled": sum(
                         1 for r in rows if (r.get("diag_cross_target_events") or 0) > 0 and r.get("entry_class") == "ACTUAL_FILL"
                         and (r.get("target_fill_qty") or 0) == 0),
                     "crossed_states_after_resyncs_never_credited": sum(r.get("diag_cross_snapshot_events") or 0 for r in rows),
                     "replica_crossed_events": sum(r.get("diag_replica_crossed_events") or 0 for r in rows),
                     "signals_with_stale_queue_event": sum(1 for r in rows if (r.get("diag_stale_queue_events") or 0) > 0)},
            "note": ("PRIMARY = prints only (frozen SHADOW_QUEUE_V1). The CROSS variants are PRESPECIFIED SENSITIVITIES on the same raw stream and are "
                     "never merged into the primary. A quote crossing our price is evidence of a reprice through the level, not proof of our fill. "
                     "Actual exchange fill acknowledgements, if ever attached, would supersede both inferences (no order is sent in this study, so none exist).")}


def queue_variant_table(cap_rows: list[dict] | None) -> list[dict]:
    """Fills by queue / sensitivity variant at the primary size and latency (capacity ledger rows of primary signals)."""
    if not cap_rows:
        return []
    by: dict[str, list[dict]] = {}
    for r in cap_rows:
        if r.get("size_contracts") == C.PRIMARY_CONTRACTS and r.get("latency_ms") == C.SUBMIT_LATENCY_MS:
            by.setdefault(r["variant"], []).append(r)
    out = []
    for v, rs in sorted(by.items()):
        out.append({"variant": v, **_econ(rs, "")} | {"n_signals": len(rs)})
    return out


def fill_audit_block(prim: list[dict], cap_rows: list[dict] | None = None) -> dict:
    return {"entry_class_table": entry_class_table(prim), "adverse_selection": adverse_selection(prim),
            "velocity": velocity(prim), "fast_candles": fast_candles(prim), "pre_entry_calibration": pre_entry_calibration(prim),
            "censoring": censoring(prim), "breakeven": breakeven(prim), "ev_bounds": ev_bounds(prim),
            "indeterminate_exposure": indeterminate_exposure(prim), "cross_sensitivity": cross_block(prim),
            "queue_variants": queue_variant_table(cap_rows)}
