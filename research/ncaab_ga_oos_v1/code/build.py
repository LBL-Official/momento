"""Entry panel for the GA study. Same builder for archive (receipt-timed Kalshi quotes + ESPN scoreboard receipts) and recorder (ladder jsonl).
Per date chunk -> out/panel/{src}_{date}.parquet (features) + .npz (lastf, cmin int8 on 10 s blocks; event block indices). READ-ONLY."""
import sys, glob, math, gc, json, datetime as dt
from pathlib import Path
V1 = Path("/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1"); V2 = Path("/Users/user/Desktop/Momento/research/ncaab_pace_gap_ladder_v2")
sys.path.insert(0, str(V1 / "code")); sys.path.insert(0, str(V2 / "code")); sys.path.insert(0, "/Users/user/Desktop/Momento/momento-ncaab/replay_mm"); sys.path.insert(0, "/Users/user/Desktop/Momento/momento-ncaab")
import numpy as np, pandas as pd, pyarrow.parquet as pq
import data as D
from build_gw import curve, quant
OUT = Path(__file__).resolve().parents[1] / "out" / "panel"; OUT.mkdir(parents=True, exist_ok=True)
SEAL = "2026-11-28"; FRESH, SCAN_S = 60.0, 120; BLK, L = 10, 1200
WIN = {"1H16": (1, 960), "1H12": (1, 720), "1H8": (1, 480), "1H4": (1, 240), "HALF": (1, 0.5), "2H16": (2, 960), "2H12": (2, 720), "2H8": (2, 480)}
TP = (10, 15, 20, 25, 30); SO = [(l, m) for l in (85, 88, 90) for m in (5, 8)]; DER = (8, 6, 5, 4, 3)

def sb_anchors(ts, per, clk, home, away):
    S = home + away; out = {}
    for w, (p, thr) in WIN.items():
        idx = np.nonzero((per == p) & (clk <= thr))[0]
        if not len(idx): continue
        i = int(idx[0])
        if w != "HALF" and clk[i] < thr - 150: continue          # first receipt far past the threshold: the window was missed
        h1 = S[np.nonzero(per == 1)[0][-1]] if (per == 1).any() and p == 2 or w == "HALF" else np.nan
        if w == "HALF": h1 = S[i]
        out[w] = dict(t=float(ts[i]), S=float(S[i]), clk=float(clk[i]), per=int(per[i]), margin=float(abs(home[i] - away[i])), H1=float(h1) if h1 == h1 else np.nan)
    return out

def loo_fair(g, k, si, fresh=FRESH):
    ok = (g.age[:, k] <= fresh) & ~np.isnan(g.nb[:, k]) & ~np.isnan(g.na[:, k]) & ((g.na[:, k] - g.nb[:, k]) <= 0.15 + 1e-9) & (g.na[:, k] > g.nb[:, k]); ok[si] = False
    if ok.sum() < 2: return np.nan
    K = g.strike[ok]; p = 1.0 - (g.nb[ok, k] + g.na[ok, k]) / 2; o = np.argsort(K); K, p = K[o], np.minimum.accumulate(p[o]); k0 = g.strike[si]
    if k0 < K[0] or k0 > K[-1]: return np.nan
    return float(np.interp(k0, K, p))                                    # P(over) from neighbours; NO value = 1 - p

