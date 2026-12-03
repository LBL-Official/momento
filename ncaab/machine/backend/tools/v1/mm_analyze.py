"""Scores the M5-M8 walk-forward predictions against FLAT / ELO / MARKET / M1 on the identity games; paired bootstrap + Holm. -> mm/results.json"""
from __future__ import annotations
import json, pickle, sys
import numpy as np, pandas as pd
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
import mm_common as C
from mm_common import S

PRED, META = pickle.load(open(C.OUT / "preds.pkl", "rb"))
m1 = pd.read_parquet(C.M1_EVAL).assign(game_id=lambda d: d.game_id.astype(str)).set_index("game_id")
h = C.hist.History(); G = h.by_gid
ids = [g for g in C.identity_gids() if g in G]
y = {g: float(G[g]["hs"] > G[g]["as"]) for g in ids}
PRED["M1"] = {g: {"p": float(m1.loc[g, "p_home"]), "margin": float(m1.loc[g, "m_margin"]), "total": float(m1.loc[g, "m_total"])} for g in ids}
MODELS = ["M5", "M6", "M7", "M8"]
res = {"split": S.SPLIT, "n_identity": len(ids), "coverage": {}, "scores": {}, "paired": {}, "holm": {}, "ablations": {}, "crps": {}, "notes": []}

def arr(model, gs, key="p"): return np.array([PRED[model][g][key] for g in gs])
def yy(gs): return np.array([y[g] for g in gs])
common = [g for g in ids if all(g in PRED[m] for m in MODELS + ["ELO", "FLAT"])]
mk = [g for g in common if g in PRED["MARKET"]]
res["common_n"] = len(common); res["common_market_n"] = len(mk)
for m in MODELS + ["M1", "ELO", "FLAT", "MARKET"]:
    own = [g for g in ids if g in PRED[m]]
    res["coverage"][m] = {"n": len(own), "of": len(ids), "missing_reason": "cold start (<3 prior 2026-27 games for a team) or AWAITING_DATA" if m in MODELS and len(own) < len(ids) else None}
    res["scores"][m] = {"own": S.summarize(arr(m, own), yy(own)), "common": S.summarize(arr(m, common), yy(common)) if m != "MARKET" else None,
                        "market_subset": S.summarize(arr(m, mk), yy(mk)) if mk and all(g in PRED[m] for g in mk) else None}
def paired(a, b, gs):
    la = S.logloss_each(arr(a, gs), yy(gs)); lb = S.logloss_each(arr(b, gs), yy(gs))
    ba = S.brier_each(arr(a, gs), yy(gs)); bb = S.brier_each(arr(b, gs), yy(gs))
    return {"logloss": S.paired_boot(la, lb), "brier": S.paired_boot(ba, bb), "n": len(gs)}
fam = {}
for m in MODELS:
    for bm in ("ELO", "FLAT"):
        r = paired(m, bm, common); res["paired"][f"{m}_vs_{bm}"] = r; fam[f"{m}_vs_{bm}"] = r["logloss"]["p_boot"]
    r = paired(m, "M1", common); res["paired"][f"{m}_vs_M1"] = r
    r = paired(m, "MARKET", mk); res["paired"][f"{m}_vs_MARKET"] = r
for bm in ("ELO", "FLAT", "MARKET"):
    gs = mk if bm == "MARKET" else common
    res["paired"][f"M1_vs_{bm}"] = paired("M1", bm, [g for g in gs if g in PRED["M1"]])
res["paired"]["ELO_vs_FLAT"] = paired("ELO", "FLAT", common)
res["holm"]["vs_ELO_FLAT_family"] = S.holm(fam)
fam2 = {f"{m}_vs_MARKET": res["paired"][f"{m}_vs_MARKET"]["logloss"]["p_boot"] for m in MODELS}
res["holm"]["vs_MARKET_family"] = S.holm(fam2)
res["verdict"] = {}
for m in MODELS:
    for bm in ("ELO", "FLAT"):
        k = f"{m}_vs_{bm}"; res["verdict"][k] = S.superiority_verdict(res["paired"][k]["logloss"], res["holm"]["vs_ELO_FLAT_family"][k]["reject"])
    k = f"{m}_vs_MARKET"; res["verdict"][k] = S.superiority_verdict(res["paired"][k]["logloss"], res["holm"]["vs_MARKET_family"][k]["reject"])
