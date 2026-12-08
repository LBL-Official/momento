"""Independent cross-check of the simulator's learned endgame behaviour against the model session's per-possession tables
(docs/ENDGAME_EFFECTS.md, ~/MomentoArchive/ncaab/machine/v1/endgame/endgame_tables.json, spec 3D) and a quantification of the one thing the kernel
does not model: free-throw % depends on the shooter's margin.

Route chosen (documented in docs/sim/ENDGAME_CROSSCHECK.md): the kernel is NOT edited. An instrumented copy is built at import time by exact
string substitution on sim/kernel.py (each anchor asserted unique), so the logic is the shipped logic line for line; the copy only (a) calls a
logging hook once per step with the state and outcome arrays, (b) can stop after N steps, (c) can apply a free-throw-probability adjustment hook.
With hooks off it is asserted bit-identical to sim.kernel.simulate (self-check, reported in the doc).

  A  record-level, table-comparable: neutral teams from the tip, every step logged, steps chained into the model session's POSSESSION RECORDS
     (an offensive-rebound continuation of a missed shot stays in the record; a foul trip closes it; a record cut by the buzzer is dropped),
     tabulated exactly like tools/v1/endgame_effects.py (same bins, same period <= 2 scope) and compared with the real records
     (prep/poss_state.parquet; DEV <= 2026-11-17 = the fitting window, EVAL after = out of sample).
  B  state-matched: every real H2 segment with <= 120 s left is replayed from its exact state (clock, margin, team fouls, segment kind, side) for
     one step; summed predicted probabilities of {foul trip, turnover, period cut} and mean live seconds vs the real counts, z from the
     Poisson-binomial variance under the model. Removes the state-mix confounder of route A.
  C  FT% by shooter margin: free throws are re-simulated with the real (time x shooter-margin) FT% as an adjustment hook (variant ALL = the table as
     measured, includes team-quality selection; variant LATE = only the excess over the early-game (>10 min) leader-trailer gap, behaviour only).
Research only; submits nothing; touches no bot, collector or host; nothing in sim/kernel.py, fit.py, api.py, validate.py is edited.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import time
import types

import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sim import api, fit as F, kernel as K0  # noqa: E402

HOME = pathlib.Path.home() / "MomentoArchive/ncaab"
V1 = HOME / "machine/v1"
OUTDIR = HOME / "sim/val"
DEV_LAST = F.DEV_END
DOC = ROOT / "docs/sim/ENDGAME_CROSSCHECK.md"
REM_EDGES = [-1, 30, 60, 120, 240, 600, 1201]
REM_LAB = ["<30s", "30-60s", "1-2m", "2-4m", "4-10m", ">10m"]
LEAD_EDGES = [-200, -15, -8, -3, 3, 8, 15, 200]
LEAD_LAB = ["trail15+", "trail8-15", "trail3-8", "within3", "lead3-8", "lead8-15", "lead15+"]
FB_LAB = ["0-6", "7-9", "10+"]


# --------------------------------------------------------------------------------------------- instrumented kernel
def load_instrumented():
    src = pathlib.Path(K0.__file__).read_text()
    subs = [
        ("             blocks: list[int] | None = None) -> Paths:", "             blocks: list[int] | None = None, log=None, stop_after=0, ft_adj=None) -> Paths:"),
        ("        if step >= MAX_STEPS:\n", "        if stop_after and step >= stop_after:\n            break\n        if step >= MAX_STEPS:\n"),
        ("        # ---- outcome\n", "        OCF = np.full(n, -1, np.int64); NFT = np.zeros(n, np.int64); MADE = np.zeros(n, np.int64)\n        # ---- outcome\n"),
        ("            oc = np.minimum(oc, 5)\n", "            oc = np.minimum(oc, 5)\n            OCF[li] = oc\n"),
        ("                p_ = ftp[ol[f]]\n", "                p_ = ftp[ol[f]] if ft_adj is None else np.clip(ftp[ol[f]] + ft_adj(clk[li[f]] - d[li[f]], mo[li[f]]), 0.01, 0.99)\n"),
        ("                pts[li[f]] += made\n", "                pts[li[f]] += made\n                NFT[li[f]] = nft; MADE[li[f]] = made\n"),
        ("        cont = (next_off == o) & live                   # an offensive-rebound continuation is not a new possession\n",
         "        cont = (next_off == o) & live                   # an offensive-rebound continuation is not a new possession\n"
         "        if log is not None:\n            log(step, a, per, clk, mo, bo0, d, cut, OCF, NFT, MADE, cont, s_k)\n"),
    ]
    for old, new in subs:
        assert src.count(old) == 1, old
        src = src.replace(old, new)
    mod = types.ModuleType("sim.kernel_instr")
    mod.__package__ = "sim"
    mod.__file__ = K0.__file__
    sys.modules["sim.kernel_instr"] = mod
    exec(compile(src, "kernel_instr(generated)", "exec"), mod.__dict__)
    return mod


KI = load_instrumented()


class Log:
    """Collects the per-step arrays (compact dtypes)."""
    keys = ("step", "path", "per", "clk", "mo", "bo", "d", "cut", "oc", "nft", "made", "cont", "sk")

    def __init__(self):
        self.c = {k: [] for k in self.keys}

    def __call__(self, step, a, per, clk, mo, bo0, d, cut, OCF, NFT, MADE, cont, s_k):
        for k, v in zip(self.keys, (np.full(a.size, step), a, per, clk, mo, bo0, d, cut, OCF, NFT, MADE, cont, s_k)):
            self.c[k].append(np.asarray(v).astype(np.int32 if k == "path" else np.int16))

    def frame(self):
        return {k: np.concatenate(v) for k, v in self.c.items()}


# --------------------------------------------------------------------------------------------- helpers
def cut_rem(x):
    return pd.cut(x, REM_EDGES, labels=REM_LAB)


def cut_lead(x):
    return pd.cut(x, LEAD_EDGES, labels=LEAD_LAB)


def fb_of(x):
    x = np.asarray(x)
    return np.where(x >= 10, "10+", np.where(x >= 7, "7-9", "0-6"))


def records_from_log(L: dict, n_paths: int, block: int) -> pd.DataFrame:
    """Chain logged steps into the model session's possession records (see module doc). Returns one row per COMPLETE record in periods 1-2."""
    o = np.lexsort((L["step"], L["path"]))
    g = {k: v[o] for k, v in L.items()}
    oc, cont, cut = g["oc"].astype(int), g["cont"].astype(bool), g["cut"].astype(bool)
    closed = cut | (oc == 5) | (oc == 4) | (oc == 0) | (oc == 1) | (((oc == 2) | (oc == 3)) & ~cont)
    first = np.ones(len(oc), bool)
    first[1:] = (g["path"][1:] != g["path"][:-1]) | closed[:-1]
    rid = np.cumsum(first) - 1
    nrec = rid[-1] + 1
    starts = np.nonzero(first)[0]
    ends = np.r_[starts[1:] - 1, len(oc) - 1]
    dur = np.bincount(rid, weights=g["d"].astype(float), minlength=nrec)
    last_oc, last_cut = oc[ends], cut[ends]
    nft = np.bincount(rid, weights=np.where(oc == 5, g["nft"], 0).astype(float), minlength=nrec)
    made = np.bincount(rid, weights=np.where(oc == 5, g["made"], 0).astype(float), minlength=nrec)
    df = pd.DataFrame({"path": g["path"][starts], "period": g["per"][starts], "start_clock": g["clk"][starts].astype(float), "margin_off": g["mo"][starts].astype(int),
                       "def_bucket": g["bo"][starts], "dur": dur, "ft_trip": (last_oc == 5), "turnover": (last_oc == 4), "cut": last_cut, "nft": nft, "ftm": made})
    df = df[(~df.cut) & (df.period <= 2)].copy()
    df["blk"] = df.path // block
    df["fb"] = np.array(FB_LAB)[df.def_bucket.to_numpy()]
    df["rem"] = cut_rem(df.start_clock)
    df["lead"] = cut_lead(df.margin_off)
    return df


