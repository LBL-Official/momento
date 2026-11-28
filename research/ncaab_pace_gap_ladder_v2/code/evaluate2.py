"""Score the five frozen candidates once on EVAL1, EVAL2, pooled; vol conditioning; replication of the DEV top cells; descriptive ladder x exit table. Writes out/eval_results.json and out/tables/*.md"""
import sys, json
sys.path.insert(0, "/Users/user/Desktop/Momento/research/ncaab_pace_gap_ladder_v2/code")
from lib2 import *
Path(ROOT / "out/tables").mkdir(exist_ok=True)
df, P = load_all(); C = json.load(open(ROOT / "out/candidate_frozen.json"))
ex = exit_grid(); out, aux = simulate(df, P, ex); om, _ = simulate(df, P, ex, "mid"); oa, _ = simulate(df, P, ex, "no_ask")
codes = pd.factorize(df.espn_id + "|" + df.window)[0]
Q25, H63 = C["Q25"], C["H63"]
popm = {"low_abs": (df.H1 <= H63).values, "low_sur": (df.surprise <= Q25).values, "either": ((df.H1 <= H63) | (df.surprise <= Q25)).values, "all": np.ones(len(df), bool)}
off = df.atm_offset.values
bk = {"ATM": off == 0, "OTM1": off == -1, "OTM2+": off <= -2, "ITM1+": off >= 1, "ATM+OTM1": (off == 0) | (off == -1), "L3": (off >= -1) & (off <= 1), "BAND": np.ones(len(df), bool)}
def cmask(c):
    return ((df.window == c["window"]).values & popm[c["pop"]] & (df.gap.values >= c["gap_floor"]) & (df.no_bid.values >= c["bid_lo"]) & (df.no_bid.values < c["bid_hi"]) & bk[c["basket"]])
def gmean(v, m):
    c = codes[m]; u, inv = np.unique(c, return_inverse=True); return np.bincount(inv, weights=v[m]) / np.bincount(inv)
def stat(v, m):
    g = gmean(v, m) if m.any() else np.array([])
    if len(g) < 3: return dict(games=len(g), mean=np.nan, lo=np.nan, hi=np.nan, best=np.nan)
    r = np.random.default_rng(0); b = g[r.integers(0, len(g), (2000, len(g)))].mean(axis=1)
    return dict(games=len(g), mean=float(g.mean()), lo=float(np.percentile(b, 2.5)), hi=float(np.percentile(b, 97.5)), best=float(g.max() / g.sum()) if g.sum() > 0 else np.nan)
vol_cut = {w: tuple(df[(df.split == "DEV") & (df.window == w)].drop_duplicates(["espn_id"]).vol_med.quantile([1 / 3, 2 / 3])) for w in ("HALF", "TO1")}
res = {}; rows = []
hold = "TP-|SL-|settle"
for name in ("primary", "stop", "rev", "ladder", "lowscoring"):
    c = C[name]; m0 = cmask(c); nm = c["exit"]
    for sp in ("DEV", "EVAL1", "EVAL2", "EVAL"):
        sel = (df.split == sp).values if sp != "EVAL" else df.split.isin(["EVAL1", "EVAL2"]).values
        m = m0 & sel; r = dict(cand=name, split=sp, window=c["window"], pop=c["pop"], gap_floor=c["gap_floor"], bid=f"{c['bid_lo']}-{c['bid_hi']}", basket=c["basket"], exit=nm)
        if not m.any(): rows.append(r | dict(games=0)); continue
        s = stat(out[nm], m); h = stat(out[hold], m)
        r |= dict(games=s["games"], entries=int(m.sum()), bid_mean=float(df.no_bid[m].mean()), gap_mean=float(df.gap[m].mean()), win=float(gmean(df.no_wins.values.astype(float), m).mean()),
                  net=s["mean"], lo=s["lo"], hi=s["hi"], best_share=s["best"], hold_net=h["mean"], hold_lo=h["lo"], hold_hi=h["hi"], net_mid=stat(om[nm], m)["mean"], net_ask=stat(oa[nm], m)["mean"],
                  hit10=float(gmean((aux["mx"].max(axis=1) >= aux["e"] + 10).astype(float), m).mean()), hit20=float(gmean((aux["mx"].max(axis=1) >= aux["e"] + 20).astype(float), m).mean()),
                  dd60m=float(gmean(np.where((aux["mn"][:, :720] >= 0).any(axis=1), np.where(aux["mn"][:, :720] >= 0, aux["mn"][:, :720], 999).min(axis=1) - aux["e"], np.nan), m).mean()))
        rows.append(r)
