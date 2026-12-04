"""SM V1 section 6, pregame checkpoint: chronological split, matched comparison, breakdowns, ablation, immutable record.
Splits (frozen in docs/models/validation/protocol.json BEFORE any sealed-test score): TRAIN 2026-11-01..11-10, DEV 11-11..11-17 (hyper-parameters chosen on DEV and TRAIN),
EXPOSED_TEST 11-18..11-30 (already scored once by the M5-M8 work and the M1 report: retrospective, NOT untouched), SEALED_TEST >= 2026-12-02 (no game in the store copy; never read).
Checkpoints beyond pregame (halftime, first 2H media timeout), strike ladders, bonus / slow-half breakdowns and the live ablation steps need the supervisor/live snapshots: reported NOT_RUN with the reason."""
from __future__ import annotations
import hashlib, json, pickle, sys, datetime as dt
from collections import Counter
import numpy as np, pandas as pd
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
import mm_common as C
from mm_common import S
import dataclasses

OUT = C.MACHINE / "docs/models/validation"; OUT.mkdir(parents=True, exist_ok=True)
PRED, META = pickle.load(open(C.OUT / "preds.pkl", "rb"))
h = C.hist.History(); G = h.by_gid
m1 = pd.read_parquet(C.M1_EVAL).assign(game_id=lambda d: d.game_id.astype(str)).set_index("game_id")
ids = [g for g in C.identity_gids() if g in G]
K = {}
for line in open(C.OUT.parent / "compare/kalshi_quotes.jsonl"):
    r = json.loads(line); K[str(r["gid"])] = r
lines = C.hist and __import__("ncaab_machine.mm.baselines", fromlist=["x"]).load_lines().set_index("game_id")
SPLITS = {"TRAIN": ("2026-11-01", "2026-11-10"), "DEV": ("2026-11-11", "2026-11-17"), "EXPOSED_TEST": ("2026-11-18", "2026-11-30"), "SEALED_TEST": ("2026-12-02", "2099-01-01")}
def block(d):
    for k, (a, b) in SPLITS.items():
        if a <= d <= b: return k
    return "GAP(2026-12-01)"
counts = {k: {"games": 0, "team_rows": 0} for k in SPLITS}; counts["GAP(2026-12-01)"] = {"games": 0, "team_rows": 0}
for g in h.games:
    b = block(g["date"]); counts[b]["games"] += 1; counts[b]["team_rows"] += 2
# ---- DEV predictions of M5 (walk-forward, registered spec) for the blend fit
m5 = C.load_model_module("m5"); h_, layer, store, dev, ev = C.setup()
spec = m5.Spec(**{k: v for k, v in json.load(open(C.MACHINE / "m5/artifacts/spec.json")).items() if k != "selection"})
dev_p = {}
for d in dev:
    tr = h.before(d); day = h.on(d)
    if len(tr) < m5.MIN_TRAIN_GAMES or not day: continue
    fit = m5.Fit(tr, d, spec)
    for g in day:
        dev_p[g["gid"]] = m5.forecast_game(fit, spec, layer, g, int(hashlib.sha256(f"m5|{g['gid']}".encode()).hexdigest()[:8], 16), 200)["p_home"]
