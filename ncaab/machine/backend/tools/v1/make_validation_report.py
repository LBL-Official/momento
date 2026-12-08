import json, sys
from pathlib import Path
V = Path(__file__).resolve().parents[3] / "docs/models/validation"; R = json.load(open(V / "checkpoint_results.json")); PG = json.load(open(V / "pregame_results.json"))
f = lambda x, d=3: "" if x is None else (f"{x:.{d}f}" if isinstance(x, float) else str(x))
def row(name, m, cols): return f"| {name} | " + " | ".join(f(m.get(c)) if m else "" for c in cols) + " |"
out = []
w = out.append
w("# SM V1 section 6: validation report (checkpoint level), 2026-12-04\n")
w("Protocol frozen BEFORE scoring: `docs/models/validation/protocol.json` + `protocol_checkpoint_addendum.json` (sha256 in `MANIFEST.sha256`). Data: supervisor holdout replay batch, **141 games, all dated 2026-11-28..11-30 inside EXPOSED_TEST** (not untouched: the M5-M8 work and the M1 report scored 11-18..11-30 before; the SEALED_TEST >= 12-02 has no games). Predictions: `predictions_holdout/predictions.jsonl` (hash-chained, 4,407 rows, originals). Code `backend/tools/v1/sm_checkpoint_eval.py`, numbers `validation/checkpoint_results.json`. Replay is **event-time**; receipt times are reconstructed, not recorded.\n")
w("## Findings")
w("1. **Pregame:** independent SM (M1, M5) is not distinguishable from the Kalshi midpoint (+0.025 to +0.028 log loss, CIs include 0) and both beat the Elo baseline; M5 is nominally ahead of M1. The SM-market blend equals Kalshi (weights fit on DEV give the SM almost no weight). No edge is claimed.")
w("2. **Checkpoints:** every live arm is far better than carrying its pregame forecast forward (about -0.12 to -0.14 log loss, CIs below 0): the live updates do what a score-aware forecast must. But against the simple score-state baseline (current margin plus the remaining fraction of the Elo margin) the gain is small and **not significant** (halftime -0.03 [-0.09, +0.02], media timeout -0.015 [-0.07, +0.03]); at halftime the baseline already scores 0.31-0.32 log loss. The live methods are not shown to beat a simple score-aware baseline on these 138 games.")
w("3. **Regressions to note:** M5xL7 (particle regimes) is worse than the other live methods in log loss and margin MAE; total-interval coverage of L3/L4/L5 at media_2h is low (0.75-0.79 at the 90% level); total MAE of every live arm is worse than the ELO-state baseline's at media_2h (10.2 vs 10.7-11.2). M6/M7/M8 pregame are no better than M5.")
w("4. **Not run:** strike ladder metrics (no ladder or strike quotes in the export), Kalshi at checkpoints, foul/FT and endgame ablation steps (L6 and an endgame arm are not in the batch), SM-market blend at checkpoints.\n")
w("## What this can and cannot say")
w("* 141 games on three consecutive days is a small, schedule-correlated sample (76 / 50 / 15 games); paired CIs are wide and the bootstrap resamples games independently.")
w("* M6 and M7 margin, and M6/M7/M8 total, are DERIVED team-level fields (probit of p_home; M5 ridge total), not the models' own outputs: their identical total columns are M5's total. Only the win-probability columns are their own.")
w("* **No Kalshi quote exists at halftime / first-2H-media-timeout** (candles only at pregame/closing), and **no listed-strike quotes or ladder probabilities are in the export** (ladder null in every game file). So: the market arm and the SM-market blend are pregame-only; strike Brier/log loss, strike coverage and matched-strike comparisons are **NOT RUN**. A stale pregame Kalshi mid is shown at checkpoints as a labelled reference only.")
w(f"* Baseline residual sds at checkpoints were fitted on TRAIN+DEV games only: halftime margin sd {R['checkpoint_baseline_sd']['halftime']['margin_sd']:.2f} / total sd {R['checkpoint_baseline_sd']['halftime']['total_sd']:.2f} (n {R['checkpoint_baseline_sd']['halftime']['n']}); media_2h margin sd {R['checkpoint_baseline_sd']['media_2h']['margin_sd']:.2f} / total sd {R['checkpoint_baseline_sd']['media_2h']['total_sd']:.2f} (n {R['checkpoint_baseline_sd']['media_2h']['n']}).")
w(f"* Coverage: checkpoints available {R['coverage']['checkpoints_ok']} of 141; Kalshi at-forecast quotes {R['coverage']['kalshi_at_forecast']}, closing {R['coverage']['kalshi_closing']} (age at forecast p50/p90/max {R['coverage']['kalshi_age_min_at_forecast']} minutes); game classes {R['coverage']['game_class']}; games without a PIT Elo (dropped by the box filter): {R.get('games_without_elo_baseline')}.\n")
w(f"## 1. Pregame checkpoint (matched on M1, M5, Elo and a Kalshi at-forecast mid: n = {R['pregame']['matched_n']})")
cols = ["n", "log_loss", "brier", "margin_MAE", "margin_CRPS", "margin_cov90", "total_MAE", "total_CRPS", "total_cov90"]
w("| arm | " + " | ".join(cols) + " |\n|---|" + "---|" * len(cols))
for k, m in R["pregame"]["matched"].items(): w(row(k, m, cols))
w("\nPaired log-loss differences (arm minus reference, negative = arm better, game bootstrap):")
w("| pair | mean diff | 95% CI | n |\n|---|---|---|---|")
for k, v in R["paired"].items():
    if k.startswith("pregame"): w(f"| {k} | {v['mean_diff']:+.4f} | [{v['ci95'][0]:+.3f}, {v['ci95'][1]:+.3f}] | {v['n']} |")