def one_game(g, anchors, desc, bid_sz=None):
    rows, arrs = [], []
    leftg = np.where(g.el >= 0, np.maximum(0.0, 40.0 - g.el), np.nan)
    for w, a in anchors.items():
        ka = int(math.ceil(a["t"] - g.T0))
        if ka < 0 or ka >= g.n - 30: continue
        left0 = (20 + a["clk"] / 60) if a["per"] == 1 else a["clk"] / 60; e0 = 40 - left0
        if e0 < 3 or a["S"] <= 0: continue
        kk = min(g.n, ka + SCAN_S + 1)
        valid = (~np.isnan(g.nb[:, ka:kk])) & (~np.isnan(g.na[:, ka:kk])) & (g.na[:, ka:kk] > g.nb[:, ka:kk]) & (g.age[:, ka:kk] <= FRESH) & ((g.na[:, ka:kk] - g.nb[:, ka:kk]) <= 0.10 + 1e-9)
        ents = []
        for si in range(len(g.tickers)):
            if not valid[si].any(): continue
            ks = ka + int(np.argmax(valid[si])); K = float(g.strike[si])
            if math.floor(K) + 1 - a["S"] < 1: continue
            ents.append((si, ks))
        if not ents: continue
        I0 = quant(curve(g, ka), 0.5); gap = ((I0 - a["S"]) / left0) / (a["S"] / e0) - 1 if I0 == I0 else np.nan
        mids = {si: 100 * (g.nb[si, ks] + g.na[si, ks]) / 2 for si, ks in ents}; atm = min(mids, key=lambda i: abs(mids[i] - 50))
        order = sorted(mids, key=lambda i: g.strike[i]); rank = {si: j for j, si in enumerate(order)}
        for si, ks in ents:
            bid, ask = round(100 * g.nb[si, ks]), round(100 * g.na[si, ks]); K = float(g.strike[si])
            needed = math.floor(K) + 1 - a["S"]; accel = (needed / left0) / (a["S"] / e0) - 1
            f = loo_fair(g, ks, si); disl = (100 * (g.nb[si, ks] + g.na[si, ks]) / 2 - 100 * (1 - f)) if f == f else np.nan
            x = 100 * g.nb[si, ks:]; nsec = len(x); nb_ = min(L, math.ceil(nsec / BLK)); pad = L * BLK - min(nsec, L * BLK)
            y = np.concatenate([x[:L * BLK], np.full(pad, np.nan)]).reshape(L, BLK); ok_ = ~np.isnan(y)
            mx = np.where(ok_, y, -1).max(axis=1); mn = np.where(ok_, y, 999).min(axis=1); mn = np.where(mn > 998, -1, mn)
            last = np.array([row[~np.isnan(row)][-1] if (~np.isnan(row)).any() else -1 for row in y])
            lf = pd.Series(np.where(last >= 0, last, np.nan)).ffill().fillna(0).values
            lg = leftg[ks:]; lb = np.array([lg[min(len(lg) - 1, j * BLK + BLK - 1)] for j in range(L)]); lb = np.where(np.arange(L) < nb_, lb, np.nan)
            live = (np.arange(L) < nb_) & (mx >= 0); fj = lambda c: int(np.argmax(c)) if c.any() else L
            ev = [fj(live & (mx >= bid + t)) for t in TP] + [fj(live & (mx >= lv) & (lb >= ml)) for lv, ml in SO] + [fj((np.arange(L) < nb_) & (lb <= m)) for m in DER]
            j5 = ev[len(TP) + len(SO) + DER.index(5)]
            late_min = float(np.where((np.arange(L) >= j5) & (np.arange(L) < nb_) & (mn >= 0), mn, 999).min()) if j5 < L else np.nan
            if late_min == 999: late_min = np.nan
            bid5 = float(lf[j5]) if j5 < L else np.nan
            cm = np.minimum.accumulate(np.where((mn >= 0) & (np.arange(L) < nb_), mn, 100))
            rows.append(dict(date=desc["date"], espn_id=desc["id"], src=desc["src"], window=w, strike=K, no_bid=bid, no_ask=ask, spread=ask - bid, atm_offset=rank[si] - rank[atm], S=a["S"], left0=left0, e0=e0,
                             margin=a["margin"], H1=a["H1"], I0=I0, gap=gap, accel=accel, disl=disl, t_entry=g.T0 + ks, endb=int(nb_), no_wins=bool(g.no_wins[si]), final_total=g.final_total, ot=bool(g.ot),
                             late_min=late_min, bid5=bid5, pre_total=desc.get("pre_total", np.nan), nrung=len(ents)))
            arrs.append((lf.astype(np.int8), cm.astype(np.int8), np.array(ev, dtype=np.int16)))
    return rows, arrs

def save(tag, rows, arrs):
    if not rows: return
    pd.DataFrame(rows).to_parquet(OUT / f"{tag}.parquet")
    np.savez_compressed(OUT / f"{tag}.npz", lastf=np.stack([a[0] for a in arrs]), cmin=np.stack([a[1] for a in arrs]), ev=np.stack([a[2] for a in arrs]))

