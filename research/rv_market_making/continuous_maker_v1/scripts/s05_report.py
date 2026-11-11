"""Aggregate the quoting backtest: policy table, paired treatment-vs-baseline differences, attribution, risk, freeze.

All intervals are game-clustered bootstraps (games resampled, 2,000 draws). Selection uses train + validation games
under the CONSERVATIVE fill rule; the test split and the unseen games are only read after the freeze.
Usage: s05_report.py            -> out/results.json, out/policy_table.csv, out/frozen_spec.json, out/REPORT_tables.md
       JD_FORWARD=1 s05_report.py --forward   -> out/forward_results.json (frozen policies only)
"""
import collections, csv, glob, json, os, sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "joint_distribution_v1"))
from jd.common import split_of  # noqa: E402

OUT = os.path.join(HERE, "..", "out")
ROOT = os.path.expanduser("~/MomentoArchive/rv_mm/cm1")
FWD = {f"KXNBAGAME-26NOV10{x}" for x in ("MILNYK", "BOSPHI", "LACPHX", "MIAUTA", "ORLSAC", "OKCPOR")}
RNG = np.random.default_rng(5)
PAIRS = [("INV", "FIX_JOIN", "inventory skew"), ("INV_SHOCK", "INV", "pause after a score change"),
         ("INV_REFRESH10", "INV", "re-post every 10 s (queue priority given up)"), ("INV_BACK1", "INV", "rest one tick behind the touch"),
         ("FIX_IMP", "FIX_JOIN", "one tick inside the touch, no signal"), ("INV_SHOCK_ATM", "INV_SHOCK", "at-the-money strikes only"),
         ("INV_SHOCK_WINGS", "INV_SHOCK", "wing strikes only"),
         ("SKEW_INV", "INV", "residual skew"), ("CANCEL_INV", "INV", "residual cancellation"), ("SKEW_CANCEL_INV", "INV", "residual skew + cancellation"),
         ("FULL", "INV_SHOCK", "S1 residual-aware vs S0 ordinary maker"), ("ONE_SIDED", "INV_SHOCK", "one-sided on the residual vs S0"),
         ("FV_c3", "FV_c3~nosignal", "S2 fair-value quoting: with vs without the residual"), ("FV_c3_fullconv", "FV_c3~nosignal", "fair value at full convergence vs none"),
         ("FV_c2", "FV_c3", "compensation 2c vs 3c"), ("FULL_HEDGE", "FULL", "S3 maker hedges in total / margin"),
         ("COMBINED", "FV_c3", "adding residual cancellation to fair-value quoting"), ("COMBINED_HEDGE", "COMBINED", "maker hedges on the combined policy"),
         ("COMBINED_HEDGE", "INV_SHOCK", "S4 combined vs S0 ordinary maker"), ("FULL_IMP", "FULL", "residual-aware, one tick inside"),
         ("FULL_ATM", "INV_SHOCK_ATM", "residual-aware vs ordinary, at the money"), ("FULL_WINGS", "INV_SHOCK_WINGS", "residual-aware vs ordinary, wings"),
         ("FULL", "FULL~randsign", "placebo: real vs sign-randomised residual"), ("FULL", "FULL~flip", "placebo: real vs sign-flipped residual"),
         ("FULL", "FULL~lagged", "placebo: real vs 20-minute-old residual"), ("ONE_SIDED", "ONE_SIDED~randsign", "placebo: one-sided real vs sign-randomised"),
         ("ONE_SIDED", "ONE_SIDED~lagged", "placebo: one-sided real vs 20-minute-old"), ("FV_c3", "FV_c3~randsign", "placebo: fair value real vs sign-randomised"),
         ("ONE_SIDED_theta3", "ONE_SIDED_theta3~randsign", "placebo: strongly-favourable-only real vs sign-randomised"),
         ("FULL", "FULL_normal_est", "flexible vs normal estimator"), ("FULL_theta1.0", "FULL", "threshold 1.0c vs 1.5c"), ("FULL_theta2.5", "FULL", "threshold 2.5c vs 1.5c")]
