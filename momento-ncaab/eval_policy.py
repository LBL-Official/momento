"""Historical evaluation of the strike-selection rule on the archived NCAAB totals ladder panel (2026-11-02 .. 11-23, DEV + EVAL splits).
Reads ~/MomentoArchive/ncaab/h2pace/panel/ladder_scored.parquet (full ladder at each decision state: all strikes, quote age, taker ask, settlement).
Models are the P5 2024-26 history (strictly earlier than every game scored). Nothing is fitted on the panel. The forward holdout (11-25 onward) is NOT read.
Top-of-book prices only: P&L is per contract at the displayed ask plus the exact fee on a 100-lot order; NO size-specific claims.
Output: hist/policy_eval.json.  Research only; places no orders."""
import json, math, sys, time
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).parent))
import calc, dists, house

PANEL = Path.home() / "MomentoArchive/ncaab/h2pace/panel"
OUT = Path(__file__).parent / "hist" / "policy_eval.json"
L = pd.read_parquet(PANEL / "ladder_scored.parquet"); G = pd.read_parquet(PANEL / "games.parquet")[["espn_id", "pre_total", "final_total", "sched_date", "split"]]
L = L.drop(columns=[c for c in ("pre_total", "sched_date") if c in L.columns]).merge(G, on="espn_id", how="left", suffixes=("", "_g"))
L = L[(L.sched_date <= "2026-11-23") & L.under.notna() & L.margin.notna()].copy()                    # forward boundary respected
L["floor"] = np.floor(L.strike)
L["spread"] = L.yes_ask - L.yes_bid
ok = (L.quote_age_s <= 60) & L.no_ask_taker.notna() & (L.no_ask_taker.between(.03, .97)) & (L.spread <= .10) & (L.strike >= L.S) & L.m.between(2, 39)
E = L[ok].copy()
print("eligible rows", len(E), "decision states", E.groupby(["espn_id", "panel", "t_dec"]).ngroups, "games", E.espn_id.nunique(), flush=True)

def fee_c(p): return calc.fee(100, p)        # cents per contract on a 100-lot taker order (rounded up to the cent)
ph, phs, rows = [], [], []
t0 = time.time()
for (gid, pan, t), g in E.groupby(["espn_id", "panel", "t_dec"], sort=False):
    r0 = g.iloc[0]; S, m, mg = int(r0.S), float(r0.m), float(r0.margin); pt = float(r0.pre_total) if pd.notna(r0.pre_total) else None
    hz = house.distribution(S, m, mg, pt); j = int(min(39, max(2, round(40 - m))))
    if hz is None: continue
    use = ["margin", "pt"] if pt else ["margin"]
    _, hp, _ = dists.curve(j, S, {"margin": mg, "pt": pt}, use)
    for r in g.itertuples():
        fl = int(r.floor)
        rows.append((r.espn_id, pan, t, r.split, r.sched_date, r.strike, float(r.quote_age_s), float(r.no_ask_taker), float(r.mid), hz.p_le(fl), hp(fl), bool(r.under), bool(r.primary_strike), pt is not None, S, m))
print("scored in", round(time.time() - t0), "s", flush=True)
D = pd.DataFrame(rows, columns=["gid", "panel", "t", "split", "date", "K", "age", "ask", "mid", "p_house", "p_hist", "under", "primary", "has_pt", "S", "m"])
D["p_mkt"] = 1 - D.mid; D["y"] = D.under.astype(float)
D["cost_c"] = 100 * D.ask + D.ask.map(fee_c)
D["edge_house"] = 100 * D.p_house - D.cost_c; D["edge_hist"] = 100 * D.p_hist - D.cost_c
D["pnl_c"] = 100 * D.y - D.cost_c
rng = np.random.default_rng(11)

def boot(df, f, n=600):
    """Game-clustered bootstrap of f(df)."""
    gids = df.gid.unique(); idx = {g: np.where(df.gid.values == g)[0] for g in gids}; vals = []
    for _ in range(n):
        pick = rng.choice(gids, len(gids)); ii = np.concatenate([idx[g] for g in pick]); vals.append(f(df.iloc[ii]))
    return [float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))]

def ll(p, y): p = np.clip(p, .005, .995); return -(y * np.log(p) + (1 - y) * np.log(1 - p))
def bs(p, y): return (p - y) ** 2
out = {"scope": {"rows": int(len(D)), "states": int(D.groupby(["gid", "panel", "t"]).ngroups), "games": int(D.gid.nunique()), "dates": [D.date.min(), D.date.max()],
                 "panels": D.panel.value_counts().to_dict(), "with_pregame_total": float(D.has_pt.mean()),
                 "note": "models = P5 2024-26 history, never fitted on this panel; DEV+EVAL both used (EVAL already spent by earlier studies); 11-25+ forward holdout untouched; top-of-book prices only"}}
# ---- 1. forecast accuracy across ALL eligible strikes vs raw market
acc = {}
for name, sub in (("all", D), ("HALF", D[D.panel == "HALF"]), ("PRIMARY", D[D.panel == "PRIMARY"]), ("with pregame total", D[D.has_pt])):
    r = {"rows": int(len(sub)), "games": int(sub.gid.nunique())}
    for k in ("p_mkt", "p_house", "p_hist"):
        r[k] = {"logloss": float(ll(sub[k].values, sub.y.values).mean()), "brier": float(bs(sub[k].values, sub.y.values).mean())}
    for k in ("p_house", "p_hist"):
        f = lambda d, k=k: float((ll(d[k].values, d.y.values) - ll(d.p_mkt.values, d.y.values)).mean())
        r[k]["dlogloss_vs_market"] = f(sub); r[k]["dlogloss_ci95"] = boot(sub, f, 300)
    acc[name] = r