w("\nIndependent SM on its **full** pregame sample (all 141 where it forecast):")
w("| arm | n | log loss | Brier | margin MAE | total MAE |\n|---|---|---|---|---|---|")
for k, m in R["pregame"]["full_sample"].items(): w(row(k, m, ["n", "log_loss", "brier", "margin_MAE", "total_MAE"]))
for ck, title in (("halftime", "2. Halftime checkpoint"), ("media_2h", "3. First observed second-half media timeout checkpoint")):
    c = R["checkpoints"][ck]
    w(f"\n## {title} (matched on baseline + M5xL2 + M1xL2: n = {c['matched_n']})")
    cols = ["n", "log_loss", "brier", "margin_MAE", "margin_CRPS", "margin_cov90", "margin_w90", "total_MAE", "total_CRPS", "total_cov90"]
    w("| arm | " + " | ".join(cols) + " |\n|---|" + "---|" * len(cols))
    for k, m in c["arms"].items(): w(row(k, m, cols))
    w("\nPaired log-loss differences (negative = arm better):")
    w("| pair | mean diff | 95% CI |\n|---|---|---|")
    for k, v in R["paired"].items():
        if k.startswith(ck) and ("M5x" in k or k.startswith(ck + " M1xL2")): w(f"| {k} | {v['mean_diff']:+.4f} | [{v['ci95'][0]:+.3f}, {v['ci95'][1]:+.3f}] |")
w("\n## 4. Breakdowns (primary live arm M5xL2; paired log loss vs ELO-state baseline and vs M5 pregame carried forward; negative = M5xL2 better; n shown; margin MAE of M5xL2)")
for ck in ("halftime", "media_2h"):
    w(f"\n### {ck}")
    w("| dimension | level | n | M5xL2 LL | baseline LL | pregame-carried LL | M5xL2 - baseline | M5xL2 - pregame | margin MAE |\n|---|---|---|---|---|---|---|---|---|")
    for dim, d in R["breakdowns"][ck].items():
        for lab, v in d.items(): w(f"| {dim} | {lab} | {v['n']} | {v['M5xL2_LL']:.3f} | {v['baseline_LL']:.3f} | {v['M5_pregame_carried_LL']:.3f} | {v['M5xL2_minus_baseline']:+.3f} | {v['M5xL2_minus_pregame']:+.3f} | {v['M5xL2_margin_MAE']:.2f} |")
w("\nPregame breakdowns on the 114-game Kalshi-matched set (conference vs cross, venue, mismatch, roster continuity, input coverage, market freshness, season part): see `VALIDATION.md` (earlier, pregame-only); in this batch the Kalshi-matched games are D-I vs D-I and recent, so conference / non-D-I / stale-quote cells have n too small to report (rolled into the tables above where they exist).")
w("\n## 5. Ablation on the same games (halftime matched set)")
w("| step | n | log loss | Brier | paired vs reference |\n|---|---|---|---|---|")
for k, v in R["ablation"].items():
    if isinstance(v, str): w(f"| {k} | | | | {v} |"); continue
    ref = v.get("vs_step1") or v.get("vs_step2 (pregame M5 carried)"); w(f"| {k} | {v['n']} | {v['log_loss']:.4f} | {v['brier']:.4f} | " + (f"{ref['mean_diff']:+.4f} [{ref['ci95'][0]:+.3f}, {ref['ci95'][1]:+.3f}]" if ref else "") + " |")
open(Path(__file__).resolve().parents[3] / "docs/SM_V1_VALIDATION_REPORT.md", "w").write("\n".join(out) + "\n")
