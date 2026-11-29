"""Entry-state profile of your manual NO buys (recorder-covered fills, 11-26+): clock, score, price, spread, strike rank, desk pace gap at the fill instant. READ-ONLY."""
import json, glob, math
from pathlib import Path
import numpy as np, pandas as pd
OUT = Path(__file__).resolve().parents[1] / "out"; R = json.load(open(OUT / "account_raw.json")); F = pd.DataFrame(R["fills"])
F = F[F.ticker.str.startswith("KXNCAAMBTOTAL") & (F.action == "buy")].copy(); F["t"] = (pd.to_datetime(F.created_time) - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds(); F["px"] = np.where(F.outcome_side == "no", F.no_price_dollars.astype(float), F.yes_price_dollars.astype(float)) * 100; F["q"] = F.count_fp.astype(float)
F = F[F.t >= 1795651200]; events = set(F.ticker.str.rsplit("-", n=1).str[0]); recs = {}
for f in sorted(glob.glob(str(Path.home() / "MomentoArchive/momento-ncaab/ladder/2026-11-2*.jsonl"))):
    for line in open(f):
        i = line.find('"event": "')
        if i < 0: continue
        e = line[i + 10:line.find('"', i + 10)]
        if e in events: r = json.loads(line); recs.setdefault(e, []).append((r["ts"], r["period"], r["clock"], r["home"], r["away"], r["rungs"]))
def implied(rungs):
    pts = sorted((q[1], (q[2] + q[3]) / 2) for q in rungs if q[2] is not None and q[3] is not None and q[3] > q[2] and q[3] - q[2] <= .15 + 1e-9)
    if len(pts) < 3: return np.nan
    K = np.array([a for a, _ in pts]); p = np.minimum.accumulate(np.array([b for _, b in pts]))
    if p[0] < .5 or p[-1] > .5: return np.nan
    i = int(np.nonzero(p <= .5)[0][0]); return float(K[0]) if i == 0 else float(K[i - 1] + (p[i - 1] - .5) / (p[i - 1] - p[i]) * (K[i] - K[i - 1]))
rows = []
for r in F.itertuples():
    ev = r.ticker.rsplit("-", 1)[0]; s = sorted(recs.get(ev, []), key=lambda x: x[0])
    if not s: continue
    T = np.array([x[0] for x in s]); j = np.searchsorted(T, r.t, side="right") - 1
    if j < 0 or r.t - T[j] > 30: continue
    ts, per, clk, h, a, rungs = s[j]; m, sec = clk.split(":"); cs = int(m) * 60 + float(sec); left = (20 + cs / 60) if per == 1 else cs / 60; e0 = 40 - left; S = h + a
    h1 = next((x[3] + x[4] for x in reversed(s[:j + 1]) if x[1] == 1), np.nan) if per == 2 else np.nan
    I = implied(rungs); gap = ((I - S) / left) / (S / e0) - 1 if I == I and S > 0 and left > 0.5 and e0 > 3 else np.nan
    me = [q for q in rungs if q[0] == r.ticker]
    if not me: continue
    me = me[0]; bid = 100 * (1 - me[3]); ask = 100 * (1 - me[2]); strikes = sorted(q[1] for q in rungs if q[2] is not None and q[3] is not None and q[3] > q[2])
    mids = {q[1]: 100 * (1 - (q[2] + q[3]) / 2) for q in rungs if q[2] is not None and q[3] is not None and q[3] > q[2]}; atm = min(mids, key=lambda k: abs(mids[k] - 50)); rk = {k: i for i, k in enumerate(sorted(mids))}
    K = me[1]; need = math.floor(K) + 1 - S
    rows.append(dict(ticker=r.ticker, event=ev, q=r.q, fill=r.px, bid=bid, ask=ask, spread=ask - bid, period=per, left=left, S=S, margin=abs(h - a), pace_pts_min=S / e0, strike=K, need=need, req_rate=need / left, K_minus_I=K - I if I == I else np.nan, gap=gap,
                     atm_offset=rk[K] - rk[atm] if K in rk and atm in rk else np.nan, H1=h1))
P = pd.DataFrame(rows); P.to_csv(OUT / "entry_profile.csv", index=False); pd.set_option("display.width", 250, "display.max_columns", 30)
big = P[P.q >= 50]; print(len(P), "fills,", len(big), "fills >= 50 contracts,", big.event.nunique(), "games")
print(big[["event", "q", "fill", "spread", "period", "left", "S", "margin", "pace_pts_min", "strike", "need", "req_rate", "K_minus_I", "gap", "atm_offset"]].round(2).to_string())
w = big.q; wm = lambda c: float((big[c] * w).sum() / w[big[c].notna()].sum())
print("contract-weighted: fill %.1fc, spread %.1f, left %.1f min, K-I %.1f pts, gap %.0f%%, atm_offset %.1f, 2H share %.0f%%" % (wm("fill"), wm("spread"), wm("left"), wm("K_minus_I"), 100 * wm("gap"), wm("atm_offset"), 100 * (big.q * (big.period == 2)).sum() / w.sum()))