from sklearn.linear_model import LogisticRegression
rows = [(g, dev_p[g], K[g]["at_forecast"]["p_home"]) for g in dev_p if g in K and K[g].get("at_forecast")]
Xb = np.array([[S.logit(p)[()] if np.ndim(S.logit(p)) == 0 else S.logit(p), S.logit(k)] for _, p, k in rows]).reshape(len(rows), 2)
yb = np.array([float(G[g]["hs"] > G[g]["as"]) for g, _, _ in rows])
blend = LogisticRegression(C=1.0, max_iter=1000).fit(Xb, yb)       # fit on DEV (and no EVAL) data only; mild L2
BL = {"a_sm": float(blend.coef_[0, 0]), "b_kalshi": float(blend.coef_[0, 1]), "c": float(blend.intercept_[0]), "n_fit": len(rows), "fit_dates": "2026-11-0x..2026-11-17"}
# ---- matched set: EVAL games with M5, M1, ELO, FLAT, Kalshi at_forecast
def ok(g): return g in PRED["M5"] and g in PRED["ELO"] and K.get(g, {}).get("at_forecast") and block(G[g]["date"]) == "EXPOSED_TEST"
matched = [g for g in ids if ok(g)]
y = {g: float(G[g]["hs"] > G[g]["as"]) for g in ids}; am = {g: G[g]["hs"] - G[g]["as"] for g in ids}; at = {g: G[g]["hs"] + G[g]["as"] for g in ids}
P = {"ELO (opponent-adjusted baseline)": {g: PRED["ELO"][g]["p"] for g in matched}, "M1 (independent SM)": {g: float(m1.loc[g, "p_home"]) for g in matched},
     "M5 1.1.0 (independent SM, ratings)": {g: PRED["M5"][g]["p"] for g in matched},
     "KALSHI mid at forecast time": {g: K[g]["at_forecast"]["p_home"] for g in matched},
     "KALSHI mid at close": {g: K[g]["closing"]["p_home"] for g in matched if K[g].get("closing")}}
P["SM-KALSHI blend (M5 x Kalshi, weights fit on DEV)"] = {g: float(blend.predict_proba(np.array([[S.logit(P['M5 1.1.0 (independent SM, ratings)'][g]), S.logit(P['KALSHI mid at forecast time'][g])]]).reshape(1, 2))[0, 1]) for g in matched}
yv = lambda gs: np.array([y[g] for g in gs])
res = {"protocol": "docs/models/validation/protocol.json", "splits": SPLITS, "split_counts": counts, "blend": BL, "n_matched": len(matched), "matched_filter": "EXPOSED_TEST games with M5, M1, Elo and a Kalshi at-forecast mid",
       "winner": {}, "paired_vs_kalshi_at_forecast": {}, "paired_vs_elo": {}}
for name, d in P.items():
    gs = [g for g in matched if g in d]; res["winner"][name] = {**S.summarize(np.array([d[g] for g in gs]), yv(gs))}
ref = P["KALSHI mid at forecast time"]; base = P["ELO (opponent-adjusted baseline)"]
for name, d in P.items():
    gs = [g for g in matched if g in d]
    for tag, rf, out in (("kalshi", ref, "paired_vs_kalshi_at_forecast"), ("elo", base, "paired_vs_elo")):
        if d is rf: continue
        res[out][name] = {"logloss": S.paired_boot(S.logloss_each([d[g] for g in gs], yv(gs)), S.logloss_each([rf[g] for g in gs], yv(gs))),
                          "brier": S.paired_boot(S.brier_each([d[g] for g in gs], yv(gs)), S.brier_each([rf[g] for g in gs], yv(gs))), "n": len(gs)}
