"""Frozen analysis (PROTOCOL.md §7-9). Fits on DEV only, scores EVAL once. Writes results/*.csv + results/RESULTS.md.

  uv run --with pandas --with numpy --with pyarrow --with scipy --with scikit-learn --with duckdb python analysis.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit, logit
from sklearn.linear_model import LinearRegression, LogisticRegression

HERE = Path(__file__).parent
CFG = json.loads((HERE / "config_frozen.json").read_text())
P = Path.home() / "MomentoArchive/ncaab/h2pace/panel"
R = HERE / "results"
NS = 1_000_000_000
RNG = np.random.default_rng(CFG["bootstrap"]["seed"])
NB = CFG["bootstrap"]["n"]
MD = []


def md(s=""):
    MD.append(s)


def tbl(df: pd.DataFrame, name: str, floatfmt=3):
    df.to_csv(R / f"{name}.csv", index=False)
    md(f"\n**{name}**\n")
    md(df.round(floatfmt).to_markdown(index=False))


def boot(df: pd.DataFrame, fn, unit="espn_id") -> tuple[float, float, float]:
    """Point estimate and game-clustered 95% CI of fn(df)."""
    df = df.reset_index(drop=True)
    est = fn(df)
    pos = [np.asarray(v) for v in df.groupby(unit).indices.values()]
    vals = []
    for _ in range(NB):
        s = RNG.integers(0, len(pos), len(pos))
        vals.append(fn(df.iloc[np.concatenate([pos[i] for i in s])]))
    lo, hi = np.nanpercentile(vals, [2.5, 97.5])
    return est, lo, hi


def fee(p, rate, contracts=100):
    """Kalshi fee per contract ($) for one order of `contracts` at price p: ceil to the cent per order."""
    return np.ceil(rate * contracts * p * (1 - p) * 100 - 1e-9) / 100 / contracts


def ll(y, p):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def brier(y, p):
    return float(np.mean((p - y) ** 2))


# ------------------------------------------------------------------ load
def load():
    g = pd.read_parquet(P / "games.parquet")
    meta = pd.read_parquet(P / "meta.parquet") if (P / "meta.parquet").exists() else None
    if meta is not None:
        g = g.merge(meta.drop(columns=["sched_date"]), on="espn_id", how="left")
    s = pd.read_parquet(P / "states.parquet")
    lad = pd.read_parquet(P / "ladder.parquet")
    if "--dev-only" in sys.argv:   # debugging pass: EVAL rows never loaded
        g, s, lad = g[g.split == "DEV"].copy(), s[s.split == "DEV"].copy(), lad[lad.split == "DEV"].copy()
        # inner chronological fold inside DEV: fit <= 2026-11-12, score 2026-11-13..17 (labelled EVAL in tables)
        late = set(g[g.sched_date >= "2026-11-13"].espn_id)
        for df in (g, s, lad):
            df.loc[df.espn_id.isin(late), "split"] = "EVAL"
    return g, s, lad


def coverage(g, s, lad):
    rows = []
    for sp in ("DEV", "EVAL"):
        gg = g[g.split == sp]
        ok = gg[gg.has_plays.fillna(False) & gg.has_scoreboard.fillna(False) & gg.settled.fillna(False)]
        comp = ok[ok.plays_complete.fillna(False)]
        ss = s[(s.split == sp) & (s.panel == "PRIMARY") & s.espn_id.isin(comp.espn_id)]
        lp = lad[(lad.split == sp) & (lad.panel == "PRIMARY") & lad.primary_strike & lad.espn_id.isin(comp.espn_id)]
        rows.append({"split": sp, "catalog_games": len(gg), "with_feed_and_settled": len(ok),
                     "plays_complete": len(comp), "primary_state_ok": int(ss.missing.isna().sum()),
                     "primary_clock_gap": int((ss.missing == "CLOCK_GAP").sum()),
                     "primary_no_state": int((ss.missing == "NO_STATE").sum()),
                     "primary_with_valid_quote": lp.espn_id.nunique(),
                     "primary_with_taker_quote": lp[lp.no_ask_taker.notna()].espn_id.nunique(),
                     "pregame_total_known": int(comp.pre_total.notna().sum()),
                     "neutral": int(comp.get("neutral", pd.Series(dtype=bool)).fillna(False).sum()),
                     "d1_both": int(comp.get("d1_both", pd.Series(dtype=bool)).fillna(False).sum())})
    tbl(pd.DataFrame(rows), "T0_coverage")


# ------------------------------------------------------------------ forecasts
def build_rows(g, s):
    """Every non-missing 2H state with its labels and DEV-independent raw inputs."""
    gg = g[g.plays_complete.fillna(False) & g.settled.fillna(False)]
    x = s[s.missing.isna()].merge(gg[["espn_id", "F", "S2", "reg_total", "final_total", "ot", "ot_points",
                                      "pre_total", "pre_home_margin", "sched_date", "neutral", "d1_both",
                                      "conf_game"]], on="espn_id")
    x = x[x.clock_s <= 1200].copy()
    x["rem_reg"] = x.reg_total - x.S
    x["rem_all"] = x.final_total - x.S
    x["elapsed"] = 40 - x.m
    x["poss"] = x[["h_poss", "a_poss"]].sum(axis=1) / 2          # possessions per team so far
    x["pace_obs"] = x.poss / x.elapsed                            # possessions per team per minute
    x["ppp_obs"] = x.S / (2 * x.poss).replace(0, np.nan)          # points per possession (both teams)
    x["r_obs"] = x.S / x.elapsed
    x["abs_margin"] = x.margin.abs()
    x["three_rate"] = (x.h_3pa + x.a_3pa) / (2 * x.poss).replace(0, np.nan)
    x["three_share"] = (x.h_3pa + x.a_3pa) / (x.h_fga + x.a_fga).replace(0, np.nan)
    x["three_pct"] = (x.h_3pm + x.a_3pm) / (x.h_3pa + x.a_3pa).replace(0, np.nan)
    x["ft_rate"] = (x.h_fta + x.a_fta) / (x.h_fga + x.a_fga).replace(0, np.nan)
    # bonus: the offense is in the bonus when the DEFENSE has >= 7 team fouls this half (10 = double bonus)
    x["home_off_bonus"] = np.select([x.a_fouls_half >= 10, x.a_fouls_half >= 7], [2, 1], 0)
    x["away_off_bonus"] = np.select([x.h_fouls_half >= 10, x.h_fouls_half >= 7], [2, 1], 0)
    x["bonus_any"] = (x.home_off_bonus + x.away_off_bonus)
    x["fouls_to_bonus_min"] = np.minimum((7 - x.h_fouls_half).clip(lower=0), (7 - x.a_fouls_half).clip(lower=0))
    x["closeness"] = x.abs_margin / np.sqrt(x.m.clip(lower=0.25))
    x["pre_imp_r"] = x.pre_total / 40
    x["pre_ok"] = x.pre_total.notna()
    return x


def fit_forecasts(x):
    """Return a function adding forecast columns, fitted on DEV rows only."""
    dev = x[(x.split == "DEV") & x.pre_ok]
    lg_pace = float((dev.poss / dev.elapsed).median())
    lg_ppp = float(dev.ppp_obs.median())
    # C' uplift and C'' 2H clock curve (share of 2H points still to come after clock m), DEV games
    gdev = dev.drop_duplicates("espn_id")
    uplift = float((gdev.S2 - gdev.F).mean())
    curve = dev.assign(share=(dev.reg_total - dev.S) / dev.S2).groupby("clock_s").share.mean()
    w_pre = dev.assign(w=dev.rem_reg / dev.pre_total).groupby("clock_s").w.mean()
    clocks = np.array(sorted(set(curve.index)))

    def interp(series, c):
        k = np.array(series.index, float); v = series.to_numpy()
        o = np.argsort(k)
        return np.interp(c, k[o], v[o])

    # OT: P(OT) by |margin| bin x clock bin, mean OT points (DEV)
    dev = dev.assign(mb=pd.cut(dev.abs_margin, [-1, 3, 7, 10, 15, 99]), cb=pd.cut(dev.clock_s, [-1, 300, 600, 900, 1201]))
    pot = dev.groupby(["mb", "cb"], observed=False).ot.mean()
    ot_pts = float(dev.drop_duplicates("espn_id").query("ot == True").ot_points.mean())

    # D: possession model, OLS without intercept on DEV, per clock bucket (late fouling absorbed by margin terms)
    def dfeat(z):
        m = z.m
        return pd.DataFrame({
            "pace_term": m * z.pace_obs * 2 * lg_ppp,            # observed pace at league efficiency
            "eff_term": m * lg_pace * 2 * z.ppp_obs.fillna(lg_ppp),  # league pace at observed efficiency
            "pre_term": m * z.pre_total / 40,                     # pregame expectation
            "close_late": m * (z.abs_margin <= 5) * (z.m <= 5),  # close + late (fouling / FT)
            "ft_term": m * z.ft_rate.fillna(0),
            "bonus_term": z.bonus_any * np.minimum(z.m, 8)}, index=z.index)

    dmods = {}
    for cb in ("early", "late"):
        d = dev[(dev.m > 8) if cb == "early" else (dev.m <= 8)].dropna(subset=["ppp_obs", "pace_obs"])
        dmods[cb] = LinearRegression(fit_intercept=True).fit(dfeat(d), d.rem_reg)
    resid = {}

    def apply(z):
        z = z.copy()
        m = z.m
        z["f_A"] = m * z.r_obs
        z["f_B"] = interp(w_pre, z.clock_s) * z.pre_total
        z["f_C"] = np.where(z.clock_s <= 1200, (z.F + CFG["h775_uplift"]) * m / 20, np.nan)
        z["f_C1"] = (z.F + uplift) * m / 20
        z["f_C2"] = (z.F + uplift) * interp(curve, z.clock_s)
        ok = z.ppp_obs.notna() & z.pace_obs.notna() & z.pre_ok
        z["f_D"] = np.nan
        for cb, mod in dmods.items():
            sel = ok & ((z.m > 8) if cb == "early" else (z.m <= 8))
            if sel.any():
                z.loc[sel, "f_D"] = mod.predict(dfeat(z[sel]))
        mb = pd.cut(z.abs_margin, [-1, 3, 7, 10, 15, 99]); cbb = pd.cut(z.clock_s, [-1, 300, 600, 900, 1201])
        z["p_ot"] = [pot.get((a, b), np.nan) for a, b in zip(mb, cbb)]
        z["e_ot"] = z.p_ot.fillna(0) * ot_pts
        return z

    params = {"lg_pace": lg_pace, "lg_ppp": lg_ppp, "uplift_dev": uplift, "ot_points_mean": ot_pts,
              "D_coef": {k: dict(zip(list(dfeat(dev.head(1)).columns), map(float, v.coef_))) | {"icpt": float(v.intercept_)}
                         for k, v in dmods.items()}}
    z = apply(dev)
    for c in ("f_A", "f_B", "f_C", "f_C1", "f_C2", "f_D"):
        e = (z.rem_reg - z[c])
        resid[c] = z.assign(e=e).groupby("clock_s").e.agg(["std"])["std"]
    sd_curve = resid["f_D"]

    def apply_full(zz):
        zz = apply(zz)
        zz["sd_D"] = interp(sd_curve.dropna(), zz.clock_s)
        # empirical DEV residual pool for p_under, by nearest DEV clock bucket
        return zz

    pool = z.assign(e=z.rem_reg - z.f_D).dropna(subset=["e"])[["clock_s", "e"]]
    return apply_full, params, pool


def p_under_emp(z, pool):
    """P(remaining regulation + OT points <= H - 1): DEV residuals of D within +-120 s of clock, OT mixed in."""
    cache = {}
    pc, pe = pool.clock_s.to_numpy(), pool.e.to_numpy()

    def es(c):
        k = int(c // 30)
        if k not in cache:
            cache[k] = np.sort(pe[np.abs(pc - (k * 30 + 15)) <= 120])
        return cache[k]

    out = []
    for f, c, H, pot in zip(z.f_D.to_numpy(), z.clock_s.to_numpy(), z.H.to_numpy(), z.p_ot.to_numpy()):
        if np.isnan(f):
            out.append(np.nan); continue
        e = es(c)
        if len(e) < 30:
            out.append(np.nan); continue
        need = H - 1 - f                       # under wins if total remaining <= H - 1
        pot = 0.0 if np.isnan(pot) else pot
        p_reg = np.searchsorted(e, need, side="right") / len(e)
        p_ot = np.searchsorted(e, need - 18, side="right") / len(e)
        out.append(float((1 - pot) * p_reg + pot * p_ot))
    return np.array(out)


# ------------------------------------------------------------------ main
def main():
    R.mkdir(exist_ok=True)
    g, s, lad = load()
    md("# NCAAB second-half pace study: results (generated by analysis.py)\n")
    md(f"Freeze: {(HERE / 'FREEZE.sha256').read_text().strip()}\n")
    coverage(g, s, lad)
    x = build_rows(g, s)
    apply, params, pool = fit_forecasts(x)
    (R / "params_dev.json").write_text(json.dumps(params, indent=1))
    x = apply(x)

    # ---- H775 test on 2026-27 DEV games (scoring only), EVAL reported after
    gg = x.drop_duplicates("espn_id")
    rows = []
    for sp in ("DEV", "EVAL"):
        d = gg[gg.split == sp].assign(D=lambda t: t.S2 - t.F)
        est, lo, hi = boot(d, lambda t: t.D.mean())
        rows.append({"split": sp, "games": len(d), "mean_D": est, "ci_lo": lo, "ci_hi": hi, "median_D": d.D.median(),
                     "sd_D": d.D.std(), "p_two_sided_vs_7.75": float(np.mean(np.abs(
                         RNG.choice(d.D - d.D.mean() + 7.75, (NB, len(d))).mean(1) - 7.75) >= abs(est - 7.75)))})
        for lab, sub in d.groupby(pd.qcut(d.F, 3, labels=["low F", "mid F", "high F"]), observed=True):
            rows.append({"split": f"{sp} {lab}", "games": len(sub), "mean_D": sub.D.mean(), "median_D": sub.D.median(),
                         "sd_D": sub.D.std()})
        if d.pre_total.notna().sum() > 30:
            for lab, sub in d[d.pre_ok].groupby(pd.qcut(d[d.pre_ok].pre_total, 3, labels=["low pre", "mid pre", "high pre"]), observed=True):
                rows.append({"split": f"{sp} {lab}", "games": len(sub), "mean_D": sub.D.mean(), "median_D": sub.D.median(),
                             "sd_D": sub.D.std()})
    tbl(pd.DataFrame(rows), "T1a_h775_paired_difference")

    # ---- Headline 1: forecast accuracy of remaining regulation points
    rows = []
    for sp in ("DEV", "EVAL"):
        for pn in ("HALF", "PRIMARY", "C12", "C8", "C4"):
            z = x[(x.split == sp) & (x.panel == pn) & x.f_D.notna()]
            if not len(z):
                continue
            r = {"split": sp, "panel": pn, "games": z.espn_id.nunique()}
            for c, lab in (("f_A", "A_straight"), ("f_B", "B_pregame"), ("f_C", "C_h775"), ("f_C1", "C1_dev_uplift"),
                           ("f_C2", "C2_curve"), ("f_D", "D_possession")):
                r[f"MAE_{lab}"] = float((z.rem_reg - z[c]).abs().mean())
                r[f"bias_{lab}"] = float((z.rem_reg - z[c]).mean())
            if sp == "EVAL":
                est, lo, hi = boot(z, lambda t: (t.rem_reg - t.f_D).abs().mean() - (t.rem_reg - t.f_C).abs().mean())
                r.update(dMAE_D_minus_C=est, dMAE_lo=lo, dMAE_hi=hi)
            rows.append(r)
    tbl(pd.DataFrame(rows), "H1_remaining_points_forecasts", 2)

    # ---- join ladder rows
    L = lad.merge(x[["espn_id", "panel", "t_dec", "f_A", "f_B", "f_C", "f_C2", "f_D", "sd_D", "p_ot", "e_ot", "margin",
                     "abs_margin", "clock_s", "pace_obs", "ppp_obs", "three_rate", "three_share", "three_pct", "ft_rate",
                     "bonus_any", "fouls_to_bonus_min", "closeness", "pre_total", "pre_home_margin", "rem_reg",
                     "rem_all", "ot", "neutral", "d1_both", "sched_date", "F", "plays_score_lag", "poss"]],
                  on=["espn_id", "panel", "t_dec"], how="inner")
    L["adjusted_gap"] = L.H - L.f_D - L.e_ot
    L["z"] = L.adjusted_gap / L.sd_D
    L["p_under_mkt"] = 1 - L.mid
    L["p_under_model"] = p_under_emp(L, pool)
    L["y"] = L.under.astype(int)
    L.to_parquet(P / "ladder_scored.parquet")

    # ---- raw acceleration alone (primary panel)
    prim = L[(L.panel == "PRIMARY") & L.primary_strike]
    rows = []
    for sp in ("DEV", "EVAL"):
        d = prim[prim.split == sp]
        for lab, sub in d.groupby(pd.cut(d.raw_accel, [-9, 0, 0.15, 0.30, 0.50, 9]), observed=True):
            rows.append({"split": sp, "raw_accel_bin": str(lab), "games": len(sub), "under_rate": sub.y.mean(),
                         "mkt_p_under": sub.p_under_mkt.mean(), "model_p_under": sub.p_under_model.mean(),
                         "mean_adjusted_gap": sub.adjusted_gap.mean(), "mean_z": sub.z.mean()})
    tbl(pd.DataFrame(rows), "T2_raw_acceleration_bins")

    # ---- P2 / Headline 2: market increment, DEV-fit, EVAL-scored (primary panel, one row per game)
    def X(df, feats):
        cols = [logit(df.p_under_mkt.clip(0.01, 0.99))] + [df[f] for f in feats]
        return np.column_stack(cols)

    fams = {"market_only": [], "adjusted_gap_z": ["z"],
            "pace_eff": ["z", "pace_obs", "ppp_obs"],
            "three": ["z", "three_rate", "three_share", "three_pct"],
            "closeness": ["z", "abs_margin", "closeness"],
            "bonus_ft": ["z", "bonus_any", "fouls_to_bonus_min", "ft_rate"],
            "all": ["z", "pace_obs", "ppp_obs", "three_rate", "three_pct", "abs_margin", "closeness", "bonus_any", "ft_rate"]}
    rows = []
    for pn in ("PRIMARY", "ALL_PANELS"):
        base = L[L.primary_strike] if pn == "ALL_PANELS" else prim
        base = base.dropna(subset=["z", "pace_obs", "ppp_obs", "three_rate", "three_share", "three_pct", "ft_rate"])
        dv, ev = base[base.split == "DEV"], base[base.split == "EVAL"]
        if len(ev) < 20:
            continue
        plat = LogisticRegression(C=1e6).fit(X(dv, []), dv.y)
        p_cal = plat.predict_proba(X(ev, []))[:, 1]
        ll_raw, ll_cal = ll(ev.y, ev.p_under_mkt), ll(ev.y, p_cal)
        for fam, feats in fams.items():
            mod = LogisticRegression(C=1.0, max_iter=2000).fit(X(dv, feats), dv.y)
            pe = mod.predict_proba(X(ev, feats))[:, 1]
            e2 = ev.assign(pe=pe, pc=p_cal)
            est, lo, hi = boot(e2, lambda t: ll(t.y, t.pc) - ll(t.y, t.pe))
            rows.append({"panel": pn, "family": fam, "eval_rows": len(ev), "eval_games": ev.espn_id.nunique(),
                         "LL_raw_mkt": ll_raw, "LL_cal_mkt": ll_cal, "LL_model": ll(ev.y, pe),
                         "dLL_vs_cal_mkt": est, "dLL_lo": lo, "dLL_hi": hi,
                         "Brier_cal_mkt": brier(ev.y, p_cal), "Brier_model": brier(ev.y, pe),
                         "coef_z": float(mod.coef_[0][1]) if feats else np.nan})
    tbl(pd.DataFrame(rows), "H2_market_increment", 4)

    # ---- descriptive: does z predict outcome after market? binned residual (DEV + EVAL)
    rows = []
    for sp in ("DEV", "EVAL"):
        d = prim[(prim.split == sp)].dropna(subset=["z"])
        for lab, sub in d.groupby(pd.cut(d.z, [-9, -1, -0.5, 0, 0.5, 1, 9]), observed=True):
            rows.append({"split": sp, "z_bin": str(lab), "games": len(sub), "under_rate": sub.y.mean(),
                         "mkt_p_under": sub.p_under_mkt.mean(), "excess": sub.y.mean() - sub.p_under_mkt.mean()})
    tbl(pd.DataFrame(rows), "T3_z_bins_vs_market")

    # ---- Headline 3: economics (rule U1 and full-ladder benchmark)
    def econ(df, label):
        out = []
        d = df.copy()
        d["pt"] = d.no_ask_taker
        d["net_taker_c"] = 100 * (d.y - d.pt - fee(d.pt, CFG["fees"]["taker"]))
        d["pm"] = d.no_bid_maker
        d["net_maker_bench_c"] = 100 * (d.y - d.pm - fee(d.pm, CFG["fees"]["maker"]))
        for sp in ("DEV", "EVAL"):
            e = d[(d.split == sp)]
            et = e.dropna(subset=["pt"])
            if not len(et):
                continue
            est, lo, hi = boot(et, lambda t: t.net_taker_c.mean())
            pg = et.groupby("espn_id").net_taker_c.mean()
            bs = [RNG.choice(pg.to_numpy(), len(pg)).mean() for _ in range(NB)]
            out.append({"rule": label, "split": sp, "rows": len(et), "games": et.espn_id.nunique(),
                        "taker_net_c": est, "lo": lo, "hi": hi, "per_game_net_c": pg.mean(),
                        "P(net>=+1.25c)": float(np.mean(np.array(bs) >= CFG["target_net_c"])),
                        "maker_price_bench_net_c": e.net_maker_bench_c.mean(),
                        "under_rate": et.y.mean(), "avg_entry": et.pt.mean()})
        return out

    rows = []
    u1 = prim[(prim.z >= CFG["rule_U1"]["z_min"]) & (prim.raw_accel >= CFG["rule_U1"]["raw_accel_min"])]
    rows += econ(u1, "U1 (z>=1 & accel>=30%) primary")
    rows += econ(prim, "all primary (benchmark)")
    rows += econ(prim[prim.raw_accel >= 0.30], "raw_accel>=30% only")
    rows += econ(prim[prim.raw_accel >= 0.50], "raw_accel>=50% only")
    lad_all = L[(L.panel == "PRIMARY") & (L.mid.between(*CFG["ladder_mid_range"]))]
    rows += econ(lad_all[lad_all.z >= 1], "full ladder z>=1 (game-clustered)")
    tbl(pd.DataFrame(rows), "H3_economics", 3)

    # ---- closeness: does a current 11+ lead later shrink to <= 10? (retrospective mechanism check; sampled at
    #      later panel/TV-timeout states plus the final margin, so it undercounts brief dips)
    rows = []
    allst = x.sort_values("t_dec")
    fm = x.drop_duplicates("espn_id").set_index("espn_id").final_total  # placeholder to keep index
    gfin = g.set_index("espn_id").final_margin
    for sp in ("DEV", "EVAL"):
        for pn in ("PRIMARY", "C12", "C8", "C4"):
            d = x[(x.panel == pn) & (x.split == sp) & (x.abs_margin >= 11)]
            shrink, under = [], []
            for r in d.itertuples():
                later = allst[(allst.espn_id == r.espn_id) & (allst.t_dec > r.t_dec)].abs_margin.tolist()
                fmv = gfin.get(r.espn_id)
                later += [abs(fmv)] if fmv is not None and not pd.isna(fmv) else []
                shrink.append(min(later) <= 10 if later else np.nan)
            lp = prim if pn == "PRIMARY" else L[(L.panel == pn) & L.primary_strike]
            u = lp[lp.espn_id.isin(d.espn_id)]
            rows.append({"split": sp, "panel": pn, "states_11plus": len(d), "share_later_le10": np.nanmean(shrink) if shrink else np.nan,
                         "under_rate_primary_strike": u.y.mean(), "mkt_p_under": u.p_under_mkt.mean(),
                         "taker_net_c": float(np.mean(100 * (u.y - u.no_ask_taker - fee(u.no_ask_taker, CFG["fees"]["taker"])))) if len(u) else np.nan})
    tbl(pd.DataFrame(rows), "T4_lead11")

    # ---- late-game: remaining points by margin bin at C8/C4 (DEV+EVAL pooled? DEV only)
    rows = []
    for pn in ("PRIMARY", "C8", "C4"):
        d = x[(x.panel == pn) & (x.split == "DEV")]
        for lab, sub in d.groupby(pd.cut(d.abs_margin, [-1, 3, 7, 10, 15, 99]), observed=True):
            rows.append({"panel": pn, "abs_margin": str(lab), "games": len(sub), "rem_reg_mean": sub.rem_reg.mean(),
                         "rem_reg_p50": sub.rem_reg.median(), "rem_reg_p90": sub.rem_reg.quantile(.9),
                         "straight_line_mean": sub.f_A.mean(),
                         "ot_rate": sub.ot.mean(), "rate_per_min": (sub.rem_reg / sub.m).mean(),
                         "obs_rate_per_min": sub.r_obs.mean()})
    tbl(pd.DataFrame(rows), "T5_late_game_remaining_points")

    if "--dev-only" in sys.argv:
        (R / "RESULTS_DEV_DEBUG.md").write_text("\n".join(MD)); print("\n".join(MD)); return
    (R / "RESULTS.md").write_text("\n".join(MD))
    print("\n".join(MD))


if __name__ == "__main__":
    sys.exit(main())
