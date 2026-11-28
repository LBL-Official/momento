"""UCSB-Lehigh (2026-11-27) worked example. Account history = read-only signed GETs (out/ucsb_account_raw.json, code/pull_ucsb.py); score from the ESPN summary
play wallclock (event time); ladder from the momento-ncaab recorder (starts 00:40:20Z, 48 s AFTER the fills). Development example, not in the panel."""
import json, math, sys, datetime as dt
sys.path.insert(0, "/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1/code")
import numpy as np, pandas as pd, panel
R = json.load(open("out/ucsb_account_raw.json")); fills = [f for f in R["fills"][1]["fills"] if "UCSBLEH" in f["ticker"]]
orders = [o for o in R["orders"][1]["orders"] if "UCSBLEH" in o["ticker"]]; st = [s for s in R["settlements"][1]["settlements"] if "UCSBLEH" in s["ticker"]][0]
out = {"fills": [], "orders": []}
q = sum(float(f["count_fp"]) for f in fills); cost = sum(float(f["count_fp"]) * float(f["no_price_dollars"]) for f in fills); fee = sum(float(f["fee_cost"]) for f in fills)
out["qty"] = q; out["avg_price_c"] = 100 * cost / q; out["fees_usd"] = fee; out["all_in_c"] = 100 * (cost + fee) / q
out["settle_revenue_usd"] = st["revenue"] / 100; out["net_pnl_usd"] = st["revenue"] / 100 - cost - fee; out["net_per_contract_c"] = 100 * out["net_pnl_usd"] / q
out["kalshi_fee_cost_settlement_row"] = float(st["fee_cost"]); out["market_result"] = st["market_result"]
for f in fills: out["fills"].append({k: f[k] for k in ("created_time", "ticker", "action", "side", "count_fp", "no_price_dollars", "is_taker", "fee_cost", "order_id")})
for o in orders: out["orders"].append({k: o.get(k) for k in ("created_time", "ticker", "action", "side", "status", "initial_count_fp", "fill_count_fp", "no_price_dollars", "last_update_time")})
# our fee formula vs Kalshi's fee per fill
chk = []
for f in fills:
    n, p = float(f["count_fp"]), float(f["no_price_dollars"]); chk.append((n, p, 0.0175 * n * p * (1 - p), float(f["fee_cost"])))
out["fee_check_formula_vs_kalshi"] = chk
# math at the two states
def acc(K, S, H1, T):
    d = panel.accel_cols(pd.DataFrame(dict(strike=[K], S=[S], H1=[H1], T=[T]))).iloc[0]; return {k: float(d[k]) for k in ("needed", "h1_rate", "req_rate", "accel")}
out["halftime_state"] = acc(137.5, 56, 56, 20.0); assert abs(out["halftime_state"]["accel"] - 46.4285714) < 1e-4 and out["halftime_state"]["needed"] == 82
# entry state: ESPN event-time score around 00:39:32.010Z (Lehigh layup 15-30 -> 17-30, clock 2:46 -> 2:23, first-half clock). Rate so far uses elapsed first-half minutes.
for lab, S, clk in (("pre_basket", 45, 2 + 46 / 60), ("post_basket", 47, 2 + 23 / 60)):
    el = 20 - clk; T = 20 + clk; K = 137.5
    needed = math.floor(K) + 1 - S; req = needed / T; sofar = S / el
    out[f"entry_state_{lab}"] = dict(S=S, first_half_minutes_left=clk, T=T, needed=needed, req_rate=req, first_half_rate_so_far=sofar, accel_vs_rate_so_far_pct=(req / sofar - 1) * 100, accel_vs_final_H1_rate_pct=(req / (56 / 20) - 1) * 100)
# ladder path from the recorder
L = json.load(open("out/ucsb_ladder.json")); T0 = L[0]["ts"]; rows = []
for r in L:
    x = [q for q in r["rungs"] if q[1] == 137.5]
    if not x: continue
    x = x[0]; yb, ya = x[2], x[3]
    rows.append(dict(ts=r["ts"], period=r["period"], clock=r["clock"], S=r["home"] + r["away"], no_bid=None if ya is None else round(100 * (1 - ya)), no_ask=None if yb is None else round(100 * (1 - yb)), bid_sz=x[7], ask_sz=x[6]))
