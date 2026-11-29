"""Late-game (15/10/5/3 regulation minutes left) strike-level entries with bid, ask, mid, spread, forward paths, and print-based fill simulation for a resting NO bid.
READ-ONLY on ~/MomentoArchive/ncaab/h2pace (panel quotes ~1 Hz L1 PRICES, ext/trades prints, norm/game_state receipts) -> data/late_entries/{date}.parquet.
Depth: this archive has NO sizes. L2 depth comes from the S3 5-minute book checkpoints (attach_depth.py); the ladder recorder has L1 sizes (build_late_rec.py).
Fill model for a NO bid placed at time t (+1 s latency): a YES-taker print (taker_side == 'yes') at NO price n fills us iff n < bid (strict, conservative: our level was swept) or n <= bid (optimistic: we are first in the queue at the level)."""
import sys, glob, math, gc
from pathlib import Path
sys.path.insert(0, "/Users/user/Desktop/Momento/momento-ncaab/replay_mm"); sys.path.insert(0, "/Users/user/Desktop/Momento/momento-ncaab")
import numpy as np, pandas as pd, pyarrow.parquet as pq
import data as D
OUT = Path(__file__).resolve().parents[1] / "data" / "late_entries"; OUT.mkdir(parents=True, exist_ok=True)
MARKS = (15, 10, 5, 3); FRESH = 60.0; LAT = 1.0; HOR = (30, 60, 180, 300, 600); MO = (30, 60, 180)