out["accuracy_all_eligible_strikes"] = acc
# calibration of raw market and models by probability bin (all strikes)
bins = [0, .1, .25, .4, .6, .75, .9, 1.0001]
cal = {}
for k in ("p_mkt", "p_house", "p_hist"):
    c = pd.cut(D[k], bins, right=False); t_ = D.groupby(c, observed=True).agg(n=("y", "size"), pred=(k, "mean"), real=("y", "mean"), games=("gid", "nunique"))
    cal[k] = [{"bin": str(i), "n": int(r.n), "pred": float(r.pred), "realized": float(r.real), "games": int(r.games)} for i, r in t_.iterrows()]
out["calibration_all_eligible_strikes"] = cal
# ---- 2. the selection rule: one top-ranked strike per decision state, or pass
def policy(df, edge_cols, thr, name):
    d = df.copy(); d["score"] = d[edge_cols].min(axis=1)            # both models must clear when two are listed
    d = d[d.score >= thr]
    top = d.sort_values("score", ascending=False).groupby(["gid", "panel", "t"], sort=False).head(1)
    return top
states = D.groupby(["gid", "panel", "t"]).size().reset_index()[["gid", "panel", "t"]]
res = {}
for name, cols, thr in (("house v0 >= +1.25c", ["edge_house"], 1.25), ("historical baseline >= +1.25c", ["edge_hist"], 1.25), ("both models >= +1.25c", ["edge_house", "edge_hist"], 1.25),
                        ("house v0 >= +5c", ["edge_house"], 5.0), ("both models >= +5c", ["edge_house", "edge_hist"], 5.0)):
    for scope in ("all states", "one decision per game (HALF)", "one decision per game (PRIMARY)"):
        sub = D if scope == "all states" else D[D.panel == ("HALF" if "HALF" in scope else "PRIMARY")]
        top = policy(sub, cols, thr, name); nst = sub.groupby(["gid", "panel", "t"]).ngroups
        tot = top.pnl_c.sum()
        # pnl per eligible state counts passes as zero
        per_state = tot / nst
        gl = sub.gid.unique()
        def f(d, cols=cols, thr=thr, nst=None):
            t2 = policy(d, cols, thr, ""); return float(t2.pnl_c.sum() / max(1, d.groupby(["gid", "panel", "t"]).ngroups))
        res[f"{name} | {scope}"] = {"states": int(nst), "picks": int(len(top)), "coverage": float(len(top) / nst), "unique_games": int(top.gid.nunique()),
            "net_c_per_pick": float(top.pnl_c.mean()) if len(top) else None, "net_c_per_state_incl_passes": float(per_state),
            "ci95_per_state": boot(sub, f, 300) if len(top) else None, "win_rate": float(top.y.mean()) if len(top) else None,
            "avg_displayed_edge_c": float(top[cols].min(axis=1).mean()) if len(top) else None, "median_quote_age_s": float(top.age.median()) if len(top) else None,
            "worst_pick_c": float(top.pnl_c.min()) if len(top) else None, "losing_share": float((top.pnl_c < 0).mean()) if len(top) else None}
out["selected_policy_economics"] = res
# baselines
prim = D[D.primary]
out["baselines"] = {"pass always": {"net_c_per_state": 0.0},
                    "buy primary-strike under at the ask (prior study rule)": {"picks": int(len(prim)), "unique_games": int(prim.gid.nunique()), "net_c_per_pick": float(prim.pnl_c.mean()),
                                                                              "ci95": boot(prim, lambda d: float(d.pnl_c.mean()), 300)}}
# calibration of TOP-RANKED picks: displayed edge vs realized
top = policy(D, ["edge_house"], -999, "house")      # top-ranked per state regardless of threshold
tc = {}
for lab, lo, hi in (("<0", -999, 0), ("0 to +1.25", 0, 1.25), ("+1.25 to +5", 1.25, 5), ("+5 to +10", 5, 10), (">+10", 10, 999)):
    s = top[(top.edge_house >= lo) & (top.edge_house < hi)]
    if len(s) == 0: tc[lab] = {"n": 0}; continue
    f = lambda d: float(d.pnl_c.mean())
    tc[lab] = {"n": int(len(s)), "unique_games": int(s.gid.nunique()), "displayed_edge_c": float(s.edge_house.mean()), "realized_net_c": float(s.pnl_c.mean()),
               "realized_ci95": boot(s, f, 300) if s.gid.nunique() > 5 else None, "p_house_mean": float(s.p_house.mean()), "under_rate": float(s.y.mean()),
               "median_quote_age_s": float(s.age.median()), "hist_edge_c": float(s.edge_hist.mean())}
out["top_ranked_calibration_house"] = tc
D.to_parquet(Path(__file__).parent / "hist" / "policy_eval_rows.parquet")
OUT.write_text(json.dumps(out, indent=1, default=str))
print(json.dumps({k: out[k] for k in ("scope",)}, indent=1)); print(json.dumps(out["accuracy_all_eligible_strikes"]["all"], indent=1))
for k, v in res.items(): print(k, {a: (round(b, 3) if isinstance(b, float) else b) for a, b in v.items() if a != "ci95_per_state"}, v["ci95_per_state"])
print(json.dumps(tc, indent=1)); print(json.dumps(out["baselines"], indent=1))
