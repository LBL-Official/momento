"""Per game-window context for the pace-gap study: market-implied total I (desk definition), live score and regulation minutes left on 5 s blocks from the window time,
lookback volatility of I, ladder dispersion. Reuses ncaab_2h_acceleration_v1 entries (same windows, same quotes). READ-ONLY."""
import sys, glob, math, gc, json, datetime as dt
from pathlib import Path
V1 = Path("/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1")
sys.path.insert(0, str(V1 / "code")); sys.path.insert(0, "/Users/user/Desktop/Momento/momento-ncaab/replay_mm"); sys.path.insert(0, "/Users/user/Desktop/Momento/momento-ncaab")
import numpy as np, pandas as pd, pyarrow.parquet as pq
import data as D
OUT = Path(__file__).resolve().parents[1] / "out" / "gw"; OUT.mkdir(parents=True, exist_ok=True)
L, BLK = 2160, 5

def curve(g, k, spread_max=0.15, fresh=60.0):
    ok = (g.age[:, k] <= fresh) & ~np.isnan(g.nb[:, k]) & ~np.isnan(g.na[:, k]) & ((g.na[:, k] - g.nb[:, k]) <= spread_max + 1e-9) & (g.na[:, k] > g.nb[:, k])
    if ok.sum() < 3: return None
    K = g.strike[ok]; p = 1.0 - (g.nb[ok, k] + g.na[ok, k]) / 2; o = np.argsort(K)
    return K[o], np.minimum.accumulate(p[o])
def quant(c, x):
    if c is None: return np.nan
    K, p = c
    if p[0] < x or p[-1] > x: return np.nan
    i = int(np.nonzero(p <= x)[0][0])
    if i == 0: return float(K[0])
    p0, p1 = p[i - 1], p[i]
    return float(K[i - 1] + (p0 - x) / (p0 - p1) * (K[i] - K[i - 1])) if p0 != p1 else float((K[i - 1] + K[i]) / 2)

def gw_one(g, Sg, anchors):
    """anchors [(espn_id, window, t_anchor)] -> meta rows, arrays"""
    meta, arr = [], []
    for gid, w, ta in anchors:
        ka = int(math.ceil(ta - g.T0))
        if ka < 0 or ka >= g.n - 5: continue
        I = np.full(L, np.nan, np.float32); S = np.full(L, np.nan, np.float32); left = np.full(L, np.nan, np.float32)
        for j in range(L):
            k = ka + BLK * j
            if k >= g.n: break
            I[j] = quant(curve(g, k), 0.5); S[j] = Sg[k]; left[j] = max(0.0, 40.0 - g.el[k]) if g.el[k] >= 0 else np.nan
        lb = np.array([quant(curve(g, max(0, ka - 60 * m)), 0.5) for m in range(0, 11)])           # I at t_anchor - m minutes
        d = np.diff(lb[::-1]); vol = float(np.nanstd(d)) if np.isfinite(d).sum() >= 4 else np.nan
        c0 = curve(g, ka); q25, q75 = quant(c0, 0.75), quant(c0, 0.25)     # P(over)=0.75 -> low strike
        meta.append(dict(espn_id=gid, window=w, t_anchor=ta, I0=float(I[0]), vol_med=vol, mkt_sd=(q75 - q25) / 1.349 if np.isfinite(q25) and np.isfinite(q75) else np.nan, S0=float(S[0]), left0=float(left[0])))
        arr.append(np.stack([I, S, left]))
    return meta, arr