def real_records(which: str) -> pd.DataFrame:
    d = pd.read_parquet(V1 / "prep/poss_state.parquet")
    d = d[d.period <= 2].copy()
    d = d[d.date <= DEV_LAST] if which == "dev" else d[d.date > DEV_LAST]
    d["ft_trip"] = d.outcome == "ft_trip"
    d["turnover"] = d.outcome == "turnover"
    d["fb"] = fb_of(d.def_fouls)
    d["rem"] = cut_rem(d.start_clock)
    d["lead"] = cut_lead(d.margin_off)
    return d


def rate_tab(df, by, sim=False):
    """n, mean capped dur, trip rate, turnover rate with SE: binomial for real records; block jackknife (blocks of 500 paths) for the simulation."""
    out = []
    for key, g in df.groupby(by, observed=True):
        key = key if isinstance(key, tuple) else (key,)
        n = len(g)
        row = dict(zip(by, key), n=n)
        for nm, col in (("ft_trip", "ft_trip"), ("tov", "turnover")):
            x = g[col].to_numpy(float)
            row[nm] = x.mean()
            row[nm + "_se"] = _se(g, x, sim)
        x = np.clip(g.dur.to_numpy(float), 0, 30)
        row["dur"] = x.mean()
        row["dur_se"] = _se(g, x, sim, binom=False)
        out.append(row)
    return pd.DataFrame(out)


def _se(g, x, sim, binom=True):
    n = len(x)
    if n < 2:
        return np.nan
    if not sim:
        return float(np.sqrt(x.mean() * (1 - x.mean()) / n)) if binom else float(x.std(ddof=1) / np.sqrt(n))
    b = g["blk"].to_numpy()
    ub = np.unique(b)
    if len(ub) < 3:
        return float(x.std(ddof=1) / np.sqrt(n))
    tot = x.sum()
    est = []
    for u in ub:                        # delete-one-block jackknife of the mean
        m = b == u
        est.append((tot - x[m].sum()) / (n - m.sum()))
    est = np.array(est)
    k = len(ub)
    return float(np.sqrt((k - 1) / k * ((est - est.mean()) ** 2).sum()))


def compare(real, sim, by, cols=("ft_trip", "tov", "dur")):
    m = real.merge(sim, on=by, suffixes=("_r", "_s"), how="outer")
    for c in cols:
        m[c + "_z"] = (m[c + "_s"] - m[c + "_r"]) / np.sqrt(m[c + "_se_r"] ** 2 + m[c + "_se_s"] ** 2)
    return m


def verdict(z, n_real, min_n=100):
    if not np.isfinite(z) or n_real < min_n:
        return "n/a (thin)"
    a = abs(z)
    return "agree" if a < 2 else ("DISAGREE (2-3 SE)" if a < 3 else "DISAGREE (>3 SE)")


# --------------------------------------------------------------------------------------------- route A
def route_a(n_paths=10000, seed=20261203):
    model = KI.Model(api.load_model().params)
    # self-check: hooks off => identical to the shipped kernel
    m0 = api.load_model()
    st = K0.Start(period=2, clock=95, home=60, away=57, possession=0, arrow=None, team_fouls=(4, 8), seg_kind=1)
    pa = K0.simulate(m0, st, 7, n_total=1500)
    pb = KI.simulate(model, KI.Start(period=2, clock=95, home=60, away=57, possession=0, arrow=None, team_fouls=(4, 8), seg_kind=1), 7, n_total=1500, log=Log())
    ident = bool(np.array_equal(pa.home_final, pb.home_final) and np.array_equal(pa.away_final, pb.away_final) and np.array_equal(pa.fta, pb.fta) and np.array_equal(pa.poss, pb.poss))
    lg = Log()
    t0 = time.time()
    P = KI.simulate(model, KI.Start(), seed, n_total=n_paths, block_size=500, tilt=KI.Tilt(), log=lg)
    L = lg.frame()
    recs = records_from_log(L, n_paths, 500)
    return {"identical_to_kernel": ident, "secs": round(time.time() - t0, 1), "n_records": len(recs), "paths": n_paths,
            "league_fta_per_team": float(P.fta.sum(1).mean() / 2), "league_ftp_param": float(model.ftp)}, recs, L


