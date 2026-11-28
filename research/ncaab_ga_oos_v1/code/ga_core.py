"""Genome, data, fitness. Deterministic, pure numpy. See SPEC.md."""
import sys, glob, math
from pathlib import Path
import numpy as np, pandas as pd
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, "/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1/code")
import panel
TAKER, MAKER = panel.TAKER, panel.MAKER; NETEXIT = panel.NETEXIT; fee_c = panel.fee_c
TP = (10, 15, 20, 25, 30); SO = [(l, m) for l in (85, 88, 90) for m in (5, 8)]; DER = (8, 6, 5, 4, 3); L = 1200
WINS = ["1H16", "1H12", "1H8", "1H4", "HALF", "2H16", "2H12", "2H8"]
INF = np.inf
DOM = dict(
    window=list(range(8)), gap_lo=[-INF, 0, .1, .2, .3, .4, .5, .6], gap_hi=[INF, 1.0, .8, .6, .5, .4, .3, .2],
    acc_lo=[-INF, -.2, 0, .2, .4, .6, .8, 1.0], acc_hi=[INF, 1.5, 1.2, 1.0, .8, .6, .4, .2], sur=[None, 5, 0, -5, -7.5, -10, -13.5],
    bid_lo=list(range(20, 85, 5)), bid_w=[5, 10, 15, 20, 30], spr=[2, 3, 5, 10], money=list(range(1, 32)),
    disl_lo=[-INF, -4, -2, 0, 2, 4], disl_hi=[INF, -2, 0, 2, 4], mar_lo=[0, 5, 10, 15], mar_hi=[INF, 20, 15, 10, 5],
    tp=[None, 10, 15, 20, 25, 30], so=[None] + [(l, m, f) for (l, m) in SO for f in (1 / 3, 1 / 2)], der=[None, ("f", 8), ("f", 6), ("f", 4), ("f", 3), ("t", 8), ("t", 6), ("t", 4), ("t", 3)], ts=[None, 90, 180, 360])
GENES = list(DOM); DEFAULT = dict(gap_lo=0, gap_hi=0, acc_lo=0, acc_hi=0, sur=0, spr=3, money=30, disl_lo=0, disl_hi=0, mar_lo=0, mar_hi=0, tp=0, so=0, der=0, ts=0)
def n_active(g): return sum(1 for k, d in DEFAULT.items() if g[GENES.index(k)] != d)
def rand_genome(r, pd_=0.6):
    """each constraint gene sits at its 'off' default with prob pd_ (keeps random genomes tradeable); window, bid band and exits are always drawn"""
    return tuple(DEFAULT[k] if (k in DEFAULT and r.random() < pd_) else int(r.integers(len(DOM[k]))) for k in GENES)
def decode(g): return {k: DOM[k][g[i]] for i, k in enumerate(GENES)}
def jsonable(x): return {k: (None if v is None else ("-inf" if v == -INF else ("inf" if v == INF else (list(v) if isinstance(v, tuple) else v)))) for k, v in x.items()}

class Data:
    def __init__(self, df, arr, fold_of_date=None):
        self.df = df.reset_index(drop=True); self.n = len(df)
        self.lastf, self.cmin, self.ev = arr
        bid = df.no_bid.values.astype(float); self.E = bid; self.C0 = bid + fee_c(bid, MAKER)
        self.SET = np.where(df.no_wins.values, 100.0, 0.0) - self.C0; self.ENDB = df.endb.values.astype(int)
        self.late_min = df.late_min.values; self.bid5 = df.bid5.values
        self.win = {}
        for wi, w in enumerate(WINS):
            ii = np.nonzero((df.window == w).values)[0]; d = df.iloc[ii]
            gid, gi = np.unique(d.espn_id.values, return_inverse=True)
            first = pd.Series(np.arange(len(d))).groupby(gi).first().values
            fold = d.fold.values[first] if "fold" in d else np.zeros(len(gid), int)
            self.win[wi] = dict(ii=ii, gi=gi, G=len(gid), gid=gid, fold=fold,
                                gap_g=d.gap.values[first], sur_g=d.surprise.values[first], mar_g=d.margin.values[first],
                                acc=d.accel.values, bid=bid[ii], spr=d.spread.values, off=d.atm_offset.values, disl=d.disl.values)
    def perm_view(self, rng):
        """label-permutation null: permute the game-level state fields (gap, surprise, margin) across games within each window"""
        out = {}
        for wi, W in self.win.items():
            p = rng.permutation(W["G"]); out[wi] = dict(gap_g=W["gap_g"][p], sur_g=W["sur_g"][p], mar_g=W["mar_g"][p])
        return out