def archive(d):
    assert d < SEAL, "sealed"
    day = D.Day(d); nxt = (pd.Timestamp(d) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"); ids = set(day.games.espn_id.astype(str)); parts = []
    for dd in (d, nxt):
        if dd >= D.HOLDOUT_FROM: continue
        for f in sorted(glob.glob(str(D.ARCH / f"norm/game_state/date={dd}/**/*.parquet"), recursive=True)):
            t = pq.read_table(f, columns=["source", "game_id", "first_seen_ns", "period", "clock_ms", "score_home", "score_away"]).to_pandas()
            t = t[t.game_id.isin(ids) & (t.source == "espn_scoreboard") & t.score_home.notna() & t.period.notna()]
            if len(t): parts.append(t)
    sb = pd.concat(parts, ignore_index=True).sort_values("first_seen_ns", kind="stable"); sbg = {k: v for k, v in sb.groupby("game_id")}
    gm = pd.read_parquet(D.ARCH / "panel/games.parquet").set_index("espn_id")
    rows, arrs = [], []
    for r in day.games.itertuples():
        gid = str(r.espn_id)
        if r.excl or gid not in sbg: continue
        s = sbg[gid]
        an = sb_anchors(s.first_seen_ns.values / 1e9, s.period.values.astype(int), s.clock_ms.values / 1000.0, s.score_home.values.astype(float), s.score_away.values.astype(float))
        if not an: continue
        g = D.GameData(day, r)
        pt = gm.pre_total.get(gid, np.nan)
        rw, ar = one_game(g, an, dict(date=d, id=gid, src="archive", pre_total=pt)); rows += rw; arrs += ar; del g
    save(f"archive_{d}", rows, arrs); print(d, len(rows), flush=True); del day; gc.collect()

def recorder(mode):
    """mode 'dev': events dated <= 11-27; 'oos': events dated >= 11-28 (call only after the freeze)."""
    import build_recorder as R
    from build_archive import median_at
    ev = {}
    for f in sorted(R.LAD.glob("2026-11-2*.jsonl")):
        for line in open(f):
            if '"KXNCAAMBTOTAL' not in line[:60] and "KXNCAAMBTOTAL" not in line[:80]: continue
            i = line.find('"event": "') + 10; e = line[i:line.find('"', i)]
            day = dt.datetime.strptime(e.split("-")[1][:7], "%y%b%d").strftime("%Y-%m-%d")
            if (mode == "dev") != (day < SEAL) or e in R.EXCL or "DELSTON" in e: continue
            ev.setdefault(e, R.Rec()).add(json.loads(line))
    byday = {}
    for e, Rc in ev.items():
        ts = np.array(Rc.ts); o = np.argsort(ts, kind="stable"); per = np.array(Rc.per)[o]; clk = np.array(Rc.clk)[o]; ts = ts[o]; home = np.array(Rc.home)[o].astype(float); away = np.array(Rc.away)[o].astype(float)
        if len(ts) < 200 or per[-1] < 2 or not (clk[-1] <= 10): continue
        final = float((home + away)[-1]); ot = bool(per.max() > 2)
        tick = sorted(Rc.cols, key=lambda t: int(t.rsplit("-", 1)[1])); ci = [Rc.cols[t] for t in tick]; strike = np.array([int(t.rsplit("-", 1)[1]) - 0.5 for t in tick])
        T0 = math.floor(ts[0]); n = int(ts[-1] - T0) + 61; grid = T0 + np.arange(n, dtype=float); ix = np.clip(np.searchsorted(ts, grid, side="right") - 1, 0, len(ts) - 1)
        YB = np.array(Rc.yb)[o][:, ci].T; YA = np.array(Rc.ya)[o][:, ci].T
        g = R.G(); g.T0, g.n, g.tickers, g.strike, g.event = T0, n, tick, strike, e
        yb, ya = YB[:, ix], YA[:, ix]
        g.nb = np.round(np.where((ya < 1) & ~np.isnan(ya), 1 - ya, np.nan), 4); g.na = np.round(np.where((yb > 0) & ~np.isnan(yb), 1 - yb, np.nan), 4)
        g.age = np.maximum(0, grid - ts[ix])[None, :].repeat(len(tick), axis=0); g.el = np.array([R.elapsed_min(int(per[i]), float(clk[i])) for i in ix])
        g.final_total = final; g.ot = ot; g.no_wins = final < (strike + 0.5)
        an = sb_anchors(ts, per, clk, home, away)
        if not an: continue
        pre = np.nan
        if per[0] == 1 and clk[0] >= 1080: pre = median_at(g, 0)
        day = dt.datetime.strptime(e.split("-")[1][:7], "%y%b%d").strftime("%Y-%m-%d")
        rw, ar = one_game(g, an, dict(date=day, id=e.split("-")[1], src="recorder", pre_total=pre)); byday.setdefault(day, ([], [])); byday[day][0].extend(rw); byday[day][1].extend(ar)
        print(e, len(rw), flush=True); del g, YB, YA, yb, ya; gc.collect()
    for day, (rw, ar) in byday.items(): save(f"{'recorder' if mode == 'dev' else 'oos'}_{day}", rw, ar)

if __name__ == "__main__":
    if sys.argv[1] == "rec": recorder(sys.argv[2])
    else:
        for d in sys.argv[1:]: archive(d)
