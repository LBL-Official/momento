"""EVAL2 builder: the momento-ncaab ladder recorder (2 s snapshots, ESPN score/clock on each record). Streams the jsonl files once; RAM bounded by float32 per-event arrays.
Writes out/entries/rec_{date}.parquet (+paths). Quote age = record ts - rung 'updated'. UCSB-Lehigh (worked example / development) is excluded."""
import sys, json, math, gc, datetime as dt
sys.path.insert(0, "/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1/code")
from pathlib import Path
import numpy as np, pandas as pd
from entries import entries_for_game
OUT = Path("/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1/out/entries"); LAD = Path.home() / "MomentoArchive/momento-ncaab/ladder"
EXCL = {"KXNCAAMBTOTAL-26NOV27UCSBLEH"}; MAXC = 48
_pc = {}
def iso(s):
    v = _pc.get(s)
    if v is None:
        try: v = dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
        except Exception: v = np.nan
        _pc[s] = v
    return v
def clock_s(c):
    try: m, s = c.split(":"); return int(m) * 60 + float(s)
    except Exception: return np.nan

class Rec:
    def __init__(s): s.ts, s.per, s.clk, s.home, s.away, s.cols, s.yb, s.ya, s.ybs, s.yas, s.upd = [], [], [], [], [], {}, [], [], [], [], []
    def add(s, r):
        s.ts.append(r["ts"]); s.per.append(r["period"]); s.clk.append(clock_s(r["clock"])); s.home.append(r["home"]); s.away.append(r["away"])
        yb = np.full(MAXC, np.nan, np.float32); ya = yb.copy(); ybs = yb.copy(); yas = yb.copy(); up = np.full(MAXC, np.nan)
        for q in r["rungs"]:
            c = s.cols.setdefault(q[0], len(s.cols))
            if c >= MAXC: continue
            yb[c] = q[2] if q[2] is not None else np.nan; ya[c] = q[3] if q[3] is not None else np.nan
            ybs[c] = q[6] if q[6] is not None else np.nan; yas[c] = q[7] if q[7] is not None else np.nan; up[c] = iso(q[8]) if q[8] else np.nan
        s.yb.append(yb); s.ya.append(ya); s.ybs.append(ybs); s.yas.append(yas); s.upd.append(up)

class G:   # grid object compatible with entries_for_game
    pass

def elapsed_min(p, c):
    if p == 1: return 20 - c / 60
    if p == 2: return 40 - c / 60
    return 40 + (5 - c / 60) + 5 * (p - 3)

