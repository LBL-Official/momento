import sys, json, numpy as np, pandas as pd
X = sys.argv[1]; D = pd.read_csv(f"{X}/contracts_primary.csv"); el = D[D.eligible == True]
o = {}
bad = D[D.state_ok != True]
o["not_ok_contracts"] = int(len(bad)); o["not_ok_no_ask"] = int(bad.ask0.isna().sum()); o["not_ok_no_bid"] = int(bad.bid0.isna().sum()); o["not_ok_no_row"] = int((bad.age_s.isna()).sum())
o["not_ok_both_sides_games_extreme"] = int(((D.groupby("gid").state_ok.any() == False)).sum())
g = D.groupby("gid").agg(ok=("state_ok", "any"), date=("date", "first"), rows=("n_rows_win", "sum"), trades=("n_trades_win", "sum"))
g["period"] = np.where(g.date < "2026-11-28", "2026-11-01..11-12", "2026-11-29..12-04")
o["coverage_by_period"] = g.groupby("period").agg(games=("ok", "size"), two_sided_book=("ok", "sum"), rows_in_window=("rows", lambda s: int((s > 0).sum())), trades_in_window=("trades", lambda s: int((s > 0).sum()))).to_dict("index")
o["eligible_depth_T0"] = {"n": int(len(el)), "bid_qty_med": float(el.bq0.median()), "ask_qty_med": float(el.aq0.median()), "ask_qty_ge_lot100": float((el.aq0 >= 100).mean()), "bid_qty_ge_lot100": float((el.bq0 >= 100).mean()),
                          "d3_bid_med": float(el.d3b0.median()), "d3_ask_med": float(el.d3a0.median()), "spread_c_med": float((el.ask0 - el.bid0).median())}
mk = el[el.C_entry_marketable == True]; o["marketable_entries"] = {"n": int(len(mk)), "disp_ask_qty_ge_100": float((mk.aq0 >= 100).mean()), "entry_price_mean": float(mk.C_p_entry.mean() / 100)}
for per, sub in el.assign(period=np.where(el.date < "2026-11-28", "early", "late")).groupby("period"):
    ent = sub.C_entry == True; rt = sub.C_outcome == "round_trip"; eo = sub.C_outcome == "entry_only"
    v = sub.C_pnl_net.fillna(0).copy(); v[eo] = sub.loc[eo, "C_pnl_flat_net"]
    o[f"period_{per}_C"] = {"n": int(len(sub)), "entry": int(ent.sum()), "round_trip": int(rt.sum()), "per_game_net_c_flat_mean": float(v.mean())}
rt = el[el.C_outcome == "round_trip"]
o["round_trip_net_unrounded_mean_c"] = float(rt.C_pnl_net_unrounded.mean()); o["round_trip_net_cent_ceil_mean_c"] = float(rt.C_pnl_net.mean())
o["exit_taker_share_rt"] = float((rt.C_exit_taker == True).mean()); o["entry_taker_share_rt"] = float((rt.C_entry_taker == True).mean())
o["entry_only_bidT_missing"] = int(el[el.C_outcome == "entry_only"].C_bidT.isna().sum())
o["entry_only_flat_exit_price_mean"] = float(el[el.C_outcome == "entry_only"].C_bidT.mean())
# who wins entry-only under hold: team won rate among entry-only
eo = el[el.C_outcome == "entry_only"]; o["entry_only_won_rate"] = float(eo.won.dropna().astype(float).mean()); o["entry_only_n"] = int(len(eo))
cols = ["gid", "date", "side", "ticker", "mid0", "bid0", "ask0", "bq0", "aq0", "age_s", "win_s", "touch_buy_any", "touch_sell_any", "won"]
for m in "CO": cols += [f"{m}_outcome", f"{m}_p_entry", f"{m}_entry_marketable", f"{m}_entry_wait_s", f"{m}_exit_wait_s", f"{m}_pnl_gross", f"{m}_fees", f"{m}_pnl_net", f"{m}_pnl_flat_net", f"{m}_pnl_hold_net"]
el[cols].round(3).to_csv(f"{X}/per_game_primary.csv", index=False)
json.dump(o, open(f"{X}/extras.json", "w"), indent=1, default=lambda x: x.item() if hasattr(x, "item") else str(x)); print(json.dumps(o, indent=1, default=lambda x: x.item() if hasattr(x, "item") else str(x)))