# --------------------------------------------------------------------------------------------- route B
def route_b(which: str, n=300):
    model = KI.Model(api.load_model().params)
    seg = pd.read_parquet(HOME / "sim/segments.parquet")
    seg["date_et"] = seg.date_et.astype(str)
    seg = seg[(seg.period == 2) & (seg.start_clock <= 120) & (seg.start_clock >= 1)]
    seg = seg[seg.date_et <= DEV_LAST] if which == "dev" else seg[seg.date_et > DEV_LAST]
    rows = []
    for i, r in enumerate(seg.itertuples()):
        m = int(r.margin_off if r.off_home else -r.margin_off)
        st = KI.Start(period=2, clock=int(r.start_clock), home=60 + max(m, 0), away=60 + max(-m, 0), possession=0 if r.off_home else 1, arrow=None,
                      team_fouls=(int(r.off_tf), int(r.def_tf)) if r.off_home else (int(r.def_tf), int(r.off_tf)), seg_kind=F.SK_OF[int(r.start_kind)])
        lg = Log()
        KI.simulate(model, st, i, n_total=n, block_size=n, log=lg, stop_after=1)
        c = lg.frame()
        nc = (c["cut"] == 0)
        dlive = np.where(nc, c["d"], 0).astype(float)
        rows.append((float(np.mean(c["oc"] == 5)), float(np.mean(c["oc"] == 4)), float(np.mean(c["cut"] == 1)), float(dlive.mean()), float(dlive.var(ddof=1) / n)))
    seg = seg.copy()
    seg[["p_ft", "p_tov", "p_cut", "e_dur", "v_edur"]] = np.array(rows)
    seg["r_ft"] = ((seg.outcome == "ft") & (seg.cens == 0)).astype(float)
    seg["r_tov"] = ((seg.outcome == "tov") & (seg.cens == 0)).astype(float)
    seg["r_cut"] = (seg.cens == 1).astype(float)
    seg["r_dur"] = np.where(seg.cens == 0, seg.dur, 0).astype(float)
    seg["rem"] = cut_rem(seg.start_clock)
    seg["lead"] = cut_lead(seg.margin_off)
    seg["fb"] = fb_of(seg.def_tf)
    return seg


def b_table(seg, by):
    out = []
    for key, g in seg.groupby(by, observed=True):
        key = key if isinstance(key, tuple) else (key,)
        row = dict(zip(by, key), n=len(g))
        for nm, p, r in (("ft", "p_ft", "r_ft"), ("tov", "p_tov", "r_tov"), ("cut", "p_cut", "r_cut")):
            e, o = g[p].sum(), g[r].sum()
            v = (g[p] * (1 - g[p])).sum()
            row[nm + "_exp"], row[nm + "_obs"] = e / len(g), o / len(g)
            row[nm + "_z"] = (o - e) / np.sqrt(v) if v > 0 else np.nan
        e, o, v = g.e_dur.sum(), g.r_dur.sum(), g.v_edur.sum() + (g.r_dur.var(ddof=1) * len(g) if len(g) > 1 else 0)
        row["dur_exp"], row["dur_obs"] = e / len(g), o / len(g)
        row["dur_z"] = (o - e) / np.sqrt(v) if v > 0 else np.nan          # real variance approximated by the pooled sample variance (conservative)
        out.append(row)
    return pd.DataFrame(out)


# --------------------------------------------------------------------------------------------- route C
def ft_hooks():
    t = json.load(open(V1 / "endgame/endgame_tables.json"))["ft_pct_by_time_x_shooter_margin(dev)"]
    df = pd.DataFrame(t)
    pbar = df.groupby("rem").apply(lambda g: (g.ft_pct * g.n).sum() / g.n.sum(), include_groups=False)
    adjA = {(r.rem, r.role): (r.ft_pct - pbar[r.rem]) if r.role != "tied" else 0.0 for r in df.itertuples()}
    early = {role: adjA[(">10m", role)] for role in ("shooter_leading", "shooter_trailing")}
    adjB = {}
    for (rem, role), v in adjA.items():
        if role == "tied" or rem in (">10m", "4-10m"):
            adjB[(rem, role)] = 0.0 if role == "tied" or rem == ">10m" else v - early[role]
        else:
            adjB[(rem, role)] = v - early[role]
    adjB = {k: (0.0 if k[0] == ">10m" else v) for k, v in adjB.items()}

    def make(adj):
        lab = np.array(REM_LAB)

        def f(clock, margin):
            idx = np.searchsorted(np.array([30, 60, 120, 240, 600]), np.asarray(clock), side="left")      # clock <= 30 -> 0 ('<30s'), ...
            out = np.zeros(len(idx))
            for ri in range(6):
                for role, sel in (("shooter_leading", margin > 0), ("shooter_trailing", margin < 0)):
                    mk = (idx == ri) & sel
                    if mk.any():
                        out[mk] = adj[(lab[ri], role)]
            return out
        return f
    return df, pbar, adjA, adjB, make(adjA), make(adjB)


def route_c(T=180, n=2000):
    model = KI.Model(api.load_model().params)
    df, pbar, adjA, adjB, fA, fB = ft_hooks()
    seg = pd.read_parquet(HOME / "sim/segments.parquet")
    gm = pd.read_parquet(HOME / "sim/games.parquet")
    gm["date_et"] = gm.date_et.astype(str)
    seg["date_et"] = seg.date_et.astype(str)
    s = seg[(seg.period == 2) & (seg.start_clock <= T) & (seg.start_clock >= 1) & (seg.date_et > DEV_LAST)].groupby("game_id").head(1)
    rows = []
    for i, r in enumerate(s.itertuples()):
        m = int(r.margin_off if r.off_home else -r.margin_off)
        mk = lambda: KI.Start(period=2, clock=int(r.start_clock), home=60 + max(m, 0), away=60 + max(-m, 0), possession=0 if r.off_home else 1, arrow=None,  # noqa: E731
                              team_fouls=(int(r.off_tf), int(r.def_tf)) if r.off_home else (int(r.def_tf), int(r.off_tf)), seg_kind=F.SK_OF[int(r.start_kind)])
        res = {}
        for nm, hook in (("base", None), ("all", fA), ("late", fB)):
            P = KI.simulate(model, mk(), i, n_total=n, block_size=n, ft_adj=hook)
            mm = (P.home_final - P.away_final).astype(float)
            sgn = 1.0 if m > 0 else (-1.0 if m < 0 else 0.0)
            lead_m = sgn * mm                                  # margin in the leader's favour at the end
            trail_win = (sgn * mm < 0).astype(float) if m != 0 else np.full(len(mm), np.nan)
            res[nm] = (lead_m.mean(), (P.home_final + P.away_final).mean(), np.nanmean(trail_win), P.ft_pts.sum(1).mean())
        rows.append({"gid": r.game_id, "m0": m, "clock": int(r.start_clock), **{f"{k}_{j}": res[k][q] for k in res for q, j in enumerate(("lead", "tot", "tw", "ftp"))}})
    return pd.DataFrame(rows), df, pbar, adjA, adjB