def archive(d):
    ent = pd.read_parquet(V1 / f"out/entries/{d}.parquet", columns=["espn_id", "window", "t_anchor", "event"]).drop_duplicates(["espn_id", "window"])
    day = D.Day(d); nxt = (pd.Timestamp(d) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    ids = set(ent.espn_id.astype(str)); parts = []
    for dd in (d, nxt):
        if dd >= D.HOLDOUT_FROM: continue
        for f in sorted(glob.glob(str(D.ARCH / f"norm/game_state/date={dd}/**/*.parquet"), recursive=True)):
            t = pq.read_table(f, columns=["source", "game_id", "first_seen_ns", "score_home", "score_away"]).to_pandas()
            t = t[t.game_id.isin(ids) & (t.source == "espn_scoreboard") & t.score_home.notna()]
            if len(t): parts.append(t)
    sb = pd.concat(parts, ignore_index=True).sort_values("first_seen_ns", kind="stable"); sbg = {k: v for k, v in sb.groupby("game_id")}
    metas, arrs = [], []
    for r in day.games.itertuples():
        gid = str(r.espn_id)
        if r.excl or gid not in ids or gid not in sbg: continue
        an = [(gid, w, float(ta)) for w, ta in ent[ent.espn_id == gid][["window", "t_anchor"]].itertuples(index=False)]
        g = D.GameData(day, r); s = sbg[gid]
        ft = s.first_seen_ns.values / 1e9; Sv = (s.score_home + s.score_away).values.astype(float)
        grid = g.T0 + np.arange(g.n, dtype=float); ix = np.searchsorted(ft, grid, side="right") - 1
        Sg = np.where(ix >= 0, Sv[np.clip(ix, 0, None)], np.nan)
        m, a = gw_one(g, Sg, an); metas += m; arrs += a; del g
    for m in metas: m["date"] = d
    pd.DataFrame(metas).to_parquet(OUT / f"{d}.parquet"); np.savez_compressed(OUT / f"{d}.npz", a=np.stack(arrs).astype(np.float32))
    print(d, len(metas), flush=True); del day; gc.collect()

def recorder():
    import build_recorder as R
    ent = pd.concat([pd.read_parquet(f, columns=["espn_id", "event", "window", "t_anchor", "date"]) for f in sorted(glob.glob(str(V1 / "out/entries/rec_*.parquet")))]).drop_duplicates(["event", "window"])
    ev = {}
    for f in sorted(R.LAD.glob("2026-11-2*.jsonl")):
        for line in open(f):
            r = json.loads(line)
            if r["event"] in R.EXCL or r["event"] not in set(ent.event): continue
            ev.setdefault(r["event"], R.Rec()).add(r)
    byday = {}
    for e, Rc in ev.items():
        ts = np.array(Rc.ts); o = np.argsort(ts, kind="stable"); per = np.array(Rc.per)[o]; clk = np.array(Rc.clk)[o]; ts = ts[o]; S_all = (np.array(Rc.home) + np.array(Rc.away))[o].astype(float)
        tick = sorted(Rc.cols, key=lambda t: int(t.rsplit("-", 1)[1])); ci = [Rc.cols[t] for t in tick]
        strike = np.array([int(t.rsplit("-", 1)[1]) - 0.5 for t in tick]); T0 = math.floor(ts[0]); n = int(ts[-1] - T0) + 61
        grid = T0 + np.arange(n, dtype=float); ix = np.clip(np.searchsorted(ts, grid, side="right") - 1, 0, len(ts) - 1)
        YB = np.array(Rc.yb)[o][:, ci].T; YA = np.array(Rc.ya)[o][:, ci].T
        g = R.G(); g.T0, g.n, g.tickers, g.strike, g.event = T0, n, tick, strike, e
        yb, ya = YB[:, ix], YA[:, ix]
        g.nb = np.round(np.where((ya < 1) & ~np.isnan(ya), 1 - ya, np.nan), 4); g.na = np.round(np.where((yb > 0) & ~np.isnan(yb), 1 - yb, np.nan), 4)
        g.age = np.maximum(0, grid - ts[ix])[None, :].repeat(len(tick), axis=0); g.el = np.array([R.elapsed_min(int(per[i]), float(clk[i])) for i in ix])
        m, a = gw_one(g, S_all[ix], [(e.split("-")[1], w, float(ta)) for w, ta in ent[ent.event == e][["window", "t_anchor"]].itertuples(index=False)])
        day = dt.datetime.strptime(e.split("-")[1][:7], "%y%b%d").strftime("%Y-%m-%d")
        for x in m: x["date"] = day; x["event"] = e
        byday.setdefault(day, ([], []))[0].extend(m); byday[day][1].extend(a); print(e, len(m), flush=True)
    for day, (m, a) in byday.items():
        pd.DataFrame(m).to_parquet(OUT / f"rec_{day}.parquet"); np.savez_compressed(OUT / f"rec_{day}.npz", a=np.stack(a).astype(np.float32))

if __name__ == "__main__":
    if sys.argv[1] == "rec": recorder()
    else:
        for d in sys.argv[1:]:
            archive(d)
