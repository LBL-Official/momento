"""Paired comparison of two release evaluations on the SAME games: python compare_versions.py A B [suffix] (A baseline). Prints metrics, paired bootstrap, lined-game market, tails by final margin."""
import json, sys, pathlib, pandas as pd, numpy as np
R = pathlib.Path.home() / "MomentoArchive/ncaab/machine/v1/eval"
A, B = sys.argv[1], sys.argv[2]
sfx = lambda v: "" if v == "1.0.0" else f"_{v}"
a = pd.read_parquet(R / f"eval_games_scored{sfx(A)}.parquet").set_index("game_id"); b = pd.read_parquet(R / f"eval_games_scored{sfx(B)}.parquet").set_index("game_id")
a = a.loc[b.index]; rng = np.random.default_rng(1)
def pb(d):
    d = np.asarray(d, float); d = d[~np.isnan(d)]; bm = d[rng.integers(0, len(d), (2000, len(d)))].mean(1); return (round(float(d.mean()), 4), round(float(np.percentile(bm, 2.5)), 4), round(float(np.percentile(bm, 97.5)), 4))
tot = lambda t: t.act_home + t.act_away; mar = lambda t: t.act_home - t.act_away
print("n", len(b))
for nm, x in (("A=" + A, a), ("B=" + B, b)):
    print(nm, "totCRPS", round(x.crps_t_model.mean(), 3), "marCRPS", round(x.crps_m_model.mean(), 3), "Brier", round(x.brier_model.mean(), 4), "LL", round(x.ll_model.mean(), 4),
          "MAE tot/mar", round((x.m_total - tot(x)).abs().mean(), 2), round((x.m_margin - mar(x)).abs().mean(), 2), "bias tot/mar", round((x.m_total - tot(x)).mean(), 2), round((x.m_margin - mar(x)).mean(), 2))
for c in ("crps_t_model", "crps_m_model", "brier_model", "ll_model"): print("B-A", c, pb(b[c] - a[c]))
print("B-A MAE total", pb((b.m_total - tot(b)).abs() - (a.m_total - tot(a)).abs()), "margin", pb((b.m_margin - mar(b)).abs() - (a.m_margin - mar(a)).abs()))
L = b.has_line.astype(bool)
for c, k in (("crps_t_model", "crps_t_mkt"), ("crps_m_model", "crps_m_mkt"), ("brier_model", "brier_mkt")): print("lined n", int(L.sum()), c, "B-mkt", pb((b[c] - b[k])[L]), "A-mkt", pb((a[c] - a[k])[L]))
for v, x in ((A, a), (B, b)):
    p = pd.read_pickle(R / (f"eval_games{sfx(v)}.pkl")).set_index("game_id").loc[b.index]
    t = tot(p); m = mar(p); pit = np.array([(np.array(s) <= y).mean() for s, y in zip(p.sim_total, t)])
    for nm, k in (("close<=5", m.abs() <= 5), ("mid", (m.abs() > 5) & (m.abs() < 20)), ("blowout>=20", m.abs() >= 20)):
        print(v, nm, int(k.sum()), "above q90", round((pit[k.values] > .9).mean(), 3), "above q97.5", round((pit[k.values] > .975).mean(), 3), "below q10", round((pit[k.values] < .1).mean(), 3), "bias", round((p.m_total[k] - t[k]).mean(), 2))