STRATEGIES = {"S0 ordinary maker": "INV_SHOCK", "S1 residual-aware maker": "FULL", "S2 joint-distribution fair-value maker": "FV_c3",
              "S3 relative-value inventory maker": "FULL_HEDGE", "S4 combined": "COMBINED_HEDGE"}


def load(sub, forward=False):
    d = collections.defaultdict(dict)
    base = f"{ROOT}/forward/{sub}" if forward else f"{ROOT}/{sub}"
    for f in sorted(glob.glob(f"{base}/*.jsonl")):
        g = os.path.basename(f)[:-6]
        if (g in FWD) != forward:
            continue
        for line in open(f):
            r = json.loads(line)
            d[(r["policy"], r["mode"])][g] = r
    return d


def boot(num, den=None):
    num = np.asarray(num, float)
    ok = np.isfinite(num)
    num = num[ok]
    if len(num) < 2:
        return (float(num.mean()) if len(num) else None), None, None
    idx = RNG.integers(0, len(num), (2000, len(num)))
    if den is None:
        b = num[idx].mean(1); m = num.mean()
    else:
        den = np.asarray(den, float)[ok]
        b = num[idx].sum(1) / np.maximum(den[idx].sum(1), 1e-9); m = num.sum() / max(den.sum(), 1e-9)
    return float(m), float(np.quantile(b, 0.025)), float(np.quantile(b, 0.975))


def summarise(rows):
    """rows: list of per-game result dicts for one (policy, mode)."""
    rows = [r for r in rows if r["pnl"] is not None]
    if not rows:
        return None
    f = lambda k: np.array([r[k] for r in rows], float)
    pnl, hrs, qty = f("pnl"), f("hours"), f("qty")
    pg = boot(pnl); ph = boot(pnl, hrs); po = boot(pnl, f("submitted")); pf = boot(pnl, f("filled_orders"))
    e300 = f("spread") + f("adv300"); eg = boot(e300); ec = boot(100 * e300, qty); cr = boot(f("carry"))
    sd = pnl.std(ddof=1) if len(pnl) > 1 else np.nan
    return dict(games=len(rows), pnl_per_game=pg[0], pg_lo=pg[1], pg_hi=pg[2], pnl_per_quote_hour=ph[0], ph_lo=ph[1], ph_hi=ph[2],
                pnl_per_submitted_order_c=100 * po[0], pso_lo=100 * po[1] if po[1] is not None else None, pso_hi=100 * po[2] if po[2] is not None else None,
                pnl_per_filled_order_c=100 * pf[0], pfo_lo=100 * pf[1] if pf[1] is not None else None, pfo_hi=100 * pf[2] if pf[2] is not None else None,
                edge300_per_game=eg[0], e3_lo=eg[1], e3_hi=eg[2], edge300_c_per_contract=ec[0], e3c_lo=ec[1], e3c_hi=ec[2], carry_lo=cr[1], carry_hi=cr[2],
                capital_peak_mean=float(f("cap_peak").mean()), capital_peak_max=float(f("cap_peak").max()),
                return_on_peak_capital=float(pnl.sum() / max(f("cap_peak").sum(), 1e-9)), worst_case_settlement_min=float(f("worst_case_settlement").min()),
                total=float(pnl.sum()), sharpe_per_game=float(pnl.mean() / sd) if sd > 0 else None, sd_per_game=float(sd),
                worst_game=float(pnl.min()), best_game=float(pnl.max()), share_games_positive=float((pnl > 0).mean()),
                submitted_per_game=float(f("submitted").mean()), fill_rate=float(f("filled_orders").sum() / max(f("submitted").sum(), 1)),
                rejected_share=float(f("rejected").sum() / max(f("submitted").sum(), 1)), contracts_per_game=float(qty.mean()),
                spread_captured_c=float(100 * f("spread").sum() / max(qty.sum(), 1e-9)), adverse_60s_c=float(100 * f("adv60").sum() / max(qty.sum(), 1e-9)),
                adverse_300s_c=float(100 * f("adv300").sum() / max(qty.sum(), 1e-9)), carry_c=float(100 * f("carry").sum() / max(qty.sum(), 1e-9)),
                net_c_per_contract=float(100 * pnl.sum() / max(qty.sum(), 1e-9)), spread_per_game=float(f("spread").mean()), adverse60_per_game=float(f("adv60").mean()),
                carry_per_game=float(f("carry").mean()), turnover=float(2 * f("round_trip_pairs").sum() / max(qty.sum(), 1e-9)),
                open_at_settlement=float(f("settle_open_contracts").mean()), mean_abs_inventory=float(f("mean_abs_inventory").mean()),
                max_abs_inventory=float(f("max_abs_inventory").max()), max_drawdown_mean=float(f("max_drawdown").mean()), max_drawdown_worst=float(f("max_drawdown").max()),
                quote_hours_per_game=float(hrs.mean()), order_hours_per_game=float(f("order_hours").mean()), fees_per_game=float(f("fees").mean()),
                hedge_fills_per_game=float(f("hedge_fills").mean()))


