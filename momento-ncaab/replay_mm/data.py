"""Data loading for the NCAAB totals replay. READ-ONLY on the local archive; never touches the network.
One schedule-date at a time. Quotes (panel/quotes) are receipt-stamped top-of-book snapshots (~1 Hz); prints from ext/trades; game clock from
norm/game_state first_seen_ns (receipt time of the ESPN poll that first showed the value: no lookahead)."""
from __future__ import annotations
import glob, math, sys
from pathlib import Path
import numpy as np, pandas as pd, pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import calc

ARCH = Path.home() / "MomentoArchive" / "ncaab" / "h2pace"
HOLDOUT_FROM = "2026-11-25"          # frozen forward holdout: load_day refuses these dates
FRESH_S = 60.0                        # neighbours older than this are dropped from the fair-value fit
PREFIX = "KXNCAAMBTOTAL-"

def split_of(d: str) -> str:
    return "DEV" if d <= "2026-11-17" else "EVAL"

class Day:
    """Everything loaded for one schedule date (shared read-only with forked workers)."""
    def __init__(self, d: str):
        if d >= HOLDOUT_FROM: raise ValueError(f"{d} is in the frozen forward holdout")
        self.date = d
        games = pd.read_parquet(ARCH / "panel/games.parquet")
        g = games[games.sched_date == d].copy()
        g["excl"] = ""
        g.loc[g.final_total.isna(), "excl"] = "no_final_total"
        g.loc[(g.settle_mismatch.fillna(0) > 0), "excl"] = "settle_mismatch"
        g.loc[g.tip_ns.isna(), "excl"] = "no_tip"
        self.games = g
        q = pq.read_table(ARCH / f"panel/quotes/{d}.parquet", columns=["ticker", "wall_ns", "yes_bid_e4", "yes_ask_e4"],
                          filters=[("ticker", ">=", PREFIX), ("ticker", "<", "KXNCAAMBTOTAL.")]).to_pandas()
        q = q.sort_values(["ticker", "wall_ns"], kind="stable")
        self.q = {t: (x.wall_ns.values / 1e9, x.yes_bid_e4.values, x.yes_ask_e4.values) for t, x in q.groupby("ticker", sort=False)}
        lo_ns, hi_ns = int(q.wall_ns.min()), int(q.wall_ns.max()) + 3600 * 10**9
        del q
        nxt = (pd.Timestamp(d) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        fs = []
        for dd in (d, nxt):
            if dd >= HOLDOUT_FROM: continue
            fs += sorted(glob.glob(str(ARCH / f"ext/trades/date={dd}/*.parquet")))
        parts = []
        for f in fs:
            t = pq.read_table(f, columns=["ticker", "wall_ns", "no_price_e4", "count_h", "is_block_trade"],
                              filters=[("ticker", ">=", PREFIX), ("ticker", "<", "KXNCAAMBTOTAL."), ("wall_ns", ">=", lo_ns), ("wall_ns", "<=", hi_ns)]).to_pandas()
            parts.append(t)
        tr = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["ticker", "wall_ns", "no_price_e4", "count_h", "is_block_trade"])
        self.n_block = int(tr.is_block_trade.sum())
        tr = tr[~tr.is_block_trade].sort_values(["ticker", "wall_ns"], kind="stable")
        self.tr = {t: (x.wall_ns.values / 1e9, x.no_price_e4.values / 1e4, x.count_h.values / 100.0) for t, x in tr.groupby("ticker", sort=False)}
        del tr
        ids = set(g.espn_id.astype(str))
        sp = []
        for dd in (d, nxt):
            if dd >= HOLDOUT_FROM: continue
            for f in sorted(glob.glob(str(ARCH / f"norm/game_state/date={dd}/**/*.parquet"), recursive=True)):
                t = pq.read_table(f, columns=["source", "game_id", "first_seen_ns", "status", "period", "clock_ms"]).to_pandas()
                t = t[t.game_id.isin(ids) & t.source.isin(["espn_scoreboard", "espn_summary"])]
                if len(t): sp.append(t)
        st = pd.concat(sp, ignore_index=True) if sp else pd.DataFrame(columns=["source", "game_id", "first_seen_ns", "status", "period", "clock_ms"])
        self.state = {k: v.sort_values("first_seen_ns", kind="stable") for k, v in st.groupby("game_id")}

