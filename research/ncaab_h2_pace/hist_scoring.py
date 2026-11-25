"""Scoring-only benchmarks on PRIOR-SEASON NCAA men's ESPN play-by-play (ncaab_h2_pace, protocol §3 "scoring-only
history"). No market data, no 2026-27 data. P5-vs-P5 games only (the only games these local stores hold).

TRAIN = 2024-25 (`Backtesting Suite/Data/NCAAB/2024-2025/warehouse/raw/espn/summary/*.json`, 819 summaries)
TEST  = 2025-26 (`Backtesting Suite/Data/NCAAB/2025-2026/warehouse/raw/espn/summary/*.json`, 849 summaries; the same
        847 ESPN ids as `ROLLER/data/ncaab/2025_2026/canonical/pbp/month=*.csv`, which is derived from these
        summaries; the raw summaries are used for both seasons so one parser serves both and the pickcenter
        pregame total is available).

Pregame total = ESPN pickcenter (DraftKings) `overUnder` (= the closing line, `total.over.close`); present only in
2025-26 summaries (2024-25 summaries carry an empty pickcenter). Anything using it is TEST-season only and is
cross-fitted within 2025-26 (labelled EXPLORATORY).

Research only; reads local files; submits nothing.

  uv run --with duckdb --with pandas --with numpy --with pyarrow python research/ncaab_h2_pace/hist_scoring.py
"""
from __future__ import annotations

import glob
import json
import math
import os
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path("/Users/user/Desktop/Momento/Backtesting Suite/Data/NCAAB")
SEASONS = {"2024-25": ROOT / "2024-2025/warehouse/raw/espn/summary",
           "2025-26": ROOT / "2025-2026/warehouse/raw/espn/summary"}
TRAIN, TEST = "2024-25", "2025-26"
OUT = Path.home() / "MomentoArchive/ncaab/h2pace/hist"
CFG = json.load(open(Path(__file__).with_name("config_frozen.json")))
H775 = CFG["h775_uplift"]
NBOOT = CFG["bootstrap"]["n"]
SEED = CFG["bootstrap"]["seed"]
CLOCKS = [20, 16, 12, 8, 4, 2]
MBINS = [(0, 3), (4, 7), (8, 10), (11, 15), (16, 999)]
MBIN_LABELS = ["0-3", "4-7", "8-10", "11-15", "16+"]
QS = [0.05, 0.25, 0.5, 0.75, 0.95]


def mbin(x: float) -> str:
    for (lo, hi), lab in zip(MBINS, MBIN_LABELS):
        if lo <= x <= hi:
            return lab
    return "16+"


def clock_s(s: str) -> float:
    s = str(s).strip()
    if ":" in s:
        a, b = s.split(":")
        return int(a) * 60 + float(b)
    return float(s)


