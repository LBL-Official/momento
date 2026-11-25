"""Next test, steps 2-4: P(remaining points incl. OT <= H-1) at the first 2H media timeout.

Baseline   : pregame total, |pregame spread|, score, clock, |margin|
Challenger : baseline + 1H possession rate, early-2H possession rate, and efficiency entered separately
             (1H points per possession, 2H points per possession so far, 3-point luck, FTA rate)
Both are OLS for remaining points; the probability for strike K is the empirical CDF of training residuals at
H - 1 - prediction. Expanding chronological folds over Nov 2-23 (fit on earlier dates only).

Selection (fixed before scoring; see PROTOCOL_MTO.md): per game, among strikes with NO bid in [0.25, 0.60],
take the strike with the largest edge = P_under(model) - NO bid - maker fee; trade it if edge >= 0.03.

  nice -n 10 uv run --with pandas --with numpy --with pyarrow --with scikit-learn --with tabulate python mto/mto_models.py [--freeze]
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression

ROOT = Path.home() / "MomentoArchive/ncaab/h2pace/mto"
HERE = Path(__file__).resolve().parent
RNG = np.random.default_rng(20261125)
BASE = ["pre_total", "abs_pre_margin", "S", "m", "abs_margin"]
CHAL = BASE + ["pace40_1h", "pace_2h_rate", "ppp_1h", "ppp_2h", "3p_luck_pts", "fta_rate"]
EDGE_MIN, BAND = 0.03, (0.25, 0.60)


def fee_pc(p, n=100):
    return math.ceil(0.0175 * n * p * (1 - p) * 100 - 1e-9) / 100 / n


def prep(g: pd.DataFrame) -> pd.DataFrame:
    g = g[(g.status == "OK") & g.plays_complete.fillna(False) & g.pre_total.notna()].copy()
    g["abs_pre_margin"] = g.pre_margin_home.abs().fillna(g.pre_margin_home.abs().median())
    g["pace_2h_rate"] = (g.poss_2h_per_team / g.min_2h_elapsed.clip(lower=0.5)).fillna(0)
    g["ppp_2h"] = (g.pts_2h_so_far / (2 * g.poss_2h_per_team).replace(0, np.nan)).fillna(g.ppp_1h)
    for c in CHAL:
        g[c] = g[c].astype(float).fillna(g[c].median())
    return g


def fit(train: pd.DataFrame, cols):
    mod = LinearRegression().fit(train[cols], train.rem_all)
    resid = np.sort((train.rem_all - mod.predict(train[cols])).to_numpy())
    return mod, resid


def p_under(pred, H, resid):
    return np.searchsorted(resid, np.asarray(H) - 1 - np.asarray(pred), side="right") / len(resid)


def boot_diff(df, a, b, unit="espn_id", n=2000):
    """Game-clustered bootstrap of mean(a) - mean(b)."""
    g = df.groupby(unit).agg(a=(a, "mean"), b=(b, "mean"), w=(a, "size"))
    x = (g.a - g.b).to_numpy(); w = g.w.to_numpy()
    est = float(np.sum(x * w) / w.sum())
    bs = []
    for _ in range(n):
        i = RNG.integers(0, len(g), len(g)); bs.append(np.sum(x[i] * w[i]) / w[i].sum())
    return est, *np.percentile(bs, [2.5, 97.5])


def main():
    g = prep(pd.read_parquet(ROOT / "games_dev.parquet"))
    k = pd.read_parquet(ROOT / "strikes_dev.parquet")
    k = k[k.espn_id.isin(g.espn_id)].merge(g[["espn_id", "mid_major"]], on="espn_id")
    dates = sorted(g.sched_date.unique())
    # expanding folds: first test block starts once >= 250 training games exist; blocks of 3 dates
    cum, start = 0, None
    for i, d in enumerate(dates):
        cum += (g.sched_date == d).sum()
        if cum >= 250 and start is None:
            start = i + 1
    blocks = [dates[i:i + 3] for i in range(start, len(dates), 3)]
    preds = []
    for blk in blocks:
        tr, te = g[g.sched_date < blk[0]], g[g.sched_date.isin(blk)]
        mb, rb = fit(tr, BASE); mc, rc = fit(tr, CHAL)
        te = te.assign(pred_b=mb.predict(te[BASE]), pred_c=mc.predict(te[CHAL]))
        kk = k[k.espn_id.isin(te.espn_id)].merge(te[["espn_id", "pred_b", "pred_c"]], on="espn_id")
        kk["p_b"] = p_under(kk.pred_b, kk.H, rb); kk["p_c"] = p_under(kk.pred_c, kk.H, rc)
        kk["fold"] = blk[0]
        preds.append((te, kk))
    te = pd.concat([p[0] for p in preds]); kk = pd.concat([p[1] for p in preds])
    out = ["# Media-timeout test (dev, chronological out-of-fold, Nov 2–23)\n",
           f"Folds: {[b[0] for b in blocks]} (expanding). OOS games {te.espn_id.nunique()}, strikes {len(kk)}.\n"]

    # remaining points
    mae = lambda c: float((te.rem_all - te[c]).abs().mean())  # noqa: E731
    te = te.assign(ab=(te.rem_all - te.pred_b).abs(), ac=(te.rem_all - te.pred_c).abs())
    e, lo, hi = boot_diff(te, "ac", "ab")
    out.append(f"**Remaining points MAE**: baseline {mae('pred_b'):.2f}, challenger {mae('pred_c'):.2f}; "
               f"challenger − baseline {e:+.2f} [{lo:+.2f}, {hi:+.2f}] (negative = possessions help)\n")

    # probability quality
    rows = []
    for lab, sel in (("all strikes 5–95%", kk.p_under_mkt.between(0.05, 0.95)),
                     ("NO bid 25–60¢", kk.no_bid.between(*BAND)),
                     ("NO bid 25–60¢, mid-major", kk.no_bid.between(*BAND) & kk.mid_major)):
        x = kk[sel].copy()
        for c in ("p_under_mkt", "p_b", "p_c"):
            x["br_" + c] = (x[c] - x.under) ** 2
        r = {"set": lab, "strikes": len(x), "games": x.espn_id.nunique(), "Brier_mkt": x.br_p_under_mkt.mean(),
             "Brier_base": x.br_p_b.mean(), "Brier_chal": x.br_p_c.mean()}
        for a, b, nm in (("br_p_c", "br_p_b", "chal−base"), ("br_p_c", "br_p_under_mkt", "chal−mkt"), ("br_p_b", "br_p_under_mkt", "base−mkt")):
            e, lo, hi = boot_diff(x, a, b); r[nm] = f"{e:+.4f} [{lo:+.4f}, {hi:+.4f}]"
        rows.append(r)
    out.append("**Brier (lower is better; differences game-clustered, negative = first is better)**\n")
    out.append(pd.DataFrame(rows).round(4).to_markdown(index=False))

    # selection + economics
    def select(df, pcol):
        x = df[df.no_bid.between(*BAND)].copy()
        x["edge"] = x[pcol] - x.no_bid - x.no_bid.map(fee_pc)
        x = x.sort_values(["espn_id", "edge"], ascending=[True, False]).groupby("espn_id").head(1)
        return x[x.edge >= EDGE_MIN]

    def econ(x, lab, n_elig):
        r = {"rule": lab, "eligible_games": n_elig, "signals": len(x)}
        if not len(x):
            return r
        x = x.copy()
        x["pnl"] = 100 * (x.under - x.no_bid - x.no_bid.map(fee_pc))
        gb = x.groupby("espn_id").pnl.mean().to_numpy()
        bs = [gb[RNG.integers(0, len(gb), len(gb))].mean() for _ in range(2000)]
        r.update({"under": x.under.mean(), "mkt_p": x.p_under_mkt.mean(), "model_p": x.get("pm", pd.Series(np.nan)).mean(),
                  "net_c_assumed_fill": x.pnl.mean(), "ci": f"{np.percentile(bs, 2.5):+.1f} … {np.percentile(bs, 97.5):+.1f}"})
        for size in (100, 800):
            for mode, col in (("opt", "fill_opt_300"), ("strict", "fill_strict_300")):
                q = np.minimum(x[col].fillna(0), size)
                filled = q > 0
                r[f"{size}_{mode}_unfilled"] = float((q == 0).mean())
                r[f"{size}_{mode}_partial"] = float(((q > 0) & (q < size)).mean())
                r[f"{size}_{mode}_net_c_per_filled"] = float((x.pnl * q).sum() / q.sum()) if q.sum() else np.nan
                r[f"{size}_{mode}_net_c_per_elig_game"] = float((x.pnl * q).sum() / (size * n_elig))
        return r

    ne = kk.espn_id.nunique()
    nem = kk[kk.mid_major].espn_id.nunique()
    eco = []
    for pcol, lab in (("p_c", "challenger"), ("p_b", "baseline"), ("p_under_mkt", "market (control, edge<0 always)")):
        s = select(kk.assign(pm=kk[pcol]), pcol)
        eco.append(econ(s.assign(pm=s[pcol]), f"{lab}: max-edge strike, edge ≥ 3¢", ne))
        eco.append(econ(s[s.mid_major].assign(pm=s[s.mid_major][pcol]), f"{lab}: same, mid-major only", nem))
    ref = kk[kk.no_bid.between(*BAND)].assign(_k=lambda t: (t.no_bid - 0.425).abs()).sort_values(["espn_id", "_k"]).groupby("espn_id").head(1)
    eco.append(econ(ref, "reference: strike nearest 42.5¢, every game", ne))
    E = pd.DataFrame(eco)
    out.append("\n**Selection economics at the media timeout (one strike per game; fill model = prints within 300 s)**\n")
    out.append(E[[c for c in E.columns if not c.startswith("800")]].round(3).to_markdown(index=False))
    out.append("\n800-contract fills:\n")
    out.append(E[["rule"] + [c for c in E.columns if c.startswith("800")]].round(3).to_markdown(index=False))
    # coefficients (full dev fit)
    mb, _ = fit(g, BASE); mc, _ = fit(g, CHAL)
    coef = pd.DataFrame({"feature": CHAL, "challenger": mc.coef_,
                         "baseline": [dict(zip(BASE, mb.coef_)).get(c, np.nan) for c in CHAL]})
    out.append("\n**Coefficients (full Nov 2–23 fit; remaining points per unit)**\n")
    out.append(coef.round(3).to_markdown(index=False))
    (HERE / "RESULTS_MTO.md").write_text("\n".join(out))
    kk.to_parquet(ROOT / "oof_strikes.parquet"); te.to_parquet(ROOT / "oof_games.parquet")
    print("\n".join(out))
    if "--freeze" in sys.argv:
        _, rb = fit(g, BASE); _, rc = fit(g, CHAL)
        frozen = {"fit_dates": [dates[0], dates[-1]], "games": int(len(g)), "edge_min": EDGE_MIN, "band": BAND,
                  "baseline": {"cols": BASE, "coef": list(map(float, mb.coef_)), "icpt": float(mb.intercept_), "resid": list(map(float, rb))},
                  "challenger": {"cols": CHAL, "coef": list(map(float, mc.coef_)), "icpt": float(mc.intercept_), "resid": list(map(float, rc))},
                  "fill_medians": {c: float(g[c].median()) for c in CHAL}}
        (HERE / "frozen_models.json").write_text(json.dumps(frozen))
        print("frozen ->", HERE / "frozen_models.json")


if __name__ == "__main__":
    main()
