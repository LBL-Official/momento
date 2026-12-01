"""The owner's own NO-buy orders on NCAAB totals: (1) state of the ladder at order time from the recorder, (2) what the frozen normal model says there (nearest window), (3) the fill model run on the order (our simulator) vs what actually happened.
READ-ONLY: mytrades/orders_all.json (pulled by the dashboard session), recorder jsonl, S3 trades parquet."""
import glob, json, math, pickle, sys, datetime as dt
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent)); sys.path.insert(0, "/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1/code")
import numpy as np, pandas as pd
import deep_model as M
from deep_common import fill_info
import build_recorder as R
NB = Path(__file__).resolve().parents[1]; MY = Path.home() / "MomentoArchive/momento-ncaab/mytrades"
O = pd.DataFrame(json.load(open(MY / "orders_all.json"))); O = O[O.ticker.str.startswith("KXNCAAMBTOTAL") & (O.action == "buy") & (O.outcome_side == "no")].copy()
O["t"] = (pd.to_datetime(O.created_time) - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds(); O["t_end"] = (pd.to_datetime(O.last_update_time) - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds()
O["px"] = O.no_price_dollars.astype(float) * 100; O["q0"] = O.initial_count_fp.astype(float); O["qf"] = O.fill_count_fp.astype(float); O["event"] = O.ticker.str.rsplit("-", n=1).str[0]
tp = NB / "data/trades_s3_1126_1130.parquet"; t = pd.read_parquet(tp); t = t[~t.is_block_trade & (t.taker_side == "yes")].sort_values(["ticker", "wall_ns"], kind="stable")
TR = {k: (x.wall_ns.values / 1e9, x.no_price_e4.values / 1e4 * 100, x.count_h.values / 100.0) for k, x in t.groupby("ticker", sort=False)}; tmax = float(t.wall_ns.max() / 1e9)
ev = set(O.event); recs = {}
for f in sorted(glob.glob(str(R.LAD / "2026-11-*.jsonl"))):
    for line in open(f):
        i = line.find('"event": "')
        if i < 0: continue
        e = line[i + 10:line.find('"', i + 10)]
        if e in ev: r = json.loads(line); recs.setdefault(e, []).append((r["ts"], r["period"], r["clock"], r["home"], r["away"], r["rungs"]))
models = pickle.load(open(NB / "data/deep_models.pkl", "rb")); LEFTS = {"1H12": 32.0, "1H6": 26.0, "HALF": 20.0, "2H16": 16.0, "2H12": 12.0, "2H8": 8.0, "2H5": 5.0, "2H3": 3.0}
def implied(rungs):
    pts = sorted((q[1], (q[2] + q[3]) / 2) for q in rungs if q[2] is not None and q[3] is not None and q[3] > q[2] and q[3] - q[2] <= .15 + 1e-9)
    if len(pts) < 3: return np.nan
    K = np.array([a for a, _ in pts]); p = np.minimum.accumulate(np.array([b for _, b in pts]))
    if p[0] < .5 or p[-1] > .5: return np.nan
    i = int(np.nonzero(p <= .5)[0][0]); return float(K[0]) if i == 0 else float(K[i - 1] + (p[i - 1] - .5) / (p[i - 1] - p[i]) * (K[i] - K[i - 1]))
rows = []
for r in O.itertuples():
    s = sorted(recs.get(r.event, []), key=lambda x: x[0])
    row = dict(ticker=r.ticker, event=r.event, created=r.created_time, px=r.px, q0=r.q0, qf=r.qf, status=r.status, life_s=r.t_end - r.t)
    if s:
        T = np.array([x[0] for x in s]); j = np.searchsorted(T, r.t, side="right") - 1
        if j >= 0 and r.t - T[j] <= 30:
            ts, per, clk, h, a, rungs = s[j]; m, sec = clk.split(":"); cs = int(m) * 60 + float(sec); left0 = (20 + cs / 60) if per == 1 else cs / 60; e0 = 40 - left0; S = h + a
            h1 = next((x[3] + x[4] for x in reversed(s[:j + 1]) if x[1] == 1), np.nan) if per == 2 else (S if cs <= 0.5 else np.nan)
            me = [q for q in rungs if q[0] == r.ticker]
            mids = {q[1]: 100 * (1 - (q[2] + q[3]) / 2) for q in rungs if q[2] is not None and q[3] is not None and q[3] > q[2]}
            if me and mids and e0 > 3:
                me = me[0]; K = me[1]; bid, ask = 100 * (1 - me[3]), 100 * (1 - me[2]); atm = min(mids, key=lambda k: abs(mids[k] - 50)); rk = {k: i for i, k in enumerate(sorted(mids))}; I0 = implied(rungs)
                w = min(LEFTS, key=lambda k: abs(LEFTS[k] - left0)); gw = pd.DataFrame([dict(espn_id="x", window=w, S=S, left0=left0, e0=e0, margin=abs(h - a), H1=h1, I0=I0, pre_total=np.nan, final_total=np.nan)])
                P = M.predict(models, gw).iloc[0]; need = math.floor(K) + 1 - S
                row.update(S=S, left0=left0, per=per, margin=abs(h - a), strike=K, bid=bid, ask=ask, spread=ask - bid, steps=rk[K] - rk[atm] if K in rk and atm in rk else np.nan, I0=I0, window=w, mu=P.mu, sigma=P.sigma, D_pts=P.D_pts, D_sig=P.D_sig,
                           p_norm=float(M.p_under(K, S, P.mu, P.sigma)), edge_c=100 * float(M.p_under(K, S, P.mu, P.sigma)) - r.px)
    tr = TR.get(r.ticker)
    if tr is not None and r.t < tmax - 60:
        for nm, hz in (("life", max(1.0, r.t_end - r.t)), ("300", 300.0)):
            fi = fill_info(tr, r.t, r.px, hz)
            for k, v in fi.items(): row[f"{k}_{nm}"] = v
    rows.append(row)
D = pd.DataFrame(rows); D.to_parquet(NB / "data/deep_orders_check.parquet"); print(len(D), "orders;", D.S.notna().sum(), "with recorder state;", D.t_s_life.notna().sum() if "t_s_life" in D else 0, "with simulated strict fill in life")