# --------------------------------------------------------------------------------------------- parse
def parse_game(path: str, season: str):
    d = json.load(open(path))
    gid = os.path.basename(path)[:-5]
    comp = d["header"]["competitions"][0]
    rec = {"season": season, "gid": gid, "date": comp.get("date", "")[:10], "neutral": comp.get("neutralSite"),
           "conf_game": comp.get("conferenceCompetition"), "drop": None}
    teams = {c["homeAway"]: c for c in comp["competitors"]}
    try:
        hid, aid = teams["home"]["id"], teams["away"]["id"]
        rec["final"] = int(teams["home"]["score"]) + int(teams["away"]["score"])
    except Exception:
        rec["drop"] = "no_header_score"
        return rec, None
    pt = None
    for p in d.get("pickcenter") or []:
        if p.get("overUnder"):
            pt = float(p["overUnder"])
            try:
                rec["pt_open"] = float(p["total"]["over"]["open"]["line"].lstrip("ou"))
            except Exception:
                pass
            break
    rec["pt"] = pt
    status = comp.get("status", {}).get("type", {}).get("name")
    if status != "STATUS_FINAL":
        rec["drop"] = f"status_{status}"
        return rec, None
    plays = d.get("plays") or []
    if not plays:
        rec["drop"] = "no_plays"
        return rec, None
    rows, seen = [], set()
    for p in plays:
        if p["id"] in seen:
            continue
        seen.add(p["id"])
        t = p["type"]["text"]
        tm = (p.get("team") or {}).get("id")
        rows.append((int(p["sequenceNumber"]), p["period"]["number"], clock_s(p["clock"]["displayValue"]), t,
                     int(p["homeScore"]), int(p["awayScore"]), "h" if tm == hid else ("a" if tm == aid else None),
                     bool(p.get("shootingPlay")), bool(p.get("scoringPlay"))))
    rec["dup_plays"] = len(plays) - len(rows)
    df = pd.DataFrame(rows, columns=["seq", "per", "clk", "type", "hs", "as_", "side", "shoot", "score"])
    # ESPN quirk: sequenceNumber is NOT game order (late-inserted plays get high numbers) and same-clock rows
    # (FT trips, and-ones) carry inconsistent intermediate scores. Order by game clock (period, clock desc, feed
    # order) and use the max score within each (period, clock) group as "the score at that clock".
    rec["raw_nonmono_feed_order"] = int((df.hs.diff() < 0).sum() + (df.as_.diff() < 0).sum())
    df["idx"] = np.arange(len(df))
    df = df.sort_values(["per", "clk", "idx"], ascending=[True, False, True], kind="stable").reset_index(drop=True)
    grp = df.groupby(["per", "clk"], sort=False)
    df["hs"] = grp.hs.transform("max")
    df["as_"] = grp.as_.transform("max")
    df["tot"] = df.hs + df.as_
    rec["nonmono"] = int((df.hs.diff() < 0).sum() + (df.as_.diff() < 0).sum())
    rec["unattrib_box"] = int(df.side.isna().sum() - df.type.isin(["OfficialTVTimeOut", "End Period", "End Game",
                                                                      "Jumpball"]).sum())
    df["gid"] = gid
    return rec, df


def team_box(p: pd.DataFrame) -> dict:
    """Possession components from a plays slice (both teams + per side)."""
    out = {}
    for side in ("h", "a"):
        q = p[p.side == side]
        fga = int(((q.shoot) & (q.type != "MadeFreeThrow")).sum())
        fta = int((q.type == "MadeFreeThrow").sum())
        ftm = int(((q.type == "MadeFreeThrow") & q.score).sum())
        oreb = int((q.type == "Offensive Rebound").sum())
        to = int(q.type.str.contains("Turnover").sum())
        fouls = int(q.type.str.contains("Foul").sum())
        out[side] = dict(fga=fga, fta=fta, ftm=ftm, oreb=oreb, to=to, fouls=fouls,
                         poss=fga - oreb + to + 0.44 * fta)
    return out


def iter_games():
    """Stream one game at a time (parse -> process -> discard plays) to keep memory small."""
    for season, d in SEASONS.items():
        for f in sorted(glob.glob(str(d / "*.json"))):
            yield parse_game(f, season)