# ---- margin / total / score accuracy and intervals (pregame; game = unit so balanced by construction)
def mae(a): return float(np.mean(np.abs(a)))
mg = {"M5": {g: (PRED["M5"][g]["margin"], PRED["M5"][g]["margin_sd"]) for g in matched}, "M1": {g: (float(m1.loc[g, "m_margin"]), None) for g in matched}, "ELO": {g: (PRED["ELO"][g]["margin"], PRED["ELO"][g]["sd"]) for g in matched}}
tt = {"M5": {g: (PRED["M5"][g]["total"], PRED["M5"][g]["total_sd"]) for g in matched}, "M1": {g: (float(m1.loc[g, "m_total"]), None) for g in matched}, "FLAT": {g: (PRED["FLAT"][g]["total"], PRED["FLAT"][g]["tsd"]) for g in matched}}
dev_g = [g for g in h.games if g["date"] <= "2026-11-17"]
L = lines
sb = [g for g in matched if g in L.index]
dv = [(-float(L.loc[g["gid"], "home_spread"]), g["hs"] - g["as"], float(L.loc[g["gid"], "total"]), g["hs"] + g["as"]) for g in dev_g if g["gid"] in L.index]
bm, bt = np.mean([b - a for a, b, _, _ in dv]), np.mean([d - c for _, _, c, d in dv]); sm_, st_ = np.std([b - a for a, b, _, _ in dv]), np.std([d - c for _, _, c, d in dv])
mg["SPORTSBOOK line"] = {g: (-float(L.loc[g, "home_spread"]) + bm, sm_) for g in sb}; tt["SPORTSBOOK line"] = {g: (float(L.loc[g, "total"]) + bt, st_) for g in sb}
res["sportsbook_dev_fit"] = {"margin_bias": float(bm), "margin_sd": float(sm_), "total_bias": float(bt), "total_sd": float(st_), "n_dev": len(dv)}
res["margin_total"] = {}
for m in mg:
    gs = [g for g in matched if g in mg[m]]
    e = np.array([am[g] - mg[m][g][0] for g in gs]); row = {"n": len(gs), "margin_MAE": mae(e), "margin_bias": float(e.mean())}
    if mg[m][gs[0]][1] is not None:
        mu = np.array([mg[m][g][0] for g in gs]); sd = np.array([mg[m][g][1] for g in gs]); a = np.array([am[g] for g in gs])
        row.update(margin_CRPS=float(S.crps_norm(mu, sd, a).mean()), margin_cov50=float(np.mean(abs(a - mu) <= 0.6745 * sd)), margin_cov90=float(np.mean(abs(a - mu) <= 1.645 * sd)),
                   margin_width90=float(np.mean(2 * 1.645 * sd)))
    res["margin_total"][f"margin:{m}"] = row
for m in tt:
    gs = [g for g in matched if g in tt[m]]
    e = np.array([at[g] - tt[m][g][0] for g in gs]); row = {"n": len(gs), "total_MAE": mae(e), "total_bias": float(e.mean())}
    if tt[m][gs[0]][1] is not None:
        mu = np.array([tt[m][g][0] for g in gs]); sd = np.array([tt[m][g][1] for g in gs]); a = np.array([at[g] for g in gs])
        row.update(total_CRPS=float(S.crps_norm(mu, sd, a).mean()), total_cov50=float(np.mean(abs(a - mu) <= 0.6745 * sd)), total_cov90=float(np.mean(abs(a - mu) <= 1.645 * sd)), total_width90=float(np.mean(2 * 1.645 * sd)))
    elif m == "M1":
        row["total_CRPS_M1report_ensemble"] = float(m1.loc[gs, "crps_t_model"].mean())
    res["margin_total"][f"total:{m}"] = row
sg = [g for g in matched if g in mg["SPORTSBOOK line"]]
res["margin_total"]["score_MAE_home_away"] = {}
for m, (mm, tm) in {"M5": (mg["M5"], tt["M5"]), "M1": (mg["M1"], tt["M1"]), "SPORTSBOOK line": (mg["SPORTSBOOK line"], tt["SPORTSBOOK line"])}.items():
    gs = [g for g in matched if g in mm and g in tm]
    hs = np.array([(tm[g][0] + mm[g][0]) / 2 - G[g]["hs"] for g in gs]); as_ = np.array([(tm[g][0] - mm[g][0]) / 2 - G[g]["as"] for g in gs])
    res["margin_total"]["score_MAE_home_away"][m] = {"n": len(gs), "home_MAE": mae(hs), "away_MAE": mae(as_)}
pairs = {"margin_AE_M5_minus_ELO": ([abs(am[g] - mg["M5"][g][0]) for g in matched], [abs(am[g] - mg["ELO"][g][0]) for g in matched]),
         "margin_AE_M5_minus_M1": ([abs(am[g] - mg["M5"][g][0]) for g in matched], [abs(am[g] - mg["M1"][g][0]) for g in matched]),
         "total_AE_M5_minus_M1": ([abs(at[g] - tt["M5"][g][0]) for g in matched], [abs(at[g] - tt["M1"][g][0]) for g in matched]),
         "total_AE_M5_minus_FLAT": ([abs(at[g] - tt["M5"][g][0]) for g in matched], [abs(at[g] - tt["FLAT"][g][0]) for g in matched]),
         "margin_AE_M5_minus_SPORTSBOOK": ([abs(am[g] - mg["M5"][g][0]) for g in sg], [abs(am[g] - mg["SPORTSBOOK line"][g][0]) for g in sg]),
         "total_AE_M5_minus_SPORTSBOOK": ([abs(at[g] - tt["M5"][g][0]) for g in sg], [abs(at[g] - tt["SPORTSBOOK line"][g][0]) for g in sg])}
