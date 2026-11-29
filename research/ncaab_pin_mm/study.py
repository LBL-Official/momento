"""PROTOCOL.md: Pinnacle gap vs Kalshi NCAAB O/U NO price, and the Pin-bid maker simulation. READ-ONLY, local archives only.
uv run --python 3.12 --with pyarrow --with pandas --with numpy python study.py   -> out/samples.parquet, out/sims.json"""
from __future__ import annotations
import json, math, pickle, sys, time
from pathlib import Path
import numpy as np, pandas as pd, pyarrow.parquet as pq
HERE = Path(__file__).parent; OUT = HERE / "out"
sys.path.insert(0, str(HERE.parents[1] / "momento-ncaab")); sys.path.insert(0, str(HERE.parents[0] / "ncaab_pace_gap_reversion"))
import pin, calc, study as base
DAYS = [d for d in pd.date_range("2026-11-12", "2026-11-23").strftime("%Y-%m-%d")]
if len(sys.argv) > 1: DAYS = [d for d in DAYS if sys.argv[1] <= d <= sys.argv[2]]
SPLIT = lambda d: "DEV" if d <= "2026-11-17" else "EVAL"
H_S = (60, 180, 300); SAMPLE_STEP = 30; N_SAMPLES = 10; MAXAGE = 90.0; USD = 1000.0; TTL = 300; HOLD = 300
TPS = (8, 12, 16, "fair"); STOPS = (None, "pin3")

PINS = pickle.load(open(OUT / "pin_series.pkl", "rb"))
def _ncdf(x): return 0.5 * (1 + math.erf(x / math.sqrt(2)))

class PinGame:
    """All Pinnacle events (prematch + live ids) matched to one Kalshi game, merged by receipt time."""
    def __init__(self, a, b, start_iso):
        import datetime as dt
        st = dt.datetime.fromisoformat(start_iso.replace("Z", "+00:00")); parts = []
        for ev, s in PINS.items():
            try: d0 = dt.datetime.fromisoformat(s["starts"].replace("Z", "+00:00"))
            except Exception: continue
            if abs((d0 - st).total_seconds()) > 14 * 3600: continue
            sa, sb_ = max(pin.name_score(a, s["away"]), pin.name_score(a, s["home"])), max(pin.name_score(b, s["away"]), pin.name_score(b, s["home"]))
            if min(sa, sb_) >= 0.8: parts.append(s)
        self.ok = bool(parts)
        if parts:
            rt = np.concatenate([p["rt"] for p in parts]); o = np.argsort(rt, kind="stable")
            self.rt = rt[o]; self.mu = np.concatenate([p["mu"] for p in parts])[o]; self.sg = np.concatenate([p["sigma"] for p in parts])[o]; self.live = np.concatenate([p["live"] for p in parts])[o]
    def at(self, t):
        if not self.ok: return None
        i = np.searchsorted(self.rt, t, side="right") - 1
        if i < 0 or t - self.rt[i] > MAXAGE or not self.live[i]: return None
        return float(self.mu[i]), float(self.sg[i])

def u_of(fit, K): return _ncdf((K - fit[0]) / fit[1])

def two_sided(yb, ya): return yb > 0 and ya < 1 and ya > yb

def windows(g):
    w = {}; pl = g.pl
    p1 = pl[pl.period == 1].first_seen_ns.values / 1e9; p2 = pl[pl.period == 2].first_seen_ns.values / 1e9
    i = np.where(g.sb_status == "STATUS_HALFTIME")[0]
    if len(i): w["HT"] = float(g.sb_t[i[0]])
    if len(p2): w["2H-TO1"] = float(p2.min())
    if len(p1): w["1H-LAST"] = float(p1.max())
    return w

# ---------------------------------------------------------------- Test 1
def test1(g, pg, win, t0):
    rows = []
    for k in range(N_SAMPLES):
        t = t0 + SAMPLE_STEP * k; fit = pg.at(t)
        if fit is None: continue
        S, e = g.state(t)
        if not np.isfinite(e) or e >= 40: continue
        L0 = g.ladder(t); Lh = {h: g.ladder(t + h) for h in H_S}
        for i in range(len(g.tick)):
            yb, ya = L0[0][i], L0[1][i]
            if not (np.isfinite(yb) and two_sided(yb, ya)) or ya - yb > 0.10: continue
            nm = 1 - (yb + ya) / 2
            if not (0.25 <= nm <= 0.75): continue
            r = dict(event=g.event, win=win, split=SPLIT(g.date), k=k, e=e, D=100 * (u_of(fit, g.K[i]) - nm), nm=nm, spr=100 * (ya - yb))
            okall = True
            for h in H_S:
                yb2, ya2 = Lh[h][0][i], Lh[h][1][i]
                if np.isfinite(yb2) and two_sided(yb2, ya2):
                    r[f"dmid{h}"] = 100 * ((1 - (yb2 + ya2) / 2) - nm); r[f"dbid{h}"] = 100 * ((1 - ya2) - (1 - ya)); r[f"dask{h}"] = 100 * ((1 - yb2) - (1 - yb))
                else: r[f"dmid{h}"] = r[f"dbid{h}"] = r[f"dask{h}"] = np.nan
            rows.append(r)
    return rows

