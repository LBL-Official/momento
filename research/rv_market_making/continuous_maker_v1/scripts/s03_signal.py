"""Is the cross-market residual worth anything to a team-total market maker, beyond what it already sees?

Rows: every 15 s, every team-total contract priced 15-85c with spread <= 8c, in play (more than 2 minutes left).
Target: change of the contract's YES mid over the next 60 s and 180 s (cents).
Signal x = -slope * delta: the move full convergence to the total+margin reference would cause (cents), for three
estimators of delta (flexible convolution, normal means, ladder medians).
Controls (all signed toward the YES price): 60 s momentum, 60 s taker flow, top-of-book imbalance, spread, quote age,
60 s absolute mid change, time left, lead. Game-clustered standard errors; coefficients estimated on TRAINING games,
out-of-sample skill on validation and test games; placebo = the same game's residual from 20 minutes earlier, and a
sign-randomised residual.
Also: settlement Brier score of mid vs mid + kappa * x.
Output: out/signal.json, out/signal_model.json (kappa used by the simulator)
"""
import glob, json, os, sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "joint_distribution_v1"))
from jd.common import split_of  # noqa: E402

CM = os.path.expanduser("~/MomentoArchive/rv_mm/cm1")
OUT = os.path.join(HERE, "..", "out")
FWD = {f"KXNBAGAME-26NOV10{x}" for x in ("MILNYK", "BOSPHI", "LACPHX", "MIAUTA", "ORLSAC", "OKCPOR")}
CTRL = ["mom60", "flow60", "imb", "spread", "age", "vol60", "tau", "lead_signed"]


def rows_of(f, gi):
    z = np.load(f, allow_pickle=True)
    meta = json.loads(str(z["meta"]))
    bid, ask = z["bid"].astype(float), z["ask"].astype(float)
    mid = (bid + ask) / 2; N, n = mid.shape
    specs = meta["specs"]
    out = []
    rng = np.random.default_rng(gi)
    for j, s in enumerate(specs):
        if s[5] != "TEAM_TOTAL":
            continue
        c = 0 if s[1] == "H" else 1
        idx = np.arange(12, N - 36, 3)
        m = mid[idx, j]
        ok = np.isfinite(m) & (m >= 15) & (m <= 85) & ((ask[idx, j] - bid[idx, j]) <= 8) & (z["tau"][idx] > 2 / 48) & np.isfinite(z["slope"][idx, j])
        ok &= np.isfinite(z["dflex"][idx, c]) & np.isfinite(z["dnorm"][idx, c]) & np.isfinite(z["dmed"][idx, c]) & np.isfinite(mid[idx + 12, j]) & np.isfinite(mid[idx - 12, j])
        idx = idx[ok]
        if not len(idx):
            continue
        sl = z["slope"][idx, j].astype(float)
        lag = np.clip(idx - 240, 0, None)                         # the residual 20 minutes earlier (placebo)
        lead = (z["sh"][idx] - z["sa"][idx]) * (1 if c == 0 else -1)
        bq, aq = np.nan_to_num(z["bq"][idx, j]), np.nan_to_num(z["aq"][idx, j])
        d180 = mid[idx + 36, j] - mid[idx, j]
        out.append(np.c_[np.full(len(idx), gi), idx, np.full(len(idx), j),
                         mid[idx + 12, j] - mid[idx, j], d180,
                         -sl * z["dflex"][idx, c], -sl * z["dnorm"][idx, c], -sl * z["dmed"][idx, c],
                         -sl * np.nan_to_num(z["dflex"][lag, c]), -sl * z["dflex"][idx, c] * rng.choice([-1, 1], len(idx)),
                         mid[idx, j] - mid[idx - 12, j], z["flow"][idx, j], (bq - aq) / np.maximum(bq + aq, 1), ask[idx, j] - bid[idx, j],
                         np.minimum(np.nan_to_num(z["age"][idx, j]), 120), np.nan_to_num(z["vol"][idx, j]), z["tau"][idx], lead,
                         mid[idx, j], np.full(len(idx), z["result"][j]), z["scale"][idx, c]])
    return np.vstack(out) if out else np.zeros((0, 21))


