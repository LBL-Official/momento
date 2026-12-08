"""Aggregate sim/validate.py JSON lines into the validation tables (coverage, CRPS, bias, PIT, ladder reliability, slow/cold-half and close/blowout tails)."""
from __future__ import annotations
import json, sys, os
import numpy as np
import pandas as pd

D = os.path.expanduser("~/MomentoArchive/ncaab/sim/")


def load(path) -> pd.DataFrame:
    rows = []
    for l in open(path):
        r = json.loads(l)
        rows.append({"gid": r["gid"], "date": r["date"], "cp": r["cp"], "period": r["start"][0], "clock": r["start"][1], "h0": r["start"][2], "a0": r["start"][3],
                     "margin0": r["start"][2] - r["start"][3], "ot": r["ot"], "mu_h": r["mu_c"][0], "mu_a": r["mu_c"][1], "pace": r["mu_c"][2],
                     "m_reg": r["sim"]["reg_tot"][0], "s_reg": r["sim"]["reg_tot"][1], "y_reg": r["y"]["reg_tot"], "m_fin": r["sim"]["fin_tot"][0], "s_fin": r["sim"]["fin_tot"][1],
                     "y_fin": r["y"]["fin_tot"], "crps_reg": r["crps_reg"], "crps_fin": r["crps_fin"], "pit_reg": r["pit_reg"], "pit_fin": r["pit_fin"], "pit_margin": r["pit_margin"],
                     "m_mar": r["sim"]["margin"][0], "s_mar": r["sim"]["margin"][1], "y_mar": r["y"]["margin"], "p_home": r["sim"]["p_home"], "p_ot": r["sim"]["p_ot"],
                     "q": r["sim"]["q"], "ladder": r["ladder"], "poss_sim": r["sim"]["poss"]})
    return pd.DataFrame(rows)


def half_residuals(df: pd.DataFrame) -> pd.DataFrame:
    seg = pd.read_parquet(D + "segments.parquet")
    s = seg[(seg.period == 1) & (seg.cens == 0)]
    fga = s.outcome.isin(["m2", "m3", "x2", "x3"]).astype(int)
    t = pd.DataFrame({"game_id": s.game_id, "fga": fga, "oreb": s.oreb + s.ft_oreb, "tov": (s.outcome == "tov").astype(int), "fta": s.nft, "pts": s.pts})
    g = t.groupby("game_id").sum()
    g["poss_team"] = (g.fga - g.oreb + g.tov + 0.44 * g.fta) / 2
    g["ppp"] = g.pts / (2 * g.poss_team)
    x = df.merge(g[["poss_team", "ppp"]], left_on="gid", right_index=True, how="left")
    x["r_pace"] = x.poss_team / (x.pace / 2) - 1
    x["r_eff"] = x.ppp / ((x.mu_h + x.mu_a) / (2 * x.pace)) - 1
    return x


def fouls_at_media(df: pd.DataFrame) -> pd.DataFrame:
    """Team fouls (home, away) at the media_2h checkpoint: the first 2H segment starting at or before the checkpoint clock."""
    seg = pd.read_parquet(D + "segments.parquet")
    s2 = seg[seg.period == 2][["game_id", "start_clock", "off_home", "off_tf", "def_tf"]]
    s2 = s2.assign(htf=np.where(s2.off_home == 1, s2.off_tf, s2.def_tf), atf=np.where(s2.off_home == 1, s2.def_tf, s2.off_tf))
    g = {k: v for k, v in s2.groupby("game_id")}
    out = []
    for r in df.itertuples():
        x = g.get(r.gid)
        y = x[x.start_clock <= r.clock].head(1) if x is not None else None
        out.append((float(y.htf.iloc[0]), float(y.atf.iloc[0])) if y is not None and len(y) else (np.nan, np.nan))
    df = df.copy()
    df["htf"], df["atf"] = zip(*out) if out else ([], [])
    df["bonus"] = np.fmax(df.htf, df.atf)
    return df


