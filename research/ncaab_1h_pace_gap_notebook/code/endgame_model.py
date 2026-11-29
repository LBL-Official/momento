"""Job 2: does a model of the remaining points at 10/5/3 minutes left beat the ladder? DEV = 11-03..11-17 (fit), EVAL = 11-18..11-23 (never tuned on). Model class, features, ridge and the
residual-by-margin-band predictive distribution are fixed in this file before EVAL is read. Outputs data/endgame_*.parquet / json."""
import glob, json, math, sys
from pathlib import Path
import numpy as np, pandas as pd
NB = Path(__file__).resolve().parents[1]; DEVEND = "2026-11-17"
LE = pd.concat([pd.read_parquet(f) for f in sorted(glob.glob(str(NB / "data/late_entries/*.parquet")))]); F = pd.read_parquet(NB / "data/endgame_feats.parquet")
G = pd.read_parquet("/Users/user/MomentoArchive/ncaab/h2pace/panel/games.parquet")[["espn_id", "pre_total"]]
def fee(p, r): p = np.asarray(p, float) / 100; return np.ceil(r * 100 * p * (1 - p) * 100 - 1e-9) / 100

def implied(g):
    d = g[(g.age <= 60) & (g.spread <= 15)]
    if len(d) < 3: return np.nan
    d = d.sort_values("strike"); K = d.strike.values; p = np.minimum.accumulate(1 - d.mid.values / 100)
    if p[0] < .5 or p[-1] > .5: return np.nan
    i = int(np.nonzero(p <= .5)[0][0]); 
    if i == 0: return float(K[0])
    return float(K[i - 1] + (p[i - 1] - .5) / (p[i - 1] - p[i]) * (K[i] - K[i - 1])) if p[i - 1] != p[i] else float((K[i - 1] + K[i]) / 2)
gm = LE.groupby(["espn_id", "mark"]).apply(lambda g: pd.Series(dict(I=implied(g), S0=g.S0.iloc[0], left=g.left.iloc[0], margin=g.margin.iloc[0], H1=g.H1.iloc[0], margin_ht=g.margin_ht.iloc[0], final=g.final_total.iloc[0], ot=g.ot.iloc[0], date=g.date.iloc[0], t0=g.t0.iloc[0])), include_groups=False).reset_index()
gm = gm.merge(F.drop(columns=["date", "t0"]), on=["espn_id", "mark"]).merge(G, on="espn_id", how="left")
# the loader names the three-point attempts 'tpa' (side_feats) -> h_tpa / a_tpa
def feats(d):
    e = 40 - d.left; lead_home = (d.hs >= d["as_"]).values
    lead = lambda c: np.where(lead_home, d[f"h_{c}"], d[f"a_{c}"]); trail = lambda c: np.where(lead_home, d[f"a_{c}"], d[f"h_{c}"])
    X = pd.DataFrame(index=d.index)
    X["left"] = d.left; X["S0"] = d.S0; X["pace_pts_min"] = d.S0 / e; X["m_abs"] = d.margin; X["m_min10"] = np.minimum(d.margin, 10); X["m_gt15"] = np.maximum(d.margin - 15, 0)
    X["poss_min_2h"] = (d.h_poss2 + d.a_poss2) / (20 - d.left).clip(lower=1); X["ppp"] = d.S0 / (d.h_poss + d.a_poss).clip(lower=1)
    X["luck3"] = (d.h_tpm + d.a_tpm) - 0.34 * (d.h_tpa + d.a_tpa)
    X["ftpct_trail"] = (trail("ftm") + 7) / (trail("fta") + 10); X["ftpct_lead"] = (lead("ftm") + 7) / (lead("fta") + 10)
    X["fouls2_lead"] = lead("fouls2"); X["fouls2_trail"] = trail("fouls2"); X["bonus_for_trail"] = (lead("fouls2") >= 7).astype(float); X["bonus_for_lead"] = (trail("fouls2") >= 7).astype(float)
    X["fta2_rate"] = (d.h_fta2 + d.a_fta2) / (20 - d.left).clip(lower=1); X["H1"] = d.H1; X["pre_total"] = d.pre_total.fillna(d.pre_total.mean())
    return X