T = pd.DataFrame(rows); T.to_json(ROOT / "out/eval_results.json", orient="records", indent=1)
def f(v, d=1): return "" if v != v else f"{v:.{d}f}"
L1 = ["| cand | sample | window | population | gap | NO bid | basket | exit | games (entries) | win | net EV c/contract [95% CI] | hold-to-settle EV [CI] | mid / ask entry | +10c / +20c touched | worst bid in 60 min vs entry | best game |", "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
for r in T.itertuples():
    if r.games == 0: L1.append(f"| {r.cand} | {r.split} | | | | | | | 0 | | | | | | | |"); continue
    L1.append(f"| **{r.cand}** | {r.split} | {r.window} | {r.pop} | >= {100*r.gap_floor:.0f}% | {r.bid} | {r.basket} | {r.exit} | {r.games} ({r.entries}) | {100*r.win:.0f}% | **{f(r.net,2)}** [{f(r.lo)}, {f(r.hi)}] | {f(r.hold_net,2)} [{f(r.hold_lo)}, {f(r.hold_hi)}] | {f(r.net_mid)} / {f(r.net_ask)} | {100*r.hit10:.0f}% / {100*r.hit20:.0f}% | {f(r.dd60m)} | {"" if r.best_share != r.best_share else format(100*r.best_share, ".0f") + "%"} |")
open(ROOT / "out/tables/candidates.md", "w").write("\n".join(L1))
# replication of DEV top cells
Rg = pd.read_parquet(ROOT / "out/dev_grid.parquet").sort_values("score", ascending=False).head(200); rep = []
for r in Rg.itertuples():
    m = cmask(dict(window=r.window, pop=r.pop, gap_floor=r.gap_floor, bid_lo=r.bid_lo, bid_hi=r.bid_hi, basket=r.basket)) & df.split.isin(["EVAL1", "EVAL2"]).values
    rep.append((r.score, r.mean, stat(out[r.exit], m)["mean"] if m.any() else np.nan, int(len(np.unique(codes[m]))) if m.any() else 0, r.exit))
Rp = pd.DataFrame(rep, columns=["dev_score", "dev_mean", "eval_mean", "eval_games", "exit"]).dropna()
rp = {f"top{k}": dict(positive_share=float((Rp.head(k).eval_mean > 0).mean()), dev=float(Rp.head(k).dev_mean.mean()), evalm=float(Rp.head(k).eval_mean.mean())) for k in (20, 50, 200)}
rp["corr"] = float(np.corrcoef(Rp.dev_mean, Rp.eval_mean)[0, 1]); json.dump(rp, open(ROOT / "out/replicate_top.json", "w"), indent=1)
# descriptive: the owner's setup, low 30s / low 40s NO, by basket and exit, low-scoring vs all, gap >= 15%
exs = [hold, "TP12|SL-|nto", "TP16|SL-|nto", "TP20|SL-|settle", "TP12|SL12|nto", "TP16|SL20|nto", "TP-|SL12|settle", "TP-|SL-|REVhalf|settle", "TP-|SL-|REV25|settle"]
D = []
for w in ("HALF", "TO1"):
    for pn in ("either", "all"):
        for (b0, b1) in ((30, 40), (40, 50)):
            for bn in ("OTM2+", "OTM1", "ATM", "ITM1+", "L3"):
                m0 = (df.window == w).values & popm[pn] & (df.gap.values >= 0.15) & (df.no_bid.values >= b0) & (df.no_bid.values < b1) & bk[bn]
                for sp in ("DEV", "EVAL"):
                    m = m0 & ((df.split == "DEV").values if sp == "DEV" else df.split.isin(["EVAL1", "EVAL2"]).values)
                    if len(np.unique(codes[m])) < 8: continue
                    r = dict(window=w, pop=pn, bid=f"{b0}-{b1}", basket=bn, sample=sp, games=len(np.unique(codes[m])), win=float(gmean(df.no_wins.values.astype(float), m).mean()))
                    for e_ in exs: r[e_] = float(gmean(out[e_], m).mean())
                    D.append(r)
Dd = pd.DataFrame(D); Dd.to_csv(ROOT / "out/tables/descriptive_ladder_exits.csv", index=False)
# vol conditioning on the pooled, price 30-60, gap>=15% hold-to-settlement and TP12 nto, by DEV-learned tercile of vol_med and mkt_sd
V = []
for w in ("HALF", "TO1"):
    lo_, hi_ = vol_cut[w]
    for sp in ("DEV", "EVAL"):
        base = (df.window == w).values & (df.gap.values >= 0.15) & (df.no_bid.values >= 30) & (df.no_bid.values < 60) & ((df.split == "DEV").values if sp == "DEV" else df.split.isin(["EVAL1", "EVAL2"]).values)
        for lab, mm in (("vol_med low", df.vol_med.values <= lo_), ("vol_med mid", (df.vol_med.values > lo_) & (df.vol_med.values <= hi_)), ("vol_med high", df.vol_med.values > hi_)):
            m = base & mm
            if len(np.unique(codes[m])) < 8: continue
            V.append(dict(window=w, sample=sp, tercile=lab, games=len(np.unique(codes[m])), win=float(gmean(df.no_wins.values.astype(float), m).mean()), hold=float(gmean(out[hold], m).mean()), tp12_nto=float(gmean(out["TP12|SL-|nto"], m).mean()), sl12=float(gmean(out["TP-|SL12|settle"], m).mean()), cut=f"{lo_:.2f}/{hi_:.2f}"))
pd.DataFrame(V).to_csv(ROOT / "out/tables/vol_terciles.csv", index=False)
print(open(ROOT / "out/tables/candidates.md").read()); print(json.dumps(rp)); print(pd.DataFrame(V).round(2).to_string())
