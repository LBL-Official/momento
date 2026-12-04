"""Aggregate contracts_<name>.csv into the tables of docs/EXECUTION_EVAL.md. Game-level uncertainty: eligible contracts are clustered by game (bootstrap 4 000 resamples of games,
seed 7; Wilson 95 % for proportions). Usage: summarize.py CONTRACTS.csv"""
import sys, json, numpy as np, pandas as pd
D = pd.read_csv(sys.argv[1]); rng = np.random.default_rng(7)
def wilson(k, n, z=1.96):
    if n == 0: return (np.nan, np.nan)
    p = k / n; d = 1 + z * z / n; c = p + z * z / (2 * n); h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)); return ((c - h) / d, (c + h) / d)
def boot(x, B=4000):
    x = np.asarray(x, float); x = x[~np.isnan(x)]
    if len(x) == 0: return (np.nan, np.nan, np.nan)
    m = rng.choice(x, size=(B, len(x))).mean(1); return (x.mean(), *np.quantile(m, [.025, .975]))
out = {}
games = D.drop_duplicates("gid"); out["games_with_window"] = int(len(games)); out["contracts"] = int(len(D))
out["games_hour_pulled"] = int(D[D.hour_pulled].gid.nunique())
G = D.groupby("gid")
out["games_any_state_ok"] = int(G.state_ok.any().sum()); out["games_both_state_ok"] = int(G.state_ok.all().sum())
out["games_any_rows_in_window"] = int((G.n_rows_win.sum() > 0).sum()); out["games_any_trades_in_window"] = int((G.n_trades_win.sum() > 0).sum())
ok = D[D.state_ok == True]
out["state_ok_contracts"] = int(len(ok)); out["state_age_s_median"] = float(ok.age_s.median()); out["state_age_s_p90"] = float(ok.age_s.quantile(.9))
out["win_min_median"] = float(D.win_s.median() / 60)
out["depth_at_T0_contracts"] = {"bid_qty_med": float(ok.bq0.median()), "ask_qty_med": float(ok.aq0.median()), "d3_bid_med": float(ok.d3b0.median()), "d3_ask_med": float(ok.d3a0.median()),
                                "bid_qty_ge_100": float((ok.bq0 >= 100).mean()), "ask_qty_ge_100": float((ok.aq0 >= 100).mean())}
el = D[D.eligible == True].copy(); out["eligible"] = int(len(el)); out["eligible_games"] = int(el.gid.nunique())
out["eligible_by_date"] = el.groupby("date").size().to_dict()
out["mid0_buckets_all_state_ok"] = pd.cut(ok.mid0, [0, 40, 50, 55, 60, 70, 75, 80, 101]).value_counts().sort_index().astype(int).rename(str).to_dict()
out["touch_naive"] = {"eligible_touch_63_any": float(el.touch_buy_any.mean()), "eligible_touch_69_any": float(el.touch_sell_any.mean()),
                      "eligible_touch_both": float((el.touch_buy_any & el.touch_sell_any).mean()), "eligible_won": float(el.won.dropna().astype(float).mean()), "n_won_known": int(el.won.notna().sum())}
models = {}
for m in ("C", "Q", "O"):
    r = {}
    n = len(el)
    ent = el[f"{m}_entry"] == True; rt = el[f"{m}_outcome"] == "round_trip"; eo = el[f"{m}_outcome"] == "entry_only"
    r["n"] = n; r["entry"] = int(ent.sum()); r["entry_rate"] = (ent.mean(), *wilson(ent.sum(), n)); r["entry_marketable"] = int((el[f"{m}_entry_marketable"] == True).sum())
    r["round_trip"] = int(rt.sum()); r["round_trip_rate_of_eligible"] = (rt.mean(), *wilson(rt.sum(), n)); r["exit_rate_given_entry"] = (rt.sum() / max(ent.sum(), 1), *wilson(rt.sum(), ent.sum()))
    r["entry_only"] = int(eo.sum())
    r["entry_wait_s_median"] = float(el.loc[ent, f"{m}_entry_wait_s"].median()) if ent.any() else None
    r["exit_wait_s_median"] = float(el.loc[rt, f"{m}_exit_wait_s"].median()) if rt.any() else None
    # per-eligible-game net cents per contract (no entry = 0), by end-of-window disposition of an open position
    base = el[f"{m}_pnl_net"].fillna(0.0)
    for disp, col in (("flat_at_window_end_taker", f"{m}_pnl_flat_net"), ("hold_to_settlement", f"{m}_pnl_hold_net")):
        v = base.copy(); eo_idx = eo & el[col].notna(); v[eo] = el.loc[eo, col]
        v[eo & el[col].isna()] = np.nan
        r[f"per_game_net_c_{disp}"] = boot(v.values)
    r["per_round_trip_net_c"] = boot(el.loc[rt, f"{m}_pnl_net"].values)
    r["round_trip_gross_c_mean"] = float(el.loc[rt, f"{m}_pnl_gross"].mean()) if rt.any() else None
    r["round_trip_fees_c_mean"] = float(el.loc[rt, f"{m}_fees"].mean()) if rt.any() else None
    r["per_entry_only_flat_net_c"] = boot(el.loc[eo, f"{m}_pnl_flat_net"].values); r["per_entry_only_hold_net_c"] = boot(el.loc[eo, f"{m}_pnl_hold_net"].values)
    r["p_loss_entry_only_flat"] = float((el.loc[eo, f"{m}_pnl_flat_net"] < 0).mean()) if eo.any() else None
    models[m] = r
out["models"] = models
# cohort split: entry that is marketable at halftime (ask <= buy price: a taker fill at the touch) vs a resting bid (price must come to us)
coh = {}
for m in ("C", "O"):
    for name, mask in (("marketable_at_T0", el[f"{m}_entry_marketable"] == True), ("resting_bid", (el[f"{m}_entry_marketable"] != True))):
        sub = el[mask]; n = len(sub); ent = sub[f"{m}_entry"] == True; rt = sub[f"{m}_outcome"] == "round_trip"; eo = sub[f"{m}_outcome"] == "entry_only"
        v = sub[f"{m}_pnl_net"].fillna(0.0).copy(); v[eo] = sub.loc[eo, f"{m}_pnl_flat_net"]
        coh[f"{m}:{name}"] = {"n": int(n), "entry": int(ent.sum()), "round_trip": int(rt.sum()), "entry_only": int(eo.sum()), "per_game_net_c_flat": boot(v.values), "round_trip_net_c_mean": float(sub.loc[rt, f"{m}_pnl_net"].mean()) if rt.any() else None}
out["cohorts"] = coh
json.dump(out, open(sys.argv[1].replace(".csv", "_summary.json"), "w"), indent=1, default=lambda o: None if isinstance(o, float) and np.isnan(o) else (o.item() if hasattr(o, "item") else str(o)))
print(json.dumps(out, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))[:6000])