def elapsed_min(period, clock_ms):
    """Regulation game minute (0..40; 40+ in overtime) from ESPN period + remaining clock."""
    if period is None or not (period >= 1): return -1.0
    c = (clock_ms or 0.0) / 60000.0
    if period == 1: return 20.0 - c
    if period == 2: return 40.0 - c
    return 40.0 + (5.0 - c) + 5.0 * (period - 3)

class GameData:
    """Per-game 1 s grid of NO-side L1 quotes (as of receipt time), prints, game minute and lazy neighbour-implied fair value."""
    def __init__(self, day: Day, row):
        self.event, self.espn_id, self.date = row.event, str(row.espn_id), day.date
        self.final_total = float(row.final_total); self.ot = bool(row.ot) if row.ot is not None else False
        tick = sorted([t for t in day.q if t.startswith(self.event + "-")], key=lambda t: int(t.rsplit("-", 1)[1]))
        self.tickers = tick; S = len(tick)
        self.suffix = np.array([int(t.rsplit("-", 1)[1]) for t in tick]); self.strike = self.suffix - 0.5
        self.no_wins = self.final_total < self.suffix            # YES iff final >= suffix
        stt = day.state.get(self.espn_id)
        tip = row.tip_ns / 1e9
        end = None
        if stt is not None and len(stt):
            fin = stt[stt.status == "STATUS_FINAL"]
            end = (fin.first_seen_ns.min() if len(fin) else stt.first_seen_ns.max()) / 1e9 + 60
        last_q = max((day.q[t][0][-1] for t in tick), default=tip)
        if end is None: end = last_q
        self.T0 = math.floor(tip - 600); end = min(max(end, tip + 3600), self.T0 + 6 * 3600)
        n = int(end - self.T0) + 1; self.n = n
        grid = self.T0 + np.arange(n, dtype=float)
        nb = np.full((S, n), np.nan); na = np.full((S, n), np.nan); age = np.full((S, n), np.inf)
        for i, t in enumerate(tick):
            ts, yb, ya = day.q[t]
            ix = np.searchsorted(ts, grid, side="right") - 1; ok = ix >= 0; ixc = np.clip(ix, 0, None)
            b = yb[ixc] / 1e4; a = ya[ixc] / 1e4
            na[i] = np.where(ok & (yb[ixc] > 0), 1.0 - b, np.nan)                 # NO ask = 1 - YES bid
            nb[i] = np.where(ok & (ya[ixc] < 10000), 1.0 - a, np.nan)             # NO bid = 1 - YES ask
            age[i] = np.where(ok, grid - ts[ixc], np.inf)
        self.nb, self.na, self.age = np.round(nb, 4), np.round(na, 4), age
        self.PT, self.PP, self.PC = [], [], []
        for t in tick:
            x = day.tr.get(t)
            if x is None: self.PT.append([]); self.PP.append([]); self.PC.append([])
            else: self.PT.append(x[0].tolist()); self.PP.append(x[1].tolist()); self.PC.append(x[2].tolist())
        # game minute as of the grid second (ESPN poll first_seen: no lookahead)
        el = np.full(n, -1.0); per = np.zeros(n)
        if stt is not None and len(stt):
            sb = stt[stt.source == "espn_scoreboard"]
            if len(sb) < 20: sb = stt
            sb = sb.sort_values("first_seen_ns", kind="stable")
            ft = sb.first_seen_ns.values / 1e9
            e_arr = np.array([elapsed_min(p, c) for p, c in zip(sb.period.values, sb.clock_ms.values)]); p_arr = np.nan_to_num(sb.period.values.astype(float))
            ix = np.searchsorted(ft, grid, side="right") - 1
            el = np.where(ix >= 0, e_arr[np.clip(ix, 0, None)], -1.0); per = np.where(ix >= 0, p_arr[np.clip(ix, 0, None)], 0.0)
        self.el, self.per = el, per
        self.newbid_ok = (per >= 1) & (per <= 2) & (el >= 5.0) & (el <= 32.0)
        self.mid_c = 100 * (self.nb + self.na) / 2; self.spr_c = 100 * (self.na - self.nb)
        self._ver(); self._target(); self._fc = {}; self._ft = None; self._e2 = None

    # ---- ladder version (any quote or freshness flag change) so fair value can be cached
    def _ver(self):
        S, n = self.nb.shape
        fresh = self.age <= FRESH_S
        ch = np.zeros(n, dtype=bool)
        d_nb = ~((self.nb[:, 1:] == self.nb[:, :-1]) | (np.isnan(self.nb[:, 1:]) & np.isnan(self.nb[:, :-1])))
        d_na = ~((self.na[:, 1:] == self.na[:, :-1]) | (np.isnan(self.na[:, 1:]) & np.isnan(self.na[:, :-1])))
        d_fr = fresh[:, 1:] != fresh[:, :-1]
        ch[1:] = (d_nb | d_na | d_fr).any(axis=0)
        self.ver = np.cumsum(ch)

    # ---- V1 strike choice: widest NO spread >= 5c with mid in [25,75], tie -> closest to 50 (policy independent)
    def _target(self):
        valid = ~np.isnan(self.nb) & ~np.isnan(self.na) & (self.na > self.nb)
        spr = np.round(self.spr_c); mid = self.mid_c
        el = valid & (spr >= 5) & (mid >= 25) & (mid <= 75)
        score = np.where(el, spr * 1000 - np.abs(mid - 50), -np.inf)
        self.tgt = np.where(el.any(axis=0), score.argmax(axis=0), -1)
        self.tgt = np.where(self.newbid_ok, self.tgt, -1)
        S, n = self.nb.shape
        self.nbT = np.where(self.tgt >= 0, np.round(100 * self.nb[np.clip(self.tgt, 0, None), np.arange(n)]), np.nan)
        self.naT = np.where(self.tgt >= 0, np.round(100 * self.na[np.clip(self.tgt, 0, None), np.arange(n)]), np.nan)
        self.eligible = bool((self.tgt >= 0).any())
        self.opps = len(set(self.tgt[self.tgt >= 0].tolist()))

    # ---- leave-one-out neighbour-implied fair NO value (cents), fresh neighbours only; None if not computable
    def fair_np(self, s, k):
        key = (s, int(self.ver[k]))
        v = self._fc.get(key, False)
        if v is not False: return v
        rungs = []
        for i in range(len(self.tickers)):
            nbv, nav = self.nb[i, k], self.na[i, k]
            if i == s: rungs.append({"ticker": i, "strike": float(self.strike[i]), "no_bid": None, "yes_bid": None}); continue
            if self.age[i, k] > FRESH_S or math.isnan(nbv) or math.isnan(nav): continue
            rungs.append({"ticker": i, "strike": float(self.strike[i]), "no_bid": float(nbv), "yes_bid": float(1.0 - nav)})
        p = calc.neighbor_fair(rungs, s)["p"]
        v = None if p is None else 100.0 * p
        self._fc[key] = v
        return v

    def fair_c(self, s, k):
        """V1 fair: neighbour-implied, else the mid (zero model tilt). Returns (cents, is_neighbour)."""
        f = self.fair_np(s, k)
        if f is not None: return f, True
        m = self.mid_c[s, k]
        return (None if math.isnan(m) else float(m)), False

    def fair_target(self):
        """Fair at the V1 target strike for every window second (cached)."""
        if self._ft is None:
            ft = np.full(self.n, np.nan)
            for k in np.nonzero(self.tgt >= 0)[0]:
                f, _ = self.fair_c(int(self.tgt[k]), int(k))
                if f is not None: ft[k] = f
            self._ft = ft
        return self._ft

    def e2_events(self):
        """Local bid-withdrawal episodes (replay_scalp.py rule): NO bid falls >=4c in 10 s while the NO ask moves <=1c down, the
        neighbour fair moves <=1.5c and the spread widens >=3c. Returns [(k, s, pre_bid_c)] inside the new-bid window, 120 s apart per strike."""
        if self._e2 is not None: return self._e2
        ev = []; S = len(self.tickers)
        for s in range(S):
            nb, na = self.nb[s], self.na[s]; last = -10**9
            idx = np.nonzero(self.newbid_ok)[0]
            idx = idx[idx >= 10]
            d_bid = nb[idx] - nb[idx - 10]; d_ask = na[idx] - na[idx - 10]
            sp0 = na[idx - 10] - nb[idx - 10]; sp1 = na[idx] - nb[idx]; pre = nb[idx - 10]
            cand = np.nonzero((d_bid <= -0.04 + 1e-9) & (d_ask >= -0.01 - 1e-9) & ((sp1 - sp0) >= 0.03 - 1e-9) & (pre >= 0.20 - 1e-9) & (pre <= 0.80 + 1e-9))[0]
            for c in cand:
                k = int(idx[c])
                if k - last < 120: continue
                f1, f0 = self.fair_np(s, k), self.fair_np(s, k - 10)
                if f1 is None or f0 is None or abs(f1 - f0) > 1.5 + 1e-9: continue
                ev.append((k, s, int(round(100 * pre[c])))); last = k
        ev.sort(); self._e2 = ev
        return ev
