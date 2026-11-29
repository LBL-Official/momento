"""Where did your maker buys fill relative to the book, and what did the NO bid do next? Recorder (2 s snapshots) for 11-26+ games. READ-ONLY."""
import json, glob, datetime as dt
from pathlib import Path
import numpy as np, pandas as pd
OUT = Path(__file__).resolve().parents[1] / "out"; L = pd.read_csv(OUT / "ncaab_totals_ledger.csv"); R = json.load(open(OUT / "account_raw.json")); F = pd.DataFrame(R["fills"])
F = F[F.ticker.str.startswith("KXNCAAMBTOTAL") & (F.action == "buy") & (F.outcome_side == "no")].copy(); F["t"] = (pd.to_datetime(F.created_time) - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds(); F["px"] = F.no_price_dollars.astype(float) * 100; F["q"] = F.count_fp.astype(float)
F = F[F.t >= 1795651200]   # recorder starts 11-26 00:00Z
events = set(F.ticker.str.rsplit("-", n=1).str[0]); series = {}
for f in sorted(glob.glob(str(Path.home() / "MomentoArchive/momento-ncaab/ladder/2026-11-2*.jsonl"))):
    for line in open(f):
        i = line.find('"event": "')
        if i < 0: continue
        e = line[i + 10:line.find('"', i + 10)]
        if e not in events: continue
        r = json.loads(line); S = r["home"] + r["away"]
        for q in r["rungs"]:
            if q[3] is None or q[2] is None: continue
            series.setdefault(q[0], []).append((r["ts"], 100 * (1 - q[3]), 100 * (1 - q[2]), r["period"], r["clock"], S))
rows = []
for r in F.itertuples():
    s = series.get(r.ticker)
    if not s: continue
    s = sorted(s); T = np.array([x[0] for x in s]); j = np.searchsorted(T, r.t, side="right") - 1
    if j < 0 or r.t - T[j] > 30: continue
    _, bid, ask, per, clk, S = s[j]; row = dict(ticker=r.ticker, t=r.t, q=r.q, fill=r.px, bid_at=bid, ask_at=ask, mid_at=(bid + ask) / 2, spread=ask - bid, period=per, clock=clk, S=S, below_mid=(bid + ask) / 2 - r.px)
    for m in (30, 60, 180, 600):
        k = np.searchsorted(T, r.t + m, side="right") - 1; row[f"bid_{m}"] = s[k][1] - r.px if k < len(s) and T[k] > r.t else np.nan
    rows.append(row)
print("series tickers", len(series), "fills considered", len(F), "matched rows", len(rows))
if not rows: raise SystemExit
M = pd.DataFrame(rows); M.to_csv(OUT / "markouts.csv", index=False)
w = lambda c: float((M[c] * M.q).sum() / M.q[M[c].notna()].sum()) if M[c].notna().any() else np.nan
print(len(M), "buy fills matched to recorder;", int(M.q.sum()), "contracts")
print("fill vs book at the fill instant: mid minus your price %.1fc (contract-weighted), your price vs best bid: %.1fc; spread %.1fc" % (float((M.below_mid * M.q).sum() / M.q.sum()), float(((M.fill - M.bid_at) * M.q).sum() / M.q.sum()), float((M.spread * M.q).sum() / M.q.sum())))
print("NO bid change after your fill (c vs your price, contract-weighted): +30s %.1f, +1m %.1f, +3m %.1f, +10m %.1f" % tuple(w(f"bid_{m}") for m in (30, 60, 180, 600)))
print(M[["ticker", "q", "fill", "bid_at", "ask_at", "period", "clock", "S", "bid_30", "bid_180"]].round(1).to_string())