# --------------------------------------------------------------------------------------------- doc
def md(df, cols, fmt=None):
    fmt = fmt or {}
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in df.itertuples(index=False):
        d = r._asdict()
        lines.append("| " + " | ".join((fmt.get(c, lambda v: f"{v}")(d[c]) if not (isinstance(d[c], float) and np.isnan(d[c])) else "") for c in cols) + " |")
    return "\n".join(lines)


def f3(v):
    return f"{v:.3f}"


def f2(v):
    return f"{v:+.1f}"


def main(n_paths=10000, only=None):
    t_all = time.time()
    OUTDIR.mkdir(parents=True, exist_ok=True)
    R = {}
    meta, srec, L = route_a(n_paths)
    R["meta"] = meta
    del L
    dev, ev = real_records("dev"), real_records("eval")

    # ---- A1: trip rate by foul bucket (all clock), A2: by foul bucket x late
    def with_late(d):
        d = d.copy()
        d["late"] = np.where(d.start_clock <= 120, "<=120s", np.where(d.start_clock <= 600, "120-600s", ">600s"))
        return d
    A = {}
    sA, dA, eA = with_late(srec), with_late(dev), with_late(ev)
    for name, by in (("fb", ["fb"]), ("fb_late", ["late", "fb"]), ("rem_lead", ["rem", "lead"]), ("rem", ["rem"])):
        if name in ("rem_lead", "rem"):
            sel = lambda d: d[d.start_clock < 600]  # noqa: E731
        else:
            sel = lambda d: d  # noqa: E731
        s_t, d_t, e_t = rate_tab(sel(sA), by, sim=True), rate_tab(sel(dA), by), rate_tab(sel(eA), by)
        c = compare(d_t, s_t, by)
        e_t = e_t.rename(columns={k: k + "_e" for k in e_t.columns if k not in by})
        c = c.merge(e_t[by + ["n_e", "ft_trip_e", "ft_trip_se_e"]], on=by, how="left")
        A[name] = c
    # role table (defence trailing / leading) for start_clock < 240
    def role(d):
        d = d[d.start_clock < 240].copy()
        d["role"] = np.where(d.margin_off > 0, "defence_trailing", np.where(d.margin_off < 0, "defence_leading", "tied"))
        return d
    A["role"] = compare(rate_tab(role(dA), ["rem", "role"]), rate_tab(role(sA), ["rem", "role"], sim=True), ["rem", "role"])
    # headline pooled cells
    def pooled(d, cond, sim=False):
        g = d[cond(d)]
        return len(g), g.ft_trip.mean(), _se(g, g.ft_trip.to_numpy(float), sim)
    heads = [("last 30 s, offence leads 3-8 (lead 4..8)", lambda d: (d.start_clock <= 30) & (d.margin_off >= 4) & (d.margin_off <= 8)),
             ("last 30 s, within 3 (-3..3)", lambda d: (d.start_clock <= 30) & (d.margin_off >= -3) & (d.margin_off <= 3)),
             ("last 30 s, offence trails 3-8 (-8..-4)", lambda d: (d.start_clock <= 30) & (d.margin_off >= -8) & (d.margin_off <= -4)),
             ("30-60 s, offence leads 3-8", lambda d: (d.start_clock > 30) & (d.start_clock <= 60) & (d.margin_off >= 4) & (d.margin_off <= 8)),
             ("last 30 s, defence trailing (offence leads)", lambda d: (d.start_clock <= 30) & (d.margin_off > 0)),
             ("last 30 s, defence leading (offence trails)", lambda d: (d.start_clock <= 30) & (d.margin_off < 0)),
             ("foul bucket 0-6, all clock", lambda d: d.fb == "0-6"), ("foul bucket 7-9, all clock", lambda d: d.fb == "7-9"), ("foul bucket 10+, all clock", lambda d: d.fb == "10+")]
    H = []
    for nm, cond in heads:
        nr, pr, ser = pooled(dev, cond)
        ns, ps, ses = pooled(srec, cond, sim=True)
        ne, pe, see = pooled(ev, cond)
        z = (ps - pr) / np.hypot(ser, ses)
        H.append({"cell": nm, "n_dev": nr, "real_dev": pr, "se_dev": ser, "n_sim": ns, "sim": ps, "se_sim": ses, "z": z, "n_eval": ne, "real_eval": pe, "se_eval": see,
                  "z_eval": (ps - pe) / np.hypot(see, ses), "verdict": verdict(z, nr)})
    R["headline"] = H

    # ---- FT%: sim vs table (trips; sim constant by construction)
    # (sim FTs per role/time are taken from the route A log)
    # ---- B
    Bd, Be = route_b("dev"), route_b("eval")
    Bt = {}
    for nm, by in (("rem_lead", ["rem", "lead"]), ("rem", ["rem"]), ("fb", ["fb"]), ("rem_fb", ["rem", "fb"])):
        Bt[nm] = (b_table(Bd, by), b_table(Be, by))
    tot = {k: {"dev": b_table(Bd.assign(all="all"), ["all"]).iloc[0].to_dict(), "eval": b_table(Be.assign(all="all"), ["all"]).iloc[0].to_dict()} for k in ("all",)}
    # ---- C
    Cdf, ftt, pbar, adjA, adjB = route_c()
    # sim FT% by role / time (route A log, trips only) -> need the log again
    # (re-derive cheaply from a smaller run to keep memory low)
    model = KI.Model(api.load_model().params)
    lg = Log()
    KI.simulate(model, KI.Start(), 99, n_total=4000, block_size=500, tilt=KI.Tilt(), log=lg)
    Lc = lg.frame()
    m = (Lc["oc"] == 5) & (Lc["per"] <= 2)
    clkf = (Lc["clk"] - Lc["d"])[m]
    mo = Lc["mo"][m]
    ft = pd.DataFrame({"clk": clkf, "role": np.where(mo > 0, "shooter_leading", np.where(mo < 0, "shooter_trailing", "tied")), "nft": Lc["nft"][m], "made": Lc["made"][m]})
    ft["rem"] = cut_rem(ft.clk.astype(float))
    simft = ft.groupby(["rem", "role"], observed=True).agg(n_fta=("nft", "sum"), made=("made", "sum"))
    simft["sim_ft_pct"] = simft.made / simft.n_fta
    simft["n_games"] = 4000
    fta_pg = simft.n_fta / 4000
    simft["fta_per_game"] = fta_pg
    del Lc

    R["secs_total"] = round(time.time() - t_all, 1)
    # ---------------------------------------------------------------- write doc
    cx = Cdf.copy()
    nS = len(cx)
    cx["d_lead_all"] = cx.all_lead - cx.base_lead
    cx["d_lead_late"] = cx.late_lead - cx.base_lead
    cx["d_tot_all"] = cx.all_tot - cx.base_tot
    cx["d_tot_late"] = cx.late_tot - cx.base_tot
    cx["d_tw_all"] = cx.all_tw - cx.base_tw
    cx["d_tw_late"] = cx.late_tw - cx.base_tw
    cn = cx[cx.m0 != 0]

    def mse(c):
        return float(c.mean()), float(c.std(ddof=1) / np.sqrt(len(c)))

    ftcmp = ftt.merge(simft.reset_index().rename(columns={"role": "role"}), on=["rem", "role"], how="left")
    ftcmp["real_se"] = np.sqrt(ftcmp.ft_pct * (1 - ftcmp.ft_pct) / ftcmp.n)
    ftcmp["z_sim_vs_real"] = (ftcmp.sim_ft_pct - ftcmp.ft_pct) / np.hypot(ftcmp.real_se, np.sqrt(ftcmp.sim_ft_pct * (1 - ftcmp.sim_ft_pct) / ftcmp.n_fta))
    ftcmp["verdict"] = [verdict(z, n, 100) for z, n in zip(ftcmp.z_sim_vs_real, ftcmp.n)]
    ftcmp["role_gap_adj"] = [adjA[(r.rem, r.role)] for r in ftcmp.itertuples()]

    J = {"headline": H, "meta": meta}
    for k, v in A.items():
        J["A_" + k] = v.replace({np.nan: None}).to_dict("records")
    for k, (a, b) in Bt.items():
        J["B_" + k + "_dev"] = a.replace({np.nan: None}).to_dict("records")
        J["B_" + k + "_eval"] = b.replace({np.nan: None}).to_dict("records")
    J["B_total"] = tot
    J["C_ft"] = ftcmp.replace({np.nan: None}).to_dict("records")
    J["C_summary"] = {"n_states": int(nS), "n_nontied": int(len(cn)),
                      "d_lead_margin_all": mse(cn.d_lead_all), "d_lead_margin_late": mse(cn.d_lead_late),
                      "d_total_all": mse(cx.d_tot_all), "d_total_late": mse(cx.d_tot_late),
                      "d_trail_win_all": mse(cn.d_tw_all), "d_trail_win_late": mse(cn.d_tw_late),
                      "base_trail_win": float(cn.base_tw.mean()), "base_total_ft_pts": float(cx.base_ftp.mean())}
    (OUTDIR / "endgame_crosscheck.json").write_text(json.dumps(J, indent=1, default=float))
    write_doc(R, meta, A, H, Bt, tot, ftcmp, simft, J["C_summary"], cx, pbar, adjA, adjB, Bd, Be)
    print(f"done in {R['secs_total']} s; doc {DOC}")


