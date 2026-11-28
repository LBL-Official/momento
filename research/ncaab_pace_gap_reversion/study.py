"""NCAAB pace-gap reversion study (PROTOCOL.md, frozen before outcomes). READ-ONLY on ~/MomentoArchive/ncaab/h2pace; no network, no orders.
Usage: uv run --python 3.12 --with pyarrow --with pandas --with numpy python study.py [--days a b]   -> out/windows.parquet, out/part_a.json, out/part_b.json"""
from __future__ import annotations
import glob, json, math, sys
from pathlib import Path
import numpy as np, pandas as pd, pyarrow.parquet as pq

ARCH = Path.home() / "MomentoArchive/ncaab/h2pace"; OUT = Path(__file__).parent / "out"; OUT.mkdir(exist_ok=True)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "momento-ncaab")); import calc
PREFIX = "KXNCAAMBTOTAL-"; DAYS = [d for d in pd.date_range("2026-11-03", "2026-11-23").strftime("%Y-%m-%d")]
SPLIT = lambda d: "DEV" if d <= "2026-11-17" else "EVAL"
EXCLUDE_EVENTS = ("VILLKU", "UCSBLEH")                        # the owner's two trades: in-sample inspiration (outside the date range anyway)
TPS = (8, 12, 16, 20); SLS = (7, 10, None); QTY = 100
STEP = 10.0; HOR = {"HT": 80 * 60, "TO1": 45 * 60}

def elapsed(period, clock_ms):
    c = (np.nan_to_num(clock_ms) / 60000.0)
    return np.where(period == 1, 20.0 - c, np.where(period == 2, 40.0 - c, 40.0 + (5.0 - c) + 5.0 * (period - 3)))

class G:
    """One game: strike series, scoreboard, prints."""
    def __init__(self, row, q, tr, sb, pl):
        self.event, self.espn = row.event, str(row.espn_id); self.final = float(row.final_total); self.date = row.sched_date
        self.tick = sorted([t for t in q if t.startswith(self.event + "-")], key=lambda t: int(t.rsplit("-", 1)[1]))
        self.suf = np.array([int(t.rsplit("-", 1)[1]) for t in self.tick]); self.K = self.suf - 0.5
        self.q = [q[t] for t in self.tick]; self.tr = [tr.get(t) for t in self.tick]
        sb = sb.sort_values("first_seen_ns", kind="stable"); sb = sb[sb.score_home.notna() & sb.period.notna()]
        self.sb_t = sb.first_seen_ns.values / 1e9; self.sb_S = (sb.score_home + sb.score_away).values.astype(float); self.sb_status = sb.status.values
        self.sb_per = sb.period.values.astype(float); self.sb_e = elapsed(self.sb_per, sb.clock_ms.values.astype(float))
        self.pl = pl

    def state(self, t):
        i = np.searchsorted(self.sb_t, t, side="right") - 1
        return (np.nan, np.nan) if i < 0 else (self.sb_S[i], self.sb_e[i])

    def ladder(self, t):
        """arrays over strikes at time t (latest quote at or before t): yes_bid, yes_ask, age"""
        n = len(self.tick); yb = np.full(n, np.nan); ya = np.full(n, np.nan); age = np.full(n, np.inf)
        for i, (ts, b, a) in enumerate(self.q):
            j = np.searchsorted(ts, t, side="right") - 1
            if j >= 0: yb[i], ya[i], age[i] = b[j] / 1e4, a[j] / 1e4, t - ts[j]
        return yb, ya, age

    def implied(self, t, lad=None):
        yb, ya, age = lad or self.ladder(t)
        ok = (age <= 60) & (yb > 0) & (ya < 1) & (ya > yb) & ((ya - yb) <= 0.15)
        if ok.sum() < 3: return np.nan
        k = self.K[ok]; p = ((yb + ya) / 2)[ok]; o = np.argsort(k); k, p = k[o], p[o]
        for i in range(len(k) - 1):
            if p[i] >= 0.5 >= p[i + 1] and p[i] != p[i + 1]: return float(k[i] + (k[i + 1] - k[i]) * (p[i] - 0.5) / (p[i] - p[i + 1]))
        return np.nan

