"""Generate docs/MACHINE_READINESS_REPORT.md — the authoritative final engineering report (pre-MACHINE mandate section 30,
structure A–L) — from persisted evidence only: state/readiness/*.json, the acceptance manifest, the status computation
and the git state. Narrative sentences are static and reviewed against the code; every number is read from a file.
Run inside the API (POST /api/readiness/run/report) or offline: STRYKE_DATA=... .venv/bin/python -m stryke.readiness.report"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

from .. import config
from . import manifest as MF
from . import status as ST

DOCS = Path(__file__).resolve().parents[3] / "docs"
OUT = config.STATE / "readiness"


def f(x, d=3):
    try:
        return "—" if x is None else f"{float(x):.{d}f}"
    except (TypeError, ValueError):
        return str(x)


def pc(x, d=1):
    try:
        return "—" if x is None else f"{100 * float(x):.{d}f}%"
    except (TypeError, ValueError):
        return "—"


def ci(x, d=3):
    if not x or x.get("mean") is None:
        return "—"
    return f"{f(x['mean'], d)} [{f(x.get('lo'), d)}, {f(x.get('hi'), d)}]"


def _git(args):
    try:
        return subprocess.run(["git"] + args, capture_output=True, text=True, cwd=str(DOCS.parent), timeout=30).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def _load(name):
    p = OUT / name
    try:
        return json.loads(p.read_text()) if p.exists() else None
    except ValueError:
        return None


def main(out: str | None = None) -> str:
    E = ST.evidence(); st = ST.compute(); man = MF.build()
    g = {x["id"]: x for x in st["gates"]}
    L: list[str] = []
    A = L.append
    A("# STRYKE pre-MACHINE readiness — final engineering report\n")
    A(f"Generated {dt.datetime.now(dt.timezone.utc).isoformat(timespec='minutes')} by `stryke.readiness.report` from `{OUT}`; branch `{_git(['rev-parse', '--abbrev-ref', 'HEAD'])}`, HEAD `{_git(['rev-parse', '--short', 'HEAD'])}` at generation time (the commit that adds this report is reported by the session). Machine-readable twin: `state/readiness/readiness_manifest.json` (`GET /api/readiness/manifest`). Vocabulary, never collapsed: **Implemented** (code runs on real data) · **Validated** (beats a stated baseline on chronologically later held-out data with a game-clustered CI) · **Calibrated** (per-bucket reliability within sampling error) · **Experimentally promising** · **Incomplete** · **Blocked**.\n")
    A("## Readiness decision (summary)\n")
    A("| category | status | reason |\n|---|---|---|")
    for cid, c in (st.get("categories") or {}).items():
        why = c.get("reason") or ("; ".join(f"{x['id']}: {x['evidence'][:160]}" for x in c.get("failing_gates", [])) or "; ".join(x[:160] for x in (c.get("limitations") or [])[:3]) or "all gates pass")
        A(f"| {c['name']} | **{c['status']}** | {why} |")
    A("")

    # ------------------------------------------------------------------ A
    A("## A. Implementation inventory\n")
    A(f"- Branch `{_git(['rev-parse', '--abbrev-ref', 'HEAD'])}`; STRYKE history: " + "; ".join(_git(["log", "--oneline", "-12", "--", "stryke"]).splitlines()) + ".")
    A("- Implemented in this phase (packages): `q2/` — store (EvaluationAccess label guard), paths, labels (1.1: first passage, multiscale), features (point-in-time Q2 12:00 frame), enrich (rotation + bundle families, offline read-only workers), assimilation, transitions, kernel (joint competing-risks event kernel with semi-Markov timing), latent (dependence tests), state (continuous in-Q2 state), benchmarks (M1–M7, Q1 ladder, ρ=0 variant, phases), context (Q2PredictionContext 1.1), wp (win-probability preparation); `readiness/` — coverage, reconstruction, contamination, features_audit, ablation, rotation_eval, rotation_openers, dependence, early_season, inq2, live, parity, enrichment_probe, acceptance, criteria, status, manifest, report; `availability/targets.py`; `metrics/scope.py` quality levels; `rotation/model.py` remaining probability mass + opener mixture hook; API `/api/readiness/*`, `/api/q2/*`; frontend `Readiness.tsx`, `ReadinessExtra.tsx`, player **Q2 12:00** tab; docs `docs/machine_readiness/` (33 files).")
    A("- Schema additions (DuckDB, additive): `game_quality`, `q2_path_events`, `q2_path_summary`, `q2_path_labels`, `q2_features`, `q2_forecasts`, `q2_evaluation`, `wp_states`, `wp_labels`. Model artifacts: retrained rotation models (11, same split dates; registry rebuilt), `models/availability/targets_<season>.json`.")
    t = E.get("tests")
    A(f"- Tests: {('`' + t['summary_line'] + '` (' + t['ran_at'] + ')') if t else 'no persisted run'}.\n")

    # ------------------------------------------------------------------ B
    A("## B. Dataset quality\n")
    cov = E.get("coverage"); rq = E.get("reconstruction")
    if cov:
        A("| season | comp | expected | final | gap | PBP ok | box ok | lineups ok | score ok | ESPN | strict | recon | quarantined |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for r in cov["rows"]:
            A(f"| {r['season']} | {r['stype']} | {r['expected_completed'] or '—'} | {r['final']} | {r['coverage_gap'] if r['coverage_gap'] is not None else '—'} | {r['pbp_complete']} | {r['box_complete']} | {r['lineups_valid']} | {r['score_reconciled']} | {r['espn_sourced']} | {r['eligible_strict']} | {r['eligible_reconstructed']} | {r['quarantined']} |")
        A("")
    if rq:
        A(f"Reconstruction audit: {rq['n_games']} games, {rq['n_quarantined']} quarantined ({rq['quarantine_reasons']}); tolerances {rq['tolerances']}.\n")
    ds = _load("q2_dataset_counts.json")
    try:
        from ..q2 import store as QS
        c = QS.counts()
        A(f"Q2 research tables: {c}.\n")
    except Exception:  # noqa: BLE001
        pass
    A("Injury source: official NBA injury-report PDFs from 2019-11 (Tier B, slot publication time); 2015-16 → 2018-19 Tier C. Replay tiers per game in the acceptance records; no mode is certified zero-leakage.\n")
    ct = E.get("contamination")
    if ct:
        A("Contamination repair (features-1.1.0) — relative change of player features when quarantined games are excluded (sample players with the most quarantined minutes):\n")
        A("| season | quarantined share | css | oei | fgi | orrp | csmr | sdd FGA |\n|---|---|---|---|---|---|---|---|")
        for s, v in ct["seasons"].items():
            a = v["aggregate"]
            A(f"| {s} | {pc(v['quarantined_share_of_games'])} | " + " | ".join(f"{pc((a.get(k) or {}).get('mean_rel_change'))} (max {pc((a.get(k) or {}).get('max_rel_change'))})" for k in ("css", "oei", "fgi", "orrp", "csmr", "sdd_n_fga")) + " |")
        shares = sorted(b["quarantined_share"] for b in ct.get("bundles", []) if b.get("quarantined_share") is not None)
        if shares:
            A(f"\n{len(shares)} cutoff bundles fitted before the repair: median {pc(shares[len(shares) // 2])} of their training games are now quarantined (max {pc(shares[-1])}); future fits exclude them, existing bundles keep their training data and carry this share.\n")

    # ------------------------------------------------------------------ C
    A("## C. Advanced features (26-entry registry)\n")
    fa = E.get("features")
    if fa:
        A(f"{fa['computed_on_sample']}/{fa['n_features']} compute on the sample; {fa['with_eff_n']} expose effective n / exposure; {fa['with_uncertainty']} expose an interval; {fa['with_quality_flag']} carry a quality flag; {fa['validated_out_of_sample']} have a held-out task; descriptive research only: {', '.join(fa['descriptive_only'])}.\n")
        A("| # | feature | family | computes | uncertainty | eff n | quality | held-out task | class |\n|---|---|---|---|---|---|---|---|---|")
        for r in fa["rows"]:
            cls = "Validated (task)" if r["validated_out_of_sample"] and r["computed_on_sample"] else ("Descriptive research" if r["computed_on_sample"] else "Incomplete")
            A(f"| {r['n']} | {r['name']} (`{r['id']}`) | {r['family']} | {'✓' if r['computed_on_sample'] else (r['sample_reason'] or '✗')} | {'✓' if r['uncertainty_field'] else '—'} | {'✓' if r['eff_n_field'] else '—'} | {'✓' if r['quality_flag'] else '—'} | {r['validation_task']} | {cls} |")
        A("")
    A("Whether a family improves forecasts is decided by section G (ablations), not by its presence in the registry.\n")

    # ------------------------------------------------------------------ D
    A("## D. Rotation models\n")
    rot = E.get("rotation")
    if rot and rot.get("seasons"):
        A("| season | team-games | participation Brier | top-1 model / Q1-rule / last-10 | top-3 / top-5 | joint log loss model / Q1-rule | minutes MAE | cov80 | occupancy err min | return-to-court Brier | exits pred / real |\n|---|---|---|---|---|---|---|---|---|---|---|")
        for s, v in sorted(rot["seasons"].items()):
            if not v.get("participation"):
                continue
            oj = v["opener_joint"]
            A(f"| {s} | {v['n_team_games']} | {f(v['participation']['brier']['mean'], 4)} | {f(oj['model']['top1']['mean'])} / {f(oj['q1_rule']['top1']['mean'])} / {f(oj['last10']['top1']['mean'])} | {f(oj['model']['top3']['mean'])} / {f(oj['model']['top5']['mean'])} | {f(oj['model']['logloss']['mean'])} / {f(oj['q1_rule']['logloss']['mean'])} | {f(v['minutes']['mae']['mean'], 2)} | {f(v['minutes']['cov80']['mean'])} | {f(v['occupancy']['abs_err_minutes_per_team']['mean'], 1)} | {f((v['return_to_court']['brier'] or {}).get('mean'))} | {int(v['substitution_hazard']['total_predicted_exits'])} / {v['substitution_hazard']['total_realised_exits']} |")
        A(f"\nPooled: {json.dumps(rot.get('pooled'))}\n")
    ro = E.get("openers")
    if ro:
        A("Opening-five investigation — continuity (share of Q2 openers equal to the Q1-buzzer five, all games): " + ", ".join(f"{s} {pc(v['share_q2_opener_equals_q1_buzzer_five'])}" for s, v in sorted(ro["continuity"].items())) + f". Decision on the Q1-rule mixture: {(ro.get('decision') or {}).get('reason', '—')}. Joint opening-five outputs now expose `remaining_probability_mass` and a documented sampler for it.\n")
    av = E.get("av_targets")
    if av:
        A("Target-specific availability (Brier fitted vs legacy fixed multipliers, held-out season):\n")
        A("| season | active | appears game | appears Q1 | enters Q2 \\| not Q1 | active \\| not Q1 |\n|---|---|---|---|---|---|")
        for s, v in av["seasons"].items():
            ev = v["evaluation"]
            A(f"| {s} | " + " | ".join(f"{f(ev[k]['brier_fitted'], 4)} / {f(ev[k]['brier_legacy_multipliers'], 4)}" if k in ev else "—" for k in ("active", "appears_game", "appears_q1", "enters_q2_not_q1", "active_not_q1")) + " |")
        A("\nThe fitted `P(active | not in Q1, status, played rate)` replaced the fixed multipliers as the group-C eligibility prior (snapshot-1.1.0); rotation models were retrained with it.\n")

    # ------------------------------------------------------------------ E
    A("## E. Event models\n")
    kr = E.get("kernel")
    if kr:
        A("| season | test events | anomalies | selection (depth, α) | joint log score indep. / league phase / selected | Δ selected vs league [CI] | class log loss | timing CRPS s | timing MAE s | PIT deciles |\n|---|---|---|---|---|---|---|---|---|---|")
        for s, v in kr["seasons"].items():
            if v.get("unsupported"):
                A(f"| {s} | — | — | — | {v.get('reason')} | | | | | |"); continue
            sc = v["scores"]
            A(f"| {s} | {v['n_test']} | {pc(v['audit_test']['anomaly_rate'], 2)} | {(v.get('selection') or {}).get('choice')} | {f(sc['independent_phase']['joint_logscore']['mean'])} / {f(sc['league_phase']['joint_logscore']['mean'])} / {f(sc['selected']['joint_logscore']['mean'])} | {ci(v['joint_delta_vs_league_phase'].get('selected'), 4)} | {f(sc['selected']['class_logloss']['mean'])} | {f(sc['selected']['timing_crps_s']['mean'], 2)} | {f(sc['selected']['timing_mae_median_s']['mean'], 2)} | {' '.join(str(x) for x in (sc['selected']['timing_pit_hist'] or []))} |")
        last = [v for v in kr["seasons"].values() if not v.get("unsupported")][-1:]
        if last:
            v = last[0]
            A(f"\nTeam effect (online, shrunk): Δ vs no team effect = {f(v['scores']['full_backoff_team_online']['joint_logscore']['mean'] - v['scores']['full_backoff']['joint_logscore']['mean'], 5)} nats (latest season). Possession duration (life table): " + "; ".join(f"{k} log loss {f((x.get('logloss') or {}).get('mean'))}, MAE {f((x.get('mae_median_s') or {}).get('mean'), 2)} s" for k, x in v["durations"]["possession_duration"].items()) + ". Time between a team's scores: " + "; ".join(f"{k} log loss {f((x.get('logloss') or {}).get('mean'))}" for k, x in v["durations"]["time_between_team_scores"].items()) + ".\n")
    ab = E.get("ablation_events")
    if ab:
        A("Conditional event models vs baselines A–E (held-out games after a chronological split; Δ log loss vs league prior A, CI excluding 0 marked ✓):\n")
        A("| season | task | n | A | D (player+lineup) | E (STRYKE) | Δ E vs A |\n|---|---|---|---|---|---|---|")
        for s, r in sorted(ab.items()):
            for t_, v in r["tasks"].items():
                k = "logloss" if v["models"]["A"].get("logloss") is not None else "mae_median_forecast"
                de = v["delta_vs_A"].get("E")
                A(f"| {s} | {t_} | {v['n']} | {f(v['models']['A'].get(k))} | {f(v['models'].get('D', {}).get(k))} | {f(v['models'].get('E', {}).get(k))} | {ci(de, 4)}{' ✓' if de and de.get('better') else ''} |")
        A("")
    trn = E.get("transitions")
    if trn:
        A("Q2 empirical mixes (held-out log loss model / uniform / previous season): " + "; ".join(f"{s}: " + ", ".join(f"{t_} {f(v['tasks'][t_]['logloss']['model'])}/{f(v['tasks'][t_]['logloss']['uniform'])}/{f(v['tasks'][t_]['logloss']['prev_season'])}" for t_ in v["tasks"]) for s, v in sorted(trn["seasons"].items()) if not v.get("unsupported")) + ".\n")

    # ------------------------------------------------------------------ F
    A("## F. Q2 scoring models (M1–M7)\n")
    b = E.get("benchmarks")
    if b:
        A(f"Walk-forward run `{b['run_id']}` ({b['version']}): every model trained on earlier seasons only, λ fixed; test seasons {', '.join(b['seasons'])}.\n")
        A("| model | n | MAE margin | MAE total | CRPS margin | CRPS total | log score | cov80 margin | cov80 total | Brier P(home wins Q2) | Δ CRPS margin vs M1 | Δ CRPS margin vs M5 |\n|---|---|---|---|---|---|---|---|---|---|---|---|")
        for m, a in b["pooled"].items():
            d1 = (b.get("pooled_improvement_vs_M1") or {}).get(m, {}).get("crps_margin"); d5 = (b.get("pooled_improvement_vs_M5") or {}).get(m, {}).get("crps_margin")
            A(f"| {m} | {(a.get('ae_margin') or {}).get('n')} | {f((a.get('ae_margin') or {}).get('mean'), 3)} | {f((a.get('ae_total') or {}).get('mean'), 3)} | {f((a.get('crps_margin') or {}).get('mean'))} | {f((a.get('crps_total') or {}).get('mean'))} | {f((a.get('logscore') or {}).get('mean'))} | {pc((a.get('cov80_margin') or {}).get('mean'))} | {pc((a.get('cov80_total') or {}).get('mean'))} | {f((a.get('brier_home_wins') or {}).get('mean'), 4)} | {ci(d1, 4)} | {ci(d5, 4)} |")
        A("\nPer season (CRPS margin): " + "; ".join(f"{s}: " + ", ".join(f"{m} {f(v['models'][m]['overall']['crps_margin']['mean'])}" for m in v["models"] if m in ("M1_league", "M5_q1", "M6_lineup_injury", "M7_full")) for s, v in b["seasons"].items()) + ".\n")
        if b.get("pooled_by_phase"):
            A("By season phase (CRPS margin; n): " + "; ".join(f"{m}: " + ", ".join(f"{ph.replace('games_', '')} {f((v or {}).get('crps_margin', {}).get('mean') if isinstance((v or {}).get('crps_margin'), dict) else None)} ({(v or {}).get('n')})" for ph, v in b["pooled_by_phase"][m].items()) for m in ("M5_q1", "M7_full") if m in b["pooled_by_phase"]) + ".\n")
    A(f"Production Q2 scoring benchmark: {g.get('m6_m7_population', {}).get('evidence', '—')}.\n")
    es = E.get("early")
    if es:
        A("Ten-game launch regime (games on or after the date every team has 10 games):\n")
        A("| protocol / model | CRPS margin | CRPS total | cov80 margin | cov80 total | 10-15 | 16-30 | 31-50 | 51+ |\n|---|---|---|---|---|---|---|---|---|")
        for k, v in es["pooled"].items():
            A(f"| {k} | {f((v['all'].get('crps_margin') or {}).get('mean'))} | {f((v['all'].get('crps_total') or {}).get('mean'))} | {pc((v['all'].get('cov80_margin') or {}).get('mean'))} | {pc((v['all'].get('cov80_total') or {}).get('mean'))} | " + " | ".join(f"{f(v['by_phase'][p].get('crps_margin'))} ({v['by_phase'][p]['n']})" for p in ("games_10_15", "games_16_30", "games_31_50", "games_51_plus")) + " |")
        A("\nLaunch dates: " + ", ".join(f"{s} {v.get('launch_date') or v.get('reason')}" for s, v in es["seasons"].items()) + ". Monthly refit vs cross-season: " + ", ".join(f"{m} {ci(d['crps_margin'], 4)}" for m, d in (es.get("pooled_refit_vs_cross") or {}).items()) + ".\n")
    asm = E.get("assimilation")
    if asm:
        A(f"Q1 assimilation (team, train {', '.join(asm['train_seasons'])} → test {', '.join(asm['test_seasons'])}): prior MAE {f(asm['team_eval']['ae_prior']['mean'])} → posterior {f(asm['team_eval']['ae_post']['mean'])}, naive Q2 = Q1 {f(asm['team_eval']['ae_naive_q1']['mean'])}; Δ {ci(asm['team_eval']['post_minus_prior_mae'])}; Q1 scoring persistence slope {f(asm['team']['q1_scoring_persistence_slope'])}. Player share k = {asm['player']['k']}: {asm['player_eval']['verdict']}. The ladder pregame → +score → +Q1 box → full assimilation → +rotations → +advanced is M4 → M4b → M4c → M5 → M6 → M7 in the table above.\n")

    # ------------------------------------------------------------------ G
    A("## G. Feature ablations\n")
    aq = E.get("ablation_q2")
    if aq and aq.get("families"):
        A(f"Family ablation of {aq['base_model']} on {aq['n_games']} games (Δ when the family is removed; positive = the family adds value; game-clustered CI):\n")
        A("| family removed | Δ CRPS margin | Δ CRPS total | Δ MAE margin | Δ log score |\n|---|---|---|---|---|")
        for fam, v in aq["families"].items():
            d = v["removed_delta"]
            A(f"| {fam} | {ci(d['crps_margin'], 4)} | {ci(d['crps_total'], 4)} | {ci(d['ae_margin'], 4)} | {ci(d['logscore'], 4)} |")
        A(f"\n{aq['base_model']} vs M5: {ci((aq.get('base_vs_M5') or {}).get('crps_margin'), 4)} (CRPS margin); vs M4: {ci((aq.get('base_vs_M4') or {}).get('crps_margin'), 4)}.\n")
    else:
        A("Q2 family ablation not available.\n")

    # ------------------------------------------------------------------ H
    A("## H. Path-fidelity readiness\n")
    lt = E.get("latent")
    try:
        from ..q2 import labels as QL, store as QS
        acc = QS.labels_access("final report: descriptive label distribution")
        dsum = QL.distribution_summary(acc)
        A(f"Q2 path labels ({QL.LABEL_VERSION}) over {dsum.get('n')} quality-ok games: Q2 total mean {f((dsum.get('q2_total') or {}).get('mean'), 1)} (sd {f((dsum.get('q2_total') or {}).get('sd'), 1)}); margin-change sd {f((dsum.get('q2_margin_change') or {}).get('sd'), 1)}; P(no lead change) {pc((dsum.get('lead_changes') or {}).get('p_zero'))}; P(largest run ≥ 8) {pc((dsum.get('largest_run') or {}).get('p_ge_8'))}; P(path visits both +5 and −5) {pc((dsum.get('excursion') or {}).get('p_both_sides_ge5'))}; threshold hit rates {json.dumps({k: round(v, 3) for k, v in (dsum.get('threshold_hit_rate') or {}).items()})}.\n")
    except Exception as e:  # noqa: BLE001
        A(f"Label summary unavailable ({type(e).__name__}).\n")
    if lt:
        A("Dependence: overdispersion (latent game effect better?) " + ", ".join(f"{s} {v['latent_minus_independent']['latent_better']} (dispersion ratio {f(v['dispersion_ratio_train'])})" for s, v in lt["overdispersion"].items()) + "; serial dependence beyond origin " + ", ".join(f"{s} {ci(v['delta'], 5)}" for s, v in lt["serial"].items()) + ".")
        for name, d in lt["permutation"]["nulls"].items():
            A(f"\nPermutation null **{name}** ({lt['permutation']['n_games']} games): " + "; ".join(f"{k} observed {f(v['observed_mean'], 2)} vs null {f(v['null_mean'], 2)} ({v['reading']})" for k, v in d.items()) + ".")
        A("")
    dep = E.get("dependence")
    if dep:
        A("Dependence checks: " + "; ".join(f"{k} {f(v.get('corr', v.get('excess_share_variance_across_lineups')))} [{f(v.get('lo'))}, {f(v.get('hi'))}]" for k, v in dep["checks"].items() if v.get("lo") is not None) + ".\n")
    iq = E.get("inq2")
    if iq and iq.get("bands") and not iq["bands"].get("unsupported"):
        bd = iq["bands"]
        A(f"Multiscale bands: pointwise 80% coverage by minute {[round(x, 3) for x in bd['pointwise_cov80_by_minute']]}; whole-path coverage of those pointwise bands {pc(bd['simultaneous_coverage_of_pointwise_80_bands'])}; calibrated simultaneous multiplier k = {f(bd['simultaneous_multiplier_k'], 2)} → {pc(bd['simultaneous_coverage_with_k'])} whole-path coverage on the test seasons.\n")
    if iq and iq.get("horizons") and not iq["horizons"].get("unsupported"):
        A("Continuous in-Q2 updating (scaled frozen M5 vs naive league rate, CRPS margin): " + "; ".join(f"{k} {f(v['scaled_frozen_M5']['crps_margin'])} vs {f(v['naive_league_rate']['crps_margin'])} (stale {f(v['stale_by_s_mean'], 1)} s)" for k, v in iq["horizons"]["horizons"].items()) + f"; leakage: {iq['horizons']['leakage']}.")
        if iq.get("latency"):
            A(" Latency sensitivity: " + "; ".join(f"{L_}s → score differs {pc(v['share_score_differs'])}, lineups {pc(v['share_lineup_differs'])}" for L_, v in iq["latency"]["by_latency_s"].items()) + ".\n")

    # ------------------------------------------------------------------ I
    A("## I. Historical integrity\n")
    A(f"- Leakage: {g.get('no_leakage', {}).get('evidence', '—')}. Attacks: docs/machine_readiness/13 (future Q2 substitutions, minutes, halftime scores, injuries, starters, rosters, statistics, season aggregates, future-fitted models / preprocessing, retrospective participant lists, later revisions, Oracle mode, label joins, later-season calibration maps).")
    A(f"- Cutoff enforcement: {g.get('cutoff_enforcement', {}).get('evidence', '—')}; in-Q2: {g.get('inq2_updating', {}).get('evidence', '—')}.")
    A("- Replay tiers: A (receipt times, live only), B (2019-20+ injury reports by publication time, Q1 by feed wallclock + 45 s), C (2015-19 reconstructed availability); the 45 s latency is an assumption with sensitivity analysis, not a measured delay.")
    par = E.get("parity")
    A(f"- Live/replay parity: {json.dumps(par['summary']) if par else 'not run'} (recorded streams synthetic until 2026-27 archives exist).\n")

    # ------------------------------------------------------------------ J
    A("## J. Operational readiness\n")
    lv = E.get("live")
    if lv:
        A(f"Live audit {lv['checked_at']}: {lv['verdict']}. Capabilities: " + "; ".join(f"{c['input']} = {c['status']}" for c in lv["capabilities"]) + f". Staleness: last archive receipt {lv['staleness']['last_archive_rx']}. 2026-27: regular season starts {lv['season_2026_27']['regular_season_starts']}; validation games so far {lv['season_2026_27']['regular_season_validation_games']}.\n")
    pr = E.get("probe")
    if pr:
        A(f"Optional NBA Stats enrichment: {pr['verdict']}.\n")

    # ------------------------------------------------------------------ K
    A("## K. MACHINE interfaces\n")
    A("- `GET /api/q2/context/{gid}` → Q2PredictionContext q2-context/1.1.0 (typed schema, forbidden future fields, normalisation, exact fives, minutes = 60, oracle rejection, cutoff consistency, snapshot hash); validator `POST /api/q2/context/validate`; schema `/api/q2/context/schema`.")
    A("- `GET /api/q2/kernel/{gid}` → joint P(next class, elapsed game clock | state) with sampling instructions; `GET /api/q2/transitions/{gid}` → bundle chains (shooter → zone → make) + Q2 empirical mixes with Dirichlet concentrations; `GET /api/q2/state/{gid}?clock_s=&latency_s=` → point-in-time in-Q2 state.")
    A("- Uncertainty propagation and coherent sampling: docs/machine_readiness/26. Win-probability data contract: docs/machine_readiness/33.\n")

    # ------------------------------------------------------------------ L
    A("## L. Final readiness decision\n")
    for cid, c in (st.get("categories") or {}).items():
        A(f"### {c['name']}: **{c['status']}**\n")
        if c.get("reason"):
            A(c["reason"] + "\n")
        for x in c.get("failing_gates", []):
            A(f"- {x['id']} — {x['status']}: {x['evidence']}")
        for x in (c.get("limitations") or []):
            A(f"- limitation: {x}")
        A("")
    A("Gate table:\n\n| gate | group | status | evidence |\n|---|---|---|---|")
    for x in st["gates"]:
        A(f"| {x['name']} | {x['group']} | {x['status']} | {x['evidence'][:300]} |")
    A("\nSection classification (manifest):\n\n| section | class | evidence |\n|---|---|---|")
    for k, v in man["classification"].items():
        A(f"| {k} | {v['class']} | {v['evidence']} |")
    A("\nNot implemented by design: the Monte Carlo path simulator, first-passage / TP-SL optimisation, trade recommendations, Kalshi order logic.\n")
    xc = config.STATE / "pre_machine"
    files = sorted(xc.glob("*.json")) if xc.exists() else []
    A("## Independent cross-check (not used by any gate)\n")
    if files:
        A("A second session re-implemented several analyses independently (parametric competing-risks timing logit, branch models, dependence, bands, first passage, early season, latency, probe) on a read-only copy of the store. Its evidence files are listed for comparison; they do not drive the readiness statuses above:\n")
        for p_ in files:
            A(f"- `state/pre_machine/{p_.name}` ({p_.stat().st_size} bytes, modified {dt.datetime.fromtimestamp(p_.stat().st_mtime, dt.timezone.utc).isoformat(timespec='minutes')})")
        A("")
    else:
        A("None present.\n")
    text = "\n".join(L)
    if out:
        Path(out).write_text(text)
    return text


if __name__ == "__main__":
    print(main(sys.argv[1] if len(sys.argv) > 1 else str(DOCS / "MACHINE_READINESS_REPORT.md"))[:2000])