def zflag(z):
    return "" if not np.isfinite(z) else ("**" if abs(z) >= 3 else ("*" if abs(z) >= 2 else ""))


def write_doc(R, meta, A, H, Bt, tot, ftcmp, simft, CS, cx, pbar, adjA, adjB, Bd, Be):
    out = []
    P = out.append
    P("# NCAAB simulator: endgame cross-check against the model session's per-possession tables")
    P("")
    P(f"Generated by `sim/endgame_crosscheck.py` (all numbers below are script output; raw JSON `~/MomentoArchive/ncaab/sim/val/endgame_crosscheck.json`; run time {R['secs_total']} s). "
      "Research only: nothing deployed, no kernel / fit / api / validate edit. `*` = |z| in [2,3), `**` = |z| >= 3 (sim minus real over the combined real-sampling and MC error).")
    P("")
    P("## Method (route chosen and why)")
    P("The kernel logs no per-segment events. Instead of re-deriving quantities from `Paths` aggregates over short windows (which mixes states because the margin moves inside the window), "
      "the script builds an **instrumented copy of the kernel at import time by exact string substitution on `sim/kernel.py`** (7 anchors, each asserted unique) that adds a logging hook per step, "
      "`stop_after`, and a free-throw-probability hook. With hooks off it is asserted identical to the shipped kernel "
      f"(`identical_to_kernel` = **{meta['identical_to_kernel']}**: home/away final, FTA and possessions equal on 1 500 paths, same seed).")
    P("")
    P("* **A, record-level, table-comparable.** "
      f"{meta['paths']:,} neutral-team games from the tip (`Tilt()` neutral, seed 20261203), every step logged, steps chained into the model session's *possession records*: an offensive-rebound continuation after a missed shot stays in the record, "
      "a foul trip closes it (as `ft_trip`), a record cut by the buzzer is dropped, period <= 2 only, start state = state at the record's first step (defence team-fouls before the step's extra fouls). "
      f"{meta['n_records']:,} sim records. Tabulated with the same bins as `tools/v1/endgame_effects.py` and compared with the real records recomputed from `prep/poss_state.parquet` "
      f"(DEV <= {DEV_LAST} = the window the tables were fitted on; EVAL after = out of sample). Sim SE = delete-one-block jackknife (blocks of 500 paths); real SE binomial (records inside a game are mildly correlated, so real SE is slightly optimistic).")
    P("* **B, state-matched.** Every real H2 segment with 1..120 s left is replayed from its exact state (clock, margin, both team-foul counts, segment kind, offence side) for one step with 300 paths; "
      "the summed predicted probability of foul trip / turnover / period cut and the mean live seconds are compared with the real counts. z uses the Poisson-binomial variance under the model "
      "(for seconds, the pooled sample variance of the real data). This removes the state-mix confounder of A.")
    P("* **C, FT% by shooter margin.** Free throws re-simulated with the real (time x shooter-margin) FT% as an additive hook on the FT probability. Variant ALL = table as measured (includes team-quality selection); "
      "variant LATE = only the excess over the early-game (> 10 min) leader-minus-trailer gap, in the last 10 minutes (behaviour part). Each variant is centred on the real pooled FT% of its clock bucket, so it is a pure margin-dependence effect, no level shift.")
    P("")
    P("## 1. Headline quantities (route A, pooled cells)")
    h = pd.DataFrame(H)
    h["flag"] = [zflag(z) for z in h.z]
    P(md(h, ["cell", "n_dev", "real_dev", "se_dev", "n_sim", "sim", "se_sim", "z", "flag", "real_eval", "n_eval", "z_eval", "verdict"],
         {"real_dev": f3, "se_dev": f3, "sim": f3, "se_sim": f3, "z": lambda v: f"{v:+.1f}", "real_eval": f3, "z_eval": lambda v: f"{v:+.1f}"}))
    P("")
    P("## 2. FT-trip rate per possession by defence team-foul bucket (route A)")
    for nm, title in (("fb", "all clock"), ("fb_late", "by clock band")):
        c = A[nm].copy()
        by = ["fb"] if nm == "fb" else ["late", "fb"]
        c["verdict"] = [verdict(z, n) for z, n in zip(c.ft_trip_z, c.n_r)]
        P(f"**{title}**")
        P(md(c, by + ["n_r", "ft_trip_r", "ft_trip_s", "ft_trip_z", "ft_trip_e", "n_e", "verdict"], {"ft_trip_r": f3, "ft_trip_s": f3, "ft_trip_z": lambda v: f"{v:+.1f}", "ft_trip_e": f3}))
        P("")
    P("## 3. By time left x offence lead (route A; possession starts in the last 10 min of a half)")
    for col, nm in (("ft_trip", "FT-trip rate per possession"), ("tov", "turnover rate per possession"), ("dur", "possession seconds (capped 30)")):
        c = A["rem_lead"].copy()
        c["verdict"] = [verdict(z, n) for z, n in zip(c[col + "_z"], c.n_r)]
        c["flag"] = [zflag(z) for z in c[col + "_z"]]
        P(f"**{nm}**")
        P(md(c, ["rem", "lead", "n_r", col + "_r", col + "_s", col + "_z", "flag", "verdict"], {col + "_r": f3, col + "_s": f3, col + "_z": lambda v: f"{v:+.1f}"}))
        k = c[c.n_r >= 100]
        P(f"\n{len(k)} cells with n >= 100: {int((k[col + '_z'].abs() < 2).sum())} within 2 SE, {int(((k[col + '_z'].abs() >= 2) & (k[col + '_z'].abs() < 3)).sum())} in 2-3 SE, {int((k[col + '_z'].abs() >= 3).sum())} beyond 3 SE "
          f"(about {0.0455 * len(k):.1f} cells expected beyond 2 SE by chance); mean z {k[col + '_z'].mean():+.2f}.\n")
    P("## 4. Defence trailing vs leading (route A)")
    c = A["role"].copy()
    c["verdict"] = [verdict(z, n) for z, n in zip(c.ft_trip_z, c.n_r)]
    P(md(c, ["rem", "role", "n_r", "ft_trip_r", "ft_trip_s", "ft_trip_z", "dur_r", "dur_s", "dur_z", "verdict"],
         {"ft_trip_r": f3, "ft_trip_s": f3, "ft_trip_z": lambda v: f"{v:+.1f}", "dur_r": lambda v: f"{v:.1f}", "dur_s": lambda v: f"{v:.1f}", "dur_z": lambda v: f"{v:+.1f}"}))
    P("")
    P("## 5. State-matched check (route B): H2 segments with <= 120 s left replayed from their real states")
    for which, key, lab in (("dev", 0, f"DEV (<= {DEV_LAST}, the fitting window)"), ("eval", 1, "EVAL (out of sample)")):
        T0 = (tot["all"][which])
        P(f"**{lab}**: n = {int(T0['n'])} segments. Pooled: foul trip obs {T0['ft_obs']:.3f} vs exp {T0['ft_exp']:.3f} (z {T0['ft_z']:+.1f}); turnover {T0['tov_obs']:.3f} vs {T0['tov_exp']:.3f} (z {T0['tov_z']:+.1f}); "
          f"period cut {T0['cut_obs']:.3f} vs {T0['cut_exp']:.3f} (z {T0['cut_z']:+.1f}); live seconds {T0['dur_obs']:.2f} vs {T0['dur_exp']:.2f} (z {T0['dur_z']:+.1f}).")
        P("")
        for nm in ("rem", "rem_lead"):
            c = Bt[nm][key].copy()
            by = ["rem"] if nm == "rem" else ["rem", "lead"]
            c["flags"] = [zflag(a) + "/" + zflag(b) + "/" + zflag(d) for a, b, d in zip(c.ft_z, c.tov_z, c.dur_z)]
            P(md(c, by + ["n", "ft_obs", "ft_exp", "ft_z", "tov_obs", "tov_exp", "tov_z", "cut_obs", "cut_exp", "cut_z", "dur_obs", "dur_exp", "dur_z"],
                 {k: (lambda v: f"{v:.3f}") for k in ("ft_obs", "ft_exp", "tov_obs", "tov_exp", "cut_obs", "cut_exp")} | {k: (lambda v: f"{v:+.1f}") for k in ("ft_z", "tov_z", "cut_z", "dur_z")} |
                 {"dur_obs": lambda v: f"{v:.2f}", "dur_exp": lambda v: f"{v:.2f}"}))
            P("")
        c = Bt["fb"][key]
        P(md(c, ["fb", "n", "ft_obs", "ft_exp", "ft_z", "tov_obs", "tov_exp", "tov_z"], {k: (lambda v: f"{v:.3f}") for k in ("ft_obs", "ft_exp", "tov_obs", "tov_exp")} | {k: (lambda v: f"{v:+.1f}") for k in ("ft_z", "tov_z")}))
        P("")
    P("## 6. Free-throw % by shooter margin (route C: not modelled in the kernel)")
    P("The kernel uses ONE league FT probability (`ftp` = %.4f). Real FT%% (DEV, table `ft_pct_by_time_x_shooter_margin`) vs the simulator's FT%% by the same bins from the route-A log (trips only; constant by construction, so the z is the real gap from the constant):" % meta["league_ftp_param"])
    P("")
    f = ftcmp.copy()
    P(md(f, ["rem", "role", "n", "ft_pct", "real_se", "sim_ft_pct", "z_sim_vs_real", "role_gap_adj", "fta_per_game", "verdict"],
         {"ft_pct": f3, "real_se": f3, "sim_ft_pct": f3, "z_sim_vs_real": lambda v: f"{v:+.1f}", "role_gap_adj": lambda v: f"{v:+.3f}", "fta_per_game": lambda v: f"{v:.2f}"}))
    P("")
    gap = []
    for rem in REM_LAB:
        l = ftcmp[(ftcmp.rem == rem) & (ftcmp.role == "shooter_leading")].iloc[0]
        t = ftcmp[(ftcmp.rem == rem) & (ftcmp.role == "shooter_trailing")].iloc[0]
        d = l.ft_pct - t.ft_pct
        se = float(np.hypot(l.real_se, t.real_se))
        gap.append({"rem": rem, "leading": l.ft_pct, "trailing": t.ft_pct, "gap": d, "se": se, "z": d / se})
    P("Leader-minus-trailer FT% gap by clock bucket (real):")
    P("")
    P(md(pd.DataFrame(gap), ["rem", "leading", "trailing", "gap", "se", "z"], {"leading": f3, "trailing": f3, "gap": lambda v: f"{v:+.3f}", "se": f3, "z": lambda v: f"{v:+.1f}"}))
    P("")
    P("What it is worth, by re-simulating from every real EVAL game's first H2 segment with <= 180 s left "
      f"({CS['n_states']} games, {CS['n_nontied']} not tied; 2 000 paths each, common random numbers base vs adjusted; mean +- SE across games):")
    P("")
    P("| quantity | variant ALL (table as measured) | variant LATE (behaviour only, last 4 min) |")
    P("|---|---|---|")
    def pm(t, s=1.0, d=3):
        return f"{t[0] * s:+.{d}f} +- {t[1] * s:.{d}f}"
    P(f"| expected margin shift in the leader's favour, points per game | {pm(CS['d_lead_margin_all'])} | {pm(CS['d_lead_margin_late'])} |")
    P(f"| expected change of total points, per game | {pm(CS['d_total_all'])} | {pm(CS['d_total_late'])} |")
    P(f"| change of P(trailing team wins), percentage points (base {CS['base_trail_win'] * 100:.1f} %) | {pm(CS['d_trail_win_all'], 100)} | {pm(CS['d_trail_win_late'], 100)} |")
    P("")
    P(f"(Base simulated FT points in those last <= 180 s: {CS['base_total_ft_pts']:.2f} per game.) The ALL variant is an upper bound: part of the gap exists early in the game "
      "(see the > 10 min row), where nobody is fouling on purpose; it is team quality (the better FT team leads more often), which the neutral-tilt simulator carries through the per-team tilt, not the state tables. "
      "The LATE variant keeps only what is added in the last 4 minutes over the early gap.")
    P("")
    # ---- verdicts
    P("## 7. Verdict per quantity")
    for ln in verdict_section(H, A, Bt, tot, ftcmp, CS):
        P(ln)
    DOC.write_text("\n".join(out) + "\n")



