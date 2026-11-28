"""Tables for PROTOCOL.md Part A and Part B from out/*.  Usage: python analyze.py -> out/RESULTS_tables.json and prints"""
import json, numpy as np, pandas as pd
from pathlib import Path
O = Path(__file__).parent / "out"; rng = np.random.default_rng(7)
W = pd.read_parquet(O / "windows.parquet"); R = json.load(open(O / "revs.json")); S = json.load(open(O / "sims.json"))
def ci(x, key=None, reps=2000):
    x = np.asarray(x, float); x = x[np.isfinite(x)]
    if len(x) < 5: return [float(x.mean()) if len(x) else None, None, None, len(x)]
    m = x[rng.integers(0, len(x), (reps, len(x)))].mean(axis=1); return [float(x.mean()), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5)), len(x)]
out = {}
print("== A1 gap distribution")
for w, x in W.groupby("win"):
    g = x.g0.dropna(); out[f"A1_{w}"] = dict(n=len(g), pct={str(q): float(g.quantile(q)) for q in (.05, .25, .5, .75, .95)}, ge50=float((g >= .5).mean()), ge30=float((g >= .3).mean()), le0=float((g <= 0).mean()), n_ge50=int((g >= .5).sum()))
    print(w, out[f"A1_{w}"])
print("== A2 reversion (windows with g0>=50%)")
for w in ("HT", "TO1"):
    tr = [r for r in R if r["win"] == w]; rv = [r["rev"] for r in tr if r["rev"]]; n = len(tr)
    if not n: continue
    a = dict(n_windows=n, n_reverted=len(rv), share=len(rv) / n)
    if rv:
        a.update(wall_s_med=float(np.median([r["wall_s"] for r in rv])), wall_s_q25_75=[float(np.percentile([r["wall_s"] for r in rv], q)) for q in (25, 75)], game_min_med=float(np.median([r["game_min"] for r in rv])),
                 game_min_q25_75=[float(np.percentile([r["game_min"] for r in rv], q)) for q in (25, 75)], dI_med=float(np.median([r["dI"] for r in rv])), dS_med=float(np.median([r["dS"] for r in rv])), before_tip=float(np.mean([r["before_tip"] for r in rv])),
                 I0_med=float(np.median([r["I0"] for r in rv])))
    out[f"A2_{w}"] = a; print(w, a)
print("== A3 ladder change (cents, mean over windows of the bucket mean)")
for w in ("HT", "TO1"):
    for lab, get in (("at reversion", lambda t: t["rev"]["ladder"] if t["rev"] else None), ("+5 game min", lambda t: t["hz"].get("5")), ("+10 game min", lambda t: t["hz"].get("10"))):
        row = {}
        for b in ("NO-ITM", "ATM", "NO-OTM"):
            xs = [get(t)[b] for t in R if t["win"] == w and get(t) and b in get(t)]
            if xs: row[b] = dict(n=len(xs), d_bid=float(np.mean([x["d_bid"] for x in xs])), d_ask=float(np.mean([x["d_ask"] for x in xs])), d_mid=float(np.mean([x["d_mid"] for x in xs])))
        out[f"A3_{w}_{lab}"] = row; print(w, lab, {k: (v["n"], round(v["d_bid"], 1), round(v["d_ask"], 1), round(v["d_mid"], 1)) for k, v in row.items()})
print("== A4 calibration: final - I0 by gap bucket (points; negative = market over-priced the total)")
W["gb"] = pd.cut(W.g0, [-9, 0, .3, .5, 99], labels=["<0", "0-30", "30-50", ">=50"], right=False)
for w, x in W.dropna(subset=["g0", "I0"]).groupby("win"):
    for b, y in x.groupby("gb", observed=True):
        c = ci(y.d_final_I0.values); u = ci(y.under_I0.values); out[f"A4_{w}_{b}"] = dict(d_final_I0=c, under=u); print(w, b, "n", c[3], "final-I0 %.2f [%.2f,%.2f]" % tuple(c[:3]) if c[1] is not None else c, "| P(under I0) %.2f" % u[0])
print("== B trade sim")
D = pd.DataFrame([{**{k: s[k] for k in ("event", "win", "split", "ctrl", "strict", "g0", "filled", "p")}, **({"cfg": c, **v} if s.get("res") else {"cfg": None}) } for s in S for c, v in (s["res"].items() if s.get("res") else [(None, {})])])
rows = []
for (w, ctrl, strict, cfg), x in D.groupby(["win", "ctrl", "strict", "cfg"], dropna=False):
    pass
B = {}
cfgs = sorted({c for s in S if s.get("res") for c in s["res"]})
for w in ("HT", "TO1"):
    for ctrl in ("gap50", "gap0_50", "all"):
        for strict in (True,):
            for sp in ("DEV", "EVAL"):
                sims = [s for s in S if s["win"] == w and s["ctrl"] == ctrl and s["strict"] == strict and s["split"] == sp]
                if not sims: continue
                for cfg in cfgs:
                    pn = [s["res"][cfg]["pnl"] if s.get("res") and cfg in s["res"] else 0.0 for s in sims]
                    c = ci(pn); fills = sum(1 for s in sims if s["filled"])
                    B[f"{w}|{ctrl}|{sp}|{cfg}"] = dict(n=len(sims), fills=fills, net_per_window=c[:3], kinds={k: sum(1 for s in sims if s.get("res") and cfg in s["res"] and s["res"][cfg]["kind"] == k) for k in ("tp", "stop", "time", "settle")})
out["B"] = B
for w in ("HT", "TO1"):
    for ctrl in ("gap50", "gap0_50", "all"):
        dev = {c: B[f"{w}|{ctrl}|DEV|{c}"] for c in cfgs if f"{w}|{ctrl}|DEV|{c}" in B}
        if not dev: continue
        best = max(dev, key=lambda c: dev[c]["net_per_window"][0]); ev = B.get(f"{w}|{ctrl}|EVAL|{best}")
        d = dev[best]; print(w, ctrl, "DEV n", d["n"], "fills", d["fills"], "best", best, "net/win $%.2f [%s,%s]" % (d["net_per_window"][0], *(None if v is None else round(v, 2) for v in d["net_per_window"][1:])), "| EVAL", (ev["n"], ev["fills"], round(ev["net_per_window"][0], 2), [None if v is None else round(v, 2) for v in ev["net_per_window"][1:]]) if ev else None)
        out[f"B_best_{w}_{ctrl}"] = dict(cfg=best, dev=d, eval=ev)
# MFE / MAE of filled gap50 entries
for w in ("HT", "TO1"):
    f = [s for s in S if s["win"] == w and s["ctrl"] == "gap50" and s["strict"] and s["filled"]]
    if f: m = dict(n=len(f), mae_med=float(np.median([s["mae_c"] for s in f if s["mae_c"] is not None])), mfe_med=float(np.median([s["mfe_c"] for s in f if s["mfe_c"] is not None])), no_wins=float(np.mean([s["no_wins"] for s in f]))); out[f"B_excursion_{w}"] = m; print("excursion", w, m)
json.dump(out, open(O / "RESULTS_tables.json", "w"), indent=1, default=float)
