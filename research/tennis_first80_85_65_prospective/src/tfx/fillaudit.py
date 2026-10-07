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
T85, T65 = "85_BEFORE_65", "65_BEFORE_85"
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
    ef = Counter(r.get("exec_first_barrier") for r in filled if not r.get("outcome_censored"))
    resolved = [r for r in filled if not r.get("outcome_censored") and r.get("net_pnl_usd") is not None]
    q = sum(r["filled_contracts"] for r in resolved)
    net = sum(r["net_pnl_usd"] for r in resolved)
    out = {"n": n, "struct_85_before_65": _p(st[T85], dec, p0), "struct_uncertain": st["UNCERTAIN"],
           "struct_bounds": _bounds(st[T85], dec, st["UNCERTAIN"]), "n_filled": len(filled)}
    if filled:
        nb = len(wins) + len(losses)
        out["exec_win_rate"] = _p(len(wins), nb, p0)
        out["exec_win_bounds"] = _bounds(len(wins), nb, len(cens))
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
    fills = subset(prim, "ACTUAL_FILL")
    nof = [r for r in prim if entry_class_of(r) in ("RIP_THROUGH_NO_FILL", "NO_FILL_OTHER")]
    rip = subset(prim, "RIP_THROUGH_NO_FILL")
    kf, nf_ = _group_struct(fills)
    kn, nn_ = _group_struct(nof)
    out = {"fills": {"struct": _p(kf, nf_), **path_metrics(fills)}, "no_fill": {"struct": _p(kn, nn_), **path_metrics(nof)},
           "rip_through": {"struct": _p(*_group_struct(rip)), **path_metrics(rip)}}
    diff = None
    if nf_ and nn_:
        diff = {"no_fill_minus_fill_pp": 100 * (kn / nn_ - kf / nf_), "bootstrap95_pp": None}
        ci = _boot_diff(fills, nof)
        if ci:
            diff["bootstrap95_pp"] = [100 * ci[0], 100 * ci[1]]
    out["difference"] = diff
    # the mechanism: fills that happen BEFORE the market ever leaves our bid vs fills on a pull-back after it escaped
    pre = [r for r in fills if r.get("fill_phase") == "PRE_ESCAPE"]
    post = [r for r in fills if r.get("fill_phase") == "POST_ESCAPE_PULLBACK"]
    out["fill_phase"] = {"PRE_ESCAPE": class_row(pre), "POST_ESCAPE_PULLBACK": class_row(post)}
    out["verdict"] = _verdict(diff, nf_, nn_)
    return out


def _verdict(diff, nf_, nn_) -> str:
    if diff is None or nf_ < 10 or nn_ < 10:
        return "INSUFFICIENT_DATA (needs >= 10 decided fills and >= 10 decided no-fills)"
    ci = diff.get("bootstrap95_pp")
    if ci and ci[0] > 0:
        return (f"EVIDENCE OF MAKER ADVERSE SELECTION: no-fill signals continue {diff['no_fill_minus_fill_pp']:.1f} pp more often than "
                f"actual fills (95% bootstrap [{ci[0]:.1f}, {ci[1]:.1f}] pp, excludes 0)")
    if ci and ci[1] < 0:
        return "NO adverse selection: actual fills continue MORE often than no-fill signals (interval entirely below 0)"
    return "NO CLEAR EVIDENCE of maker adverse selection (the 95% interval of the gap includes 0)"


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
                           "struct_85_before_65_all": _p(*_group_struct(g)),
                           "struct_85_before_65_fills": cr["struct_85_before_65"],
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
            "struct_85_before_65": _p(*_group_struct(g)),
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
        out[cls] = {"n": len(g), "p_actual_fill": _p(len(fl), len(g)), "struct_85_before_65": _p(*_group_struct(g))}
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
    """Net breakeven from observed economics (entry + target + taker-stop fees, actual slippage, partial fills):
    trade level p = L/(W+L) from whole-trade net cents, and CONTRACT level from the per-contract attribution."""
    fills = [r for r in subset(prim, "ACTUAL_FILL") if not r.get("outcome_censored") and r.get("net_pnl_usd") is not None]
    wins = [r for r in fills if r.get("barrier_outcome") == "TARGET_ALL"]
    losses = [r for r in fills if r.get("barrier_outcome") in LOSS_OUTCOMES]
    w_t = _mean([r["net_cents_per_contract"] for r in wins])
    l_t = _mean([-r["net_cents_per_contract"] for r in losses])
    tq = sum(r.get("ca_target_qty_h", 0) for r in fills)
    sq = sum(r.get("ca_stop_qty_h", 0) for r in fills)
    w_c = (sum(r.get("ca_net_target_micro", 0) for r in fills) / tq / 100.0) if tq else None
    l_c = (-sum(r.get("ca_net_stop_micro", 0) for r in fills) / sq / 100.0) if sq else None
    def be(w, l):
        return (l / (w + l)) if (w is not None and l is not None and (w + l) > 0) else None
    nb = len(wins) + len(losses)
    pbe_t, pbe_c = be(w_t, l_t), be(w_c, l_c)
    out = {"trade_level": {"avg_net_winner_c": w_t, "avg_abs_net_loser_c": l_t, "p_breakeven_net": pbe_t},
           "contract_level": {"avg_net_c_per_contract_exited_on_target": w_c, "avg_abs_net_c_per_contract_exited_on_stop": l_c,
                              "contracts_target": tq / 100.0, "contracts_stop": sq / 100.0, "p_breakeven_net": pbe_c},
           "actual_fill_win_rate": _p(len(wins), nb, C.P0)}
    for key, pbe in (("vs_trade_level_breakeven", pbe_t), ("vs_contract_level_breakeven", pbe_c)):
        if pbe is not None and nb:
            out[key] = _p(len(wins), nb, pbe)
    return out


def fill_audit_block(prim: list[dict]) -> dict:
    return {"entry_class_table": entry_class_table(prim), "adverse_selection": adverse_selection(prim),
            "velocity": velocity(prim), "fast_candles": fast_candles(prim), "pre_entry_calibration": pre_entry_calibration(prim),
            "censoring": censoring(prim), "breakeven": breakeven(prim)}
