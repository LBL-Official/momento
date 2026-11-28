"""All descriptive / diagnostic tables for REPORT.md (markdown fragments in out/tables/). Uses out/panel_all.pkl written by evaluate.py."""
import sys, json
sys.path.insert(0, "/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1/code")
import numpy as np, pandas as pd, panel
from lib import *
df = pd.read_pickle("out/panel_all.pkl"); P = np.concatenate([np.load(f)["p"] for f in []]) if False else None
df, P = panel.load_entries(include_rec=True); df = panel.add_history(df)
df["split"] = np.where(df.date <= "2026-11-17", "DEV", np.where(df.src.eq("recorder"), "EVAL2", "EVAL1"))
df["ev"] = df.split.isin(["EVAL1", "EVAL2"]); df["SPL"] = np.where(df.ev, "EVAL", "DEV")
o = panel.policies(df, P); codes = pd.factorize(df.espn_id)[0]
df["settle"] = o["settle"]; df["scalp10n"] = o["scalp_10_nto"]; df["scalp10f"] = o["scalp_10_5m"]; df["scalp20n"] = o["scalp_20_nto"]
for t in (10, 20): df[f"hit{t}"] = o[f"reach_{t}"].astype(float); df[f"unr{t}"] = (~o[f"reachable_{t}"]).astype(float)
for k in ("mfe_nto", "mae_nto", "mfe_5m", "mae_5m", "dd_10"): df[k] = o[k]
df["win"] = df.no_wins.astype(float)
def md(t, floatfmt=".1f"):
    f = lambda v: (format(v, floatfmt) if isinstance(v, (float, np.floating)) and v == v else ("" if isinstance(v, (float, np.floating)) else str(v)))
    t = t.reset_index() if t.index.name or isinstance(t.index, pd.MultiIndex) else t
    cols = [str(c) for c in t.columns]
    return "\n".join(["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)] + ["| " + " | ".join(f(v) for v in r) + " |" for r in t.itertuples(index=False)])
def gcell(sub, cols):
    """equal-game weighting: mean per game of each col, then mean over games"""
    g = sub.groupby("espn_id")[cols].mean()
    return g.mean(), len(g)
def boot(sub, col, B=1000, seed=1):
    g = sub.groupby("espn_id")[col].mean().values
    if len(g) < 5: return (np.nan, np.nan)
    r = np.random.default_rng(seed); m = g[r.integers(0, len(g), (B, len(g)))].mean(axis=1); return np.percentile(m, 2.5), np.percentile(m, 97.5)
elig = df[(df.spread <= 10) & (df.no_bid >= 20) & (df.no_bid <= 95) & np.isfinite(df.accel) & (df.H1 >= 20)].copy()
W = lambda t, f: open(f"out/tables/{f}", "w").write(t)

# --- A. definition of low scoring (DEV-learned)
rows = []
for w in ("HALF", "TO1"):
    g = df[(df.window == w) & (df.SPL == "DEV")].drop_duplicates("espn_id")
    rows.append(dict(window=w, dev_games=len(g), H1_mean=g.H1.mean(), H1_p25=g.H1.quantile(.25), H1_p10=g.H1.quantile(.10), surprise_sd=g.surprise.std(), surprise_p25=g.surprise.quantile(.25), surprise_p10=g.surprise.quantile(.10),
                     corr_surprise_vs_H1pct=g[["surprise", "H1_pct"]].corr().iloc[0, 1]))
A = pd.DataFrame(rows); W(md(A, ".2f"), "A_definitions.md")
g = df[(df.window == "HALF") & df.surprise.notna()].drop_duplicates("espn_id")
g["abs_low"] = g.H1 <= 62.0   # DEV p25 H1 value printed in table A; used as a label only
q25 = A.set_index("window").loc["HALF", "surprise_p25"]
g["sur_low"] = g.surprise <= q25
ct = pd.crosstab([g.SPL, g.abs_low], g.sur_low); W(md(ct, ".0f"), "A_cross_abs_vs_surprise.md")

# --- B. acceleration x settlement/scalp (10pp bands) for entries priced 60-90 and all, by split
elig["accb"] = pd.cut(elig.accel, list(range(-60, 131, 10)) + [999], right=False)
def band_table(sub, label):
    out = []
    for b, s in sub.groupby("accb", observed=True):
        if s.espn_id.nunique() < 8: continue
        m, n = gcell(s, ["no_bid", "win", "settle", "scalp10n", "scalp10f", "hit10", "hit20", "unr20", "spread"])
        lo, hi = boot(s, "settle"); out.append(dict(band=str(b), games=n, entries=len(s), bid=m.no_bid, spread=m.spread, win=m.win, settle_EV=m.settle, settle_lo=lo, settle_hi=hi, scalp10_nto=m.scalp10n, scalp10_5m=m.scalp10f, hit10_ever=m.hit10, hit20_ever=m.hit20, unreach20=m.unr20))
    return pd.DataFrame(out)
for lab, lo_, hi_ in (("60-90", 60, 91), ("all20-95", 20, 96)):
    for spl in ("DEV", "EVAL"):
        s = elig[(elig.SPL == spl) & (elig.no_bid >= lo_) & (elig.no_bid < hi_)]
        W(md(band_table(s, lab), ".2f"), f"B_accel_bands_bid{lab}_{spl}.md")

# --- B2. price-adjusted: settle EV minus the 5c price-bin mean (price bins fitted on the SAME split), by acceleration band
def adj_table(spl):
    s = elig[(elig.SPL == spl) & (elig.no_bid >= 40)].copy(); s["pb"] = (s.no_bid // 5) * 5
    s["resid"] = s.settle - s.groupby("pb").settle.transform("mean"); s["resid_scalp"] = s.scalp10n - s.groupby("pb").scalp10n.transform("mean")
    out = []
    for b, x in s.groupby("accb", observed=True):
        if x.espn_id.nunique() < 8: continue
        lo, hi = boot(x, "resid"); out.append(dict(band=str(b), games=x.espn_id.nunique(), entries=len(x), resid_settle=x.groupby("espn_id").resid.mean().mean(), lo=lo, hi=hi, resid_scalp10=x.groupby("espn_id").resid_scalp.mean().mean()))
    # slope per 10pp of accel with price-bin FE, game-cluster bootstrap
    def slope(x):
        a = x.accel.values - x.groupby("pb").accel.transform("mean").values; y = x.resid.values
        return (a * y).sum() / (a * a).sum() * 10
    gids = x_ids = s.espn_id.unique(); r = np.random.default_rng(2); sl = []
    gi = {k: v.index.values for k, v in s.groupby("espn_id")}
    for _ in range(300):
        pick = r.choice(len(gids), len(gids)); idx = np.concatenate([gi[gids[i]] for i in pick]); sl.append(slope(s.loc[idx]))
    return pd.DataFrame(out), slope(s), np.percentile(sl, [2.5, 97.5])
for spl in ("DEV", "EVAL"):
    t, sl, ci = adj_table(spl); W(md(t, ".2f") + f"\n\nSlope of settlement EV vs acceleration within 5c price bins (bid >= 40, per +10pp acceleration): {sl:.2f}c  95% CI [{ci[0]:.2f}, {ci[1]:.2f}]  ({spl})\n", f"B2_price_adjusted_{spl}.md")

# --- C. moneyness x price (all accel)
def money_table(spl):
    s = elig[(elig.SPL == spl) & (elig.no_bid >= 40)]
    out = []
    for (mn, pb), x in s.assign(pb=pd.cut(s.no_bid, [40, 60, 75, 90, 96], right=False)).groupby(["money", "pb"], observed=True):
        if x.espn_id.nunique() < 8: continue
        m, n = gcell(x, ["no_bid", "accel", "win", "settle", "scalp10n", "hit10"]); out.append(dict(money=mn, bid_band=str(pb), games=n, entries=len(x), bid=m.no_bid, accel=m.accel, win=m.win, settle_EV=m.settle, scalp10_nto=m.scalp10n, hit10_ever=m.hit10))
    return pd.DataFrame(out)
for spl in ("DEV", "EVAL"): W(md(money_table(spl), ".2f"), f"C_moneyness_{spl}.md")

# --- D. paired within-game: higher strike vs the ATM strike of the same game-window
def paired(spl):
    s = elig[(elig.SPL == spl)]; out = []
    for off in (1, 2, 3):
        rows = []
        for (gid, w), x in s.groupby(["espn_id", "window"]):
            a = x[x.atm_offset == 0]; h = x[x.atm_offset == off]
            if len(a) and len(h):
                a, h = a.iloc[0], h.iloc[0]
                rows.append(dict(espn_id=gid, extra_cost=h.no_bid - a.no_bid, extra_settle_return=h.settle - a.settle, extra_scalp=h.scalp10n - a.scalp10n, extra_accel=h.accel - a.accel,
                                 same_outcome=float(h.no_wins == a.no_wins), win_gain=float(h.no_wins) - float(a.no_wins), hi_bid=h.no_bid))
        if rows:
            d = pd.DataFrame(rows); m = d.groupby("espn_id").mean().mean(); lo, hi = boot(d.assign(v=d.extra_settle_return), "v")
            out.append(dict(pair=f"ATM+{off} vs ATM", games=d.espn_id.nunique(), pairs=len(d), extra_cost_c=m.extra_cost, extra_accel_pp=m.extra_accel, extra_settle_return_c=m.extra_settle_return, lo=lo, hi=hi, extra_scalp10_nto=m.extra_scalp, same_outcome_share=m.same_outcome))
    return pd.DataFrame(out)
for spl in ("DEV", "EVAL"): W(md(paired(spl), ".2f"), f"D_paired_{spl}.md")

# --- F. low-scoring vs controls at HALF, price 60-90, accel >= 30
def lowctl(spl):
    s = elig[(elig.SPL == spl) & (elig.window == "HALF") & (elig.no_bid >= 60) & (elig.no_bid < 90) & elig.surprise.notna() & (elig.accel >= 30)]
    qs = json.load(open("out/candidate_frozen.json"))["secondary_low_scoring"]["surprise_max"]
    out = []
    for lab, x in (("surprise <= DEV q25", s[s.surprise <= qs]), ("ordinary (|surprise| <= 4)", s[s.surprise.abs() <= 4]), ("high (>= +7.5)", s[s.surprise >= 7.5])):
        if x.espn_id.nunique() < 5: continue
        m, n = gcell(x, ["no_bid", "accel", "win", "settle", "scalp10n", "scalp10f", "hit10"]); lo, hi = boot(x, "settle")
        out.append(dict(first_half=lab, games=n, entries=len(x), bid=m.no_bid, accel=m.accel, win=m.win, settle_EV=m.settle, lo=lo, hi=hi, scalp10_nto=m.scalp10n, scalp10_5m=m.scalp10f, hit10=m.hit10))
    return pd.DataFrame(out)
for spl in ("DEV", "EVAL"): W(md(lowctl(spl), ".2f"), f"F_lowscoring_{spl}.md")

# --- G. recovery and repricing for ITM 75-90 / accel >= 40 (the dev region), HALF + TO1
def repricing(spl):
    s = df[(df.SPL == spl) & (df.spread <= 10) & (df.no_bid >= 75) & (df.no_bid < 90) & (df.accel >= 40) & (df.atm_offset >= 1)].copy()
    out = []
    for w, x in s.groupby("window"):
        x = x.copy(); x["d_bid300"] = x.bid_300 - x.no_bid; x["d_med300"] = x.med_300 - x.median0; x["d_nbr300"] = x.nbrmid_300; x["d_mid300"] = x.mid_300 - x.mid
        x["game_min_300"] = x.el_300 - x.el_entry
        out.append(dict(window=w, games=x.espn_id.nunique(), entries=len(x), dbid_5m=x.d_bid300.mean(), dmid_5m=x.d_mid300.mean(), dnbr_mid_5m=x.d_nbr300.mean(), dmedian_pts_5m=x.d_med300.mean(), corr_dbid_dmedian=x[["d_bid300", "d_med300"]].corr().iloc[0, 1], game_min_elapsed_5m=x.game_min_300.mean(),
                        bid_30s=(x.bid_30 - x.no_bid).mean(), bid_1m=(x.bid_60 - x.no_bid).mean(), bid_3m=(x.bid_180 - x.no_bid).mean(), bid_5m=(x.bid_300 - x.no_bid).mean(), bid_nto=(x.bid_nto - x.no_bid).mean(), mfe_nto=x.mfe_nto.mean(), mae_nto=x.mae_nto.mean(), dd10=x.dd_10.mean()))
    return pd.DataFrame(out)
for spl in ("DEV", "EVAL"): W(md(repricing(spl), ".2f"), f"G_repricing_{spl}.md")

# --- H. price sensitivity (bid / mid / ask) for the primary and for the whole accel>=40 population
cand = json.load(open("out/candidate_frozen.json"))["primary"]
om = panel.policies(df, P, entry="mid"); oa = panel.policies(df, P, entry="no_ask")
rows = []
for lab, base in (("primary cell", (df.window == "HALF") & (df.accel >= 40) & (df.accel < 60) & (df.no_bid >= 75) & (df.no_bid < 90) & (df.atm_offset >= 1) & (df.spread <= 10)),
                  ("all HALF accel>=40, bid 60-90", (df.window == "HALF") & (df.accel >= 40) & (df.no_bid >= 60) & (df.no_bid < 90) & (df.spread <= 10))):
    for spl in ("DEV", "EVAL"):
        m = (base & (df.SPL == spl)).values
        if not m.any(): continue
        r = dict(set=lab, split=spl, games=len(np.unique(codes[m])), entries=int(m.sum()))
        for nm, oo in (("bid", o), ("mid", om), ("ask", oa)):
            r[f"settle_{nm}"] = game_means(codes, oo["settle"], m)[0].mean(); r[f"scalp10nto_{nm}"] = game_means(codes, oo["scalp_10_nto"], m)[0].mean(); r[f"scalp10_5m_{nm}"] = game_means(codes, oo["scalp_10_5m"], m)[0].mean()
        rows.append(r)
W(md(pd.DataFrame(rows), ".2f"), "H_price_sensitivity.md")
# --- I. headline sanity: population summary
pop = df.groupby(["SPL", "window"]).agg(games=("espn_id", "nunique"), entries=("espn_id", "size")).reset_index(); W(md(pop, ".0f"), "I_population.md")
print("tables written")