P = pd.DataFrame(rows).dropna(subset=["no_bid"]); P["t"] = P.ts.map(lambda t: dt.datetime.fromtimestamp(t, dt.UTC).strftime("%H:%M:%S"))
ent = out["all_in_c"]; nx = lambda b: b - float(panel.fee_c(b, panel.TAKER))
FILL_TS = dt.datetime(2026, 11, 28, 0, 39, 32, 10000, tzinfo=dt.UTC).timestamp()
asof = {}
for lab, tsx in (("order1_placed_00:33:59", dt.datetime(2026, 11, 28, 0, 33, 59, tzinfo=dt.UTC).timestamp()), ("order2_placed_00:38:34", dt.datetime(2026, 11, 28, 0, 38, 34, tzinfo=dt.UTC).timestamp()), ("fills_00:39:32.010", FILL_TS)):
    rr = [r for r in L if r["ts"] <= tsx][-1]; x = [q for q in rr["rungs"] if q[1] == 137.5][0]
    S_ = rr["home"] + rr["away"]; clk = rr["clock"]; m, s_ = clk.split(":"); left = int(m) + int(s_) / 60
    T_ = (20 + left) if rr["period"] == 1 else left; needed = 138 - S_
    h1_sofar = S_ / (20 - left) if rr["period"] == 1 else None
    asof[lab] = dict(record_t=dt.datetime.fromtimestamp(rr["ts"], dt.UTC).strftime("%H:%M:%S.%f")[:-3], record_lag_s=round(tsx - rr["ts"], 2), period=rr["period"], clock=clk, score=f'{rr["home"]}-{rr["away"]}', S=S_, espn_receipt_age_s=rr["espn_age"],
                     no_bid=round(100 * (1 - x[3])), no_ask=round(100 * (1 - x[2])), no_bid_sz=x[7], no_ask_sz=x[6], needed=needed, T=T_, req_rate=needed / T_, rate_so_far=h1_sofar, accel_vs_rate_so_far_pct=(needed / T_ / h1_sofar - 1) * 100 if h1_sofar else None,
                     ladder=[(q[1], round(100 * (1 - q[3])), round(100 * (1 - q[2]))) for q in rr["rungs"] if 130 <= q[1] <= 146])
out["recorder_asof_orders_and_fills"] = asof
L2 = [r for r in L]; P = P[P.ts >= FILL_TS].copy(); P["net_exit"] = P.no_bid.map(nx) - ent
ft = [r for r in rows if r["period"] == 1 and r["clock"] == "0:00"][0]
out["halftime_ladder_137_5"] = {k: ft[k] for k in ("ts", "no_bid", "no_ask", "bid_sz", "ask_sz")}; out["halftime_ladder_137_5"]["t"] = dt.datetime.fromtimestamp(ft["ts"], dt.UTC).strftime("%H:%M:%S")
ent = out["all_in_c"]; nx = lambda b: b - float(panel.fee_c(b, panel.TAKER))
out["path"] = dict(first_record=P.t.iloc[0], first_bid=int(P.no_bid.iloc[0]), min_bid=int(P.no_bid.min()), min_bid_t=P.loc[P.no_bid.idxmin(), "t"], max_bid=int(P.no_bid.max()), max_net_exit_c=float(P.net_exit.max()),
                   share_records_underwater=float((P.net_exit < 0).mean()), first_time_net_ge_0=P[P.net_exit >= 0].t.iloc[0] if (P.net_exit >= 0).any() else None,
                   reached={t: (P[P.net_exit >= t].t.iloc[0] if (P.net_exit >= t).any() else None) for t in (5, 10, 15, 20)}, ceiling_note="ceiling at all-in %.2f: +20c net needs an exit bid >= %d" % (ent, next(b for b in range(1, 100) if nx(b) - ent >= 20)))
sel = P[(P.period == 2) & (P.t >= "01:00:00")].head(1); out["start_2h_ladder"] = sel.to_dict("records")
ent_sz = P[P.t <= "00:44:00"].tail(1).to_dict("records")
out["bid_size_halftime_vs_100_800_2200"] = dict(L1_bid_size=out["halftime_ladder_137_5"]["bid_sz"], note="L1 only; 800 and 2,200 exceed it" if out["halftime_ladder_137_5"]["bid_sz"] < 800 else "L1 covers 800")
out["espn_final"] = {"home": 75, "away": 43, "total": 118}
json.dump(out, open("out/worked_example.json", "w"), indent=1, default=float)
P.to_csv("out/ucsb_137_5_path.csv", index=False)
print(json.dumps({k: v for k, v in out.items() if k not in ("fills", "orders", "fee_check_formula_vs_kalshi")}, indent=1, default=float)[:3500])