def load_trades(d, ids_unused=None):
    nxt = (pd.Timestamp(d) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"); parts = []
    for dd in (d, nxt):
        for f in sorted(glob.glob(str(D.ARCH / f"ext/trades/date={dd}/*.parquet"))):
            parts.append(pq.read_table(f, columns=["ticker", "wall_ns", "no_price_e4", "count_h", "taker_side", "is_block_trade"], filters=[("ticker", ">=", D.PREFIX), ("ticker", "<", "KXNCAAMBTOTAL.")]).to_pandas())
    t = pd.concat(parts, ignore_index=True); t = t[~t.is_block_trade & (t.taker_side == "yes")].sort_values(["ticker", "wall_ns"], kind="stable")
    return {k: (x.wall_ns.values / 1e9, x.no_price_e4.values / 1e4 * 100, x.count_h.values / 100.0) for k, x in t.groupby("ticker", sort=False)}

def fills(tr, t0, bid, n_end):
    """strict / optimistic fill info for a resting NO bid `bid` (cents) placed at t0. tr = (wall_s, no_price_c, qty) of YES-taker prints."""
    out = {}
    if tr is None: tr = (np.array([]), np.array([]), np.array([]))
    ts, pr, q = tr; lo = np.searchsorted(ts, t0 + LAT, side="left"); hi = np.searchsorted(ts, t0 + n_end, side="right")
    ts, pr, q = ts[lo:hi], pr[lo:hi], q[lo:hi]
    for nm, m in (("strict", pr < bid - 1e-9), ("opt", pr <= bid + 1e-9)):
        tt, qq = ts[m], q[m]
        out[f"tfill_{nm}"] = float(tt[0] - t0) if len(tt) else np.nan
        for h in HOR: out[f"qty_{nm}_{h}"] = float(qq[tt - t0 <= h].sum())
        out[f"qty_{nm}_end"] = float(qq.sum())
    return out

def run(d):
    day = D.Day(d); tr_all = load_trades(d); nxt = (pd.Timestamp(d) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"); ids = set(day.games.espn_id.astype(str)); parts = []
    for dd in (d, nxt):
        if dd >= D.HOLDOUT_FROM: continue
        for f in sorted(glob.glob(str(D.ARCH / f"norm/game_state/date={dd}/**/*.parquet"), recursive=True)):
            t = pq.read_table(f, columns=["source", "game_id", "first_seen_ns", "period", "clock_ms", "score_home", "score_away"]).to_pandas()
            t = t[t.game_id.isin(ids) & (t.source == "espn_scoreboard") & t.score_home.notna() & t.period.notna()]
            if len(t): parts.append(t)
    sb = pd.concat(parts, ignore_index=True).sort_values("first_seen_ns", kind="stable"); sbg = {k: v for k, v in sb.groupby("game_id")}
    rows = []
    for r in day.games.itertuples():
        gid = str(r.espn_id)
        if r.excl or gid not in sbg: continue
        s = sbg[gid]; ts = s.first_seen_ns.values / 1e9; per = s.period.values.astype(int); clk = s.clock_ms.values / 1000.0; H = s.score_home.values.astype(float); A = s.score_away.values.astype(float); S_all = H + A
        ih = np.nonzero((per == 1) & (clk <= 0.5))[0]
        if not len(ih): continue
        margin_ht = float(abs(H[ih[0]] - A[ih[0]])); h1 = float(S_all[ih[0]])
        g = D.GameData(day, r); n = g.n
        grid = g.T0 + np.arange(n, dtype=float); ix = np.searchsorted(ts, grid, side="right") - 1; Sg = np.where(ix >= 0, S_all[np.clip(ix, 0, None)], np.nan)
        for L in MARKS:
            idx = np.nonzero((per == 2) & (clk <= L * 60))[0]
            if not len(idx) or clk[idx[0]] < L * 60 - 150: continue
            i = int(idx[0]); t0 = float(ts[i]); k0 = int(math.ceil(t0 - g.T0))
            if k0 >= n - 60: continue
            S0 = float(S_all[i]); mg = float(abs(H[i] - A[i])); left = float(clk[i] / 60)
            valid = [si for si in range(len(g.tickers)) if not np.isnan(g.nb[si, k0]) and not np.isnan(g.na[si, k0]) and g.na[si, k0] > g.nb[si, k0] and math.floor(g.strike[si]) + 1 - S0 >= 1]
            if not valid: continue
            mids = {si: 100 * (g.nb[si, k0] + g.na[si, k0]) / 2 for si in valid}; atm = min(mids, key=lambda a: abs(mids[a] - 50)); order = sorted(valid, key=lambda a: g.strike[a]); rank = {si: j for j, si in enumerate(order)}
            for si in valid:
                bid, ask = 100 * g.nb[si, k0], 100 * g.na[si, k0]
                rec = dict(date=d, espn_id=gid, ticker=g.tickers[si], strike=float(g.strike[si]), mark=L, t0=t0, S0=S0, left=left, margin=mg, margin_ht=margin_ht, H1=h1, bid=bid, ask=ask, mid=(bid + ask) / 2, spread=ask - bid,
                           age=float(g.age[si, k0]), atm_offset=rank[si] - rank[atm], nrungs=len(valid), no_wins=bool(g.no_wins[si]), final_total=g.final_total, ot=bool(g.ot), game_end_s=float(n - k0))
                for h in (30, 60, 180, 300):
                    kh = min(n - 1, k0 + h); b, a = g.nb[si, kh], g.na[si, kh]; rec[f"bid_{h}"] = np.nan if np.isnan(b) else 100 * b; rec[f"ask_{h}"] = np.nan if np.isnan(a) else 100 * a; rec[f"S_{h}"] = float(Sg[kh]) if np.isfinite(Sg[kh]) else np.nan
                f = fills(tr_all.get(g.tickers[si]), t0, bid, n - k0); rec.update(f)
                for nm in ("strict", "opt"):
                    tf = f[f"tfill_{nm}"]
                    if tf == tf:
                        kf = min(n - 1, int(round(k0 + LAT + tf)))
                        for m in MO:
                            b = g.nb[si, min(n - 1, kf + m)]; rec[f"mo_{nm}_{m}"] = np.nan if np.isnan(b) else 100 * b - bid
                        rec[f"S_fill_{nm}"] = float(Sg[kf]) - S0 if np.isfinite(Sg[kf]) else np.nan          # points scored (our scoreboard receipt) between the mark and the fill instant
                        rec[f"S_fill30_{nm}"] = float(Sg[min(n - 1, kf + 30)]) - S0 if np.isfinite(Sg[min(n - 1, kf + 30)]) else np.nan   # same, 30 s later (ESPN receipt lags ~25 s)
                rows.append(rec)
        del g; gc.collect()
    df = pd.DataFrame(rows); df.to_parquet(OUT / f"{d}.parquet"); print(d, len(df), "entries", df.espn_id.nunique(), "games", flush=True)

if __name__ == "__main__":
    for d in sys.argv[1:]:
        run(d)
