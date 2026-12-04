"""NCAAB ensemble layer (parity with NBA machine/ensemble): weights and calibrators fit ONLY on chronologically eligible predictions (games dated before the
scored date, expanding window inside EXPOSED_TEST; the first 6 ET dates are fit-only burn-in), scored on the later held-out games against the strongest individual model.
Candidates: EQ_MEAN of logits (M1,M5,M6,M7,M8), EQ_MEAN of M5-M8 only, MEDIAN of probabilities, STACK (L2 logistic on the logits). Raw and Platt-calibrated both reported.
The SM-market blend is NOT part of this file (separately identified in sm_validate.py). Decision rule: keep the simpler single model unless the ensemble improves held-out Brier
with a paired 95% CI entirely below 0."""
import json, pickle, sys
import numpy as np, pandas as pd
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
import mm_common as C
from mm_common import S
from sklearn.linear_model import LogisticRegression
PRED, META = pickle.load(open(C.OUT / "preds.pkl", "rb"))
h = C.hist.History(); G = h.by_gid
m1 = pd.read_parquet(C.M1_EVAL).assign(game_id=lambda d: d.game_id.astype(str)).set_index("game_id")
MS = ["M1", "M5", "M6", "M7", "M8"]
P = {m: {g: float(m1.loc[g, "p_home"]) for g in m1.index if g in G} if m == "M1" else {g: v["p"] for g, v in PRED[m].items()} for m in MS}
common = sorted([g for g in P["M5"] if all(g in P[m] for m in MS)], key=lambda g: (G[g]["date"], g))
dates = sorted({G[g]["date"] for g in common}); burn = set(dates[:6]); held_dates = dates[6:]
y = {g: float(G[g]["hs"] > G[g]["as"]) for g in common}
X = {g: np.array([S.logit(P[m][g]) for m in MS]).ravel() for g in common}
def cand(g, d_elig):
    x = X[g]; out = {}
    out["EQ_MEAN_5 (M1,M5,M6,M7,M8)"] = float(S.sigmoid(x.mean()))
    out["EQ_MEAN_M5-M8"] = float(S.sigmoid(x[1:].mean()))
    out["MEDIAN_prob_5"] = float(np.median([P[m][g] for m in MS]))
    return out
rows = []; stack_w = []
for d in held_dates:
    elig = [g for g in common if G[g]["date"] < d]
    te = [g for g in common if G[g]["date"] == d]
    st = LogisticRegression(C=0.5, max_iter=1000).fit(np.array([X[g] for g in elig]), np.array([y[g] for g in elig])); stack_w.append((d, [round(float(w), 3) for w in st.coef_[0]], len(elig)))
    # chronologically strongest individual: lowest log loss on eligible games
    best = min(MS, key=lambda m: S.logloss_each([P[m][g] for g in elig], [y[g] for g in elig]).mean())
    # Platt calibrators for each candidate fitted on eligible raw outputs (needs the candidate's own raw eligible outputs)
    raw_el = {}
    for g in elig:
        c = cand(g, None); c["STACK"] = float(st.predict_proba(X[g][None, :])[0, 1])   # in-sample for eligible rows: used only to fit the calibrator
        raw_el[g] = c
    for g in te:
        r = {"gid": g, "date": d, "y": y[g], **{m: P[m][g] for m in MS}, "best_individual_by_eligible": P[best][g], "best_name": best}
        c = cand(g, None); c["STACK"] = float(st.predict_proba(X[g][None, :])[0, 1]); r.update({f"raw|{k}": v for k, v in c.items()})
        if len(elig) >= 80:
            for k in c:
                a, b = S.platt_fit(np.array([raw_el[e][k] for e in elig]), np.array([y[e] for e in elig]))
                r[f"cal|{k}"] = float(S.sigmoid(a * S.logit(c[k]) + b))
        rows.append(r)
df = pd.DataFrame(rows); yv = df["y"].values
res = {"n_common": len(common), "burn_in_dates": sorted(burn), "held_out_dates": held_dates, "n_held_out": len(df), "stack_weights_by_date(M1,M5,M6,M7,M8)": stack_w[-3:], "tables": {}, "paired_vs_M5": {}, "paired_vs_best_individual": {}}
cols = MS + ["best_individual_by_eligible"] + [c for c in df.columns if c.startswith(("raw|", "cal|"))]
for c in cols:
    v = df[c].values; res["tables"][c] = {"log_loss": float(S.logloss_each(v, yv).mean()), "brier": float(S.brier_each(v, yv).mean()), "slope": S.calibration_slope(v, yv)["slope"], "ece10": S.ece(v, yv)}
for c in [c for c in cols if c.startswith(("raw|", "cal|"))]:
    for ref, out in (("M5", "paired_vs_M5"), ("best_individual_by_eligible", "paired_vs_best_individual")):
        res[out][c] = {"brier": S.paired_boot(S.brier_each(df[c].values, yv), S.brier_each(df[ref].values, yv)), "log_loss": S.paired_boot(S.logloss_each(df[c].values, yv), S.logloss_each(df[ref].values, yv))}
res["best_individual_names"] = df["best_name"].value_counts().to_dict()
# margin CRPS: equal-mean margin of M5/M8/M1 vs M5 (Gaussian with M5 sd)
gs = [g for g in df["gid"] if g in PRED["M5"] and g in PRED["M8"] and g in m1.index]
am = np.array([G[g]["hs"] - G[g]["as"] for g in gs]); sd = np.array([PRED["M5"][g]["margin_sd"] for g in gs])
mu5 = np.array([PRED["M5"][g]["margin"] for g in gs]); mu8 = np.array([PRED["M8"][g]["margin"] for g in gs]); mu1 = np.array([float(m1.loc[g, "m_margin"]) for g in gs])
res["margin_crps"] = {"n": len(gs), "M5": float(S.crps_norm(mu5, sd, am).mean()), "mean(M5,M8)": float(S.crps_norm((mu5 + mu8) / 2, sd, am).mean()), "mean(M1,M5,M8)": float(S.crps_norm((mu1 + mu5 + mu8) / 3, sd, am).mean()),
                      "paired_mean(M1,M5,M8)_minus_M5": S.paired_boot(S.crps_norm((mu1 + mu5 + mu8) / 3, sd, am), S.crps_norm(mu5, sd, am))}
json.dump(res, open(C.MACHINE / "docs/models/evidence/ensemble.json", "w"), indent=1, default=float)
df.to_csv(C.MACHINE / "docs/models/evidence/ensemble_heldout_predictions.csv", index=False)
print("held-out", len(df), "games,", len(held_dates), "dates")
for c, v in res["tables"].items(): print(f"{c:42s} LL={v['log_loss']:.4f} Brier={v['brier']:.4f} slope={v['slope']:.2f}")
for c, v in res["paired_vs_M5"].items(): print("vs M5", c, "Brier", round(v["brier"]["mean_diff"], 4), [round(x, 4) for x in v["brier"]["ci95"]], "LL", round(v["log_loss"]["mean_diff"], 4))
print(res["margin_crps"]); print(res["stack_weights_by_date(M1,M5,M6,M7,M8)"], res["best_individual_names"])