res["paired_errors"] = {k: S.paired_boot(np.array(a), np.array(b)) | {"n": len(a)} for k, (a, b) in pairs.items()}
# ---- breakdowns (M5 vs Kalshi, M5 vs Elo paired log loss; negative = M5 better), sizes shown
def ru(g):
    def top8(gid, t):
        pl = h.pgames.get((gid, t), {}); return {a for a, r in sorted(pl.items(), key=lambda x: -x[1]["minutes"])[:8]}
    out = []
    for t in (G[g]["home"], G[g]["away"]):
        pr = h.team_prior(t, G[g]["date"])
        if len(pr) < 3: return None
        last = top8(pr[-1]["gid"], t); earlier = set().union(*[top8(x["gid"], t) for x in pr[-6:-1]]) if len(pr) > 1 else set()
        out.append(len(last & earlier) / max(len(last | earlier), 1))
    return float(np.mean(out))
cont = {g: ru(g) for g in matched}
ev_dates = sorted({G[g]["date"] for g in matched}); half = ev_dates[len(ev_dates) // 2]
def cat(g):
    x = G[g]; mm_ = abs(PRED["M5"][g]["margin"]); c = {}
    c["season_part"] = "early (<= " + half + ")" if x["date"] <= half else "later"
    c["conference_game"] = "conference" if x["conf"] else "cross-conference/non-conf"
    c["opponent_class"] = "non-D-I opponent (conf NONE)" if "NONE" in (x["hc"], x["ac"]) else "D-I vs D-I"
    c["venue"] = "neutral" if x["neutral"] else "home/away"
    c["mismatch_size_|M5 margin|"] = "<10" if mm_ < 10 else ("10-20" if mm_ < 20 else ">=20")
    c["roster_continuity"] = "n/a (<3 games)" if cont[g] is None else ("low (<0.6)" if cont[g] < 0.6 else "high")
    c["input_coverage"] = "cold (<5 prior games)" if PRED["M5"][g]["cold"] else "warm"
    age = K[g]["at_forecast"]["age_min"]; c["market_freshness_min"] = "<=60" if age <= 60 else ("60-360" if age <= 360 else ">360")
    c["result_closeness (post-hoc, outcome-conditioned)"] = "close (<=5)" if abs(am[g]) <= 5 else ("blowout (>=20)" if abs(am[g]) >= 20 else "middle")
    return c
cats = {g: cat(g) for g in matched}
M5p, KLp, ELp = P["M5 1.1.0 (independent SM, ratings)"], ref, base
res["breakdowns"] = {}
for dim in cats[matched[0]]:
    rows_ = {}
    for lab in sorted({cats[g][dim] for g in matched}):
        gs = [g for g in matched if cats[g][dim] == lab]
        l5, lk, le = S.logloss_each([M5p[g] for g in gs], yv(gs)), S.logloss_each([KLp[g] for g in gs], yv(gs)), S.logloss_each([ELp[g] for g in gs], yv(gs))
        rows_[lab] = {"n": len(gs), "M5_logloss": float(l5.mean()), "Kalshi_logloss": float(lk.mean()), "Elo_logloss": float(le.mean()), "M5_minus_Kalshi": S.paired_boot(l5, lk)["mean_diff"] if len(gs) >= 20 else None,
                      "M5_minus_Kalshi_ci95": S.paired_boot(l5, lk)["ci95"] if len(gs) >= 20 else None, "M5_minus_Elo": S.paired_boot(l5, le)["mean_diff"] if len(gs) >= 20 else None}
    res["breakdowns"][dim] = rows_
ev_all = [g for g in ids if block(G[g]["date"]) == "EXPOSED_TEST"]
mapc = Counter(K[g]["mapping_confidence"] for g in ev_all if g in K)
res["market_coverage"] = {"exposed_test_identity_games": len(ev_all), "with_kalshi_at_forecast": sum(1 for g in ev_all if K.get(g, {}).get("at_forecast")), "with_kalshi_close": sum(1 for g in ev_all if K.get(g, {}).get("closing")),
                          "with_sportsbook_line": sum(1 for g in ev_all if g in L.index), "kalshi_mapping_confidence": dict(mapc), "kalshi_at_forecast_age_min": {q: float(np.percentile([K[g]["at_forecast"]["age_min"] for g in matched], q)) for q in (50, 90, 100)}}
# ---- ablation on the same matched games (pregame-feasible steps)
ab = {}
steps = [("1 team strength + pace (M5, availability off)", "M5:none"), ("2 + roster/minutes proxy (availability, flat)", "M5:flat"), ("2b + roster/minutes proxy (availability, recency) = registered M5", "M5:recency")]
prev = None
for lab, key in steps:
    gs = [g for g in matched if g in PRED[key]]; p = np.array([PRED[key][g]["p"] for g in gs]); l = S.logloss_each(p, yv(gs))
    row = {"n": len(gs), "log_loss": float(l.mean()), "brier": float(S.brier_each(p, yv(gs)).mean())}
    if prev is not None:
        pl = S.logloss_each([PRED[prev][g]["p"] for g in gs], yv(gs)); row["vs_previous_step"] = S.paired_boot(l, pl); row["verdict"] = "regression" if row["vs_previous_step"]["mean_diff"] > 0 else "improvement/no change"
    ab[lab] = row; prev = key
res["ablation_pregame"] = ab
res["not_run"] = {"checkpoints_halftime_and_first_2H_media_timeout": "needs the supervisor checkpoint snapshots (SM_V1 section 2); not available to this session yet",
                  "strike_ladder_brier_logloss": "needs the live session's per-checkpoint ladder probabilities and listed strike quotes", "breakdowns_slow_cold_half_bonus_state": "need halftime/2H checkpoints",
                  "ablation_steps_matchup_live_pace_foul_ft_endgame": "matchup features (m234), live pace/efficiency, foul/FT and endgame belong to checkpoint models; must be run on the same games once their predictions are saved",
                  "roster_minutes_starter_experiment": "owned by the model session (section 3C)"}
json.dump(res, open(OUT / "pregame_results.json", "w"), indent=1, default=float)
pd.DataFrame([{"gid": g, "date": G[g]["date"], "block": block(G[g]["date"]), "home_win": y[g], **{k: v.get(g) for k, v in P.items()}, "m5_margin": mg["M5"][g][0], "m5_total": tt["M5"][g][0], "m1_margin": mg["M1"][g][0], "m1_total": tt["M1"][g][0]} for g in matched]).to_csv(OUT / "predictions_exposed_test_matched.csv", index=False)
print(json.dumps({k: res[k] for k in ("split_counts", "blend", "n_matched", "market_coverage")}, default=float))
for n, v in res["winner"].items(): print(f"{n:55s} n={v['n']} LL={v['log_loss']:.4f} Brier={v['brier']:.4f} slope={v['slope']:.2f}")
for n, v in res["paired_vs_kalshi_at_forecast"].items(): print("vs Kalshi", n, round(v["logloss"]["mean_diff"], 4), [round(x, 3) for x in v["logloss"]["ci95"]])
for k, v in res["margin_total"].items(): print(k, {a: round(b, 3) if isinstance(b, float) else b for a, b in v.items()} if "n" in v else v)
for k, v in res["paired_errors"].items(): print(k, round(v["mean_diff"], 3), [round(x, 2) for x in v["ci95"]], v["n"])
for k, v in res["ablation_pregame"].items(): print(k, {a: (round(b, 4) if isinstance(b, float) else b) for a, b in v.items() if a != "vs_previous_step"}, v.get("vs_previous_step", {}).get("ci95"))