# ---------------- ablations
ab = res["ablations"]
def pr(a, b, gs): return {"n": len(gs), "logloss_diff_a_minus_b": S.paired_boot(S.logloss_each(arr(a, gs), yy(gs)), S.logloss_each(arr(b, gs), yy(gs)))}
g5 = [g for g in ids if all(g in PRED[k] for k in ("M5:recency", "M5:flat", "M5:none"))]
ab["M5"] = {"recency_vs_none": pr("M5:recency", "M5:none", g5), "flat_vs_none": pr("M5:flat", "M5:none", g5),
            "scores": {k: S.summarize(arr(k, g5), yy(g5)) for k in ("M5:none", "M5:flat", "M5:recency")}, "spec": META["m5_spec"]}
g6 = [g for g in ids if "M6:avail" in PRED and g in PRED["M6:avail"] and g in PRED["M6:base"]]
ab["M6"] = {"avail_vs_base": pr("M6:avail", "M6:base", g6), "scores": {k: S.summarize(arr(k, g6), yy(g6)) for k in ("M6:avail", "M6:base")}, "meta": {k: v for k, v in META.items() if k.startswith("m6")}}
v7 = [k for k in PRED if k.startswith("M7:")]
ab["M7"] = {"avail_vs_noavail": pr("M7", "M7:noavail", [g for g in ids if g in PRED["M7"] and g in PRED["M7:noavail"]]),
            "scores_own_coverage": {k: S.summarize(arr(k, [g for g in ids if g in PRED[k]], "p"), yy([g for g in ids if g in PRED[k]])) for k in v7},
            "registered_vs_variant": {k: pr("M7", k, [g for g in ids if g in PRED["M7"] and g in PRED[k]]) for k in v7 if k != "M7:" + META["m7_registered"]["variant"] and k != "M7:noavail"},
            "selection": META["m7_selection"], "registered": META["m7_registered"],
            "note": "roll10_ha and roll20_ha are identical while no team has played 11+ games",
            "raw_vs_calibrated": {"raw": S.summarize(arr("M7", [g for g in ids if g in PRED["M7"]], "p_raw"), yy([g for g in ids if g in PRED["M7"]])),
                                  "calibrated": S.summarize(arr("M7", [g for g in ids if g in PRED["M7"]], "p"), yy([g for g in ids if g in PRED["M7"]]))}}
v8 = [k for k in PRED if k.startswith("M8:")]
g8 = [g for g in ids if g in PRED["M8"]]
pub = np.array([PRED["M8"][g]["pub_p"] for g in g8]); yv = yy(g8)
ab["M8"] = {"scores_own_coverage": {k: S.summarize(arr(k, [g for g in ids if g in PRED[k]]), yy([g for g in ids if g in PRED[k]])) for k in v8}, "selection": META["m8_selection"], "registered": META["m8_registered"],
            "published_nba_as_is": {**S.summarize(pub, yv), "p_min": float(pub.min()), "p_max": float(pub.max()), "share_clipped_1e-6": float(((pub < 1e-6) | (pub > 1 - 1e-6)).mean()),
                                    "n_wrong_side_gt_0.99": int((((pub > 0.99) & (yv == 0)) | ((pub < 0.01) & (yv == 1))).sum()),
                                    "logloss_vs_clip_eps": {str(e): float(-np.mean(yv * np.log(np.clip(pub, e, 1)) + (1 - yv) * np.log(np.clip(1 - pub, e, 1)))) for e in (1e-12, 1e-9, 1e-6, 1e-4, 1e-3)}},
            "refit_raw_logit_unclipped_vs_headline": {"raw": S.summarize(arr("M8", g8, "p_raw"), yv), "headline_calibrated_floored": S.summarize(arr("M8", g8, "p"), yv)},
            "published_margin_mae": float(np.mean(np.abs(np.array([PRED["M8"][g]["pub_margin"] - (G[g]["hs"] - G[g]["as"]) for g in g8])))),
            "refit_margin_mae": float(np.mean(np.abs(np.array([PRED["M8"][g]["margin"] - (G[g]["hs"] - G[g]["as"]) for g in g8])))),
            "branch_disagree_share": float(np.mean([PRED["M8"][g]["sign_disagree"] for g in g8]))}
