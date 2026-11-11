"""Calibrate the live model D on TRAINING games, then measure how the four distributions disagree.

A: total + margin ladders   B: team-total ladders   C: joint fit of all ladders   D: pregame-anchored live model
Outputs: out/live_model.json, out/calibration.json
"""
import glob, json, os, sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from jd.common import OUT, WORK, split_of, universe  # noqa: E402
from jd.dist import LiveModel, fair_yes, surv  # noqa: E402
from jd.payoff import Spec  # noqa: E402

NS = 1_000_000_000


def q(x, qs=(0.1, 0.25, 0.5, 0.75, 0.9)):
    x = np.asarray(x, float); x = x[np.isfinite(x)]
    return [round(float(v), 4) for v in np.quantile(x, qs)] if len(x) else None


def load_all():
    out = {}
    for f in sorted(glob.glob(f"{WORK}/panel/*.npz")):
        z = np.load(f, allow_pickle=True)
        meta = json.loads(str(z["meta"]))
        out[meta["game"]] = (z, meta)
    return out


def anchor(meta):
    sb, ka = meta.get("sportsbook_anchor"), meta.get("kalshi_anchor")
    if sb:
        import datetime as dt
        age = meta["tip_ns"] / NS - dt.datetime.fromisoformat(sb["t"].replace("Z", "+00:00")).timestamp()
        if 0 <= age <= 45 * 60:
            return sb["T0"], sb["M0"], "SPORTSBOOK_CONSENSUS", age
    if ka:
        return ka["T0"], ka["M0"], "KALSHI_PREGAME_FIT", (meta["live_start_ns"] - ka["t_ns"]) / NS
    return None