def main():
    forward = "--forward" in sys.argv
    D = load("bt", forward)
    for sub_ in ("bt_share", "bt_extra"):
        for k, v in load(sub_, forward).items():
            D[k] = v
    games = sorted({g for v in D.values() for g in v})
    if forward:
        spec = json.load(open(f"{OUT}/frozen_spec.json"))
        out = dict(games=games)
        for fz in spec["frozen"] + [dict(policy=b) for b in spec["baselines"]]:
            for m in ("CONS", "BASE", "OPT"):
                s = summarise(list(D.get((fz["policy"], m), {}).values()))
                if s:
                    out[f"{fz['policy']}:{m}"] = {k: s[k] for k in ("games", "pnl_per_game", "pg_lo", "pg_hi", "pnl_per_quote_hour", "ph_lo", "ph_hi", "total", "worst_game",
                                                                    "fill_rate", "spread_captured_c", "adverse_60s_c", "net_c_per_contract", "contracts_per_game")}
        for t, b, label in PAIRS[:6]:
            for m in ("CONS", "BASE"):
                a_, b_ = D.get((t, m), {}), D.get((b, m), {})
                gs = [g for g in a_ if g in b_ and a_[g]["pnl"] is not None and b_[g]["pnl"] is not None]
                if gs:
                    mu, lo, hi = boot([a_[g]["pnl"] - b_[g]["pnl"] for g in gs])
                    out[f"diff:{t}-{b}:{m}"] = dict(games=len(gs), mean=mu, lo=lo, hi=hi)
        json.dump(out, open(f"{OUT}/forward_results.json", "w"), indent=1)
        print(json.dumps(out, indent=1)); return
    sp = {g: split_of(g) for g in games}
    S = {"all": set(games), "dev": {g for g in games if sp[g] in ("train", "validation")}, "train": {g for g in games if sp[g] == "train"},
         "validation": {g for g in games if sp[g] == "validation"}, "test": {g for g in games if sp[g] == "test"}}
    table = []
    for (pol, mode), v in D.items():
        for nm, gs in S.items():
            s = summarise([r for g, r in v.items() if g in gs])
            if s:
                table.append(dict(policy=pol, mode=mode, split=nm, **s))
    cols = list(table[0].keys())
    with open(f"{OUT}/policy_table.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, cols); w.writeheader()
        for r in sorted(table, key=lambda r: (r["split"], r["mode"], -r["pnl_per_game"])):
            w.writerow({k: (round(v, 5) if isinstance(v, float) else v) for k, v in r.items()})
    get = lambda p, m, s: next((r for r in table if r["policy"] == p and r["mode"] == m and r["split"] == s), None)
    res = dict(n_games=len(games), games_by_split={k: len(v) for k, v in S.items()})
    # paired differences
    diffs = {}
    for t, b, label in PAIRS:
        for m in ("CONS", "BASE", "OPT", "SHARE"):
            for nm, gs in S.items():
                a_, b_ = D.get((t, m), {}), D.get((b, m), {})
                gg = [g for g in gs if g in a_ and g in b_ and a_[g]["pnl"] is not None and b_[g]["pnl"] is not None]
                if len(gg) < 5:
                    continue
                dp = [a_[g]["pnl"] - b_[g]["pnl"] for g in gg]
                mu, lo, hi = boot(dp)
                de = boot([(a_[g]["spread"] + a_[g]["adv300"]) - (b_[g]["spread"] + b_[g]["adv300"]) for g in gg])
                qa, qb = sum(a_[g]["qty"] for g in gg), sum(b_[g]["qty"] for g in gg)
                diffs[f"{label}|{t} - {b}|{m}|{nm}"] = dict(games=len(gg), d_pnl_per_game=mu, lo=lo, hi=hi, d_edge300_per_game=de[0], de_lo=de[1], de_hi=de[2], sd_diff=float(np.std(dp, ddof=1)), share_games_better=float(np.mean(np.array(dp) > 0)),
                                                             d_adverse60_c=100 * (sum(a_[g]["adv60"] for g in gg) / max(qa, 1e-9) - sum(b_[g]["adv60"] for g in gg) / max(qb, 1e-9)),
                                                             d_spread_c=100 * (sum(a_[g]["spread"] for g in gg) / max(qa, 1e-9) - sum(b_[g]["spread"] for g in gg) / max(qb, 1e-9)),
                                                             d_carry_per_game=float(np.mean([a_[g]["carry"] - b_[g]["carry"] for g in gg])),
                                                             contracts_ratio=qa / max(qb, 1e-9), order_hours_ratio=sum(a_[g]["order_hours"] for g in gg) / max(sum(b_[g]["order_hours"] for g in gg), 1e-9))
    res["paired_differences"] = diffs
    # freeze: best dev under CONS among non-placebo policies; also the declared residual policy
    cand = [r for r in table if r["split"] == "dev" and r["mode"] == "CONS" and "~" not in r["policy"] and not r["policy"].startswith("PROBE")]
    cand.sort(key=lambda r: -r["pnl_per_game"])
    frozen = [dict(tag="best_dev_CONS", policy=cand[0]["policy"], dev_pnl_per_game=cand[0]["pnl_per_game"], lo=cand[0]["pg_lo"], hi=cand[0]["pg_hi"])]
    for p, tag in (("FULL", "declared_S1_residual_aware"), ("FV_c3", "declared_S2_fair_value"), ("COMBINED_HEDGE", "declared_S4_combined")):
        if p != cand[0]["policy"]:
            r = get(p, "CONS", "dev")
            frozen.append(dict(tag=tag, policy=p, dev_pnl_per_game=r["pnl_per_game"], lo=r["pg_lo"], hi=r["pg_hi"]))
    spec = dict(frozen=frozen, baselines=["FIX_JOIN", "INV", "INV_SHOCK", "FV_c3~nosignal"], n_policies_compared=len(cand),
                selection="highest net $ per game on train + validation under the conservative fill rule (CONS); nothing is changed afterwards",
                execution="100% post-only. No taker order of any kind. Unfilled exits are held to settlement inside the caps.",
                parameters=dict(decision_clock_s=1, order_latency_s=0.5, size=5, inv_soft=5, inv_cap=15, quoting_band_c=[20, 80], theta_c=1.5, back_ticks=2,
                                shock_pause_s=10, run_off="last 2 minutes: inventory-reducing quotes only", signal="x = -slope * delta_flex (cents), 15 s distribution rows",
                                fees="team totals: no maker fee; total / spread hedges: 0.0175 P (1 - P)"),
                success_criterion="on >= 60 unseen games: game-clustered 95% CI lower bound of net $ per game > 0 under CONS, and the paired difference "
                                  "(policy minus its matched baseline) CI lower bound > 0 under CONS. A second disjoint block is required before any live discussion.",
                not_validated_by_this="queue priority; fills of quotes placed inside the touch; other makers' reaction. Only real resting orders can measure those.")
    json.dump(spec, open(f"{OUT}/frozen_spec.json", "w"), indent=1)
    res["frozen"] = [dict(**fz, **{f"{s}_{m}": (lambda r: r and {k: r[k] for k in ("games", "pnl_per_game", "pg_lo", "pg_hi", "pnl_per_quote_hour", "ph_lo", "ph_hi")})(get(fz["policy"], m, s))
                                    for s in ("dev", "test", "all") for m in ("CONS", "BASE", "OPT")}) for fz in frozen]
    res["positive_ci_cells"] = [dict(policy=r["policy"], mode=r["mode"], split=r["split"], pnl_per_game=r["pnl_per_game"], lo=r["pg_lo"], hi=r["pg_hi"])
                                for r in table if r["pg_lo"] is not None and r["pg_lo"] > 0]
    # per-game distribution for the risk report
    risk = {}
    for p in dict.fromkeys(["FIX_JOIN", "INV_SHOCK", "FULL", "FV_c3", "FULL_HEDGE", "COMBINED_HEDGE", "ONE_SIDED", "FIX_IMP", cand[0]["policy"]]):
        for m in ("CONS", "BASE"):
            v = np.array([r["pnl"] for g, r in D[(p, m)].items() if r["pnl"] is not None])
            dd = np.array([r["max_drawdown"] for g, r in D[(p, m)].items() if r["pnl"] is not None])
            risk[f"{p}:{m}"] = dict(pnl_q=[round(float(x), 2) for x in np.quantile(v, [0, 0.05, 0.25, 0.5, 0.75, 0.95, 1])],
                                    drawdown_q=[round(float(x), 2) for x in np.quantile(dd, [0.5, 0.9, 1])], cum_min=round(float(np.cumsum(v).min()), 2),
                                    cum_end=round(float(v.sum()), 2))
    res["risk"] = risk
    # sensitivity: 5 s clock
    D5 = load("bt5")
    if D5:
        res["clock_5s"] = {f"{p}:{m}": (lambda s: s and {k: s[k] for k in ("games", "pnl_per_game", "pg_lo", "pg_hi", "spread_captured_c", "adverse_60s_c", "fill_rate")})(
            summarise(list(D5.get((p, m), {}).values()))) for p in ("FIX_JOIN", "INV_SHOCK", "FULL", "ONE_SIDED", "FV_c3") for m in ("CONS", "BASE")}
    res["five_strategies"] = {nm: {m: (lambda r: r and {k: r[k] for k in ("games", "pnl_per_game", "pg_lo", "pg_hi", "pnl_per_quote_hour", "ph_lo", "ph_hi", "edge300_per_game", "e3_lo",
                                                                           "e3_hi", "edge300_c_per_contract", "contracts_per_game", "fill_rate", "spread_captured_c", "adverse_60s_c",
                                                                           "adverse_300s_c", "carry_per_game", "carry_lo", "carry_hi", "sd_per_game", "max_drawdown_mean", "worst_game",
                                                                           "open_at_settlement", "capital_peak_mean", "return_on_peak_capital", "pnl_per_submitted_order_c",
                                                                           "pnl_per_filled_order_c")})(get(p, m, "all")) for m in ("CONS", "BASE", "OPT", "SHARE")} for nm, p in STRATEGIES.items()}
    # power: games needed for a 95% CI to exclude zero with 80% power, given the per-game sd seen here
    pw = {}
    for p in ("INV_SHOCK", "FULL", "FV_c3", "FIX_IMP"):
        r = get(p, "CONS", "all")
        if r:
            sd = r["sd_per_game"]
            pw[p] = dict(sd_per_game=round(sd, 2), observed_mean=round(r["pnl_per_game"], 2),
                         games_needed_to_detect={f"${e:g}/game": int(np.ceil((2.8 * sd / e) ** 2)) for e in (0.5, 1, 2, 5)},
                         ci_half_width_with_60_games=round(1.96 * sd / np.sqrt(60), 2))
    d_ = diffs.get("S1 residual-aware vs S0 ordinary maker|FULL - INV_SHOCK|CONS|all")
    if d_:
        pw["paired FULL - INV_SHOCK"] = dict(sd_of_difference=round(d_["sd_diff"], 2), observed=round(d_["d_pnl_per_game"], 2),
                                              games_needed_to_detect={f"${e:g}/game": int(np.ceil((2.8 * d_["sd_diff"] / e) ** 2)) for e in (0.5, 1, 2, 5)},
                                              ci_half_width_with_60_games=round(1.96 * d_["sd_diff"] / np.sqrt(60), 2))
    res["power"] = pw
    json.dump(res, open(f"{OUT}/results.json", "w"), indent=1)
    with open(os.path.join(HERE, "..", "ALPHA_LEADERBOARD.csv"), "w", newline="") as fh:
        keep = ["policy", "mode", "split", "games", "pnl_per_game", "pg_lo", "pg_hi", "pnl_per_quote_hour", "ph_lo", "ph_hi", "pnl_per_submitted_order_c", "pnl_per_filled_order_c",
                "edge300_per_game", "e3_lo", "e3_hi", "edge300_c_per_contract", "fill_rate", "contracts_per_game", "spread_captured_c", "adverse_60s_c", "adverse_300s_c", "carry_per_game",
                "carry_lo", "carry_hi", "sharpe_per_game", "sd_per_game", "share_games_positive", "worst_game", "max_drawdown_mean", "max_drawdown_worst", "open_at_settlement",
                "mean_abs_inventory", "capital_peak_mean", "return_on_peak_capital", "turnover", "fees_per_game", "hedge_fills_per_game", "quote_hours_per_game", "order_hours_per_game"]
        w_ = csv.DictWriter(fh, ["evidence"] + keep, extrasaction="ignore"); w_.writeheader()
        for r in sorted(table, key=lambda r: (r["split"] != "all", r["split"], r["mode"], -r["pnl_per_game"])):
            ev = "placebo" if "~" in r["policy"] else "diagnostic probe" if r["policy"].startswith("PROBE") else "exploratory (research-exposed games)"
            w_.writerow(dict(evidence=ev, **{k: (round(r[k], 4) if isinstance(r[k], float) else r[k]) for k in keep}))

    # ---- markdown tables ---------------------------------------------------------------------------------------
    o = []; w = o.append
    f2 = lambda v, d=2: "–" if v is None else f"{v:.{d}f}"
    ci = lambda a, b, c, d=2: f"{f2(a, d)} ({f2(b, d)}, {f2(c, d)})"
    for mode in ("CONS", "BASE", "OPT", "SHARE"):
        ng_ = max([r["games"] for r in table if r["split"] == "all" and r["mode"] == mode] or [0])
        if not ng_:
            continue
        w(f"\n## P{mode}. Policies, {ng_} exposed games, fill rule {mode}\n")
        w("| policy | net $/game (95% CI) | edge to 300 s $/game (CI) | net $/quote-hour (CI) | ¢ per submitted order | ¢ per filled order | fill rate | contracts/game | spread ¢ | adverse 60 s ¢ | adverse 300 s ¢ | carry $/game | net ¢/contract | turnover | open at settle | mean drawdown | worst game | games > 0 |")
        w("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for r in sorted([r for r in table if r["split"] == "all" and r["mode"] == mode], key=lambda r: -r["pnl_per_game"]):
            w(f"| {r['policy']} | {ci(r['pnl_per_game'], r['pg_lo'], r['pg_hi'])} | {ci(r['edge300_per_game'], r['e3_lo'], r['e3_hi'])} | {ci(r['pnl_per_quote_hour'], r['ph_lo'], r['ph_hi'])} | {f2(r['pnl_per_submitted_order_c'], 3)} | "
              f"{f2(r['pnl_per_filled_order_c'], 1)} | {100 * r['fill_rate']:.2f}% | {r['contracts_per_game']:.0f} | {f2(r['spread_captured_c'])} | {f2(r['adverse_60s_c'])} | "
              f"{f2(r['adverse_300s_c'])} | {f2(r['carry_per_game'])} | {f2(r['net_c_per_contract'])} | {f2(r['turnover'])} | {r['open_at_settlement']:.0f} | {f2(r['max_drawdown_mean'])} | "
              f"{f2(r['worst_game'])} | {100 * r['share_games_positive']:.0f}% |")
    w("\n## D. Paired differences, treatment minus matched baseline, same games (net $ per game)\n")
    w("| comparison | policies | CONS all (CI) | CONS edge to 300 s (CI) | BASE all (CI) | CONS test (CI) | games better (CONS) | Δ adverse 60 s ¢ | Δ spread ¢ | Δ carry $/game | contracts ratio |")
    w("|---|---|---|---|---|---|---|---|---|---|---|")
    for t, b, label in PAIRS:
        g_ = lambda m, s: diffs.get(f"{label}|{t} - {b}|{m}|{s}")
        a = g_("CONS", "all"); bb = g_("BASE", "all"); c = g_("CONS", "test")
        if a:
            w(f"| {label} | {t} − {b} | {ci(a['d_pnl_per_game'], a['lo'], a['hi'])} | {ci(a['d_edge300_per_game'], a['de_lo'], a['de_hi'])} | {ci(bb['d_pnl_per_game'], bb['lo'], bb['hi']) if bb else '–'} | "
              f"{ci(c['d_pnl_per_game'], c['lo'], c['hi']) if c else '–'} | {100 * a['share_games_better']:.0f}% | {f2(a['d_adverse60_c'])} | {f2(a['d_spread_c'])} | {f2(a['d_carry_per_game'])} | {f2(a['contracts_ratio'])} |")
    w("\n## F. Frozen on train + validation (CONS), then test\n")
    w("| tag | policy | dev CONS (CI) | test CONS (CI) | test BASE (CI) | test OPT (CI) |")
    w("|---|---|---|---|---|---|")
    for fz in res["frozen"]:
        c_ = lambda k: "–" if not fz.get(k) else ci(fz[k]["pnl_per_game"], fz[k]["pg_lo"], fz[k]["pg_hi"])
        w(f"| {fz['tag']} | {fz['policy']} | {c_('dev_CONS')} | {c_('test_CONS')} | {c_('test_BASE')} | {c_('test_OPT')} |")
    w(f"\ncells (policy × fill rule × split) with a CI lower bound above zero: {len(res['positive_ci_cells'])} of {len(table)}")
    for c in res["positive_ci_cells"][:15]:
        w(f"- {c['policy']} {c['mode']} {c['split']}: {ci(c['pnl_per_game'], c['lo'], c['hi'])}")
    w("\n## R. Risk: per-game net $ (min, 5%, 25%, median, 75%, 95%, max), drawdown (median, 90%, max), cumulative low / end\n")
    for k, v in risk.items():
        w(f"- {k}: {v['pnl_q']} · drawdown {v['drawdown_q']} · cumulative low {v['cum_min']}, end {v['cum_end']}")
    if res.get("clock_5s"):
        w("\n## C. 5 s decision clock (sensitivity)\n")
        for k, v in res["clock_5s"].items():
            if v:
                w(f"- {k}: {ci(v['pnl_per_game'], v['pg_lo'], v['pg_hi'])} $/game · spread {f2(v['spread_captured_c'])}¢ · adverse 60 s {f2(v['adverse_60s_c'])}¢ · fill rate {100 * v['fill_rate']:.2f}%")
    open(f"{OUT}/REPORT_tables.md", "w").write("\n".join(o) + "\n")
    print("\n".join(o))


if __name__ == "__main__":
    main()