def ols_cluster(X, y, g):
    XtX = X.T @ X
    beta = np.linalg.solve(XtX, X.T @ y)
    e = y - X @ beta
    ug, inv = np.unique(g, return_inverse=True)
    S = np.zeros((X.shape[1], len(ug)))
    np.add.at(S.T, inv, X * e[:, None])
    meat = S @ S.T
    Vi = np.linalg.inv(XtX)
    V = Vi @ meat @ Vi * (len(ug) / (len(ug) - 1))
    return beta, np.sqrt(np.diag(V))


def clustered_mean(v, g):
    ug, inv = np.unique(g, return_inverse=True)
    s = np.bincount(inv, weights=v); c = np.bincount(inv)
    rng = np.random.default_rng(3)
    idx = rng.integers(0, len(ug), (2000, len(ug)))
    b = s[idx].sum(1) / c[idx].sum(1)
    return float(v.mean()), float(np.quantile(b, 0.025)), float(np.quantile(b, 0.975))


def main():
    files = [f for f in sorted(glob.glob(f"{CM}/prep/*.npz")) if os.path.basename(f)[:-4] not in FWD] + sorted(glob.glob(f"{CM}/forward/prep/*.npz"))
    games = [os.path.basename(f)[:-4] for f in files]
    R = [rows_of(f, i) for i, f in enumerate(files)]
    sp = np.array([("forward" if g in FWD else split_of(g)) for g in games])
    D = np.vstack(R)
    gi = D[:, 0].astype(int)
    split = sp[gi]
    col = dict(y60=3, y180=4, flex=5, norm=6, med=7, lagged=8, randsign=9, mom60=10, flow60=11, imb=12, spread=13, age=14, vol60=15, tau=16, lead=17, mid=18, res=19, scale=20)
    tr = split == "train"; va = split == "validation"; te = split == "test"
    res = dict(n_rows=int(len(D)), n_games=len(games), rows_by_split={s: int((split == s).sum()) for s in ("train", "validation", "test", "forward")},
               abs_signal_cents_q={k: [round(float(v), 2) for v in np.quantile(np.abs(D[:, col[k]]), [0.5, 0.9, 0.99])] for k in ("flex", "norm", "med")},
               y60_sd=float(D[:, 3].std()), y180_sd=float(D[np.isfinite(D[:, 4]), 4].std()))

    def Xc(m, sig=None):
        # signed controls enter directly; unsigned ones only scale the noise, so they enter through interactions with the signal below
        cols = [np.ones(m.sum()), D[m, col["mom60"]], D[m, col["flow60"]], D[m, col["imb"]], D[m, col["lead"]] * D[m, col["tau"]]]
        if sig is not None:
            cols.append(D[m, col[sig]])
        return np.c_[tuple(cols)]

    tab = {}
    for tgt in ("y60", "y180"):
        y = D[:, col[tgt]]; fin = np.isfinite(y)
        for sig in ("flex", "norm", "med", "lagged", "randsign"):
            m = tr & fin
            b, se = ols_cluster(Xc(m, sig), y[m], gi[m])
            b0, _ = ols_cluster(Xc(m), y[m], gi[m])
            row = dict(kappa=float(b[-1]), se=float(se[-1]), t=float(b[-1] / se[-1]), n_train=int(m.sum()))
            for nm, mm in (("validation", va & fin), ("test", te & fin)):
                e1 = (y[mm] - Xc(mm, sig) @ b) ** 2; e0 = (y[mm] - Xc(mm) @ b0) ** 2
                mu, lo, hi = clustered_mean(e0 - e1, gi[mm])
                row[nm] = dict(n=int(mm.sum()), mse_controls=float(e0.mean()), mse_gain=mu, lo=lo, hi=hi, r2_gain=float(mu / y[mm].var()))
            tab[f"{tgt}:{sig}"] = row
    res["predictive_value"] = tab
    # choose the estimator on VALIDATION (60 s horizon), report the test separately
    best = max(("flex", "norm", "med"), key=lambda s: tab[f"y60:{s}"]["validation"]["mse_gain"])
    res["estimator_chosen_on_validation"] = best
    k60, k180 = tab[f"y60:{best}"]["kappa"], tab[f"y180:{best}"]["kappa"]
    # raw (no controls) and with every control interacted: does the slope survive?
    y = D[:, col["y60"]]
    m = tr
    b_raw, se_raw = ols_cluster(np.c_[np.ones(m.sum()), D[m, col[best]]], y[m], gi[m])
    res["kappa_without_controls_train"] = dict(kappa=float(b_raw[1]), se=float(se_raw[1]))
    strata = {}
    dev = tr | va
    for nm, v, cuts in (("spread_c", D[:, col["spread"]], [0, 2, 4, 6, 9]), ("share_of_game_left", D[:, col["tau"]], [0, 0.25, 0.5, 0.75, 1.01]),
                        ("quote_age_s", D[:, col["age"]], [0, 2, 10, 30, 121]), ("abs_move_60s_c", D[:, col["vol60"]], [0, 1, 3, 6, 100]),
                        ("abs_flow_60s", np.abs(D[:, col["flow60"]]), [0, 1e-9, 20, 200, 1e9]), ("abs_signal_c", np.abs(D[:, col[best]]), [0, 1, 2, 4, 100])):
        for a, b_ in zip(cuts[:-1], cuts[1:]):
            mm = dev & (v >= a) & (v < b_)
            if mm.sum() < 500 or len(np.unique(gi[mm])) < 10:
                continue
            bb, ss = ols_cluster(Xc(mm, best), y[mm], gi[mm])
            strata[f"{nm}:[{a},{b_})"] = dict(n=int(mm.sum()), kappa=round(float(bb[-1]), 3), se=round(float(ss[-1]), 3))
    res["kappa_60s_by_stratum_dev"] = strata
    # what a maker would capture: mean 60 s move in the signal's direction, by signal size, dev and test
    cap = {}
    for nm, mm in (("dev", dev), ("test", te)):
        for a, b_ in ((1, 2), (2, 3), (3, 5), (5, 100)):
            q = mm & (np.abs(D[:, col[best]]) >= a) & (np.abs(D[:, col[best]]) < b_)
            if q.sum() < 100:
                continue
            for tgt in ("y60", "y180"):
                yy = D[q, col[tgt]]; f = np.isfinite(yy)
                mu, lo, hi = clustered_mean((np.sign(D[q, col[best]]) * yy)[f], gi[q][f])
                cap[f"{nm}:{tgt}:|x| in [{a},{b_})"] = dict(n=int(f.sum()), share_of_rows=float(q.sum() / mm.sum()), move_c=round(mu, 3), lo=round(lo, 3), hi=round(hi, 3),
                                                             half_spread_c=round(float(D[q, col["spread"]].mean() / 2), 2))
    res["directional_move_by_signal_size"] = cap
    # settlement: is mid + kappa180 * x a better probability than the mid?
    br = {}
    for nm, mm in (("validation", va), ("test", te), ("forward", split == "forward")):
        mm = mm & np.isfinite(D[:, col["res"]])
        if not mm.any():
            continue
        p0 = D[mm, col["mid"]] / 100; p1 = np.clip(p0 + k180 * D[mm, col[best]] / 100, 0.01, 0.99); p2 = np.clip(p0 + D[mm, col[best]] / 100, 0.01, 0.99)
        o = D[mm, col["res"]]
        mu, lo, hi = clustered_mean((p0 - o) ** 2 - (p1 - o) ** 2, gi[mm]); mu2, lo2, hi2 = clustered_mean((p0 - o) ** 2 - (p2 - o) ** 2, gi[mm])
        br[nm] = dict(n=int(mm.sum()), games=int(len(np.unique(gi[mm]))), brier_mid=float(((p0 - o) ** 2).mean()), gain_partial=mu, lo=lo, hi=hi,
                      gain_full_convergence=mu2, lo_full=lo2, hi_full=hi2)
    res["settlement_brier_gain_over_mid"] = br
    json.dump(res, open(f"{OUT}/signal.json", "w"), indent=1)
    json.dump(dict(estimator=best, kappa60=k60, kappa180=k180, trained_on="train split", note="x = -slope * delta (cents)"), open(f"{OUT}/signal_model.json", "w"), indent=1)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
