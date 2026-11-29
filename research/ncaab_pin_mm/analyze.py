import json, numpy as np, pandas as pd
from pathlib import Path
O = Path(__file__).parent / "out"; rng = np.random.default_rng(7)
S = pd.read_parquet(O / "samples.parquet"); SIM = json.load(open(O / "sims.json")); out = {}
def clus_slope(df, y, reps=1000):
    d = df.dropna(subset=[y, "D"]); 
    if len(d) < 30 or d.D.std() == 0: return None
    ev = d.event.values; ue = np.unique(ev); idx = {e: np.where(ev == e)[0] for e in ue}
    def sl(ix): x = d.D.values[ix]; yy = d[y].values[ix]; return np.cov(x, yy)[0, 1] / x.var(ddof=1) if x.var() > 0 else np.nan
    b = sl(np.arange(len(d))); bs = []
    for _ in range(reps):
        ch = rng.choice(ue, len(ue)); ix = np.concatenate([idx[e] for e in ch]); bs.append(sl(ix))
    return [float(b), float(np.nanpercentile(bs, 2.5)), float(np.nanpercentile(bs, 97.5)), int(len(ue))]
print("== TEST 1: samples", len(S), "games", S.event.nunique())
print(S.groupby("win").agg(n=("D", "size"), games=("event", "nunique"), D_mean=("D", "mean"), D_abs=("D", lambda x: x.abs().mean())).round(2))
for w in ("HT", "2H-TO1", "1H-LAST", "ALL"):
    d = S if w == "ALL" else S[S.win == w]
    for y in ("dmid60", "dmid180", "dmid300", "dbid300", "dask300"):
        r = clus_slope(d, y); out[f"slope_{w}_{y}"] = r
        if r: print(f"slope {w:8} {y:8} {r[0]:+.3f} [{r[1]:+.3f}, {r[2]:+.3f}] games {r[3]}")
print("-- mean change (cents) by D bucket, all windows")
S["Db"] = pd.cut(S.D, [-99, -3, -1, 1, 3, 99], labels=["<=-3", "-3..-1", "-1..1", "1..3", ">=3"])
t = S.groupby("Db", observed=True).agg(n=("D", "size"), dmid60=("dmid60", "mean"), dmid180=("dmid180", "mean"), dmid300=("dmid300", "mean"), dbid300=("dbid300", "mean"), dask300=("dask300", "mean")).round(2); print(t); out["bucket"] = t.reset_index().to_dict("records")
for w in ("HT", "2H-TO1", "1H-LAST"):
    t = S[S.win == w].groupby("Db", observed=True).agg(n=("D", "size"), dmid300=("dmid300", "mean"), dbid300=("dbid300", "mean")).round(2); print(w, t.to_dict("index"))
print("== TEST 2")
CF = sorted({c for s_ in SIM for c in (s_.get("res") or {})})
def vec(sims, cfg):
    return np.array([(s_["res"].get(cfg, 0.0) if s_.get("res") else 0.0) for s_ in sims if (cfg in (s_.get("res") or {}) or not s_.get("res") or s_["mode"] == "PIN" or True)])
def ci(x, reps=2000):
    x = np.asarray(x, float)
    if len(x) < 5: return [float(x.mean()) if len(x) else np.nan, np.nan, np.nan]
    m = x[rng.integers(0, len(x), (reps, len(x)))].mean(axis=1); return [float(x.mean()), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))]
def cell(mode, win, sp, cfg):
    sims = [s_ for s_ in SIM if s_["mode"] == mode and (win == "ALL" or s_["win"] == win) and (sp == "ALL" or s_["split"] == sp)]
    if not sims: return None
    if mode == "C0" and cfg.startswith(("tpfair", "tp8_pin3")) or (mode == "C0" and cfg.endswith("pin3")): return None
    pn = np.array([(s_["res"][cfg] if s_.get("res") and cfg in s_["res"] else 0.0) for s_ in sims]); fl = sum(1 for s_ in sims if s_["filled"] > 0)
    return dict(n=len(sims), fills=fl, net=ci(pn), per_fill=float(pn[[s_["filled"] > 0 for s_ in sims]].mean()) if fl else None)
