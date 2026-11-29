"""Same late-game entry table as build_late.py, from the ladder recorder (2 s snapshots: bid/ask AND L1 sizes, ESPN score/clock stamped on each record) with fills from Kalshi trade prints
(S3 normalized trades, ticker totals only). Usage: build(dates, trades_parquet) -> DataFrame. Quote age = record staleness (each rung is re-posted every record)."""
import sys, json, math, gc, datetime as dt
from pathlib import Path
sys.path.insert(0, "/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1/code"); sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np, pandas as pd
import build_recorder as R
from build_late import fills, MARKS, LAT, MO
LAD = Path.home() / "MomentoArchive/momento-ncaab/ladder"

def trades_dict(path):
    t = pd.read_parquet(path); t = t[~t.is_block_trade & (t.taker_side == "yes")].sort_values(["ticker", "wall_ns"], kind="stable")
    return {k: (x.wall_ns.values / 1e9, x.no_price_e4.values / 1e4 * 100, x.count_h.values / 100.0) for k, x in t.groupby("ticker", sort=False)}

def build(dates, trades_path, exclude=("UCSBLEH", "VILLKU", "DELSTON")):
    dates = set(dates); tr_all = trades_dict(trades_path); ev = {}
    for f in sorted(LAD.glob("2026-11-*.jsonl")):
        for line in open(f):
            i = line.find('"event": "')
            if i < 0: continue
            e = line[i + 10:line.find('"', i + 10)]
            if not e.startswith("KXNCAAMBTOTAL") or any(x in e for x in exclude): continue
            day = dt.datetime.strptime(e.split("-")[1][:7], "%y%b%d").strftime("%Y-%m-%d")
            if day not in dates: continue
            ev.setdefault(e, R.Rec()).add(json.loads(line))
    rows = []
    for e, Rc in ev.items():
        ts = np.array(Rc.ts); o = np.argsort(ts, kind="stable"); per = np.array(Rc.per)[o]; clk = np.array(Rc.clk)[o]; ts = ts[o]; Hh = np.array(Rc.home)[o].astype(float); Aa = np.array(Rc.away)[o].astype(float)
        if len(ts) < 200 or per[-1] < 2 or not (clk[-1] <= 10): continue
        S_all = Hh + Aa; final = float(S_all[-1]); ot = bool(per.max() > 2)
        ih = np.nonzero((per == 1) & (clk <= 0.5))[0]
        if not len(ih): continue
        margin_ht = float(abs(Hh[ih[0]] - Aa[ih[0]])); h1 = float(S_all[ih[0]])
        tick = sorted(Rc.cols, key=lambda t: int(t.rsplit("-", 1)[1])); ci = [Rc.cols[t] for t in tick]; strike = np.array([int(t.rsplit("-", 1)[1]) - 0.5 for t in tick])
        T0 = math.floor(ts[0]); n = int(ts[-1] - T0) + 61; grid = T0 + np.arange(n, dtype=float); ix = np.clip(np.searchsorted(ts, grid, side="right") - 1, 0, len(ts) - 1)
        YB = np.array(Rc.yb)[o][:, ci].T[:, ix]; YA = np.array(Rc.ya)[o][:, ci].T[:, ix]; BS = np.array(Rc.ybs)[o][:, ci].T[:, ix]; AS = np.array(Rc.yas)[o][:, ci].T[:, ix]
        nb = np.round(np.where((YA < 1) & ~np.isnan(YA), 1 - YA, np.nan), 4); na = np.round(np.where((YB > 0) & ~np.isnan(YB), 1 - YB, np.nan), 4)
        age = np.maximum(0, grid - ts[ix]); Sg = S_all[ix]; no_wins = final < (strike + 0.5); day = dt.datetime.strptime(e.split("-")[1][:7], "%y%b%d").strftime("%Y-%m-%d")
        for L in MARKS:
            idx = np.nonzero((per == 2) & (clk <= L * 60))[0]
            if not len(idx) or clk[idx[0]] < L * 60 - 150: continue
            i = int(idx[0]); t0 = float(ts[i]); k0 = int(math.ceil(t0 - T0)); S0 = float(S_all[i]); mg = float(abs(Hh[i] - Aa[i])); left = float(clk[i] / 60)
            if k0 >= n - 60: continue
            valid = [si for si in range(len(tick)) if not np.isnan(nb[si, k0]) and not np.isnan(na[si, k0]) and na[si, k0] > nb[si, k0] and math.floor(strike[si]) + 1 - S0 >= 1]
            if not valid: continue
            mids = {si: 100 * (nb[si, k0] + na[si, k0]) / 2 for si in valid}; atm = min(mids, key=lambda a: abs(mids[a] - 50)); order = sorted(valid, key=lambda a: strike[a]); rank = {si: j for j, si in enumerate(order)}
            for si in valid:
                bid, ask = 100 * nb[si, k0], 100 * na[si, k0]
                rec = dict(date=day, espn_id=e.split("-")[1], ticker=tick[si], strike=float(strike[si]), mark=L, t0=t0, S0=S0, left=left, margin=mg, margin_ht=margin_ht, H1=h1, bid=bid, ask=ask, mid=(bid + ask) / 2, spread=ask - bid,
                           age=float(age[k0]), atm_offset=rank[si] - rank[atm], nrungs=len(valid), no_wins=bool(no_wins[si]), final_total=final, ot=ot, game_end_s=float(n - k0), bid_sz=float(AS[si, k0]), ask_sz=float(BS[si, k0]), src="recorder")
                for h in (30, 60, 180, 300):
                    kh = min(n - 1, k0 + h); b, a = nb[si, kh], na[si, kh]; rec[f"bid_{h}"] = np.nan if np.isnan(b) else 100 * b; rec[f"ask_{h}"] = np.nan if np.isnan(a) else 100 * a; rec[f"S_{h}"] = float(Sg[kh])
                f = fills(tr_all.get(tick[si]), t0, bid, n - k0); rec.update(f)
                for nm in ("strict", "opt"):
                    tf = f[f"tfill_{nm}"]
                    if tf == tf:
                        kf = min(n - 1, int(round(k0 + LAT + tf)))
                        for m in MO:
                            b = nb[si, min(n - 1, kf + m)]; rec[f"mo_{nm}_{m}"] = np.nan if np.isnan(b) else 100 * b - bid
                        rec[f"S_fill_{nm}"] = float(Sg[kf]) - S0; rec[f"S_fill30_{nm}"] = float(Sg[min(n - 1, kf + 30)]) - S0
                rows.append(rec)
        del YB, YA, BS, AS, nb, na; gc.collect()
    return pd.DataFrame(rows)

if __name__ == "__main__":
    out = Path(__file__).resolve().parents[1] / "data" / "late_entries_rec.parquet"
    df = build(["2026-11-26", "2026-11-27"], Path(__file__).resolve().parents[1] / "data/trades_s3_1126_1129.parquet"); df.to_parquet(out); print(len(df), df.espn_id.nunique(), "games", df.groupby("mark").size().to_dict())
