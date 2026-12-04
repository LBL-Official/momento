"""Fit the possession simulator's tables from 2026-27 NCAAB segments (DEV only; no NBA-fit parameters, no earlier seasons).

Joint model of elapsed game clock and outcome, factorised as  P(duration | state) x P(outcome | state, duration):
  * duration: Kaplan-Meier pmf on integer seconds 0..TMAX, RIGHT-CENSORED at the clock left in the period (a segment cut by the buzzer is
    a censored observation, not dropped: dropping them biases late-clock durations down);
  * outcome | duration: six terminal outcomes (m2, m3, x2, x3, tov, ft) as a function of the seconds the segment ran.
  Intentional fouling / holding the ball are NOT hand-coded: they live in the margin x time x bonus cells (a trailing late offence's defence
  fouls at duration ~0 -> `ft`; a leading late offence runs the clock to the shot clock).
State: pt (H1 | H2+OT) x tb (clock bucket) x mc (offence margin class) x bo (defence team-fouls bucket 0-6 / 7-9 / 10+) x sk (segment kind:
  after a make | other | offensive-rebound (20 s shot clock) | period start).
Every cell is a hierarchical shrinkage down a coarse-to-fine chain, so sparse endgame cells never fall back to nothing; the cell counts are kept.
"""
from __future__ import annotations

import hashlib
import json
import numpy as np
import pandas as pd

TMAX = 35
TB_EDGES = [600, 300, 120, 60, 30]            # clock buckets: >600, 300-600, 120-300, 60-120, 30-60, <=30
MC_EDGES = [-11, -4, 0, 1, 4, 11]             # offence margin: <=-11, -10..-4, -3..-1, 0, 1..3, 4..10, >=11
DB_EDGES = [2, 5, 9, 14, 19, 24, 28]          # duration buckets for the outcome model
OUT = ["m2", "m3", "x2", "x3", "tov", "ft"]
SK_OF = {0: 3, 1: 0, 2: 1, 3: 1, 4: 1, 5: 2, 6: 2}      # start_kind -> segment-kind class (0 make, 1 other, 2 oreb, 3 period start)
NPT, NTB, NMC, NBO, NSK, NDB = 2, 6, 7, 3, 4, 8
DEV_END = "2026-11-17"                        # same DEV / EVAL cut as the live (L1-L8) and model sessions


def tb_of(clock):
    c = np.asarray(clock)
    return (c <= 600).astype(int) + (c <= 300) + (c <= 120) + (c <= 60) + (c <= 30)


def mc_of(m):
    m = np.asarray(m)
    return (m >= -10).astype(int) + (m >= -3) + (m >= 0) + (m >= 1) + (m >= 4) + (m >= 11)


def mcc_of_mc(mc):
    """3-class margin: trailing (mc 0-1), close (2-4), leading (5-6)."""
    mc = np.asarray(mc)
    return np.where(mc <= 1, 0, np.where(mc <= 4, 1, 2))


def bo_of(def_tf):
    d = np.asarray(def_tf)
    return (d >= 7).astype(int) + (d >= 10)


def db_of(d):
    d = np.asarray(d)
    return sum((d >= e).astype(int) for e in DB_EDGES)


def features(s: pd.DataFrame) -> pd.DataFrame:
    s = s.copy()
    s["pt"] = (s.period >= 2).astype(int)
    s["tb"] = tb_of(s.start_clock)
    s["mc"] = mc_of(s.margin_off)
    s["bo"] = bo_of(s.def_tf)
    s["sk"] = s.start_kind.map(SK_OF)
    s["t"] = np.minimum(np.round(s.dur_total if "dur_total" in s else s.dur).astype(int), TMAX)
    return s


def km_pmf(t: np.ndarray, cens: np.ndarray) -> tuple[np.ndarray, int]:
    n_at = np.array([(t >= k).sum() for k in range(TMAX + 1)], float)
    ev = np.bincount(t[cens == 0], minlength=TMAX + 1).astype(float)
    h = np.divide(ev, n_at, out=np.zeros_like(ev), where=n_at > 0)
    h[TMAX] = 1.0
    S, pmf = 1.0, np.zeros(TMAX + 1)
    for k in range(TMAX + 1):
        pmf[k] = S * h[k]
        S *= 1 - h[k]
    return pmf / pmf.sum(), len(t)