def main():
    ev = {}
    for f in sorted(LAD.glob("2026-11-2*.jsonl")):
        for line in open(f):
            r = json.loads(line)
            if r["event"] in EXCL: continue
            ev.setdefault(r["event"], Rec()).add(r)
    print(len(ev), "events", flush=True)
    byday = {}
    for e, R in ev.items():
        ts = np.array(R.ts); o = np.argsort(ts, kind="stable"); R.o = o
        per = np.array(R.per)[o]; clk = np.array(R.clk)[o]; ts = ts[o]; home = np.array(R.home)[o]; away = np.array(R.away)[o]
        if len(ts) < 200 or per[-1] < 2 or not (clk[-1] <= 10): print("skip incomplete", e, len(ts), per[-1], clk[-1]); continue
        S_all = home + away; ot = bool(per.max() > 2); final = float(S_all[-1])
        tick = sorted(R.cols, key=lambda t: int(t.rsplit("-", 1)[1])); ci = [R.cols[t] for t in tick]
        strike = np.array([int(t.rsplit("-", 1)[1]) - 0.5 for t in tick])
        T0 = math.floor(ts[0]); n = int(ts[-1] - T0) + 61
        grid = T0 + np.arange(n, dtype=float); ix = np.clip(np.searchsorted(ts, grid, side="right") - 1, 0, len(ts) - 1)
        YB = np.array(R.yb)[o][:, ci].T; YA = np.array(R.ya)[o][:, ci].T; BS = np.array(R.ybs)[o][:, ci].T; AS = np.array(R.yas)[o][:, ci].T; UP = np.array(R.upd)[o][:, ci].T
        g = G(); g.T0, g.n, g.tickers, g.strike, g.event = T0, n, tick, strike, e
        yb = YB[:, ix]; ya = YA[:, ix]
        okb = (yb > 0) & ~np.isnan(yb); oka = (ya < 1) & ~np.isnan(ya)
        g.nb = np.round(np.where(oka, 1 - ya, np.nan), 4); g.na = np.round(np.where(okb, 1 - yb, np.nan), 4)
        # recorder rungs are re-posted every record from the live book, so a rung is current as of the record time: age = record staleness (the rung 'updated' stamp is the last CHANGE, kept in UP but not used as freshness)
        g.age = np.maximum(0, grid - ts[ix])[None, :].repeat(len(tick), axis=0)
        g.bid_sz = AS[:, ix]; g.ask_sz = BS[:, ix]     # NO bid size = YES ask size; NO ask size = YES bid size
        g.el = np.array([elapsed_min(int(per[i]), float(clk[i])) for i in ix])
        g.final_total = final; g.ot = ot
        g.no_wins = final < (strike + 0.5)
        # windows
        anchors = []; H1 = np.nan
        i_half = np.nonzero((per == 1) & (clk <= 0.5))[0]
        h_ok = len(i_half) > 0 and ts[i_half[0]] - ts[0] > 0
        if h_ok:
            i0 = i_half[0]; H1 = float(S_all[i0]); anchors.append(("HALF", float(ts[i0]), H1, 20.0, np.nan))
        # TO1 proxy: first 2H clock stall >= 75 s at 10:00 < clock <= 16:30; decision = stall start + 30 s
        stalls = []; i = np.nonzero(per == 2)[0]
        if len(i):
            j = i[0]
            while j < len(ts):
                if per[j] == 2 and 600 < clk[j] <= 990:
                    k = j
                    while k + 1 < len(ts) and per[k + 1] == 2 and clk[k + 1] == clk[j]: k += 1
                    if ts[k] - ts[j] >= 75: stalls.append((float(ts[j]), float(clk[j]), k)); j = k + 1; continue
                j += 1
        if stalls and h_ok:
            t1, c1, k1 = stalls[0]; ks = int(np.searchsorted(ts, t1 + 30, side="right") - 1)
            nxt = np.nan
            if len(stalls) > 1: nxt = stalls[1][0] + 30
            anchors.append(("TO1", t1 + 30, float(S_all[ks]), c1 / 60.0, nxt))
        if h_ok and anchors and anchors[0][0] == "HALF" and len(stalls): anchors[0] = ("HALF", anchors[0][1], anchors[0][2], 20.0, stalls[0][0] + 30)
        if not anchors: continue
        # pregame-total proxy: ladder median at the first record if it is within the first 2 minutes of period 1
        from build_archive import median_at
        pre = np.nan
        if per[0] == 1 and clk[0] >= 1080: pre = median_at(g, 0)
        d = "20" + e.split("-")[1][:2] + "-11-" + e.split("-")[1][3:5] if False else None
        day = dt.datetime.strptime(e.split("-")[1][:7], "%y%b%d").strftime("%Y-%m-%d")
        desc = dict(H1=H1, pre_total_rec=pre, rec_final=final, anchor_proxy_to1=True, src="recorder")
        rows, paths = entries_for_game(g, day, e.split("-")[1], [(w, tw, S, T, nx) for (w, tw, S, T, nx) in anchors], desc, bid_sz=g.bid_sz, ask_sz=g.ask_sz)
        byday.setdefault(day, ([], []))
        byday[day][0].extend(rows); byday[day][1].extend(paths)
        print(e, day, len(rows), "entries", [a[0] for a in anchors], "final", final, "OT" if ot else "", flush=True)
        del g, YB, YA, BS, AS, UP, yb, ya; gc.collect()
    for day, (rows, paths) in byday.items():
        pd.DataFrame(rows).to_parquet(OUT / f"rec_{day}.parquet"); np.savez_compressed(OUT / f"rec_{day}_paths.npz", p=np.stack(paths).astype(np.int16))
        print("wrote", day, len(rows))
if __name__ == "__main__": main()
