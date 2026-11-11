"""Markdown tables for REPORT.md from out/*.json  ->  out/REPORT_tables.md"""
import csv, json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from jd.common import OUT  # noqa: E402

R = json.load(open(f"{OUT}/results.json")); A = json.load(open(f"{OUT}/arb_summary.json")); C = json.load(open(f"{OUT}/calibration.json"))
X = json.load(open(f"{OUT}/arb_examples.json"))
F = json.load(open(f"{OUT}/forward_results.json")) if os.path.exists(f"{OUT}/forward_results.json") else {}
o = []
w = o.append
f2 = lambda v, d=2: "–" if v is None else f"{v:.{d}f}"
m = lambda v: "–" if v is None else (f"−${abs(v):.2f}" if v < 0 else f"${v:.2f}")

w("## T1. Exact-arbitrage scan\n")
w(f"games scanned {A['games_scanned']} · 10 s snapshots with an LP {A['lp_solved']:,} · hit snapshots {A['hits']} ({100*A['hit_share']:.3f}%) in {A['games_with_hits']} games · windows {A['windows']}\n")
w(f"cheapest $1 lock (taker, fees in), quantiles {A['unit_cost_quantiles']['q']}: {A['unit_cost_quantiles']['v']}\n")
w("hit classes: " + ", ".join(f"{k} {v}" for k, v in sorted(A["hit_classes"].items(), key=lambda kv: -kv[1])) + "\n")
ws = A["windows_summary"]
w("| windows | locked > 0 (exact fee) | > 0 with fee rounded up per leg, 1 unit | > 0 at displayed size, rounded fee | total $ at displayed size | median legs | ≤ 4 legs | median visible s | Q4 last 2 min or OT |")
w("|---|---|---|---|---|---|---|---|---|")
w(f"| {ws['n']} | {ws['locked_positive']} | {ws['locked_positive_fee_ceil']} | {ws['n_positive_at_displayed_units_fee_ceil']} | {m(ws['total_locked_at_displayed_units_fee_ceil'])} | {ws['median_legs']} | {ws['le4_legs']} | {ws['median_window_s']} | {ws['last2min_or_ot']} |\n")
w("| acquisition route (1 unit per window, settled at the real result) | windows | complete baskets | total net | mean net | worst | losing windows |")
w("|---|---|---|---|---|---|---|")
for k, n in (("ioc_0p5s", "IOC at detected price, 0.5 s"), ("ioc_2s", "IOC at detected price, 2 s"), ("ioc_scarce_first", "scarcest leg first (0.5 s), rest only if it fills (1.0 s)"), ("maker_CONS", "all legs passive 60 s, CONS"), ("maker_BASE", "all legs passive 60 s, BASE")):
    if k not in ws:
        continue
    r = ws[k]; w(f"| {n} | {r['n']} | {r['complete']} | {m(r['total_pnl'])} | {m(r['mean_pnl'])} | {m(r['worst'])} | {r['losers']} |")
w("\n| ladder | at-the-money obs | spread c | L(all others) − bid c | L(other variables only) − bid c | width of cross-variable bounds c | share L(all) > bid |")
w("|---|---|---|---|---|---|---|")
for v, b in A["bounds_cents"].items():
    w(f"| {v} | {b['n']} | {f2(b['spread_med'],1)} | {f2(b['L_all_minus_bid_med'],1)} | {f2(b['L_cross_minus_bid_med'],1)} | {f2(b['cross_bound_width_med'],1)} | {f2(100*b['share_L_all_above_bid'],1)}% |")