def _chain_dur(s: pd.DataFrame, K: float):
    """Hierarchical KM pmf tensor DUR[pt,tb,mc,bo,sk,TMAX+1] plus N[pt,tb,mc,bo,sk] (observations in the finest cell)."""
    root, _ = km_pmf(s.t.values, s.cens.values)
    L4 = np.zeros((NSK, TMAX + 1))
    for sk in range(NSK):
        x = s[s.sk == sk]
        p, n = km_pmf(x.t.values, x.cens.values) if len(x) else (root, 0)
        w = n / (n + K)
        L4[sk] = w * p + (1 - w) * root
    L3 = np.zeros((NPT, NTB, NSK, TMAX + 1))
    for g, x in s.groupby(["pt", "tb", "sk"]):
        p, n = km_pmf(x.t.values, x.cens.values)
        w = n / (n + K)
        L3[g] = w * p + (1 - w) * L4[g[2]]
    for pt in range(NPT):
        for tb in range(NTB):
            for sk in range(NSK):
                if not L3[pt, tb, sk].any():
                    L3[pt, tb, sk] = L4[sk]
    L2 = np.zeros((NPT, NTB, 3, NSK, TMAX + 1))
    for pt in range(NPT):
        for tb in range(NTB):
            for c in range(3):
                for sk in range(NSK):
                    L2[pt, tb, c, sk] = L3[pt, tb, sk]
    s = s.assign(mcc=mcc_of_mc(s.mc.values))
    for g, x in s.groupby(["pt", "tb", "mcc", "sk"]):
        p, n = km_pmf(x.t.values, x.cens.values)
        w = n / (n + K)
        L2[g] = w * p + (1 - w) * L3[g[0], g[1], g[3]]
    L1 = np.zeros((NPT, NTB, NMC, NSK, TMAX + 1))
    for mc in range(NMC):
        L1[:, :, mc] = L2[:, :, mcc_of_mc(mc)]
    for g, x in s.groupby(["pt", "tb", "mc", "sk"]):
        p, n = km_pmf(x.t.values, x.cens.values)
        w = n / (n + K)
        L1[g] = w * p + (1 - w) * L2[g[0], g[1], mcc_of_mc(g[2]), g[3]]
    L0 = np.zeros((NPT, NTB, NMC, NBO, NSK, TMAX + 1))
    N = np.zeros((NPT, NTB, NMC, NBO, NSK))
    for b in range(NBO):
        L0[:, :, :, b] = L1
    for g, x in s.groupby(["pt", "tb", "mc", "bo", "sk"]):
        p, n = km_pmf(x.t.values, x.cens.values)
        w = n / (n + K)
        L0[g] = w * p + (1 - w) * L1[g[0], g[1], g[2], g[4]]
        N[g] = n
    return L0, N


def _chain_out(s: pd.DataFrame, K: float):
    """Outcome | state, duration bucket: PO[pt,tb,mc,bo,sk,db,6] by Dirichlet shrinkage down (sk,db) -> (pt,tb,sk,db) -> +bo -> +mcc -> +mc."""
    x = s[s.cens == 0].copy()
    x["db"] = db_of(x.t.values)
    x["o"] = x.outcome.map({o: i for i, o in enumerate(OUT)})
    x = x[x.o.notna()]
    x["o"] = x.o.astype(int)
    x["mcc"] = mcc_of_mc(x.mc.values)

    def counts(keys, shape):
        C = np.zeros(shape + (6,))
        np.add.at(C, tuple(x[k].values for k in keys) + (x.o.values,), 1.0)
        return C

    def shrink(C, parent):
        n = C.sum(-1, keepdims=True)
        return (C + K * parent) / (n + K)

    root = np.bincount(x.o.values, minlength=6) / len(x)
    A = shrink(counts(["sk", "db"], (NSK, NDB)), root)
    B = shrink(counts(["pt", "tb", "sk", "db"], (NPT, NTB, NSK, NDB)), A[None, None])
    C_ = shrink(counts(["pt", "tb", "bo", "sk", "db"], (NPT, NTB, NBO, NSK, NDB)), B[:, :, None])
    cc = counts(["pt", "tb", "bo", "mcc", "sk", "db"], (NPT, NTB, NBO, 3, NSK, NDB))
    D = shrink(cc, C_[:, :, :, None])
    Ccount = counts(["pt", "tb", "bo", "mc", "sk", "db"], (NPT, NTB, NBO, NMC, NSK, NDB))
    par = D[:, :, :, [mcc_of_mc(m) for m in range(NMC)]]                    # (pt,tb,bo,mc,sk,db,6)
    E = shrink(Ccount, par)
    return np.transpose(E, (0, 1, 3, 2, 4, 5, 6)), np.transpose(Ccount.sum(-1), (0, 1, 3, 2, 4, 5))   # -> [pt,tb,mc,bo,sk,db,6]