res = {}
for mode in ("PIN", "C0"):
    for win in ("HT", "2H-TO1", "1H-LAST", "ALL"):
        for sp in ("DEV", "EVAL", "ALL"):
            for cfg in CF:
                c = cell(mode, win, sp, cfg)
                if c: res[f"{mode}|{win}|{sp}|{cfg}"] = c
out["T2"] = res
print("entries / fills per window (strict):")
for mode in ("PIN", "C0"):
    print(" ", mode, {w: (sum(1 for s_ in SIM if s_["mode"] == mode and s_["win"] == w), sum(1 for s_ in SIM if s_["mode"] == mode and s_["win"] == w and s_["filled"] > 0)) for w in ("HT", "2H-TO1", "1H-LAST")})
f = lambda v: "n/a" if v is None else f"entries {v['n']} fills {v['fills']} net/entry ${v['net'][0]:+.0f} [{v['net'][1]:+.0f},{v['net'][2]:+.0f}] per fill " + ("n/a" if v["per_fill"] is None else f"${v['per_fill']:+.0f}")
for win in ("HT", "2H-TO1", "1H-LAST", "ALL"):
    dev = {k.split("|")[3]: v for k, v in res.items() if k.startswith(f"PIN|{win}|DEV|")}
    if not dev: continue
    best = max(dev, key=lambda c: dev[c]["net"][0]); ev = res.get(f"PIN|{win}|EVAL|{best}"); c0 = res.get(f"C0|{win}|EVAL|" + (best if not best.endswith("pin3") and not best.startswith("tpfair") else "tp12_None"))
    print(f"{win:8} DEV-chosen {best:12} DEV {f(dev[best])}\n         EVAL PIN {f(ev)}\n         EVAL C0  {f(c0)}"); out[f"best_{win}"] = dict(cfg=best, dev=dev[best], eval=ev, c0=c0)
print("-- pooled DEV+EVAL, all windows")
for mode in ("PIN", "C0"):
    for cfg in CF:
        c = cell(mode, "ALL", "ALL", cfg)
        if c: print(f"  {mode:3} {cfg:14} {f(c)}")
print("-- pooled by window, tp12_None")
for mode in ("PIN", "C0"):
    for w in ("HT", "2H-TO1", "1H-LAST"):
        c = cell(mode, w, "ALL", "tp12_None"); print(f"  {mode:3} {w:8} {f(c)}")
import collections
fl = [(s_["edge"], s_["res"]["tp12_None"]) for s_ in SIM if s_["mode"] == "PIN" and s_.get("res") and "tp12_None" in s_["res"]]
df = pd.DataFrame(fl, columns=["edge", "pnl"]); df["eb"] = pd.cut(df.edge, [-9, 2, 4, 99], labels=["<2c", "2-4c", ">=4c"]); print("-- PIN tp12 filled, by Pinnacle edge at the bid"); print(df.groupby("eb", observed=True).agg(n=("pnl", "size"), mean_pnl=("pnl", "mean"), win_rate=("pnl", lambda x: (x > 0).mean())).round(2))
q = pd.DataFrame([dict(q=s_["qty"], p=s_["p_c"], filled=s_["filled"]) for s_ in SIM if s_["mode"] == "PIN" and s_["filled"] > 0]); print("-- PIN fills: median price %.0fc, median qty %d, median filled qty %d, share of $1000 filled %.0f%%" % (q.p.median(), q.q.median(), q.filled.median(), 100 * (q.filled * q.p / 100 / 1000).median()))
json.dump(out, open(O / "RESULTS_tables.json", "w"), indent=1, default=float)