# ---------------------------------------------------------------- Test 2
def choose(g, pg, t0, mode):
    fit = pg.at(t0) if pg else None; L = g.ladder(t0); best = None
    if mode == "PIN" and fit is None: return None
    for i in range(len(g.tick)):
        yb, ya = L[0][i], L[1][i]
        if not (np.isfinite(yb) and two_sided(yb, ya)) or ya - yb > 0.10 + 1e-9: continue
        nm, nb, na = 1 - (yb + ya) / 2, 1 - ya, 1 - yb
        if not (0.25 <= nm <= 0.75) or nb <= 0: continue
        if mode == "PIN":
            pu = u_of(fit, g.K[i]); pb = pin.max_maker_bid_c(pu, int(USD / 0.5))
            if pb is None: continue
            p_c = min(pb, round(na * 100) - 1)
            if p_c < round(nb * 100) or p_c < 1: continue
            edge = 100 * pu - p_c - 100 * calc.fee(int(USD / (p_c / 100)), p_c / 100, True) / int(USD / (p_c / 100))
            key = edge
        else:
            p_c = round(nb * 100); pu = None; key = -abs(nm - 0.5)
        if best is None or key > best[0]: best = (key, i, p_c, pu, fit)
    if best is None: return None
    _, i, p_c, pu, fit = best; return dict(i=i, p_c=p_c, pu=pu, fit=fit, edge=(best[0] if mode == "PIN" else None))

def simulate(g, pg, win, t0, mode):
    c = choose(g, pg, t0, mode)
    if c is None: return None
    i, p_c = c["i"], c["p_c"]; p = p_c / 100.0; qty = int(USD / p); out = dict(event=g.event, win=win, split=SPLIT(g.date), mode=mode, p_c=p_c, qty=qty, edge=c["edge"], filled=0.0)
    tr = g.tr[i]
    if tr is None: return out
    ts, npx, side, cnt = tr
    m = (ts > t0 + 1.0) & (ts <= t0 + TTL) & (side == "yes") & (npx < p - 1e-9)
    if not m.any(): return out
    tf = float(ts[m][0]); filled = float(min(qty, cnt[m].sum())); out.update(filled=filled, tf=tf)
    grid = tf + 1.0 + np.arange(0, HOLD); nbid = base.nobid_series(g, i, grid); t_end = tf + HOLD
    pu_grid = None
    if pg is not None and c["fit"] is not None:
        pu0 = u_of(c["fit"], g.K[i]); ptimes = np.arange(tf + 10, t_end + 1, 10.0); pu_grid = []
        for t in ptimes:
            f = pg.at(t); pu_grid.append((t, u_of(f, g.K[i]) if f else np.nan))
    nowins = g.final < g.suf[i]; fee_in = calc.fee(filled, p, True); cost = filled * p + fee_in; res = {}
    for tp in TPS:
        if tp == "fair":
            if mode != "PIN": continue
            q_c = int(math.floor(100 * pu0 + 1e-9))
            if q_c < p_c + 2: q_c = None
        else: q_c = p_c + tp
        if q_c is not None and q_c > 98: q_c = None
        for stop in STOPS:
            if stop == "pin3" and (mode != "PIN" or pu_grid is None): continue
            sold_q = 0.0; t_fill_done = np.inf; proceeds = 0.0; fees = 0.0
            if q_c is not None:
                q = q_c / 100.0; mt = (ts > tf) & (ts <= t_end) & (side == "no") & (npx > q + 1e-9)
                if mt.any():
                    cum = np.cumsum(cnt[mt]); tt = ts[mt]; k = int(np.searchsorted(cum, filled)); k = min(k, len(tt) - 1); t_fill_done = float(tt[k]) if cum[-1] >= filled else np.inf
                    sold_q = float(min(filled, cum[-1]))
            t_stop = np.inf
            if stop == "pin3":
                for t, pu in pu_grid:
                    if np.isfinite(pu) and pu <= pu0 - 0.03: t_stop = t; break
            # maker-sold part (only the part sold before a stop fires)
            if sold_q > 0:
                if t_stop < t_fill_done:                                   # stop first: count only what printed before the stop
                    cum_t = np.cumsum(cnt[mt]); n_before = int((tt <= t_stop).sum()); sold_q = float(min(filled, cum_t[n_before - 1])) if n_before else 0.0
                proceeds += sold_q * q; fees += calc.fee(sold_q, q, True) if sold_q > 0 else 0.0
            rem = filled - sold_q
            if rem > 1e-9:
                t_x = min(t_stop, t_end); j = int(min(len(grid) - 1, max(0, t_x - grid[0]))); px = nbid[j]
                if not np.isfinite(px): px = np.nan
                if np.isfinite(px): proceeds += rem * px; fees += calc.fee(rem, px, False)
                else: proceeds += rem * (1.0 if nowins else 0.0)
            res[f"tp{tp}_{stop}"] = float(proceeds - fees - cost)
    out["res"] = res; return out

def run():
    games = pq.read_table(base.ARCH / "panel/games.parquet").to_pandas().set_index("event")
    samp, sims = [], []; nm = nl = 0
    for d in DAYS:
        gs = base.load_day(d); day_n = 0
        for g in gs:
            row = games.loc[g.event]; m = str(row.title).rsplit(" at ", 1)
            if len(m) != 2: continue
            pg = PinGame(m[0], m[1], str(row.sched_start))
            if not pg.ok: continue
            nm += 1
            for win, t0 in windows(g).items():
                if pg.at(t0) is None and pg.at(t0 + 60) is None: continue
                nl += 1; samp += test1(g, pg, win, t0)
                for mode in ("PIN", "C0"):
                    s = simulate(g, pg, win, t0, mode)
                    if s: sims.append(s)
            day_n += 1
        print(d, "games", len(gs), "with pin", day_n, "samples", len(samp), "sims", len(sims), flush=True)
    pd.DataFrame(samp).to_parquet(OUT / "samples.parquet"); json.dump(sims, open(OUT / "sims.json", "w"), default=float)
    print("matched games", nm, "windows with live pin", nl)

if __name__ == "__main__": run()