class Ridge:
    def __init__(s, lam=3.0): s.lam = lam
    def fit(s, X, y):
        s.mu, s.sd = X.mean(), X.std().replace(0, 1); Z = ((X - s.mu) / s.sd).values; Z = np.c_[np.ones(len(Z)), Z]; R = s.lam * np.eye(Z.shape[1]); R[0, 0] = 0
        s.b = np.linalg.solve(Z.T @ Z + R, Z.T @ y.values); return s
    def predict(s, X): Z = ((X - s.mu) / s.sd).values; return np.c_[np.ones(len(Z)), Z] @ s.b

res, rows = {}, []
BANDS = [0, 5, 10, 15, 25, 99]
for mark in (10, 5, 3):
    d = gm[(gm["mark"] == mark) & gm.I.notna() & gm.final.notna()].copy().reset_index(drop=True); d["y"] = d.final - d.S0; d["rem_mkt"] = d.I - d.S0
    X = feats(d); XB = X.assign(rem_mkt=d.rem_mkt); dev = (d.date <= DEVEND).values; ev = ~dev
    mA = Ridge().fit(X[dev], d.y[dev]); mB = Ridge().fit(XB[dev], d.y[dev]); d["muA"] = mA.predict(X); d["muB"] = mB.predict(XB)
    d["band"] = pd.cut(d.margin, BANDS, right=False, labels=False); resid = {}
    for nm in ("A", "B", "M"):
        mu = d[f"mu{nm}"] if nm != "M" else d.rem_mkt; r = (d.y - mu)[dev]
        resid[nm] = {b: np.sort(r[d.band[dev] == b].values) for b in range(len(BANDS) - 1)}
    out = dict(mark=mark, games_dev=int(dev.sum()), games_eval=int(ev.sum()))
    for nm, mu in (("A", d.muA), ("B", d.muB), ("M", d.rem_mkt)):
        e_ = (d.y - mu); out[f"mae_{nm}"] = {"dev": float(e_[dev].abs().mean()), "eval": float(e_[ev].abs().mean())}; out[f"rmse_{nm}"] = {"dev": float(np.sqrt((e_[dev] ** 2).mean())), "eval": float(np.sqrt((e_[ev] ** 2).mean()))}; out[f"bias_{nm}"] = {"dev": float(e_[dev].mean()), "eval": float(e_[ev].mean())}
    out["coef_A"] = {k: float(v) for k, v in zip(["const"] + list(X.columns), mA.b)}
    res[mark] = out
    # strike-level: P(under K) from each model vs the ladder's NO mid
    le = LE[LE["mark"] == mark].merge(d[["espn_id", "muA", "muB", "rem_mkt", "band", "S0"]].rename(columns={"S0": "S0g"}), on="espn_id")
    le = le[(le.age <= 60) & (le.spread <= 20) & le.mid.between(5, 95)].copy(); le["split"] = np.where(le.date <= DEVEND, "DEV", "EVAL")
    for nm, mu in (("A", le.muA), ("B", le.muB), ("M", le.rem_mkt)):
        thr = (le.strike - le.S0 - mu).values; p = np.empty(len(le))
        for i, (t, b) in enumerate(zip(thr, le.band.values)): rr = resid[nm][int(b)]; p[i] = (np.searchsorted(rr, t, side="right") + 0.5) / (len(rr) + 1)    # empirical CDF of the DEV residuals in that margin band
        le[f"p_{nm}"] = np.clip(p, .005, .995)
    le["p_mid"] = np.clip(le.mid / 100, .005, .995)
    y = le.no_wins.astype(float).values
    for c in ("A", "B", "M", "mid"):
        pc = le[f"p_{c}"].values; le[f"ll_{c}"] = -(y * np.log(pc) + (1 - y) * np.log(1 - pc)); le[f"br_{c}"] = (pc - y) ** 2
    le["rem_mkt_dummy"] = 0
    # net P&L at the ASK (taker) and at MID, both sides; rule fixed before EVAL: trade when model edge >= 3c after fee; model B (market + features) and A (market-free)
    for nm in ("A", "B"):
        p = le[f"p_{nm}"].values; win = 100 * le.no_wins.values
        no_cost = le.ask + fee(le.ask, .07); yes_ask = 100 - le.bid; yes_cost = yes_ask + fee(yes_ask, .07)
        for th in (0, 3, 5):
            sel_no = (100 * p - no_cost) >= th; sel_yes = (100 * (1 - p) - yes_cost) >= th
            le[f"pnl_{nm}_{th}"] = np.where(sel_no, win - no_cost, np.where(sel_yes, (100 - win) - yes_cost, np.nan))
            le[f"pnlmid_{nm}_{th}"] = np.where(sel_no, win - le.mid - fee(le.mid, .0175), np.where(sel_yes, (100 - win) - (100 - le.mid) - fee(100 - le.mid, .0175), np.nan))
            le[f"side_{nm}_{th}"] = np.where(sel_no, "NO", np.where(sel_yes, "YES", ""))
    rows.append(le.assign(mark=mark))
    # CRPS of the final-total distribution: market (piecewise-linear CDF through the ladder's NO mids) vs model A / B (empirical residual CDF in the game's margin band)
    LEm = LE[(LE["mark"] == mark) & (LE.age <= 60) & (LE.spread <= 15)]; cr = []
    for r in d.itertuples():
        g = LEm[LEm.espn_id == r.espn_id].sort_values("strike")
        if len(g) < 3: continue
        K = g.strike.values - r.S0; Fm = np.maximum.accumulate(np.clip(g.mid.values / 100, 0, 1)); xs = np.arange(0.0, 80.0, 0.5); ind = (xs >= r.y).astype(float)
        Fmk = np.interp(xs, np.r_[0.0, K, 200.0], np.r_[0.0, Fm, 1.0]); out_ = dict(espn_id=r.espn_id, mark=mark, split="DEV" if r.date <= DEVEND else "EVAL", crps_M=float(((Fmk - ind) ** 2).sum() * 0.5))
        # smooth market benchmark: the normal CDF (mean, sd) that best fits the ladder's NO mids (least squares on a grid)
        best = (1e9, None)
        for m_ in np.arange(max(1.0, r.rem_mkt - 12), r.rem_mkt + 12.01, 0.5):
            for s_ in (3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 17):
                e2 = ((0.5 * (1 + np.vectorize(math.erf)((K - m_) / (s_ * math.sqrt(2)))) - np.clip(g.mid.values / 100, 0, 1)) ** 2).sum()
                if e2 < best[0]: best = (e2, (m_, s_))
        Fn = 0.5 * (1 + np.vectorize(math.erf)((xs - best[1][0]) / (best[1][1] * math.sqrt(2)))); out_["crps_Mn"] = float(((Fn - ind) ** 2).sum() * 0.5)
        for nm, mu in (("A", r.muA), ("B", r.muB)):
            rr = resid[nm][int(r.band)]; Fx = (np.searchsorted(rr, xs - mu, side="right") + 0.5) / (len(rr) + 1); out_[f"crps_{nm}"] = float(((Fx - ind) ** 2).sum() * 0.5)
        cr.append(out_)
    pd.DataFrame(cr).to_parquet(NB / f"data/endgame_crps_{mark}.parquet")
LS = pd.concat(rows, ignore_index=True); keep = [c for c in LS.columns if not c.startswith("qty_") and not c.startswith("tfill") and not c.startswith("mo_")]
LS[keep].to_parquet(NB / "data/endgame_strike_scores.parquet"); json.dump(res, open(NB / "data/endgame_model_summary.json", "w"), indent=1, default=float); gm.to_parquet(NB / "data/endgame_game_marks.parquet")
print(json.dumps({m: {k: v for k, v in r.items() if k != "coef_A"} for m, r in res.items()}, indent=1, default=float))