def pace_gap(I, S, e):
    if not (np.isfinite(I) and np.isfinite(S) and np.isfinite(e)) or S <= 0 or e < 3 or e >= 40: return np.nan
    return ((I - S) / (40 - e)) / (S / e) - 1

def load_day(d):
    games = pq.read_table(ARCH / "panel/games.parquet").to_pandas(); g = games[(games.sched_date == d) & games.final_total.notna() & games.tip_ns.notna()]
    g = g[~g.event.str.contains("|".join(EXCLUDE_EVENTS)) & (g.settle_mismatch.fillna(0) == 0)]
    q = pq.read_table(ARCH / f"panel/quotes/{d}.parquet", columns=["ticker", "wall_ns", "yes_bid_e4", "yes_ask_e4"], filters=[("ticker", ">=", PREFIX), ("ticker", "<", "KXNCAAMBTOTAL.")]).to_pandas().sort_values(["ticker", "wall_ns"], kind="stable")
    qd = {t: (x.wall_ns.values / 1e9, x.yes_bid_e4.values.astype(float), x.yes_ask_e4.values.astype(float)) for t, x in q.groupby("ticker", sort=False)}; lo, hi = q.wall_ns.min(), q.wall_ns.max() + 3600 * 10**9; del q
    nxt = (pd.Timestamp(d) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"); ids = set(g.espn_id.astype(str))
    parts, sbs, pls = [], [], []
    for dd in (d, nxt):
        for f in sorted(glob.glob(str(ARCH / f"ext/trades/date={dd}/*.parquet"))):
            parts.append(pq.read_table(f, columns=["ticker", "wall_ns", "no_price_e4", "count_h", "taker_side", "is_block_trade"], filters=[("ticker", ">=", PREFIX), ("ticker", "<", "KXNCAAMBTOTAL."), ("wall_ns", ">=", lo), ("wall_ns", "<=", hi)]).to_pandas())
        for f in sorted(glob.glob(str(ARCH / f"norm/game_state/date={dd}/**/*.parquet"), recursive=True)):
            t = pq.read_table(f, columns=["source", "game_id", "first_seen_ns", "status", "period", "clock_ms", "score_home", "score_away"]).to_pandas()
            t = t[t.game_id.astype(str).isin(ids) & (t.source == "espn_scoreboard")]
            if len(t): sbs.append(t)
        for f in sorted(glob.glob(str(ARCH / f"norm/espn_plays/date={dd}/**/*.parquet"), recursive=True)):
            t = pq.read_table(f, columns=["espn_game_id", "first_seen_ns", "period", "type_text"]).to_pandas(); t = t[t.espn_game_id.astype(str).isin(ids) & (t.type_text == "OfficialTVTimeOut")]
            if len(t): pls.append(t)
    tr = pd.concat(parts, ignore_index=True); tr = tr[~tr.is_block_trade].sort_values(["ticker", "wall_ns"], kind="stable")
    trd = {t: (x.wall_ns.values / 1e9, x.no_price_e4.values / 1e4, x.taker_side.values, x.count_h.values / 100.0) for t, x in tr.groupby("ticker", sort=False)}
    sb = pd.concat(sbs, ignore_index=True) if sbs else pd.DataFrame(); pl = pd.concat(pls, ignore_index=True) if pls else pd.DataFrame(columns=["espn_game_id", "first_seen_ns", "period"])
    sbg = {k: v for k, v in sb.groupby(sb.game_id.astype(str))} if len(sb) else {}; plg = {k: v for k, v in pl.groupby(pl.espn_game_id.astype(str))}
    out = []
    for r in g.itertuples():
        s = sbg.get(str(r.espn_id))
        if s is None or len(s) < 20: continue
        out.append(G(r, qd, trd, s, plg.get(str(r.espn_id), pd.DataFrame(columns=["first_seen_ns", "period"]))))
    return out

def windows_of(g):
    w = {}; i = np.where(g.sb_status == "STATUS_HALFTIME")[0]
    if len(i): w["HT"] = g.sb_t[i[0]]
    p1 = g.pl[g.pl.period == 1].first_seen_ns.values
    if len(p1): w["TO1"] = float(p1.min()) / 1e9
    return w

NOB = (("NO-ITM", 0.65, 1.01), ("ATM", 0.35, 0.65), ("NO-OTM", -0.01, 0.35))
def bucket(nm): return next(n for n, lo, hi in NOB if lo <= nm < hi)

def track(g, win, t0):
    """g(t) on a STEP grid after t0 plus the t0 ladder; returns the window record and the reversion record."""
    S0, e0 = g.state(t0); lad0 = g.ladder(t0); I0 = g.implied(t0, lad0); g0 = pace_gap(I0, S0, e0)
    rec = dict(date=g.date, event=g.event, win=win, t0=t0, S0=S0, e0=e0, I0=I0, g0=g0, final=g.final, split=SPLIT(g.date), under_I0=float(g.final < I0) if np.isfinite(I0) else np.nan, d_final_I0=g.final - I0 if np.isfinite(I0) else np.nan)
    if not np.isfinite(g0) or g0 < 0.5: return rec, None
    grid = t0 + STEP * np.arange(1, int(HOR[win] / STEP) + 1); rev = None; hz = {}
    yb0, ya0, age0 = lad0; ok0 = (age0 <= 60) & (yb0 > 0) & (ya0 < 1) & (ya0 > yb0); nm0 = 1 - (yb0 + ya0) / 2; nb0 = 1 - ya0; na0 = 1 - yb0
    bk0 = np.array([bucket(x) if o else "" for x, o in zip(np.nan_to_num(nm0), ok0)])
    want = {5: None, 10: None}
    for t in grid:
        S, e = g.state(t)
        if not np.isfinite(e) or e >= 36: break
        for h in want:
            if want[h] is None and e >= e0 + h: want[h] = t
        if rev is None:
            I = g.implied(t); gg = pace_gap(I, S, e)
            if np.isfinite(gg) and gg <= 0.25: rev = dict(t=t, I=I, S=S, e=e, g=gg)
        if rev is not None and all(v is not None for v in want.values()): break
    def delta(t):
        yb, ya, age = g.ladder(t); ok = ok0 & (age <= 60) & (yb > 0) & (ya < 1) & (ya > yb); out = {}
        for b in ("NO-ITM", "ATM", "NO-OTM"):
            m = ok & (bk0 == b)
            if m.sum(): out[b] = dict(n=int(m.sum()), d_bid=float(np.mean((1 - ya)[m] - nb0[m])) * 100, d_ask=float(np.mean((1 - yb)[m] - na0[m])) * 100, d_mid=float(np.mean((1 - (yb + ya) / 2)[m] - nm0[m])) * 100)
        return out
    r = None
    if rev: r = dict(win=win, event=g.event, split=SPLIT(g.date), g0=g0, I0=I0, S0=S0, e0=e0, wall_s=rev["t"] - t0, game_min=rev["e"] - e0, dI=rev["I"] - I0, dS=rev["S"] - S0, ladder=delta(rev["t"]), before_tip=bool(win == "HT" and rev["e"] <= 20.0))
    hzr = {h: delta(t) for h, t in want.items() if t is not None}
    return rec, dict(rev=r, hz=hzr, event=g.event, win=win, split=SPLIT(g.date), g0=g0)

# ---------------------------------------------------------------- Part B simulation
def entry_choice(g, t0):
    yb, ya, age = g.ladder(t0); nb = 1 - ya; na = 1 - yb; nm = 1 - (yb + ya) / 2; sp = na - nb
    ok = (age <= 60) & (yb > 0) & (ya < 1) & (ya > yb) & (nb > 0) & (sp <= 0.08 + 1e-9) & (nm >= 0.40) & (nm <= 0.60)
    if not ok.any(): return None
    i = int(np.argmin(np.where(ok, np.abs(nm - 0.5), 9))); return i, float(nb[i])

def nobid_series(g, i, grid):
    ts, b, a = g.q[i]; j = np.searchsorted(ts, grid, side="right") - 1; ok = j >= 0; jj = np.clip(j, 0, None)
    return np.where(ok & (a[jj] < 1e4), 1 - a[jj] / 1e4, np.nan)

def simulate(g, win, t0, strict=True):
    c = entry_choice(g, t0)
    if c is None: return None
    i, p = c; tr = g.tr[i]; out = dict(event=g.event, win=win, split=SPLIT(g.date), strike_i=i, p=p, filled=False)
    if tr is None: return out
    ts, npx, side, cnt = tr; m = (ts > t0 + 1.0) & (ts <= t0 + 300) & (side == "yes") & ((npx < p - 1e-9) if strict else (npx <= p + 1e-9))
    if not m.any(): return out
    tf = float(ts[m][0]); out.update(filled=True, tf=tf); S, e0 = g.state(tf); out["e_fill"] = e0
    emax = 32.0 if win == "HT" else e0 + 8.0
    grid = tf + 1.0 + np.arange(0, int(HOR[win])); nbid = nobid_series(g, i, grid); es = np.array([g.state(t)[1] for t in grid[::5]]).repeat(5)[:len(grid)]
    no_wins = g.final < g.suf[i]; res = {}
    fee_e = calc.fee(QTY, p, True); cost = QTY * p + fee_e
    t_time = next((k for k in range(len(grid)) if es[k] >= emax), None)
    for tp in TPS:
        q = round(p + tp / 100.0, 2)
        if q >= 0.99: continue
        mt = (ts > tf) & (side == "no") & ((npx > q + 1e-9) if strict else (npx >= q - 1e-9)); t_tp = float(ts[mt][0]) if mt.any() else np.inf
        for sl in SLS:
            t_sl = np.inf
            if sl is not None:
                k = np.where(nbid <= p - sl / 100.0 - 1e-9)[0]
                if len(k): t_sl = grid[k[0]]; px_sl = nbid[k[0]]
            t_ts = grid[t_time] if t_time is not None else np.inf
            tmin = min(t_tp, t_sl, t_ts)
            if tmin == np.inf: kind, pnl = "settle", QTY * (1.0 if no_wins else 0.0) - cost
            elif tmin == t_tp: kind, pnl = "tp", QTY * q - calc.fee(QTY, q, True) - cost
            elif tmin == t_sl: kind, pnl = "stop", QTY * px_sl - calc.fee(QTY, px_sl, False) - cost
            else:
                px = nbid[t_time]
                kind, pnl = ("time", QTY * px - calc.fee(QTY, px, False) - cost) if np.isfinite(px) else ("settle", QTY * (1.0 if no_wins else 0.0) - cost)
            res[f"tp{tp}_sl{sl}"] = dict(kind=kind, pnl=float(pnl))
    mae = float(np.nanmin(nbid) - p) * 100 if np.isfinite(nbid).any() else None; mfe = float(np.nanmax(nbid) - p) * 100 if np.isfinite(nbid).any() else None
    out.update(res=res, mae_c=mae, mfe_c=mfe, no_wins=bool(no_wins)); return out

def run(days):
    wins, revs, sims = [], [], []
    for d in days:
        try: gs = load_day(d)
        except Exception as ex: print(d, "load failed", repr(ex)[:120]); continue
        n = 0
        for g in gs:
            for win, t0 in windows_of(g).items():
                rec, rv = track(g, win, t0); wins.append(rec); n += 1
                if rv: revs.append(rv)
                for ctrl, cond in (("gap50", rec["g0"] >= 0.5), ("gap0_50", 0 <= rec["g0"] < 0.5), ("all", True)):
                    if np.isfinite(rec["g0"]) and cond:
                        for strict in (True, False):
                            s = simulate(g, win, t0, strict)
                            if s: s.update(ctrl=ctrl, strict=strict, g0=rec["g0"]); sims.append(s)
        print(d, "games", len(gs), "windows", n, flush=True)
    return pd.DataFrame(wins), revs, sims

if __name__ == "__main__":
    days = DAYS
    if "--days" in sys.argv: a = sys.argv.index("--days"); days = [d for d in DAYS if sys.argv[a + 1] <= d <= sys.argv[a + 2]]
    W, R, S = run(days)
    W.to_parquet(OUT / "windows.parquet"); json.dump(R, open(OUT / "revs.json", "w"), default=float); json.dump(S, open(OUT / "sims.json", "w"), default=float)
    print("windows", len(W), "reversion tracks", len(R), "sims", len(S))