def collapse_margin(tables: dict, tb_lo: int) -> dict:
    """Remove the margin dependence of every cell whose clock bucket is < tb_lo (clock > the late buckets), by count-weighted averaging over mc.
    WHY: state tables learned from real games mix a STRATEGIC margin effect (fouling, clock-holding: real, late) with a SELECTION effect (the
    leading team is the better team: scoring more | leading). Left in, the selection effect is positive feedback inside the simulator: for two
    league-average teams the full-game margin sd was 22.3 (real conditional sd ~14.8). Team quality is carried by the per-team tilt instead."""
    t = {k: v.copy() for k, v in tables.items()}
    for tb in range(min(tb_lo, NTB)):
        for name, cnt in (("DUR", t["N"][:, tb]), ("PO", t["NO"][:, tb])):
            X = t[name][:, tb]                                      # (pt, mc, bo, sk, ...)
            w = cnt[..., None]
            tot = cnt.sum(1, keepdims=True)[..., None]
            avg = np.where(tot > 0, (X * w).sum(1, keepdims=True) / np.maximum(tot, 1e-9), X.mean(1, keepdims=True))   # empty cell: unweighted mean
            t[name][:, tb] = avg
    return t


def fit(segments: pd.DataFrame, games: pd.DataFrame, dev_end: str = DEV_END, K_dur: float = 80.0, K_out: float = 40.0, margin_from_tb: int = 3) -> dict:
    s = segments.merge(games[["game_id"]], on="game_id")
    s = s[s.date_et <= dev_end]
    s = features(s)
    ng = s.game_id.nunique()
    DUR, N = _chain_dur(s, K_dur)
    PO, NO = _chain_out(s, K_out)
    c = s[s.cens == 0]
    # ---- scoring details
    m2, m3 = c[c.outcome == "m2"], c[c.outcome == "m3"]
    x2, x3 = c[c.outcome == "x2"], c[c.outcome == "x3"]
    ft = c[c.outcome == "ft"]
    ft_attempts = ft.nft.sum() + c.and1.sum()
    ftp = float((ft.ftm.sum() + c[c.and1 == 1].ftm.sum()) / ft_attempts)
    ftp_first = float(ft.ft_made_first.clip(lower=0).mean())
    # trip structure: 3-shot share of shooting trips, one-and-one share of the 7-9 bucket (inferred from single-miss trips)
    pre = ft[ft.def_tf < 7]
    p3 = float((pre.nft == 3).mean())
    r1_base = float((pre.nft == 1).mean())
    late = (ft.period >= 2) & (ft.start_clock <= 120)
    pi_oo = {}
    for name, m in (("early", ~late), ("late", late)):
        b = ft[(ft.def_tf >= 7) & (ft.def_tf < 10) & m]
        r1 = float((b.nft == 1).mean()) if len(b) else 0.0
        pi_oo[name] = {"n": int(len(b)), "single_rate": r1, "pi": float(np.clip((r1 - r1_base) / max(1.0 - ftp_first, 0.05), 0.0, 1.0))}
    q_ftreb = float(ft.ft_oreb.sum() / max((1 - ftp) * len(ft), 1.0))
    out = {
        "league": {"n_games": int(ng), "n_segments": int(len(s)), "dev_end": dev_end,
                   "oreb_x2": float(x2.oreb.mean()), "oreb_x3": float(x3.oreb.mean()),
                   "and1_m2": float(m2.and1.mean()), "and1_m3": float(m3.and1.mean()),
                   "ftp": ftp, "ftp_first": ftp_first, "p_three_shot_trip": p3, "single_trip_rate_prebonus": r1_base, "pi_one_and_one": pi_oo,
                   "q_ft_oreb_given_final_miss": q_ftreb},
    }
    # ---- non-FT team fouls per segment (feed the bonus count only; foul-TRIP frequency lives in the outcome table)
    out["fouls"] = _fouls(segments.merge(games[["game_id"]], on="game_id").query("date_et <= @dev_end"))
    out["tables"] = collapse_margin({"DUR": DUR, "N": N, "PO": PO, "NO": NO}, margin_from_tb)
    out["league"]["margin_from_tb"] = margin_from_tb
    out["edges"] = {"TMAX": TMAX, "TB": TB_EDGES, "MC": MC_EDGES, "DB": DB_EDGES, "OUT": OUT, "K_dur": K_dur, "K_out": K_out}
    return out


