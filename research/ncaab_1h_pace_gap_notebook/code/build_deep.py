"""python build_deep.py archive 2026-11-03 ... | python build_deep.py rec YYYY-MM-DD ...  -> data/deep/{src}_{date}.parquet. Archive: panel quotes + ext/trades + game_state (11-03..11-23). Recorder: ladder jsonl + S3 trades parquet."""
import sys, glob, math, gc, json, datetime as dt
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent)); sys.path.insert(0, "/Users/user/Desktop/Momento/momento-ncaab/replay_mm"); sys.path.insert(0, "/Users/user/Desktop/Momento/momento-ncaab"); sys.path.insert(0, "/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1/code")
import numpy as np, pandas as pd, pyarrow.parquet as pq
import data as D
import deep_common as C
from build_late import load_trades
NB = Path(__file__).resolve().parents[1]; OUT = NB / "data/deep"; OUT.mkdir(exist_ok=True)
OWNER = ("UCSBLEH", "VILLKU", "DELSTON", "DSUNCAT", "SCSTDUQ", "BCUCF", "MDSDSU", "OKLAPUR", "USUUSC", "UVAMARQ", "APPYALE", "MISSBYU")

def archive(d):
    day = D.Day(d); tr = load_trades(d); nxt = (pd.Timestamp(d) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"); ids = set(day.games.espn_id.astype(str)); parts = []
    for dd in (d, nxt):
        if dd >= D.HOLDOUT_FROM: continue
        for f in sorted(glob.glob(str(D.ARCH / f"norm/game_state/date={dd}/**/*.parquet"), recursive=True)):
            t = pq.read_table(f, columns=["source", "game_id", "first_seen_ns", "period", "clock_ms", "score_home", "score_away"]).to_pandas(); t = t[t.game_id.isin(ids) & (t.source == "espn_scoreboard") & t.score_home.notna() & t.period.notna()]
            if len(t): parts.append(t)
    sb = pd.concat(parts, ignore_index=True).sort_values("first_seen_ns", kind="stable"); sbg = {k: v for k, v in sb.groupby("game_id")}; gm = pd.read_parquet(D.ARCH / "panel/games.parquet").set_index("espn_id"); rows = []
    for r in day.games.itertuples():
        gid = str(r.espn_id)
        if r.excl or gid not in sbg: continue
        s = sbg[gid]; ts = s.first_seen_ns.values / 1e9; H = s.score_home.values.astype(float); A = s.score_away.values.astype(float)
        an = C.anchors_from_sb(ts, s.period.values.astype(int), s.clock_ms.values / 1000.0, H, A)
        if not an: continue
        g = D.GameData(day, r); grid = g.T0 + np.arange(g.n, dtype=float); ix = np.searchsorted(ts, grid, side="right") - 1; Sg = np.where(ix >= 0, (H + A)[np.clip(ix, 0, None)], np.nan)
        rows += C.entries(g, Sg, an, tr, dict(date=d, id=gid, src="archive", pre_total=gm.pre_total.get(gid, np.nan), final=g.final_total, ot=g.ot)); del g
    pd.DataFrame(rows).to_parquet(OUT / f"archive_{d}.parquet"); print(d, len(rows), flush=True); del day; gc.collect()

def recorder(dates):
    import build_recorder as R
    from build_late_rec import trades_dict
    tp = NB / "data/trades_s3_1126_1130.parquet"; tr = trades_dict(tp); dates = set(dates); ev = {}
    for f in sorted(R.LAD.glob("2026-11-*.jsonl")):
        for line in open(f):
            i = line.find('"event": "')
            if i < 0: continue
            e = line[i + 10:line.find('"', i + 10)]
            if not e.startswith("KXNCAAMBTOTAL") or any(x in e for x in OWNER): continue
            day = dt.datetime.strptime(e.split("-")[1][:7], "%y%b%d").strftime("%Y-%m-%d")
            if day in dates: ev.setdefault(e, R.Rec()).add(json.loads(line))
    byday = {}
    for e, Rc in ev.items():
        ts = np.array(Rc.ts); o = np.argsort(ts, kind="stable"); per = np.array(Rc.per)[o]; clk = np.array(Rc.clk)[o]; ts = ts[o]; Hh = np.array(Rc.home)[o].astype(float); Aa = np.array(Rc.away)[o].astype(float)
        if len(ts) < 200 or per[-1] < 2 or not (clk[-1] <= 10): continue
        S_all = Hh + Aa; final = float(S_all[-1]); ot = bool(per.max() > 2)
        tick = sorted(Rc.cols, key=lambda t: int(t.rsplit("-", 1)[1])); ci = [Rc.cols[t] for t in tick]; strike = np.array([int(t.rsplit("-", 1)[1]) - 0.5 for t in tick])
        T0 = math.floor(ts[0]); n = int(ts[-1] - T0) + 61; grid = T0 + np.arange(n, dtype=float); ix = np.clip(np.searchsorted(ts, grid, side="right") - 1, 0, len(ts) - 1)
        YB = np.array(Rc.yb)[o][:, ci].T[:, ix]; YA = np.array(Rc.ya)[o][:, ci].T[:, ix]; BS = np.array(Rc.ybs)[o][:, ci].T[:, ix]; AS = np.array(Rc.yas)[o][:, ci].T[:, ix]
        class G: pass
        g = G(); g.T0, g.n, g.tickers, g.strike = T0, n, tick, strike
        g.nb = np.round(np.where((YA < 1) & ~np.isnan(YA), 1 - YA, np.nan), 4); g.na = np.round(np.where((YB > 0) & ~np.isnan(YB), 1 - YB, np.nan), 4)
        g.age = np.maximum(0, grid - ts[ix])[None, :].repeat(len(tick), axis=0); g.no_wins = final < (strike + 0.5)
        an = C.anchors_from_sb(ts, per, clk, Hh, Aa)
        if not an: continue
        day = dt.datetime.strptime(e.split("-")[1][:7], "%y%b%d").strftime("%Y-%m-%d")
        rows = C.entries(g, S_all[ix], an, tr, dict(date=day, id=e.split("-")[1], src="recorder", final=final, ot=ot), bid_sz=AS, ask_sz=BS)
        byday.setdefault(day, []).extend(rows); print(e, len(rows), flush=True); del g, YB, YA, BS, AS; gc.collect()
    for day, rows in byday.items(): pd.DataFrame(rows).to_parquet(OUT / f"recorder_{day}.parquet")
if __name__ == "__main__":
    if sys.argv[1] == "rec": recorder(sys.argv[2:])
    else:
        for d in sys.argv[2:]: archive(d)