def evaluate(D, g, view=None, fold_ok=None, minfold=8, mingames=60, minfolds=4, detail=False):
    """fitness and metrics for genome g. fold_ok: boolean array over folds (which folds count). view: permuted game-level fields."""
    p = decode(g); wi = p["window"]; W = D.win[wi]
    gap_g = (view or {}).get(wi, W)["gap_g"] if view else W["gap_g"]; sur_g = view[wi]["sur_g"] if view else W["sur_g"]; mar_g = view[wi]["mar_g"] if view else W["mar_g"]
    gi = W["gi"]
    if p["gap_lo"] > p["gap_hi"] or p["acc_lo"] > p["acc_hi"] or p["disl_lo"] > p["disl_hi"] or p["mar_lo"] > p["mar_hi"]: return (-1000.0, None)
    m = (W["bid"] >= p["bid_lo"]) & (W["bid"] < p["bid_lo"] + p["bid_w"]) & (W["spr"] <= p["spr"])
    if p["gap_lo"] > -INF or p["gap_hi"] < INF: v = gap_g[gi]; m &= (v >= p["gap_lo"]) & (v <= p["gap_hi"])        # NaN fails
    if p["acc_lo"] > -INF or p["acc_hi"] < INF: m &= (W["acc"] >= p["acc_lo"]) & (W["acc"] <= p["acc_hi"])
    if p["sur"] is not None: m &= sur_g[gi] <= p["sur"]
    if p["disl_lo"] > -INF or p["disl_hi"] < INF: m &= (W["disl"] >= p["disl_lo"]) & (W["disl"] <= p["disl_hi"])
    if p["mar_lo"] > 0 or p["mar_hi"] < INF: v = mar_g[gi]; m &= (v >= p["mar_lo"]) & (v <= p["mar_hi"])
    if p["money"] != 31:
        off = W["off"]; cls = np.where(off <= -2, 0, np.where(off == -1, 1, np.where(off == 0, 2, np.where(off == 1, 3, 4)))); m &= ((p["money"] >> cls) & 1) == 1
    if fold_ok is not None: m &= fold_ok[W["fold"][gi]]
    if m.sum() < mingames: return (-1000.0 + m.sum() / 1000, None)
    loc = np.nonzero(m)[0]; ii = W["ii"][loc]; gl = gi[loc]
    net, adv, late, h10, h20 = exit_values(D, ii, p)
    cnt = np.bincount(gl, minlength=W["G"]); has = cnt > 0
    def gm(x): return np.bincount(gl, weights=x, minlength=W["G"])[has] / cnt[has]
    ev = gm(net); ng = int(has.sum())
    fold = W["fold"][has]; nf = [(fold == f).sum() for f in range(5)]
    if ng < mingames or sum(1 for c in nf if c > 0) < minfolds or any(0 < c < minfold for c in nf): return (-1000.0 + ng / 1000, None)
    fm = np.array([ev[fold == f].mean() for f in range(5) if nf[f] > 0]); se = ev.std(ddof=1) / math.sqrt(ng)
    absum = np.abs(ev).sum(); conc = float(np.abs(ev).max() / absum) if absum > 0 else 1.0
    advm = float(gm(adv).mean()); fit = float(ev.mean() - se - 0.5 * (fm.std() if len(fm) > 1 else 0) - 0.05 * advm - 2.0 * conc - 0.15 * n_active(g))
    if not detail: return (fit, dict(ev=float(ev.mean()), games=ng))
    return (fit, dict(ev=float(ev.mean()), se=float(se), games=ng, entries=int(len(loc)), adverse=advm, late=float(gm(late).mean()), hit10=float(gm(h10).mean()), hit20=float(gm(h20).mean()),
                      settle_ev=float(gm(D.SET[ii]).mean()), conc=conc, fold_means=[float(x) for x in fm], win=float(gm(D.df.no_wins.values[ii].astype(float)).mean()), bid=float(gm(D.E[ii]).mean()),
                      game_ev=ev, game_ids=W["gid"][has], loc_entries=ii))