def _fouls(s: pd.DataFrame) -> dict:
    """Team fouls NOT attributable to a recorded FT trip / and-one, per segment, by defence bonus bucket (from consecutive segment-start counts)."""
    s = s.reset_index(drop=True)
    hf = np.where(s.off_home == 1, s.off_tf, s.def_tf)
    af = np.where(s.off_home == 1, s.def_tf, s.off_tf)
    nxt_same = (s.game_id.values[1:] == s.game_id.values[:-1]) & (s.period.values[1:] == s.period.values[:-1])
    dh, da = hf[1:] - hf[:-1], af[1:] - af[:-1]
    off_is_home = s.off_home.values[:-1] == 1
    d_off = np.where(off_is_home, dh, da)
    d_def = np.where(off_is_home, da, dh)
    trip = (s.outcome.values[:-1] == "ft").astype(int) + s.and1.values[:-1]
    ok = nxt_same & (d_off >= 0) & (d_def >= 0) & (s.cens.values[:-1] == 0)
    bo = bo_of(s.def_tf.values[:-1])
    late = ((s.period.values[:-1] >= 2) & (s.start_clock.values[:-1] <= 300)).astype(int)
    res = {"def": {}, "off": {}}
    for b in range(NBO):
        for L in (0, 1):
            m = ok & (bo == b) & (late == L)
            ex_def = np.clip(d_def[m] - trip[m], 0, None)
            res["def"][f"{b}{L}"] = float(min(ex_def.mean(), 0.95)) if m.any() else 0.0
            res["off"][f"{b}{L}"] = float(min(d_off[m].mean(), 0.95)) if m.any() else 0.0
    res["n"] = int(ok.sum())
    return res


def sha_of(params: dict) -> str:
    h = hashlib.sha256()
    for k in ("DUR", "PO"):
        h.update(np.ascontiguousarray(params["tables"][k]).tobytes())
    h.update(json.dumps({k: params[k] for k in ("league", "fouls")}, sort_keys=True, default=float).encode())
    return h.hexdigest()


def save(params: dict, path_prefix: str):
    t = params["tables"]
    np.savez_compressed(path_prefix + ".npz", **t)
    meta = {k: params[k] for k in ("league", "fouls", "edges")}
    meta["sha256"] = sha_of(params)
    meta["version"] = "ncaab-possim-params/0.1"
    json.dump(meta, open(path_prefix + ".json", "w"), indent=1, default=float)


def load(path_prefix: str) -> dict:
    meta = json.load(open(path_prefix + ".json"))
    z = np.load(path_prefix + ".npz")
    return {**meta, "tables": {k: z[k] for k in z.files}}


if __name__ == "__main__":
    import sys
    root = "/Users/user/MomentoArchive/ncaab/sim/"
    seg = pd.read_parquet(root + "segments.parquet")
    gm = pd.read_parquet(root + "games.parquet")
    p = fit(seg, gm)
    save(p, root + "params_dev")
    print(json.dumps(p["league"], indent=1, default=float))
    print(p["fouls"])