w("\n## T2. Distribution disagreement (in play, 15 s)\n")
md = C["mean_disagreement"]; vd = C["variance_disagreement"]; co = C["correlation"]
w(f"observations {C['n_obs_15s']:,} in {C['n_games']} games. |H+A−T| mean {f2(md['d_sum_abs_mean'])} pt, significant {100*md['d_sum_share_sig']:.0f}%; |H−A−M| mean {f2(md['d_diff_abs_mean'])} pt, significant {100*md['d_diff_share_sig']:.0f}%.")
w(f"team residual |d|≥1 and z≥2: home {100*md['share_absdH_ge1_and_z2']:.1f}%, away {100*md['share_absdA_ge1_and_z2']:.1f}% of the time; ≥1.5: {100*md['share_absdH_ge1p5_and_z2']:.1f}%.")
w("persistence of |d_H|≥1: " + ", ".join(f"{k}s still ≥1 {100*v['still_ge1']:.0f}% (same sign {100*v['same_sign']:.0f}%)" for k, v in C["persistence_absdH_ge1"].items()))
w(f"variance (σH²+σA²)/((σT²+σM²)/2): median {f2(vd['ratio_median'])}; significantly > 1 {100*vd['share_sig_positive']:.0f}%, < 1 {100*vd['share_sig_negative']:.0f}%; by share of game left {vd['by_tau']}")
w(f"correlation ρ(H,A): implied by A and B {co['rho_implied_AB_q'][2]}, joint C {co['rho_joint_C_q'][2]}, live model D {co['rho_model_D_q'][2]} (medians)")
w("skew γ median (share significant +/−): " + "; ".join(f"{v} {C['skew'][v]['q'][2]} ({100*C['skew'][v]['share_sig_pos']:.0f}%/{100*C['skew'][v]['share_sig_neg']:.0f}%)" for v in "TMHA"))
w("\n| ladder : region | n | mid − C (c, signed on survival) | abs(mid − C) c | half-spread c | C outside bid/ask | abs(D − mid) c | abs(A0 − mid) c | abs(B0 − mid) c |")
w("|---|---|---|---|---|---|---|---|---|")
for k, v in C["by_ladder_and_moneyness"].items():
    w(f"| {k} | {v['n']:,} | {v['signed_mid_minus_C_c']} | {v['abs_mid_minus_C_c']} | {v['half_spread_c']} | {100*v['share_C_outside_quote']:.0f}% | {v['abs_D_minus_mid_c']} | {v['abs_A0_minus_mid_c']} | {v['abs_B0_minus_mid_c']} |")
w("\n| Brier, contracts 15–85c | games | market mid | joint C | model D | D − mid (se) | C − mid (se) |")
w("|---|---|---|---|---|---|---|")
for k, v in C["brier_at_the_money_contracts"].items():
    w(f"| {k} | {v['games']} | {v['brier_mid']} | {v['brier_C']} | {v['brier_D']} | {v['D_minus_mid']} ({v['D_minus_mid_se']}) | {v['C_minus_mid']} ({v['C_minus_mid_se']}) |")