def table(x: pd.DataFrame, label="") -> dict:
    if not len(x):
        return {"n": 0}
    out = {"n": int(len(x))}
    for k in ("reg", "fin"):
        res = x[f"y_{k}"] - x[f"m_{k}"]
        z = res / x[f"s_{k}"]
        pit = x[f"pit_{k}"]
        out[k] = {"bias": float(res.mean()), "bias_se": float(res.std(ddof=1) / np.sqrt(len(x))) if len(x) > 1 else None, "rmse": float(np.sqrt((res ** 2).mean())),
                  "crps": float(x[f"crps_{k}"].mean()), "z_sd": float(z.std()), "cov50": float(((pit > 0.25) & (pit < 0.75)).mean()), "cov80": float(((pit > 0.1) & (pit < 0.9)).mean()),
                  "cov90": float(((pit > 0.05) & (pit < 0.95)).mean()), "mean_sim_sd": float(x[f"s_{k}"].mean()), "emp_sd": float(res.std())}
    pm = x.pit_margin
    out["margin"] = {"bias": float((x.y_mar - x.m_mar).mean()), "cov80": float(((pm > 0.1) & (pm < 0.9)).mean()), "z_sd": float(((x.y_mar - x.m_mar) / x.s_mar).std())}
    pit = x.pit_fin
    out["pit_fin_hist10"] = np.histogram(pit, bins=np.linspace(0, 1, 11))[0].tolist()
    # winner: Brier on the realised home win (final margin sign at the end of the game)
    win = ((x.y_mar + x.margin0) > 0).astype(float)
    out["winner"] = {"brier": float(((x.p_home - win) ** 2).mean()), "logloss": float(-(win * np.log(np.clip(x.p_home, 1e-4, 1)) + (1 - win) * np.log(np.clip(1 - x.p_home, 1e-4, 1))).mean())}
    # OT: simulated P(OT) vs realised (regulation start only)
    reg = x[x.period <= 2]
    out["ot"] = {"sim_mean": float(reg.p_ot.mean()), "obs": float(reg.ot.mean())} if len(reg) else None
    # ladder: reliability over all strikes
    L = [(l["p_under"], l["y_under"], l["k"] - (r.h0 + r.a0)) for r in x.itertuples() for l in r.ladder]
    p = np.array([a for a, _, _ in L]); y = np.array([b for _, b, _ in L])
    bins = np.clip((p * 10).astype(int), 0, 9)
    out["ladder"] = {"n": int(len(p)), "brier": float(((p - y) ** 2).mean()), "rel": [[int((bins == b).sum()), float(p[bins == b].mean()) if (bins == b).any() else None, float(y[bins == b].mean()) if (bins == b).any() else None] for b in range(10)],
                     "mean_abs_gap_weighted": float(sum(abs(p[bins == b].mean() - y[bins == b].mean()) * (bins == b).sum() for b in range(10) if (bins == b).any()) / len(p))}
    return out


def main(eval_path, dev_path=None, out=None):
    ev = load(eval_path)
    ev = half_residuals(ev)
    rep = {"eval": {}, "slices": {}}
    thr = None
    if dev_path and os.path.exists(dev_path):
        dv = half_residuals(load(dev_path))
        h = dv[dv.cp == "halftime"]
        thr = {"pace": [float(h.r_pace.quantile(1 / 3)), float(h.r_pace.quantile(2 / 3))], "eff": [float(h.r_eff.quantile(1 / 3)), float(h.r_eff.quantile(2 / 3))]}
        rep["thresholds_dev_terciles"] = thr
    for cp in ("pregame", "halftime", "media_2h"):
        x = ev[ev.cp == cp]
        rep["eval"][cp] = table(x)
        if cp != "pregame" and thr:
            rep["slices"][cp] = {"slow_half(lowest pace tercile)": table(x[x.r_pace <= thr["pace"][0]]), "fast_half(top pace tercile)": table(x[x.r_pace >= thr["pace"][1]]),
                                 "cold_half(lowest eff tercile)": table(x[x.r_eff <= thr["eff"][0]]), "hot_half(top eff tercile)": table(x[x.r_eff >= thr["eff"][1]]),
                                 "close(|margin|<=5)": table(x[x.margin0.abs() <= 5]), "blowout(|margin|>=15)": table(x[x.margin0.abs() >= 15])}
    m = fouls_at_media(ev[ev.cp == "media_2h"])
    rep["slices"]["media_2h"]["bonus: either team >=7 fouls"] = table(m[m.bonus >= 7])
    rep["slices"]["media_2h"]["bonus: both teams 4-6 fouls"] = table(m[(m.htf.between(4, 6)) & (m.atf.between(4, 6))])
    rep["slices"]["media_2h"]["bonus: neither team >=4 fouls"] = table(m[m.bonus < 4])
    if out:
        json.dump(rep, open(out, "w"), indent=1)
    return rep


if __name__ == "__main__":
    r = main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None, sys.argv[3] if len(sys.argv) > 3 else None)
    print(json.dumps(r, indent=1)[:6000])