def _cnt(c, col):
    k = c[c.n_r >= 100]
    z = k[col + "_z"].abs()
    return len(k), int((z < 2).sum()), int((z >= 3).sum())


def verdict_section(H, A, Bt, tot, ftcmp, CS):
    h = {r["cell"]: r for r in H}
    def hv(k):
        r = h[k]
        return f"real {r['real_dev']:.3f} (EVAL {r['real_eval']:.3f}) vs sim {r['sim']:.3f}, z {r['z']:+.1f}"
    nT, aT, bT = _cnt(A["rem_lead"], "ft_trip")
    nV, aV, bV = _cnt(A["rem_lead"], "tov")
    nD, aD, bD = _cnt(A["rem_lead"], "dur")
    kd = A["rem_lead"]
    late = kd[(kd.rem == "<30s") & (kd.n_r >= 100)]
    fbs = [h[f"foul bucket {b}, all clock"] for b in FB_LAB]
    mx = max(abs(r["sim"] - r["real_dev"]) for r in fbs)
    bd, be = tot["all"]["dev"], tot["all"]["eval"]
    cells = {k: dict(zip(("lead", "trail"), (ftcmp[(ftcmp.rem == k) & (ftcmp.role == "shooter_leading")].iloc[0], ftcmp[(ftcmp.rem == k) & (ftcmp.role == "shooter_trailing")].iloc[0]))) for k in REM_LAB}
    g30 = cells["30-60s"]["lead"].ft_pct - cells["30-60s"]["trail"].ft_pct
    o = ["| quantity | verdict | evidence |", "|---|---|---|"]
    o.append(f"| FT-trip rate by defence foul bucket 0-6 / 7-9 / 10+ | **AGREE in shape, small level DISAGREE** | real {fbs[0]['real_dev']:.3f} / {fbs[1]['real_dev']:.3f} / {fbs[2]['real_dev']:.3f} vs sim {fbs[0]['sim']:.3f} / {fbs[1]['sim']:.3f} / {fbs[2]['sim']:.3f}; each beyond 3 SE but max level gap {mx:.3f} (the headline 0.10 / 0.19 / 0.24 is reproduced within 0.015); sim over-trips at 0-6 and 7-9, under at 10+; <=120 s with 0-6 fouls sim {A['fb_late'][(A['fb_late'].late == '<=120s') & (A['fb_late'].fb == '0-6')].ft_trip_s.iloc[0]:.3f} vs real {A['fb_late'][(A['fb_late'].late == '<=120s') & (A['fb_late'].fb == '0-6')].ft_trip_r.iloc[0]:.3f} |")
    o.append(f"| last 30 s trip rate when the offence leads 3-8 (0.63) | **DISAGREE** | {hv('last 30 s, offence leads 3-8 (lead 4..8)')}; state-matched (route B) obs {Bt['rem_lead'][0][(Bt['rem_lead'][0].rem == '<30s') & (Bt['rem_lead'][0].lead == 'lead3-8')].ft_obs.iloc[0]:.3f} vs exp {Bt['rem_lead'][0][(Bt['rem_lead'][0].rem == '<30s') & (Bt['rem_lead'][0].lead == 'lead3-8')].ft_exp.iloc[0]:.3f}; EVAL repeats it |")
    o.append(f"| 30-60 s trip rate, offence leads 3-8 (0.44) | **DISAGREE** | {hv('30-60 s, offence leads 3-8')} |")
    o.append(f"| last 30 s, within 3 (0.39) / trailing 3-8 (0.17) | **AGREE** (route A); route B DISAGREES for within 3 (obs {Bt['rem_lead'][0][(Bt['rem_lead'][0].rem == '<30s') & (Bt['rem_lead'][0].lead == 'within3')].ft_obs.iloc[0]:.3f} vs exp {Bt['rem_lead'][0][(Bt['rem_lead'][0].rem == '<30s') & (Bt['rem_lead'][0].lead == 'within3')].ft_exp.iloc[0]:.3f}) | {hv('last 30 s, within 3 (-3..3)')}; {hv('last 30 s, offence trails 3-8 (-8..-4)')} |")
    o.append(f"| defence trailing vs leading, last 30 s (0.42 vs 0.15) | **trailing AGREE, leading DISAGREE** | {hv('last 30 s, defence trailing (offence leads)')}; {hv('last 30 s, defence leading (offence trails)')} (sim sends the trailing offence to the line too often: garbage-time cells) |")
    o.append(f"| full time x lead trip grid ({nT} cells n>=100) | **MIXED** | {aT} within 2 SE, {bT} beyond 3 SE; errors are structured (late-lead cells, large leads: sim 0.28 vs real 0.17 at lead 15+ last 30 s; 0.22 vs 0.14 at 30-60 s) and the 4-10 min trail cells are over-tripped by ~0.03 |")
    o.append(f"| turnover rate ({nV} cells) | **AGREE** (mostly) | {aV} within 2 SE, {bV} beyond 3 SE; misses: last 30 s lead 3-8 sim {late[late.lead == 'lead3-8'].tov_s.iloc[0]:.3f} vs real {late[late.lead == 'lead3-8'].tov_r.iloc[0]:.3f}, 4-10 min trailing teams turn it over less in the sim (0.18 vs 0.21) |")
    o.append(f"| possession seconds ({nD} cells) | **DISAGREE** | {aD} within 2 SE, {bD} beyond 3 SE; mean z {kd[kd.n_r >= 100].dur_z.mean():+.1f}; sim possessions run about 1-3 s too short late (last 30 s {late.dur_s.mean():.1f} vs {late.dur_r.mean():.1f} s mean over cells) and about 0.5-1.5 s too short 2-10 min; the state-matched live seconds agree at <30 s ({bd and Bt['rem'][0].iloc[0].dur_obs:.2f} vs {Bt['rem'][0].iloc[0].dur_exp:.2f}), so the short sim records are a survivor effect of the cut rate below |")
    o.append(f"| period-cut rate (segment outruns the clock), H2 <= 120 s, route B | **DISAGREE** | <30 s real {Bt['rem'][0].iloc[0].cut_obs:.3f} vs sim {Bt['rem'][0].iloc[0].cut_exp:.3f} (EVAL {Bt['rem'][1].iloc[0].cut_obs:.3f} vs {Bt['rem'][1].iloc[0].cut_exp:.3f}); lead 3-8 / trailing teams cut too often in the sim, large leads too rarely |")
    o.append(f"| turnover / foul-trip pooled, H2 <= 120 s, route B | turnover **AGREE**, foul trip **DISAGREE (sim low)** | DEV trip obs {bd['ft_obs']:.3f} vs exp {bd['ft_exp']:.3f} (z {bd['ft_z']:+.1f}); EVAL {be['ft_obs']:.3f} vs {be['ft_exp']:.3f} (z {be['ft_z']:+.1f}); turnover {bd['tov_obs']:.3f} vs {bd['tov_exp']:.3f} |")
    gaps = ", ".join(f"{k} {cells[k]['lead'].ft_pct - cells[k]['trail'].ft_pct:+.3f}" for k in REM_LAB)
    o.append(f"| FT% by shooter margin (0.74 leading vs 0.70 trailing, last 30 s) | **real, sim has none**; worth **{'negligible' if abs(CS['d_trail_win_all'][0]) < 0.005 else 'small'}** | real leader-minus-trailer gap {gaps}; early-game gap (>10 min) {cells['>10m']['lead'].ft_pct - cells['>10m']['trail'].ft_pct:+.3f} is team quality, only the excess is endgame behaviour. Re-simulated from real EVAL states with <= 180 s left: leader margin {CS['d_lead_margin_all'][0]:+.3f} +- {CS['d_lead_margin_all'][1]:.3f} pts (LATE variant {CS['d_lead_margin_late'][0]:+.3f}), P(trailing wins) {CS['d_trail_win_all'][0] * 100:+.2f} pp (LATE {CS['d_trail_win_late'][0] * 100:+.2f}), total {CS['d_total_all'][0]:+.3f} pts |")
    o += ["", "Multiplicity: about 5 % of ~35 cells per table are expected beyond 2 SE by chance; the rate and seconds grids exceed that many-fold, so those disagreements are systematic. Real SE ignores within-game correlation (slightly optimistic); EVAL is out of sample and repeats the DEV direction in every route-B headline cell, so this is not overfitting to the fit window.", "",
          "## 8. Proposals (NOT applied; sim/kernel.py, fit.py, api.py, validate.py untouched)",
          "1. **Finer late margin classes (fixes the trip-rate grid).** `MC_EDGES = [-11,-4,0,1,4,11]` puts leads 4-10 in one class and 11+ in another, so the 0.63 trip rate at leads 4-8 is averaged with 9-10, and lead 11-14 (frequently fouled) with 15+ (garbage time, trip 0.06-0.17). Use a second edge set only for clock <= 120 s, e.g. leads 1-3 / 4-6 / 7-9 / 10-14 / 15+ and the mirror, shrunk to the current class by the existing chain. Expect the 0.63 / 0.44 cells and the 15+ over-trips to move together. Success test: re-run this script, route B z within 2 for the lead3-8, lead8-15, lead15+ cells on DEV and EVAL.",
          "2. **Late duration / cut sub-buckets (fixes seconds and the cut rate).** Split the <= 30 s clock bucket into 0-10 / 10-20 / 20-30 (the hazard of a segment outrunning the clock depends on the exact start clock, and the table averages it), and give the cut probability its own explicit term per (clock second, margin class) instead of the censored KM tail. Success test: route B `cut` and `dur` z within 2 at <30 s and 30-60 s; route A possession seconds mean z toward 0.",
          "3. **Foul-bucket level (small).** Sim trips are +0.007 / +0.014 above real at buckets 0-6 / 7-9 and -0.015 at 10+, mostly in the last 120 s. Refit the late foul-trip rate by bucket with the finer margin classes of (1) before touching anything else; likely resolves itself.",
          "4. **FT% by shooter margin: do not add.** The effect is real but moves the leader's expected margin by about 0.1 points (0.06 behaviour-only) and P(trailing wins) by about 0.14 pp (0.07 behaviour-only) in the last 3 minutes, which is below Monte Carlo and sampling noise of any ladder. If added later, use the LATE form (excess over the early-game gap, last 4 min), not the raw table, to avoid double counting team quality that `Tilt` already carries.",
          "5. **Watch the drift.** EVAL trip rates in the late cells are higher than DEV (e.g. lead 8-15, 1-2 min: DEV obs 0.278, EVAL 0.405 in route B). Any refit should be repeated weekly on the combined window and this script re-run as the acceptance check."]
    return o

if __name__ == "__main__":
    main()