w("\n## T3. Frictionless (mid to mid) view of the intended baskets, threshold 1.0 pt\n")
w("| builder | episodes | model edge $ | cost $ | cost to cross $ | converged | median s | ΔV to convergence $ (95% CI) | ΔV>0 | primary / hedges $ | settle P&L $ (CI) | settle sd $ | abs Δhome / Δaway | unhedged Δ | shock variance vs primary |")
w("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for k, p in R["paper_frictionless_thr1"].items():
    w(f"| {k} | {p['n']} | {f2(p['edge_mid_mean'])} | {f2(p['cost_mid_mean'])} | {f2(p['spread_cost_to_cross_mean'])} | {100*p['converged_share']:.0f}% | {f2(p['conv_s_median'],0)} | {f2(p['dV_mid_mean'],3)} ({f2(p['dV_lo'],3)}, {f2(p['dV_hi'],3)}) | {100*p['dV_share_positive']:.0f}% | {f2(p['dV_primary_mean'],3)} / {f2(p['dV_hedge_mean'],3)} | {f2(p['settle_pnl_mid_mean'],3)} ({f2(p['settle_lo'],2)}, {f2(p['settle_hi'],2)}) | {f2(p['settle_pnl_mid_sd'])} | {f2(p['abs_delta_H'],3)} / {f2(p['abs_delta_A'],3)} | {f2(p['abs_unhedged_delta'],3)} | {f2(p['scoring_shock_variance_ratio_basket_vs_primary'])} |")

w("\n## T4. Leaderboard, net $ per initiated basket, threshold 1.0 pt, all development games\n")
for mode in ("CONS", "BASE", "OPT"):
    w(f"\n**{mode}**\n\n| strategy (builder · entry · completion · exit) | initiated | traded | complete | primary fill | net/initiated (95% CI) | total $ |")
    w("|---|---|---|---|---|---|---|")
    for r in R["leaderboard_thr1"][f"all:{mode}"]:
        w(f"| {r['strategy'].replace('|', ' · ')} | {r['n']} | {r['traded']} | {100*r['complete']:.0f}% | {100*r['fill_P']:.0f}% | {f2(r['mean'],3)} ({f2(r['lo'],3)}, {f2(r['hi'],3)}) | {f2(r['total'])} |")

w("\n## T5. Frozen on train+validation, then test\n")
w("| tag | strategy @ thr | dev n | dev BASE (CI) | test n | test CONS (CI) | test BASE (CI) | test OPT (CI) |")
w("|---|---|---|---|---|---|---|---|")
ci = lambda r: "–" if not r else f"{f2(r['mean'],3)} ({f2(r['lo'],3)}, {f2(r['hi'],3)})"
for fz in R["frozen_on_test"]:
    w(f"| {fz['tag']} | {fz['strategy'].replace('|',' · ')} @ {fz['thr']} | {fz.get('dev_BASE',{}).get('n','–')} | {ci(fz.get('dev_BASE'))} | {fz.get('test_BASE',{}).get('n','–')} | {ci(fz.get('test_CONS'))} | {ci(fz.get('test_BASE'))} | {ci(fz.get('test_OPT'))} |")
w(f"\ncells (strategy × threshold × mode × split) with a 95% CI lower bound above zero: {len(R['positive_ci_cells'])}")
for c in R["positive_ci_cells"][:12]:
    w(f"- {c['strategy']} @ {c['thr']} {c['mode']} {c['split']}: {f2(c['mean'],3)} ({f2(c['lo'],3)}, {f2(c['hi'],3)}), n={c['n']}")
if F:
    w("\n**Forward (games never seen, frozen spec):** " + ", ".join(F.get("_games", [])) + "\n")
    w("| strategy @ thr : mode | initiated | traded | net/initiated (CI) | total $ | complete | worst | best |")
    w("|---|---|---|---|---|---|---|---|")
    for k, r in F.items():
        if k != "_games" and r:
            w(f"| {k.replace('|',' · ')} | {r['n']} | {r['traded']} | {ci(r)} | {f2(r['total'])} | {100*r['complete']:.0f}% | {f2(r['worst'])} | {f2(r['best'])} |")

w("\n## T6. Baselines (threshold 1.0, BASE fills, all development games)\n")
w("| baseline | initiated | traded | complete | net/initiated (CI) | when complete | when partial | fees $ | worst | best |")
w("|---|---|---|---|---|---|---|---|---|---|")
for k, r in R["baselines_thr1_BASE_all"].items():
    if "n" not in r:
        w(f"| {k} | – | – | – | 0 | – | – | 0 | – | – |"); continue
    w(f"| {k} | {r['n']} | {r['traded']} | {100*r['complete']:.0f}% | {ci(r)} | {f2(r['mean_complete'],3)} | {f2(r['mean_partial'],3)} | {f2(r['fees'])} | {f2(r['worst'])} | {f2(r['best'])} |")

w("\n## T7. Residual-aware vs matched residual-unaware control (threshold 1.0)\n")
w("| strategy : mode | signal net/initiated (CI) | control net/initiated (CI) | signal primary fill | control primary fill |")
w("|---|---|---|---|---|")
for k, r in sorted(R["residual_aware_vs_unaware_control"].items()):
    w(f"| {k.replace('|',' · ')} | {f2(r['real_mean'],3)} ({f2(r['real_lo'],3)}, {f2(r['real_hi'],3)}) | {f2(r['control_mean'],3)} ({f2(r['control_lo'],3)}, {f2(r['control_hi'],3)}) | {100*r['real_fill_P']:.0f}% | {100*r['control_fill_P']:.0f}% |")

w("\n## T8. Fills and adverse selection of passive entry fills\n")
w("| basket : episodes : scenario | episodes | primary fill | hedge fill | any fill | maker fills | mark-out 30 s c | mark-out 120 s c | 120 s negative |")
w("|---|---|---|---|---|---|---|---|---|")
for k, r in R["fills_and_adverse_selection"].items():
    w(f"| {k} | {r['episodes']} | {100*r['primary_fill_rate']:.0f}% | {'–' if r['hedge_fill_rate'] is None else f'{100*r['hedge_fill_rate']:.0f}%'} | {100*r['any_fill_share']:.0f}% | {r['maker_entry_fills']} | {f2(r['markout_30s_c'])} | {f2(r['markout_120s_c'])} | {'–' if r['markout_120s_share_negative'] is None else f'{100*r['markout_120s_share_negative']:.0f}%'} |")

w("\n## T9. Thresholds 1.5 and 2.0 (core strategies, all development games)\n")
w("| strategy @ thr : mode | initiated | complete | net/initiated (CI) |")
w("|---|---|---|---|")
for k, r in sorted(R["by_threshold_core"].items()):
    w(f"| {k.replace('|',' · ')} | {r['n']} | {100*r['complete']:.0f}% | {f2(r['mean'],3)} ({f2(r['lo'],3)}, {f2(r['hi'],3)}) |")
open(f"{OUT}/REPORT_tables.md", "w").write("\n".join(o) + "\n")
print("\n".join(o))
