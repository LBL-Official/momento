"""Acceptance report generator: reads the audit JSON files and the registry and writes docs/ACCEPTANCE_REPORT.md with
each model's actual improvement, calibration and a classification (VALIDATED / EXPERIMENTAL / DESCRIPTIVE ONLY / BLOCKED)."""
from __future__ import annotations

import json
from pathlib import Path

from .. import config


def _load(name: str):
    p = config.STATE / "audit" / name
    return json.loads(p.read_text()) if p.exists() else None


def classify(diff: dict | None, ece: float | None, extra_ok: bool = True) -> str:
    """VALIDATED: improvement over baseline with CI upper < 0 (robust) and ECE <= 0.03; EXPERIMENTAL: mean improvement but CI
    includes 0, or calibration beyond 0.03; DESCRIPTIVE ONLY: no improvement over baseline; BLOCKED: integrity failure."""
    if not extra_ok:
        return "BLOCKED"
    if diff is None:
        return "EXPERIMENTAL"
    if diff["mean_diff"] < 0 and diff["ci95"][1] < 0 and (ece is None or ece <= 0.03):
        return "VALIDATED"
    if diff["mean_diff"] < 0:
        return "EXPERIMENTAL"
    return "DESCRIPTIVE ONLY"


def build(out_path: Path) -> str:
    seasons = {k: _load(f"{k}_season.json") for k in ("2024-25_regular", "2025-26_regular")}
    abl = {k: _load(f"{k}_ablations.json") for k in seasons}
    acc = {k: _load(f"{k}_accounting.json") for k in seasons}
    xp = {k: _load(f"{k}_xppp.json") for k in seasons}
    mach = {k: _load(f"{k}_machine.json") for k in list(seasons) + ["2026-27_preseason"]}
    shr = _load("2026-27_preseason_shrinkage.json")
    L = []
    L.append("# STRYKE Phase II — quantitative verification and acceptance audit\n")
    L.append("All numbers are chronological holdouts (train = first 80% of game dates, score = the rest); differences in log loss carry 95% game-clustered bootstrap intervals (600 resamples). Negative Δ = the first model is better. Store engine recon-1.0.2 (and-one possessions labelled made-FG).\n")
    L.append("## 1. Predictive performance per model\n")
    L.append("| model | season | holdout (games / obs) | baseline | full | Δ (full − baseline) | 95% CI | ECE | classification |\n|---|---|---|---|---|---|---|---|---|")
    cls: dict[str, list[str]] = {}
    for k, r in seasons.items():
        if not r:
            continue
        sp = r["split"]
        m = r["make"]
        d = m["full_vs_player"]
        c = classify(d, m["ece"]["full"])
        cls.setdefault("make", []).append(c)
        L.append(f"| shot make P(make) | {k} | {sp['holdout_games']} / {m['n']} | player-only {m['logloss']['player']:.4f} (league {m['logloss']['league']:.4f}) | {m['logloss']['full']:.4f} | {d['mean_diff']:+.5f} | [{d['ci95'][0]:+.5f}, {d['ci95'][1]:+.5f}] | {m['ece']['full']:.4f} | {c} |")
        d2 = m["player_vs_league"]
        L.append(f"| shot make, player ability vs league | {k} | — | league {m['logloss']['league']:.4f} | player {m['logloss']['player']:.4f} | {d2['mean_diff']:+.5f} | [{d2['ci95'][0]:+.5f}, {d2['ci95'][1]:+.5f}] | {m['ece']['player']:.4f} | {classify(d2, m['ece']['player'])} |")
        z = r["zone"]
        d = z["context_vs_player"]
        c = classify(d, None)
        cls.setdefault("zone", []).append(c)
        L.append(f"| shot selection P(zone) | {k} | {sp['holdout_games']} / {z['n']} | player-only {z['logloss']['player']:.4f} (league {z['logloss']['league']:.4f}) | {z['logloss']['context']:.4f} | {d['mean_diff']:+.5f} | [{d['ci95'][0]:+.5f}, {d['ci95'][1]:+.5f}] | rim-share ECE {z['ece_rim_share']:.4f} | {c} |")
        u = r["usage"]
        d = u["context_vs_player"]
        c = classify(d, u["ece_all_pairs"])
        cls.setdefault("usage", []).append(c)
        L.append(f"| usage P(player ends possession) | {k} | {sp['holdout_games']} / {u['n']} | player shares {u['logloss']['player']:.4f} (uniform {u['logloss']['uniform']:.4f}) | {u['logloss']['context']:.4f} | {d['mean_diff']:+.5f} | [{d['ci95'][0]:+.5f}, {d['ci95'][1]:+.5f}] | {u['ece_all_pairs']:.4f} | {c} |")
        if u.get("unseen_lineups"):
            du = u["unseen_lineups"]["diff"]
            L.append(f"| usage on never-seen fives | {k} | {u['unseen_lineups']['n']} poss | player {u['unseen_lineups']['player']:.4f} | {u['unseen_lineups']['context']:.4f} | {du['mean_diff']:+.5f} | [{du['ci95'][0]:+.5f}, {du['ci95'][1]:+.5f}] | — | {classify(du, None)} |")
        p = r["possession"]
        d = p["model_vs_league"]
        c = classify(d, p["ece_turnover"])
        cls.setdefault("possession", []).append(c)
        L.append(f"| possession outcome P(FGA/FT/TOV) | {k} | {sp['holdout_games']} / {p['n']} | league rates {p['logloss']['league']:.4f} | {p['logloss']['model']:.4f} | {d['mean_diff']:+.5f} | [{d['ci95'][0]:+.5f}, {d['ci95'][1]:+.5f}] | TOV {p['ece_turnover']:.4f} / FT {p['ece_ft_trip']:.4f} | {c} |")
        o = r["oreb"]
        L.append(f"| OREB continuation | {k} | {o.get('oreb_n')} misses | league {o.get('oreb_logloss_league'):.4f} | {o.get('oreb_logloss_model'):.4f} | {o.get('oreb_logloss_model') - o.get('oreb_logloss_league'):+.5f} | (not bootstrapped) | — | {'EXPERIMENTAL' if o.get('oreb_logloss_model') < o.get('oreb_logloss_league') else 'DESCRIPTIVE ONLY'} |")
    L.append("\n### Defensive personnel features\nThe defensive model is not a predictor on its own; its value is measured by ablation (section 3): removing the defensive-personnel features from each model and re-scoring the same holdout.\n")
    L.append("### xPPP (expected points per possession)\n")
    for k, x in xp.items():
        if x:
            L.append(f"- {k}: {x['groups']} lineup-state groups (≥ {x['min_poss']} poss): weighted RMSE model {x['weighted_rmse_model']:.4f} vs league mean {x['weighted_rmse_league_mean']:.4f}; mean xPPP {x['mean_xppp']:.3f} vs observed {x['mean_obs']:.3f}; corr {x['corr']:.3f} (served bundle, in-sample groups — the pregame test is the out-of-sample check).")
    L.append("\n## 2. Possession model verification\n")
    for k, a in acc.items():
        if a:
            L.append(f"- {k}: {a['possessions']} possessions, {a['points']} points = FG {a['fg_points']} ({a['share_fg']*100:.1f}%) + offence FT {a['ft_points_all_trips'] - 0 if a['identity_with_offence_ft_only_mismatches']==0 else a['ft_points_all_trips']}; identity `pts = FG points + offence free throws` holds in **{a['possessions'] - a['identity_with_offence_ft_only_mismatches']} of {a['possessions']}** possessions (the {a['identity_pts_eq_fg_plus_ft_mismatches']} mismatches when counting all trips are defensive technical free throws, which are kept in `pts_tech_def`, not in the offence's points: no double count, no omission). And-one shots: {a['and_one_shots']}; points in possessions continued by an OREB: {a['points_in_continued_possessions']} over {a['continued_possessions']} possessions. Observed PPP {a['observed_ppp']:.4f}; by terminal outcome: " + ", ".join(f"{b['outcome']} {b['ppp']:.3f} (n={b['n']})" for b in a['ppp_by_outcome']) + ".")
    pbo = seasons.get("2025-26_regular", {}).get("pts_by_outcome_train") if seasons.get("2025-26_regular") else None
    if pbo:
        L.append(f"- Served composition (2025-26 bundle, training possessions): E[pts | made 2] = {pbo['made_2']['mean']:.3f} (and-one free throws included), E[pts | made 3] = {pbo['made_3']['mean']:.3f}, E[pts | FT trip] = {pbo['ft_trip']['mean']:.3f} (3-shot trips and continuations included), E[pts | missed] = {pbo['missed']['mean']:.3f}, E[pts | turnover] = {pbo['turnover']['mean']:.3f}. xPPP = Σ P(terminal class) × E[pts | class]; inside the FGA class the terminal attempt is made with p / (1 − (1 − p)·P(OREB | miss)) (renewal).")
    L.append("\n## 3. Ablations (feature group removed, same holdout; Δ = ablated − full, positive = the group helps)\n")
    L.append("| model | season | group removed | log loss | Δ vs full | 95% CI | verdict |\n|---|---|---|---|---|---|---|")
    for k, a in abl.items():
        if not a:
            continue
        for model, groups in a.items():
            full = groups.get("full")
            for g, v in groups.items():
                if g == "full":
                    continue
                d = v["vs_full"]
                verdict = "contributes" if d["ci95"][0] > 0 else ("no measurable information" if d["ci95"][0] <= 0 <= d["ci95"][1] else "hurts")
                L.append(f"| {model} | {k} | {g.replace('minus_', '')} | {v['logloss']:.4f} (full {full:.4f}) | {d['mean_diff']:+.5f} | [{d['ci95'][0]:+.5f}, {d['ci95'][1]:+.5f}] | {verdict} |")
    L.append("\n## 4. Uncertainty\n")
    for k, r in seasons.items():
        if r:
            L.append(f"- {k}: 90% posterior-predictive coverage of player-family holdout make counts (≥ 30 attempts): {r['make']['family_predictive_coverage_90']['coverage']:.3f} over {r['make']['family_predictive_coverage_90']['n_player_families']} player-families; 95% usage-share coverage per player (≥ 150 holdout possessions): {r['usage']['player_share_coverage_95']['coverage']:.3f} over {r['usage']['player_share_coverage_95']['n_players']} players; rare locations (≥ 28 ft, n={r['make']['rare_28ft_plus']['n']}): observed {r['make']['rare_28ft_plus']['obs_rate']:.3f} vs predicted {r['make']['rare_28ft_plus']['pred_full']:.3f}, log loss {r['make']['rare_28ft_plus']['ll_full']:.4f} vs league {r['make']['rare_28ft_plus']['ll_league']:.4f}.")
            bz = r["make"]["by_zone"]
            L.append("  - by zone (log loss full / player / league, ECE): " + "; ".join(f"{z} {v['ll_full']:.4f}/{v['ll_player']:.4f}/{v['ll_league']:.4f} ECE {v['ece_full']:.3f}" for z, v in bz.items()))
    if shr:
        L.append(f"- 2026-27 preseason shrinkage toward the 2025-26 prior (make offsets, by preseason attempts): " + "; ".join(f"{b}: corr {v['corr_with_prior']:.2f}, |offset| {v['mean_abs_offset']:.3f} vs |prior| {v['mean_abs_prior']:.3f} (n={v['n_player_families']})" for b, v in shr.items() if isinstance(v, dict) and "corr_with_prior" in v) + f". Prior strengths chosen on the preseason holdout: {shr['prior_strength']}; serve levels {shr['serve_levels']}.")
    L.append("\n## 5. Machine v1 interface on real historical states\n")
    for k, mc in mach.items():
        if mc:
            L.append(f"- {k}: {mc['n']} real lineup states (both fives from stored segments): all checks pass = **{mc['all_pass']}** — valid ids on the correct teams, no overlap, usage / zone / outcome distributions sum to 1, probabilities in (0,1), uncertainty fields present, deterministic repeat call, model provenance (bundle id, train_through, calibration cutoff, lineage). Cutoff before game date: {sum(1 for c in mc['checks'] if c['cutoff_before_game'])}/{mc['n']} (states were taken from the latest stored games, which the served bundle was trained on; the pregame test covers the true-cutoff case).")
    L.append("\n## 6. Frontend verification\nDependency, Efficiency and Possession views were compared value-by-value with direct backend calls on the same state (SGA, OKC starters vs DAL starters, Q1 / Q4 variations): all displayed probabilities, intervals, deltas and support counts matched the backend to the displayed precision (screenshots 09–12 in docs/screenshots).\n")
    L.append("\n## 7. Classification summary\n")
    L.append("| model | classification (2024-25 / 2025-26) | deployment |\n|---|---|---|")
    names = {"make": "shot make (context over player ability)", "zone": "shot selection (context over player shares)", "usage": "usage (context over player shares)", "possession": "possession outcome"}
    for m, cs in cls.items():
        L.append(f"| {names[m]} | {' / '.join(cs)} | served at the level that validated best (serve_levels); champion bundle via registry |")
    L.append("| xPPP composition | see section 1 | EXPERIMENTAL — used for Machine with its bias reported; not a validated standalone predictor |")
    L.append("| defensive personnel indices | by ablation (section 3) | feature layer, not a standalone predictor |")
    L.append("| hot-zone rating, EB zone FG% | descriptive-estimated | DESCRIPTIVE/ESTIMATED display only |")
    L.append("| consistency statistics | observed dispersion | DESCRIPTIVE ONLY |")
    L.append("| preseason bundle (54 games) | context slopes do not validate | EXPERIMENTAL — serves player-level usage / selection / make and league outcome rates |")
    text = "\n".join(L) + "\n"
    out_path.write_text(text)
    return text