def exit_values(D, ii, p):
    e = D.E[ii]; c0 = D.C0[ii]; endb = D.ENDB[ii]; EV = D.ev[ii]; lf = D.lastf; n = len(ii); ar = np.arange(n)
    j5 = EV[:, len(TP) + len(SO) + DER.index(5)].astype(int)
    big = np.full(n, L, int)
    jtp = EV[:, TP.index(p["tp"])].astype(int) if p["tp"] else big
    der = p["der"]; jdf = EV[:, len(TP) + len(SO) + DER.index(der[1])].astype(int) if der and der[0] == "f" else big
    jts = np.where(np.full(n, p["ts"] or L) < endb, p["ts"] or L, L).astype(int) if p["ts"] else big
    C = np.stack([jtp, jdf, jts], axis=1); jf = C.min(axis=1); w = C.argmin(axis=1); trig = jf < L
    jc = np.clip(jf, 0, L - 1); bidf = lf[ii, jc].astype(float)
    vtp = NETEXIT[np.clip((e + (p["tp"] or 0)).astype(int), 0, 99)] - c0
    vfull = np.where(trig, np.where(w == 0, vtp, NETEXIT[np.clip(bidf, 0, 100).astype(int)] - c0), D.SET[ii])
    tot = np.zeros(n); rem = np.ones(n)
    so = p["so"]
    if so:
        lv, ml, f = so; k = len(TP) + SO.index((lv, ml)); jso = EV[:, k].astype(int); ok = jso < jf
        tot += np.where(ok, f * (NETEXIT[min(99, lv)] - c0), 0); rem -= np.where(ok, f, 0)
    if der and der[0] == "t":
        jt = EV[:, len(TP) + len(SO) + DER.index(der[1])].astype(int); ok = jt < jf
        bt = lf[ii, np.clip(jt, 0, L - 1)].astype(float); fr = np.minimum(0.5, rem)
        tot += np.where(ok, fr * (NETEXIT[np.clip(bt, 0, 100).astype(int)] - c0), 0); rem -= np.where(ok, fr, 0)
    net = tot + np.clip(rem, 0, 1) * vfull
    jlast = np.where(trig, jf, endb - 1); cm = D.cmin[ii, np.clip(jlast, 0, L - 1)].astype(float); adv = np.where(cm < 100, np.maximum(0, e - cm), 0.0)
    alive = (jf > j5) | (jf >= L); lm = D.late_min[ii]; b5 = D.bid5[ii]
    late = np.where((j5 < L) & alive & np.isfinite(lm), np.maximum(0, b5 - lm), 0.0)
    return net, adv, late, (EV[:, 0] < L).astype(float), (EV[:, 2] < L).astype(float)

def load_panel(pats, d_from=None):
    dfs, As = [], [[], [], []]
    for pat in pats:
        for f in sorted(glob.glob(str(ROOT / f"out/panel/{pat}_*.parquet"))):
            df = pd.read_parquet(f); z = np.load(f.replace(".parquet", ".npz"))
            dfs.append(df); As[0].append(z["lastf"]); As[1].append(z["cmin"]); As[2].append(z["ev"])
    df = pd.concat(dfs, ignore_index=True); return df, tuple(np.concatenate(a) for a in As)

def add_history(df):
    g = pd.read_parquet(Path.home() / "MomentoArchive/ncaab/h2pace/panel/games.parquet")[["sched_date", "espn_id", "F", "pre_total"]]
    dates = sorted(df.date.unique()); coef = {}
    for d in dates:
        pp = g[(g.sched_date < d)].dropna(subset=["pre_total", "F"]); coef[d] = np.polyfit(pp.pre_total, pp.F, 1) if len(pp) >= 40 else None
    exp = np.array([np.polyval(coef[d], p) if coef[d] is not None and p == p else np.nan for d, p in zip(df.date, df.pre_total)])
    h1 = np.where(df.window.str.startswith("1H"), df.S - exp * df.e0 / 20.0, df.H1 - exp)
    df = df.copy(); df["surprise"] = h1; return df

def assign_folds(df, nf=5):
    per = df.drop_duplicates(["espn_id"]).groupby("date").size(); cum = per.cumsum() / per.sum(); fo = {d: min(nf - 1, int(c * nf - 1e-9)) for d, c in cum.items()}
    return df.date.map(fo).values