# ---------------- CRPS (gaussian) on margin and total
from scipy.stats import norm
def crps(mu, sd, yv): return float(np.mean(S.crps_norm(mu, sd, yv)))
am = {g: G[g]["hs"] - G[g]["as"] for g in ids}; at = {g: G[g]["hs"] + G[g]["as"] for g in ids}
cr = res["crps"]
gs = [g for g in ids if g in PRED["M5"]]
cr["margin"] = {"M5": crps(arr("M5", gs, "margin"), arr("M5", gs, "margin_sd"), np.array([am[g] for g in gs])),
                "ELO": crps(arr("ELO", gs, "margin"), arr("ELO", gs, "sd"), np.array([am[g] for g in gs])),
                "FLAT": crps(arr("FLAT", gs, "margin"), arr("FLAT", gs, "sd"), np.array([am[g] for g in gs])),
                "M8_refit": crps(arr("M8", [g for g in gs if g in PRED["M8"]], "margin"), arr("M8", [g for g in gs if g in PRED["M8"]], "resid_sd"), np.array([am[g] for g in gs if g in PRED["M8"]])),
                "M1": float(m1.loc[gs, "crps_m_model"].mean()), "n": len(gs)}
cr["total"] = {"M5": crps(arr("M5", gs, "total"), arr("M5", gs, "total_sd"), np.array([at[g] for g in gs])),
               "FLAT": crps(arr("FLAT", gs, "total"), arr("FLAT", gs, "tsd"), np.array([at[g] for g in gs])), "M1": float(m1.loc[gs, "crps_t_model"].mean()), "n": len(gs)}
mkg = [g for g in gs if bool(m1.loc[g, "has_line"])]
cr["margin_market_subset"] = {"n": len(mkg), "M5": crps(arr("M5", mkg, "margin"), arr("M5", mkg, "margin_sd"), np.array([am[g] for g in mkg])),
                              "MARKET_M1report": float(m1.loc[mkg, "crps_m_mkt"].mean()), "M1": float(m1.loc[mkg, "crps_m_model"].mean())}
cr["total_market_subset"] = {"n": len(mkg), "M5": crps(arr("M5", mkg, "total"), arr("M5", mkg, "total_sd"), np.array([at[g] for g in mkg])),
                             "MARKET_M1report": float(m1.loc[mkg, "crps_t_mkt"].mean()), "M1": float(m1.loc[mkg, "crps_t_model"].mean())}
cr["total_bias"] = {"M5": float(np.mean([at[g] - PRED["M5"][g]["total"] for g in gs])), "M1": float(np.mean([at[g] - m1.loc[g, "m_total"] for g in gs]))}
# M5 availability signal strength on EVAL
x = np.array([-(PRED["M5:recency"][g]["lostH"] - PRED["M5:recency"][g]["lostA"]) for g in gs]); r_ = np.array([am[g] - PRED["M5:none"][g]["margin"] for g in gs])
res["m5_availability_eval"] = {"corr_resid_vs_neg_lostdiff": float(np.corrcoef(x, r_)[0, 1]), "ols_slope": float((x @ r_) / (x @ x)), "mean_abs_lost_diff": float(np.mean(np.abs(x))),
                               "share_games_abs_lostdiff_gt_1": float(np.mean(np.abs(x) > 1)), "n": len(gs)}
json.dump(res, open(C.OUT / "results.json", "w"), indent=1, default=float)
def f(x): return f"{x:.4f}"
print("common", len(common), "market subset", len(mk))
for m in MODELS + ["M1", "ELO", "FLAT"]:
    s = res["scores"][m]["common"] or res["scores"][m]["own"]
    print(f"{m:5s} n={s['n']} LL={f(s['log_loss'])} Brier={f(s['brier'])} acc={s['accuracy']:.3f} ece={f(s['ece10'])} slope={s['slope']}")
print("MARKET subset", {m: f(res['scores'][m]['market_subset']['log_loss']) for m in MODELS + ['M1', 'ELO', 'FLAT', 'MARKET'] if res['scores'][m]['market_subset']})
for k, v in res["verdict"].items(): print(k, v, [round(x, 4) for x in res["paired"][k]["logloss"]["ci95"]], round(res["paired"][k]["logloss"]["mean_diff"], 4))
print(json.dumps(res["crps"], indent=0, default=float)[:900]); print(res["m5_availability_eval"])