def main():
    P = load_all()
    print("panels", len(P))
    games = sorted(P)
    split = {g: split_of(g) for g in games}
    rows = {s: [] for s in ("train", "validation", "test")}
    anchors = {}
    for g in games:
        z, meta = P[g]
        a = anchor(meta)
        if a is None:
            continue
        anchors[g] = dict(T0=a[0], M0=a[1], source=a[2], age_s=a[3],
                          sportsbook=meta.get("sportsbook_anchor"), kalshi=meta.get("kalshi_anchor") and {k: meta["kalshi_anchor"][k] for k in ("T0", "M0")})
        FT = meta["final_home"] + meta["final_away"]; FM = meta["final_home"] - meta["final_away"]
        live = (z["t"] >= meta["live_start_ns"]) & (z["tau"] > 0)
        idx = np.flatnonzero(live)[::4]
        tau = z["tau"][idx]; Tn = z["sh"][idx] + z["sa"][idx]; Mn = z["sh"][idx] - z["sa"][idx]
        x1, x2, x3, x4 = LiveModel.feats(tau, a[0], a[1], Tn, Mn)
        rows[split[g]].append(np.c_[np.full(len(idx), games.index(g)), tau, x1, x2, x3, x4, FT - Tn, FM - Mn])
    R = {s: np.vstack(v) for s, v in rows.items() if v}
    tr = R["train"]
    bT, *_ = np.linalg.lstsq(tr[:, [2, 3]], tr[:, 6], rcond=None)
    bM, *_ = np.linalg.lstsq(tr[:, [4, 5]], tr[:, 7], rcond=None)
    eT = tr[:, 6] - tr[:, [2, 3]] @ bT; eM = tr[:, 7] - tr[:, [4, 5]] @ bM
    X = np.c_[np.ones(len(tr)), tr[:, 1]]
    cT, *_ = np.linalg.lstsq(X, eT ** 2, rcond=None); cM, *_ = np.linalg.lstsq(X, eM ** 2, rcond=None)
    aT, vT = max(cT[0], 1.0), max(cT[1], 1.0); aM, vM = max(cM[0], 1.0), max(cM[1], 1.0)
    sdT = np.sqrt(aT + vT * tr[:, 1]); sdM = np.sqrt(aM + vM * tr[:, 1])
    r = float(np.corrcoef(eT / sdT, eM / sdM)[0, 1])
    p = dict(bT0=float(bT[0]), bT1=float(bT[1]), bM0=float(bM[0]), bM1=float(bM[1]), aT=float(aT), vT=float(vT),
             aM=float(aM), vM=float(vM), r=r, n_train_games=len(rows["train"]), n_train_rows=int(len(tr)))
    json.dump(p, open(f"{OUT}/live_model.json", "w"), indent=1)
    print("D params", p)
    D = LiveModel(p)
    cal = dict(live_model=p, anchors_source={k: sum(a["source"] == k for a in anchors.values()) for k in ("SPORTSBOOK_CONSENSUS", "KALSHI_PREGAME_FIT")},
               note_pinnacle="No point-in-time Pinnacle history exists for these games (one day of recordings only). The anchor is the "
                             "sportsbook closing consensus (Action Network, >=3 books, captured <=45 min before tip) when available, else the "
                             "Kalshi pregame joint fit.")
    # sportsbook vs Kalshi pregame anchors
    dT = [a["sportsbook"]["T0"] - a["kalshi"]["T0"] for a in anchors.values() if a["sportsbook"] and a["kalshi"] and a["source"] == "SPORTSBOOK_CONSENSUS"]
    dM = [a["sportsbook"]["M0"] - a["kalshi"]["M0"] for a in anchors.values() if a["sportsbook"] and a["kalshi"] and a["source"] == "SPORTSBOOK_CONSENSUS"]
    cal["sportsbook_minus_kalshi_pregame"] = dict(n=len(dT), total_q=q(dT), margin_q=q(dM), total_mae=float(np.mean(np.abs(dT))) if dT else None,
                                                  margin_mae=float(np.mean(np.abs(dM))) if dM else None)
    # D calibration out of sample (standardised residuals of remaining total / margin)
    for s in ("train", "validation", "test"):
        if s not in R:
            continue
        a = R[s]
        zT = (a[:, 6] - a[:, [2, 3]] @ bT) / np.sqrt(aT + vT * a[:, 1]); zM = (a[:, 7] - a[:, [4, 5]] @ bM) / np.sqrt(aM + vM * a[:, 1])
        cal[f"D_resid_{s}"] = dict(n=int(len(a)), games=len(rows[s]), zT_mean=float(zT.mean()), zT_sd=float(zT.std()), zM_mean=float(zM.mean()),
                                   zM_sd=float(zM.std()), corr=float(np.corrcoef(zT, zM)[0, 1]))

    # ---- disagreement between the distributions --------------------------------------------------------------
    acc = {k: [] for k in ("d_sum", "z_sum", "d_diff", "z_diff", "dH", "zH", "dA", "zA", "lnV", "zV", "rho_impl", "rho_C", "rho_D",
                           "skT", "zskT", "skM", "zskM", "skH", "zskH", "skA", "zskA", "chiC", "sT", "sM", "sH", "sA", "tau")}
    fam_stats = {}
    brier = {s: {} for s in ("train", "validation", "test")}
    persist = {15: [], 60: [], 300: []}
    for g in games:
        if g not in anchors:
            continue
        z, meta = P[g]
        specs = [Spec(*s) for s in meta["specs"]]
        live = (z["t"] >= meta["live_start_ns"]) & (z["tau"] > 2 / 48) & np.isfinite(z["C"][:, 0])
        mT, mM, mH, mA = (z["m" + v] for v in "TMHA")
        ok = live & np.isfinite(mT[:, 0]) & np.isfinite(mM[:, 0]) & np.isfinite(mH[:, 0]) & np.isfinite(mA[:, 0])
        if ok.sum() < 20:
            continue
        ds = mH[:, 0] + mA[:, 0] - mT[:, 0]; dd = mH[:, 0] - mA[:, 0] - mM[:, 0]
        ses = np.sqrt(mH[:, 2] ** 2 + mA[:, 2] ** 2 + mT[:, 2] ** 2); sed = np.sqrt(mH[:, 2] ** 2 + mA[:, 2] ** 2 + mM[:, 2] ** 2)
        dH = mH[:, 0] - (mT[:, 0] + mM[:, 0]) / 2; dA = mA[:, 0] - (mT[:, 0] - mM[:, 0]) / 2
        seR = np.sqrt(mT[:, 2] ** 2 + mM[:, 2] ** 2) / 2
        VB = mH[:, 1] ** 2 + mA[:, 1] ** 2; VA = (mT[:, 1] ** 2 + mM[:, 1] ** 2) / 2
        seVB = 2 * np.sqrt((mH[:, 1] * mH[:, 3]) ** 2 + (mA[:, 1] * mA[:, 3]) ** 2)
        seVA = np.sqrt((mT[:, 1] * mT[:, 3]) ** 2 + (mM[:, 1] * mM[:, 3]) ** 2)
        lnV = np.log(VB / VA); selnV = np.sqrt((seVB / VB) ** 2 + (seVA / VA) ** 2)
        rho_i = (mT[:, 1] ** 2 - mM[:, 1] ** 2) / (4 * mH[:, 1] * mA[:, 1])
        a = anchors[g]
        thD = np.array([D.theta(z["tau"][i], a["T0"], a["M0"], z["sh"][i], z["sa"][i]) for i in range(len(z["t"]))])
        for k, v in (("d_sum", ds), ("z_sum", ds / ses), ("d_diff", dd), ("z_diff", dd / sed), ("dH", dH), ("zH", dH / np.sqrt(mH[:, 2] ** 2 + seR ** 2)),
                     ("dA", dA), ("zA", dA / np.sqrt(mA[:, 2] ** 2 + seR ** 2)), ("lnV", lnV), ("zV", lnV / selnV), ("rho_impl", rho_i),
                     ("rho_C", z["C"][:, 4]), ("rho_D", thD[:, 4]), ("skT", mT[:, 4]), ("zskT", mT[:, 4] / mT[:, 5]), ("skM", mM[:, 4]),
                     ("zskM", mM[:, 4] / mM[:, 5]), ("skH", mH[:, 4]), ("zskH", mH[:, 4] / mH[:, 5]), ("skA", mA[:, 4]), ("zskA", mA[:, 4] / mA[:, 5]),
                     ("chiC", z["Cchi"]), ("sT", mT[:, 1]), ("sM", mM[:, 1]), ("sH", mH[:, 1]), ("sA", mA[:, 1]), ("tau", z["tau"])):
            acc[k].append(v[ok])
        for lag, key in ((1, 15), (4, 60), (20, 300)):
            big = ok[:-lag] & ok[lag:] & (np.abs(dH[:-lag]) >= 1)
            if big.any():
                persist[key].append(np.c_[np.abs(dH[lag:][big]) >= 1, np.sign(dH[lag:][big]) == np.sign(dH[:-lag][big])])
        # per-contract comparison (every 4th valid row = 60 s)
        ii = np.flatnonzero(ok)[::4]
        bid = z["bid"][ii].astype(float); ask = z["ask"][ii].astype(float); mid = (bid + ask) / 2 / 100; hs = (ask - bid) / 2 / 100
        res_yes = np.array([1.0 if meta["results"].get(s.ticker) == "yes" else 0.0 if meta["results"].get(s.ticker) == "no" else np.nan for s in specs])
        for n_, i in enumerate(ii):
            thC = z["C"][i]
            fC = fair_yes(thC, specs); fD = fair_yes(thD[i], specs)
            # A0: team totals from the total/margin fits with cov(T, M) = 0 ; B0: total/margin from team totals with rho = D's
            sHA = np.sqrt((mT[i, 1] ** 2 + mM[i, 1] ** 2) / 4)
            thA0 = np.array([(mT[i, 0] + mM[i, 0]) / 2, (mT[i, 0] - mM[i, 0]) / 2, sHA, sHA, (mT[i, 1] ** 2 - mM[i, 1] ** 2) / (4 * sHA * sHA)])
            thA0[4] = np.clip(thA0[4], -0.95, 0.95)
            thB0 = np.array([mH[i, 0], mA[i, 0], mH[i, 1], mA[i, 1], thD[i, 4]])
            fA = fair_yes(thA0, specs); fB = fair_yes(thB0, specs)
            for j, s in enumerate(specs):
                m = mid[n_, j]
                if not np.isfinite(m) or not (0.04 <= m <= 0.96) or s.family == "WINNER":
                    continue
                pS = surv(thC, s.var, s.k)       # moneyness on the survival scale
                bucket = "lower_tail" if pS > 0.85 else "body_low" if pS > 0.65 else "centre" if pS >= 0.35 else "body_high" if pS >= 0.15 else "upper_tail"
                sg = 1.0 if s.sign > 0 else -1.0
                st = fam_stats.setdefault((s.var, bucket), [])
                st.append((sg * (m - fC[j]), abs(m - fC[j]), hs[n_, j], abs(m - fC[j]) > hs[n_, j], abs(fD[j] - m), abs(fA[j] - m), abs(fB[j] - m),
                           abs(fD[j] - fC[j])))
                if np.isfinite(res_yes[j]) and 0.15 <= m <= 0.85:
                    bb = brier[split[g]].setdefault(s.var, [])
                    bb.append(((m - res_yes[j]) ** 2, (fC[j] - res_yes[j]) ** 2, (fD[j] - res_yes[j]) ** 2, games.index(g)))
    A = {k: np.concatenate(v) for k, v in acc.items()}
    n = len(A["d_sum"])
    sig = lambda zk: float(np.mean(np.abs(A[zk]) >= 2))
    cal["n_obs_15s"] = int(n); cal["n_games"] = len(acc["d_sum"])
    cal["mean_disagreement"] = dict(
        d_sum_pts_q=q(A["d_sum"]), d_sum_abs_mean=float(np.mean(np.abs(A["d_sum"]))), d_sum_share_sig=sig("z_sum"),
        d_diff_pts_q=q(A["d_diff"]), d_diff_abs_mean=float(np.mean(np.abs(A["d_diff"]))), d_diff_share_sig=sig("z_diff"),
        dH_q=q(A["dH"]), dA_q=q(A["dA"]),
        share_absdH_ge1_and_z2=float(np.mean((np.abs(A["dH"]) >= 1) & (np.abs(A["zH"]) >= 2))),
        share_absdA_ge1_and_z2=float(np.mean((np.abs(A["dA"]) >= 1) & (np.abs(A["zA"]) >= 2))),
        share_absdH_ge1p5_and_z2=float(np.mean((np.abs(A["dH"]) >= 1.5) & (np.abs(A["zH"]) >= 2))))
    cal["persistence_absdH_ge1"] = {str(k): dict(n=int(len(np.vstack(v))), still_ge1=float(np.vstack(v)[:, 0].mean()), same_sign=float(np.vstack(v)[:, 1].mean()))
                                    for k, v in persist.items() if v}
    cal["variance_disagreement"] = dict(ln_VB_over_VA_q=q(A["lnV"]), ratio_median=float(np.exp(np.median(A["lnV"]))), share_sig=sig("zV"),
                                        share_sig_positive=float(np.mean(A["zV"] >= 2)), share_sig_negative=float(np.mean(A["zV"] <= -2)),
                                        by_tau={f"{lo:.2f}-{hi:.2f}": float(np.exp(np.median(A["lnV"][(A["tau"] > lo) & (A["tau"] <= hi)])))
                                                for lo, hi in ((0.75, 1.0), (0.5, 0.75), (0.25, 0.5), (0.04, 0.25))})
    cal["correlation"] = dict(rho_implied_AB_q=q(A["rho_impl"]), rho_joint_C_q=q(A["rho_C"]), rho_model_D_q=q(A["rho_D"]),
                              share_implied_outside_unit=float(np.mean(np.abs(A["rho_impl"]) > 1)))
    cal["skew"] = {v: dict(q=q(A["sk" + v]), share_sig=sig("zsk" + v), share_sig_pos=float(np.nanmean(A["zsk" + v] >= 2)),
                           share_sig_neg=float(np.nanmean(A["zsk" + v] <= -2))) for v in "TMHA"}
    cal["widths_pts"] = {v: q(A["s" + v]) for v in "TMHA"}
    cal["joint_fit_chi2_per_dof_q"] = q(A["chiC"])
    tab = {}
    for (var, bucket), v in sorted(fam_stats.items()):
        a = np.array(v, float)
        tab[f"{var}:{bucket}"] = dict(n=int(len(a)), signed_mid_minus_C_c=round(100 * a[:, 0].mean(), 3), abs_mid_minus_C_c=round(100 * a[:, 1].mean(), 3),
                                      half_spread_c=round(100 * a[:, 2].mean(), 3), share_C_outside_quote=round(float(a[:, 3].mean()), 4),
                                      abs_D_minus_mid_c=round(100 * a[:, 4].mean(), 3), abs_A0_minus_mid_c=round(100 * a[:, 5].mean(), 3),
                                      abs_B0_minus_mid_c=round(100 * a[:, 6].mean(), 3), abs_D_minus_C_c=round(100 * a[:, 7].mean(), 3))
    cal["by_ladder_and_moneyness"] = tab
    bt = {}
    for s, d in brier.items():
        for var, v in d.items():
            a = np.array(v)
            # game-clustered difference D - market
            gid = a[:, 3]
            diffs = [np.mean(a[gid == g_, 2] - a[gid == g_, 0]) for g_ in np.unique(gid)]
            diffC = [np.mean(a[gid == g_, 1] - a[gid == g_, 0]) for g_ in np.unique(gid)]
            bt[f"{s}:{var}"] = dict(n=int(len(a)), games=int(len(diffs)), brier_mid=round(float(a[:, 0].mean()), 5), brier_C=round(float(a[:, 1].mean()), 5),
                                    brier_D=round(float(a[:, 2].mean()), 5), D_minus_mid=round(float(np.mean(diffs)), 5),
                                    D_minus_mid_se=round(float(np.std(diffs, ddof=1) / np.sqrt(len(diffs))), 5),
                                    C_minus_mid=round(float(np.mean(diffC)), 5), C_minus_mid_se=round(float(np.std(diffC, ddof=1) / np.sqrt(len(diffC))), 5))
    cal["brier_at_the_money_contracts"] = bt
    json.dump(dict(anchors=anchors), open(f"{OUT}/anchors.json", "w"), indent=0)
    json.dump(cal, open(f"{OUT}/calibration.json", "w"), indent=1)
    print(json.dumps({k: cal[k] for k in ("mean_disagreement", "variance_disagreement", "correlation", "persistence_absdH_ge1")}, indent=1))


if __name__ == "__main__":
    main()
