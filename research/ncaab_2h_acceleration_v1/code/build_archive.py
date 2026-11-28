"""Build the entry panel from the 2026-11 archive (receipt-timed Kalshi totals quotes + ESPN game_state receipts).
One schedule date at a time, one process, bounded RAM. Reuses momento-ncaab/replay_mm/data.py (Day/GameData) read-only.
Output per date: out/entries/{date}.parquet (one row per game x window x strike) + {date}_paths.npz (5-second block bid max/min/last, int8 cents)."""
from __future__ import annotations
import sys, math, gc, time
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, "/Users/user/Desktop/Momento/momento-ncaab"); sys.path.insert(0, "/Users/user/Desktop/Momento/momento-ncaab/replay_mm")
import data as D   # replay_mm.data
OUT = Path(__file__).resolve().parents[1] / "out" / "entries"; OUT.mkdir(parents=True, exist_ok=True)
ARCH = D.ARCH
FRESH, SCAN_S, BLK, LMAX = 60.0, 120, 5, 2160
HORIZ = [30, 60, 180, 300]

def median_at(g, k, fresh=FRESH):
    """Ladder-implied median total at grid second k: linear interpolation of the YES (over) mid through 0.5 across fresh strikes."""
    ok = (g.age[:, k] <= fresh) & ~np.isnan(g.nb[:, k]) & ~np.isnan(g.na[:, k])
    if ok.sum() < 2: return np.nan
    K = g.strike[ok]; p = 1.0 - (g.nb[ok, k] + g.na[ok, k]) / 2
    o = np.argsort(K); K, p = K[o], p[o]
    p = np.minimum.accumulate(p)                      # enforce monotone non-increasing in K
    if p[0] < 0.5 or p[-1] > 0.5: return np.nan
    i = int(np.nonzero(p <= 0.5)[0][0])
    if i == 0: return float(K[0])
    p0, p1, k0, k1 = p[i - 1], p[i], K[i - 1], K[i]
    return float(k0 + (p0 - 0.5) / (p0 - p1) * (k1 - k0)) if p0 != p1 else float((k0 + k1) / 2)

def blocks(x):
    """x: 1-D NO-bid cents path (float, nan allowed) from entry second -> (max, min, last) per BLK seconds, int16 with -1 = nan."""
    n = len(x); L = min(LMAX, math.ceil(n / BLK)); pad = L * BLK - min(n, L * BLK)
    y = np.concatenate([x[:L * BLK], np.full(pad, np.nan)]).reshape(L, BLK)
    with np.errstate(all="ignore"):
        mx = np.nanmax(np.where(np.isnan(y), -1, y), axis=1); mn = np.nanmin(np.where(np.isnan(y), 999, y), axis=1)
    last = np.array([next((v for v in row[::-1] if not np.isnan(v)), -1) for row in y])
    mn = np.where(mn > 998, -1, mn)
    out = np.full((3, LMAX), -2, dtype=np.int16)
    out[0, :L], out[1, :L], out[2, :L] = mx, mn, last
    return out