def per_game():
    grecs, bins, states, audit = [], [], [], []
    for i, (rd, p) in enumerate(iter_games()):
        audit.append(rd)
        if p is None:
            continue
        r = pd.Series(rd)
        p1, p2 = p[p.per == 1], p[p.per == 2]
        if p1.empty or p2.empty:
            rd["drop"] = "missing_half"
            continue
        if r.nonmono > 0:
            rd["drop"] = "score_not_monotone_across_clock"
            continue
        F = int(p1.tot.iloc[-1])
        reg = int(p2.tot.iloc[-1])
        last = int(p.tot.iloc[-1])
        if last != r.final:
            rd["drop"] = "last_play_score_ne_final"
            continue
        if p2.clk.iloc[-1] > 0 and p.per.max() == 2:
            rd["drop"] = "2H_not_to_0:00"
            continue
        if p1.clk.iloc[-1] > 0:
            rd["drop"] = "1H_not_to_0:00"
            continue
        # coverage: largest one-TEAM score jump between consecutive clock groups (> 4 = missing plays). Combined
        # jumps of 5 are common and benign (both teams score within the same ESPN clock second).
        jump = int(max(p.hs.diff().fillna(p.hs.iloc[0]).max(), p.as_.diff().fillna(p.as_.iloc[0]).max()))
        if jump > 4:
            rd["drop"] = "team_score_jump_gt4"
            continue
        ot = int(p.per.max() >= 3 or r.final != reg)
        b1, b2 = team_box(p1), team_box(p2)
        rec = dict(season=r.season, gid=r.gid, date=r.date, pt=r.pt, F=F, S2=reg - F, reg=reg, final=r.final,
                   ot=ot, ot_pts=r.final - reg, n_ot=int(max(p.per.max() - 2, 0)), D=reg - 2 * F,
                   m1H=abs(int(p1.hs.iloc[-1] - p1.as_.iloc[-1])), m_reg=abs(int(p2.hs.iloc[-1] - p2.as_.iloc[-1])))
        for h, b, pts in (("1", b1, F), ("2", b2, reg - F)):
            for k in ("fga", "fta", "ftm", "oreb", "to", "fouls", "poss"):
                rec[f"{k}{h}"] = b["h"][k] + b["a"][k]
            rec[f"poss_team{h}"] = (b["h"]["poss"] + b["a"]["poss"]) / 2
            rec[f"pts{h}"] = pts
        grecs.append(rec)
        # minute bins (regulation)
        q = p[p.per <= 2].copy()
        inc = q.tot.diff().fillna(q.tot.iloc[0])
        el = (q.per - 1) * 20 + (1200 - q.clk) / 60
        mb = np.clip(np.floor(el).astype(int), 0, 39)
        pts = np.bincount(mb, weights=inc, minlength=40)
        bins.append(dict(season=r.season, gid=r.gid, **{f"b{k}": pts[k] for k in range(40)}))
        # states
        for X in CLOCKS:
            if X == 20:
                S, m, marg, upto = F, 20.0, rec["m1H"], p1
            else:
                cand = p2[p2.clk <= X * 60]
                if cand.empty:
                    continue
                row = cand.iloc[0]
                if row.clk < X * 60 - CFG["clock_tolerance_s"]:
                    states.append(dict(season=r.season, gid=r.gid, X=X, missing=True))
                    continue
                S, m, marg = int(row.tot), row.clk / 60, abs(int(row.hs - row.as_))
                upto = p[(p.per == 1) | ((p.per == 2) & (p.clk >= row.clk))]
            bb = team_box(upto)
            poss = bb["h"]["poss"] + bb["a"]["poss"]
            states.append(dict(season=r.season, gid=r.gid, X=X, missing=False, m=m, S=S, F=F, h2=S - F,
                               margin=marg, mbin=mbin(marg), pace=poss / (40 - m), pt=r.pt,
                               rem=reg - S, ot=ot, ot_pts=r.final - reg))
    return pd.DataFrame(audit), pd.DataFrame(grecs), pd.DataFrame(bins), pd.DataFrame(states)


# --------------------------------------------------------------------------------------------- stats helpers
RNG = np.random.default_rng(SEED)


def boot_mean_ci(x: np.ndarray, n=NBOOT):
    x = np.asarray(x, float)
    idx = RNG.integers(0, len(x), (n, len(x)))
    bm = x[idx].mean(1)
    return float(np.percentile(bm, 2.5)), float(np.percentile(bm, 97.5))


def ols(X: np.ndarray, y: np.ndarray):
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    return beta


def boot_slope(x, y, n=NBOOT):
    x, y = np.asarray(x, float), np.asarray(y, float)
    b = ols(np.c_[np.ones_like(x), x], y)
    idx = RNG.integers(0, len(x), (n, len(x)))
    sl = []
    for ii in idx:
        xx, yy = x[ii], y[ii]
        sl.append(np.cov(xx, yy, bias=True)[0, 1] / xx.var())
    return float(b[0]), float(b[1]), float(np.percentile(sl, 2.5)), float(np.percentile(sl, 97.5))