def run_date(d: str, hist: pd.DataFrame):
    t0 = time.time()
    day = D.Day(d)
    st = pd.read_parquet(ARCH / "panel/states.parquet"); st = st[st.espn_id.isin(day.games.espn_id.astype(str))]
    rows, paths = [], []
    for r in day.games.itertuples():
        if r.excl: continue
        gid = str(r.espn_id); s = st[st.espn_id == gid]
        if not len(s): continue
        try: g = D.GameData(day, r)
        except Exception as e: print("skip", r.event, e); continue
        if g.n < 100 or len(g.tickers) < 3: continue
        half = s[s.panel == "HALF"]; tv = s[s.panel == "TVTO"].sort_values("t_dec")
        if not len(half): continue
        tv = tv[(tv.m >= 10) & (tv.m <= 19.6)]
        anchors = []
        h = half.iloc[0]; H1 = float(h.S)
        nxt_h = tv.iloc[0].t_dec / 1e9 if len(tv) else np.nan
        anchors.append(("HALF", h.t_dec / 1e9, h, nxt_h))
        if len(tv):
            nxt = tv.iloc[1].t_dec / 1e9 if len(tv) > 1 else np.nan
            anchors.append(("TO1", tv.iloc[0].t_dec / 1e9, tv.iloc[0], nxt))
        for w, tw, a, nxt_t in anchors:
            if not (tw > g.T0): continue
            k0 = int(math.ceil(tw - g.T0))
            if k0 >= g.n - 10: continue
            kk = min(g.n, k0 + SCAN_S + 1)
            valid = (~np.isnan(g.nb[:, k0:kk])) & (~np.isnan(g.na[:, k0:kk])) & (g.na[:, k0:kk] > g.nb[:, k0:kk]) & (g.age[:, k0:kk] <= FRESH)
            S_ = float(a.S); T = float(a.m)
            ents = []
            for si in range(len(g.tickers)):
                if not valid[si].any(): continue
                ks = k0 + int(np.argmax(valid[si]))
                K = float(g.strike[si])
                if math.floor(K) + 1 - S_ < 1: continue            # strike already beaten
                ents.append((si, ks))
            if not ents: continue
            # ladder context at the window (median) and rank of ATM at each strike's entry
            kc = min(k for _, k in ents)
            med0 = median_at(g, kc)
            mids = {si: 100 * (g.nb[si, ks] + g.na[si, ks]) / 2 for si, ks in ents}
            atm_si = min(mids, key=lambda i: abs(mids[i] - 50))
            order = sorted(mids, key=lambda i: g.strike[i]); rank = {si: j for j, si in enumerate(order)}
            for si, ks in ents:
                bid, ask = 100 * g.nb[si, ks], 100 * g.na[si, ks]
                rec = dict(date=d, espn_id=gid, event=g.event, ticker=g.tickers[si], window=w, t_entry=g.T0 + ks, t_anchor=tw, S=S_, H1=H1, T=T,
                           strike=float(g.strike[si]), no_bid=round(bid), no_ask=round(ask), age=float(g.age[si, ks]),
                           median0=med0, atm_offset=rank[si] - rank[atm_si], n_strikes=len(ents),
                           final_total=g.final_total, ot=g.ot, no_wins=bool(g.no_wins[si]), el_entry=float(g.el[ks]),
                           nxt_to_s=(nxt_t - (g.T0 + ks)) if nxt_t == nxt_t else np.nan,
                           game_end_s=g.n - ks)
                for hs in HORIZ:
                    kh = min(g.n - 1, ks + hs)
                    rec[f"el_{hs}"] = float(g.el[kh]); rec[f"med_{hs}"] = median_at(g, kh)
                    b = g.nb[si, kh]; rec[f"bid_{hs}"] = np.nan if np.isnan(b) else round(100 * b)
                    m_ = 100 * (g.nb[si, kh] + g.na[si, kh]) / 2; rec[f"mid_{hs}"] = np.nan if np.isnan(m_) else m_
                    # whole-ladder repricing: mean NO-mid change over the other fresh strikes valid at both times
                    both = (g.age[:, ks] <= FRESH) & (g.age[:, kh] <= FRESH) & ~np.isnan(g.nb[:, ks]) & ~np.isnan(g.na[:, ks]) & ~np.isnan(g.nb[:, kh]) & ~np.isnan(g.na[:, kh])
                    both[si] = False
                    rec[f"nbrmid_{hs}"] = float(np.mean(50 * (g.nb[both, kh] + g.na[both, kh] - g.nb[both, ks] - g.na[both, ks]))) if both.any() else np.nan
                if not np.isnan(nxt_t):
                    kn = int(min(g.n - 1, max(ks, math.floor(nxt_t - g.T0)))); b = g.nb[si, kn]
                    rec["bid_nto"] = np.nan if np.isnan(b) else round(100 * b); rec["el_nto"] = float(g.el[kn]); rec["med_nto"] = median_at(g, kn)
                # descriptors
                for c in ("h_poss", "a_poss", "h_fga", "a_fga", "h_fta", "a_fta", "h_ftm", "a_ftm", "h_3pa", "a_3pa", "h_3pm", "a_3pm", "h_to", "a_to",
                          "h_fouls_half", "a_fouls_half", "h_poss_2h", "a_poss_2h", "h_fta_2h", "a_fta_2h", "score_home", "score_away"):
                    rec[c] = float(a[c]) if c in a and a[c] == a[c] else np.nan
                rec["h1_poss"] = float(h.h_poss + h.a_poss); rec["h1_fga"] = float(h.h_fga + h.a_fga); rec["h1_fta"] = float(h.h_fta + h.a_fta)
                rec["h1_ftm"] = float(h.h_ftm + h.a_ftm); rec["h1_3pa"] = float(h.h_3pa + h.a_3pa); rec["h1_3pm"] = float(h.h_3pm + h.a_3pm)
                rec["h1_fouls_h"] = float(h.h_fouls_half); rec["h1_fouls_a"] = float(h.a_fouls_half); rec["h1_margin"] = float(h.margin)
                rows.append(rec); paths.append(blocks(100 * g.nb[si, ks:]))
        del g
    df = pd.DataFrame(rows); df.to_parquet(OUT / f"{d}.parquet")
    if paths: np.savez_compressed(OUT / f"{d}_paths.npz", p=np.stack(paths).astype(np.int16))
    print(d, len(df), "entries", df.espn_id.nunique() if len(df) else 0, "games", f"{time.time()-t0:.0f}s", flush=True)
    del day, st; gc.collect()

if __name__ == "__main__":
    for d in sys.argv[1:]:
        if (OUT / f"{d}.parquet").exists(): print("have", d); continue
        run_date(d, None)