def dsum(x, label, **kw):
    x = np.asarray(x, float)
    lo, hi = boot_mean_ci(x)
    se = x.std(ddof=1) / math.sqrt(len(x))
    t = (x.mean() - H775) / se
    return dict(group=label, n=len(x), mean=x.mean(), median=float(np.median(x)), sd=x.std(ddof=1),
                ci_lo=lo, ci_hi=hi, t_vs_775=t, **kw)


# --------------------------------------------------------------------------------------------- main
def main():
    OUT.mkdir(parents=True, exist_ok=True)
    g0, G, B, ST = per_game()
    g0.to_csv(OUT / "game_audit.csv", index=False)
    G.to_parquet(OUT / "games.parquet", index=False)
    B.to_parquet(OUT / "minute_bins.parquet", index=False)
    ST.to_parquet(OUT / "states.parquet", index=False)
    R: dict = {"drops": g0.groupby(["season", g0["drop"].fillna("KEPT")]).size().unstack(0).fillna(0).astype(int)
               .to_dict(), "dup_plays_total": int(g0.get("dup_plays", pd.Series(dtype=float)).fillna(0).sum()),
               "pt_coverage": G.groupby("season").pt.apply(lambda s: f"{s.notna().sum()}/{len(s)}").to_dict()}

    # ---------------- 1. paired difference D = S2 - F
    rows = []
    for s in (TRAIN, TEST, "pooled"):
        q = G if s == "pooled" else G[G.season == s]
        rows.append(dsum(q.D, s, season=s, split="all"))
        q = q.copy()
        q["Ft"] = pd.qcut(q.F, 3, labels=["F_low", "F_mid", "F_high"])
        for t, qq in q.groupby("Ft", observed=True):
            rows.append(dsum(qq.D, f"{s}:{t}", season=s, split="F_tercile", F_range=f"{qq.F.min()}-{qq.F.max()}",
                             F_mean=qq.F.mean()))
        if s == TEST:
            qp = q[q.pt.notna()].copy()
            qp["Pt"] = pd.qcut(qp.pt, 3, labels=["PT_low", "PT_mid", "PT_high"])
            for t, qq in qp.groupby("Pt", observed=True):
                rows.append(dsum(qq.D, f"{s}:{t}", season=s, split="PT_tercile",
                                 F_range=f"{qq.pt.min()}-{qq.pt.max()}", F_mean=qq.F.mean()))
    DS = pd.DataFrame(rows)
    DS.to_csv(OUT / "d_summary.csv", index=False)
    R["D_summary"] = DS.round(3).to_dict("records")
    regs = []
    for s in (TRAIN, TEST, "pooled"):
        q = G if s == "pooled" else G[G.season == s]
        a, b, lo, hi = boot_slope(q.F, q.D)
        regs.append(dict(season=s, model="D ~ F", n=len(q), intercept=a, slope=b, slope_lo=lo, slope_hi=hi,
                         D_at_Fmean_minus10=a + b * (q.F.mean() - 10), D_at_Fmean_plus10=a + b * (q.F.mean() + 10)))
        a, b, lo, hi = boot_slope(q.F, q.S2)
        regs.append(dict(season=s, model="S2 ~ F", n=len(q), intercept=a, slope=b, slope_lo=lo, slope_hi=hi))
    qp = G[(G.season == TEST) & G.pt.notna()]
    x = qp.F - qp.pt / 2
    a, b, lo, hi = boot_slope(x, qp.D)
    regs.append(dict(season=TEST, model="D ~ (F - PT/2)", n=len(qp), intercept=a, slope=b, slope_lo=lo, slope_hi=hi))
    Xm = np.c_[np.ones(len(qp)), qp.F, qp.pt]
    beta = ols(Xm, qp.D.values)
    regs.append(dict(season=TEST, model="D ~ F + PT", n=len(qp), intercept=beta[0], slope=beta[1], slope_pt=beta[2]))
    a, b, lo, hi = boot_slope(qp.pt / 2, qp.D)
    regs.append(dict(season=TEST, model="D ~ PT/2", n=len(qp), intercept=a, slope=b, slope_lo=lo, slope_hi=hi))
    REG = pd.DataFrame(regs)
    REG.to_csv(OUT / "d_regressions.csv", index=False)
    R["D_regressions"] = REG.round(3).to_dict("records")

    # ---------------- 2. halves: pace / efficiency / FT
    H = []
    for s in (TRAIN, TEST, "pooled"):
        q = G if s == "pooled" else G[G.season == s]
        N1, N2 = q.poss1, q.poss2
        e1, e2 = q.pts1 / N1, q.pts2 / N2
        d_pace = (N2 - N1) * (e1 + e2) / 2
        d_eff = (e2 - e1) * (N1 + N2) / 2
        ft_d = q.ftm2 - q.ftm1
        H.append(dict(season=s, n=len(q), pts1=q.pts1.mean(), pts2=q.pts2.mean(), D=q.D.mean(),
                      poss_team1=q.poss_team1.mean(), poss_team2=q.poss_team2.mean(),
                      pace1_poss_per_min=(N1 / 20).mean(), pace2_poss_per_min=(N2 / 20).mean(),
                      ppp1=(q.pts1.sum() / N1.sum()), ppp2=(q.pts2.sum() / N2.sum()),
                      rate1_pts_per_min=(q.pts1 / 20).mean(), rate2_pts_per_min=(q.pts2 / 20).mean(),
                      fta1=q.fta1.mean(), fta2=q.fta2.mean(), ftm1=q.ftm1.mean(), ftm2=q.ftm2.mean(),
                      fouls1=q.fouls1.mean(), fouls2=q.fouls2.mean(), to1=q.to1.mean(), to2=q.to2.mean(),
                      fga1=q.fga1.mean(), fga2=q.fga2.mean(), oreb1=q.oreb1.mean(), oreb2=q.oreb2.mean(),
                      D_pace_part=d_pace.mean(), D_eff_part=d_eff.mean(), D_check=(d_pace + d_eff).mean(),
                      D_FT_pts=ft_d.mean(), D_nonFT_pts=(q.D - ft_d).mean(),
                      D_FT_ci=boot_mean_ci(ft_d), D_nonFT_ci=boot_mean_ci(q.D - ft_d),
                      d_poss_ci=boot_mean_ci(N2 - N1)))
    HV = pd.DataFrame(H)
    HV.to_csv(OUT / "halves.csv", index=False)
    R["halves"] = HV.round(3).to_dict("records")

    # ---------------- 3. clock curve and remaining regulation points by margin
    bcols = [f"b{k}" for k in range(40)]
    curve = B.groupby("season")[bcols].mean().T
    curve["pooled"] = B[bcols].mean().values
    curve.index = [f"min_{k + 1:02d}" for k in range(40)]
    curve.to_csv(OUT / "minute_curve.csv")
    R["minute_curve_pooled"] = [round(v, 3) for v in B[bcols].mean().values]
    S = ST[~ST.missing].copy()
    R["state_coverage"] = ST.groupby(["season", "X"]).missing.agg(["size", "sum"]).reset_index() \
        .rename(columns={"sum": "missing"}).to_dict("records")
    S["rem_rate"] = S.rem / S.m
    S = S.merge(G[["gid", "pts2"]], on="gid")
    rr = []
    for X in CLOCKS:
        for scope in (TRAIN, TEST, "pooled"):
            q = S[S.X == X] if scope == "pooled" else S[(S.X == X) & (S.season == scope)]
            for lab in ["ALL"] + MBIN_LABELS:
                qq = q if lab == "ALL" else q[q.mbin == lab]
                if len(qq) == 0:
                    continue
                r = dict(X=X, scope=scope, mbin=lab, n=len(qq), rem_mean=qq.rem.mean(), rem_sd=qq.rem.std(),
                         rate_rem_per_min=(qq.rem / qq.m).mean(), rate_2H_game=(qq.pts2 / 20).mean(),
                         rate_ratio=((qq.rem / qq.m).mean() / (qq.pts2 / 20).mean()),
                         m_mean=qq.m.mean())
                qpt = qq[qq.pt.notna()]
                if len(qpt):
                    r.update(n_pt=len(qpt), rem_share_pt=(qpt.rem / qpt.pt).mean(),
                             uniform_share=(qpt.m / 40).mean())
                rr.append(r)
    RM = pd.DataFrame(rr)
    RM.to_csv(OUT / "remaining_by_margin.csv", index=False)
    R["remaining_pooled"] = RM[RM.scope == "pooled"].round(3).to_dict("records")

    # ---------------- 4. P(OT | margin, minutes remaining)
    po = []
    for X in [16, 12, 8, 4, 2]:
        q = S[S.X == X]
        for lab in ["0"] + MBIN_LABELS:
            qq = q[q.margin == 0] if lab == "0" else q[q.mbin == lab]
            n, k = len(qq), int(qq.ot.sum())
            if n == 0:
                continue
            p = k / n
            z = 1.96
            den = 1 + z * z / n
            c = (p + z * z / (2 * n)) / den
            h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
            po.append(dict(X=X, mbin=lab, n=n, n_ot=k, p_ot=p, wilson_lo=c - h, wilson_hi=c + h))
    PO = pd.DataFrame(po)
    PO.to_csv(OUT / "p_ot.csv", index=False)
    R["p_ot"] = PO.round(4).to_dict("records")
    otg = G[G.ot == 1]
    R["ot"] = dict(n_games=len(G), n_ot=len(otg), rate=len(otg) / len(G), mean_ot_pts=otg.ot_pts.mean(),
                   mean_pts_per_ot_period=otg.ot_pts.sum() / otg.n_ot.sum(), n_multi_ot=int((otg.n_ot > 1).sum()),
                   by_season=G.groupby("season").ot.mean().round(4).to_dict())

    # ---------------- 5. forecasts (fit on TRAIN, score on TEST)
    Gtr = G[G.season == TRAIN]
    u_tr = Gtr.D.mean()
    btr = B[B.season == TRAIN][bcols].mean().values
    h2 = btr[20:]  # minutes 21..40 of regulation = 2H

    def w2(m):  # share of 2H regulation points scored after 2H clock m (minutes remaining), TRAIN curve
        m = np.asarray(m, float)
        full = np.floor(m).astype(int)
        frac = m - full
        cum_after = np.array([h2[20 - k:].sum() for k in range(21)])  # points in last k minutes
        nxt = np.array([h2[20 - min(k + 1, 20):].sum() for k in range(21)])
        return (cum_after[full] + frac * (nxt[full] - cum_after[full])) / h2.sum()

    feats = ["S", "F", "pace", "h2", "margin", "m"]
    S["A"] = S.m * S.S / (40 - S.m)
    S["C"] = (S.F + H775) * S.m / 20
    S["Cp"] = (S.F + u_tr) * S.m / 20
    S["Cpp"] = (S.F + u_tr) * w2(S.m)
    S["E"] = np.nan
    S["E_PT"] = np.nan
    S["B_PT"] = np.nan
    coefs = {}
    for X in CLOCKS:
        tr = S[(S.X == X) & (S.season == TRAIN)]
        Xtr = np.c_[np.ones(len(tr)), tr[feats].values]
        beta = ols(Xtr, tr.rem.values)
        coefs[X] = dict(zip(["const"] + feats, np.round(beta, 4)))
        ix = S.X == X
        S.loc[ix, "E"] = np.c_[np.ones(ix.sum()), S.loc[ix, feats].values] @ beta
        # EXPLORATORY: pregame-total variants, 5-fold chronological cross-fit inside TEST (PT absent in TRAIN)
        te = S[ix & (S.season == TEST) & S.pt.notna()].merge(G[["gid", "date"]], on="gid").sort_values("date")
        folds = np.array_split(np.arange(len(te)), 5)
        fpt = feats + ["pt"]
        for f in folds:
            trn = te.drop(te.index[f])
            b2 = ols(np.c_[np.ones(len(trn)), trn[fpt].values], trn.rem.values)
            sub = te.iloc[f]
            pred = np.c_[np.ones(len(sub)), sub[fpt].values] @ b2
            share = (trn.rem / trn.pt).mean()
            S.loc[S.gid.isin(sub.gid) & ix, "E_PT"] = pred
            S.loc[S.gid.isin(sub.gid) & ix, "B_PT"] = sub.pt.values * share
    R["E_coefs_train"] = coefs
    R["u_train"] = u_tr
    R["w2_train"] = {X: round(float(w2(X)), 4) for X in CLOCKS}
    S.to_parquet(OUT / "states_forecasts.parquet", index=False)

    meth = ["A", "C", "Cp", "Cpp", "E", "E_PT", "B_PT"]
    fm = []
    for X in CLOCKS:
        te = S[(S.X == X) & (S.season == TEST)]
        tept = te[te.pt.notna()]
        aeC = (te.rem - te.C).abs().values
        for mth in meth:
            q = tept if mth in ("E_PT", "B_PT") else te
            res = (q.rem - q[mth]).values
            ae = np.abs(res)
            r = dict(X=X, method=mth, n=len(q), MAE=ae.mean(), RMSE=math.sqrt((res ** 2).mean()),
                     bias_actual_minus_fc=res.mean(), resid_sd=res.std(ddof=1))
            if mth != "C":
                base = np.abs(q.rem - q.C).values
                dd = ae - base
                lo, hi = boot_mean_ci(dd)
                r.update(dMAE_vs_C=dd.mean(), dMAE_lo=lo, dMAE_hi=hi)
            fm.append(r)
    FM = pd.DataFrame(fm)
    FM.to_csv(OUT / "forecast_metrics.csv", index=False)
    R["forecast_metrics"] = FM.round(3).to_dict("records")

    # ---------------- 6. residual table (pooled TRAIN+TEST)
    rt = []
    for X in CLOCKS:
        for mth in ("E", "Cpp"):
            for lab in ["ALL"] + MBIN_LABELS:
                q = S[S.X == X] if lab == "ALL" else S[(S.X == X) & (S.mbin == lab)]
                res = (q.rem - q[mth]).values
                if len(res) < 2:
                    continue
                r = dict(X=X, method=mth, mbin=lab, n=len(res), n_train=int((q.season == TRAIN).sum()),
                         n_test=int((q.season == TEST).sum()), mean=res.mean(), sd=res.std(ddof=1))
                for qq, v in zip(QS, np.quantile(res, QS)):
                    r[f"q{int(qq * 100):02d}"] = v
                rt.append(r)
    RT = pd.DataFrame(rt)
    RT.to_csv(OUT / "residual_table.csv", index=False)
    R["residual_table_note"] = ("pooled TRAIN+TEST; E and C'' fitted on TRAIN, so TRAIN residuals are in-sample "
                                "(E: OLS per clock) and TEST residuals out-of-sample")
    json.dump(R, open(OUT / "results.json", "w"), indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    print(json.dumps({k: R[k] for k in ("drops", "pt_coverage", "ot", "u_train", "w2_train")}, indent=1, default=str))
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    print(DS.round(2).to_string())
    print(REG.round(3).to_string())
    print(HV.round(3).T.to_string())
    print(RM[RM.scope == "pooled"].round(2).to_string())
    print(PO.round(3).to_string())
    print(FM.round(2).to_string())
    print(RT[RT.mbin == "ALL"].round(2).to_string())


if __name__ == "__main__":
    main()
