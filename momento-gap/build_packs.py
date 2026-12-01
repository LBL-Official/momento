"""Build the two data packs and the scoring results from MACHINE runs + the pace-gap notebook's frozen parquet files.

  python build_packs.py     ->  export/pack_public.json   (committed; ESPN + rules + MACHINE only, no market input)
                                 ~/MomentoArchive/gap/private/pack_private.json   (NEVER in the repo; Kalshi-derived)

Everything numeric is deterministic given runs.pkl (same seed -> same pmfs).
"""
import json, math, pickle, sys
import numpy as np, pandas as pd
from math import erf, sqrt
import gap_lib as L

LO, HI = 20, 200
KS = np.arange(LO, HI + 1)
RNG = np.random.default_rng(20261130)
VERSION = "gap-1.0.0"


def ncdf(x): return 0.5 * (1 + np.vectorize(erf)(x / sqrt(2)))


def norm_pmf(mu, sd):
    """2H-points pmf on LO..HI from a Normal(mu, sd) discretised at integers (same scoring grid as MACHINE's pmf)."""
    edges = np.concatenate([[-np.inf], KS[:-1] + 0.5, [np.inf]])
    p = np.diff(ncdf((edges - mu) / max(sd, 1e-6)))
    return p / p.sum()


def crps(p, y): return float(((np.cumsum(p) - (y <= KS)) ** 2).sum())


def boot(x, B=2000):
    x = np.asarray(x, float); x = x[np.isfinite(x)]
    if len(x) < 5: return [float("nan")] * 2
    idx = RNG.integers(0, len(x), (B, len(x)))
    m = x[idx].mean(1)
    return [float(np.quantile(m, .025)), float(np.quantile(m, .975))]


def r(x, n=2):
    return None if x is None or not np.isfinite(x) else round(float(x), n)


def pit_baseline(G, g):
    """Public statistical baseline: 2H points ~ Normal(a + b*H1, resid sd) with (a, b, sd) fit on games dated strictly before g (>=30 games)."""
    P = G[(G.date < g.date) & G.poss.notna()]
    if len(P) < L.MIN_PRIOR_GAMES:
        return None
    y = (P.final_total - P.H1).values; x = P.H1.values
    b, a = np.polyfit(x, y, 1)
    sd = float(np.std(y - (a + b * x), ddof=2))
    return a + b * g.H1, sd


def main():
    G = L.load_games()
    run = pickle.load(open(L.ARCHIVE / "runs.pkl", "rb"))
    cfg, runs = run["cfg"], {x["espn_id"]: x for x in run["runs"]}
    gj = json.loads((L.ARCHIVE / "grid.json").read_text())
    E = pd.read_parquet(L.NB / "data/entries_1h.parquet")
    EM = pd.read_parquet(L.NB / "data/entry_moves_1h.parquet")
    GP = pd.read_parquet(L.NB / "data/gap_paths_1h.parquet").set_index("espn_id")
    E = E.merge(EM[["espn_id", "ticker", "bid_L15", "bid_L10", "bid_L5", "bid_L2", "bid_nto"]], on=["espn_id", "ticker"], how="left")

    pub, priv, rows = [], {}, []
    for _, g in G.iterrows():
        mr = runs.get(g.espn_id)
        y2 = g.final_total - g.H1
        # ----- private (market) record: every game
        ent = E[E.espn_id == g.espn_id].sort_values("strike")
        gp = GP.loc[g.espn_id] if g.espn_id in GP.index else None
        pr = dict(ev=str(g.event).replace("KXNCAAMBTOTAL-", ""), I=r(g.I, 2), sd=r(g.mkt_sd, 2), pre=r(g.pre_total, 1), g=r(g.gap, 4), spr=r(g.spread_med, 1), band=g.band, src=g.src if isinstance(g.src, str) else "archive",
                  lad=[[float(e.strike), int(e.no_bid), int(e.no_ask), int(e.no_wins), r(e.pnl_settle_c, 2), r(e.fee_in_c, 2),
                        None if pd.isna(e.bid_L15) else float(e.bid_L15), None if pd.isna(e.bid_L10) else float(e.bid_L10),
                        None if pd.isna(e.bid_L5) else float(e.bid_L5), None if pd.isna(e.bid_L2) else float(e.bid_L2)] for e in ent.itertuples()],
                  gp=None if gp is None else {m: [r(gp[f"S_L{m}"], 0), r(gp[f"I_L{m}"], 2), r(gp[f"gap_L{m}"], 4)] for m in (15, 10, 5, 2)})
        priv[g.espn_id] = pr
        if mr is None:
            continue
        pm = np.array(mr["pmf"])
        mu, sd = mr["mean"], mr["sd"]
        base = pit_baseline(G, g)
        rec = dict(id=g.espn_id, d=g.date, sp=g.split, S=int(g.H1), mg=int(g.margin), hs=list(mr["start"]), poss=r(g.poss, 1), fga=int(g.fga), fta=int(g.fta), ftm=int(g.ftm),
                   tpa=int(g.tpa), tpm=int(g.tpm), fh=int(g.foul_h), fa=int(g.foul_a), ppa=r(g.ppa, 3), xpa=r(g.xpa, 3), lk=r(g.luck_pts, 1),
                   F=int(g.final_total), ot=int(bool(g.ot)),
                   m=dict(mu=r(mu, 2), sd=r(sd, 2), q=[r(mr["q"][k], 1) for k in ("q05", "q25", "q50", "q75", "q95")], pmf=[round(float(v), 5) for v in pm],
                          pos2=r(mr["poss2h"], 1), pot=r(mr["p_ot"], 4),
                          tr={s: [r(x, 2) for x in (mr["trips"][s]["shooting"], mr["trips"][s]["one_and_one"], mr["trips"][s]["two"])] for s in ("home", "away")},
                          cf=[r(mr["common_fouls"]["home"], 2), r(mr["common_fouls"]["away"], 2)], gap=r(mu / g.H1 - 2, 4),
                          cg={str(k): [v["S"], r(v["E"], 2), r(v["gap"], 4), v["n"]] for k, v in mr["cond"].items()},
                          inp={k: r(v, 4) for k, v in mr["inp"].items() if k in ("p2", "p3", "ftp", "q3", "ft_share")}),
                   pri=mr["prior"])
        pub.append(rec)
        row = dict(id=g.espn_id, split=g.split, date=g.date, S=g.H1, y2=y2, F=g.final_total, mu=mu, sd=sd, mgap=mu / g.H1 - 2, luck=g.luck_pts,
                   crps_m=crps(pm, y2), I=g.I, mkt_sd=g.mkt_sd, gap=g.gap, ppa=g.ppa, xpa=g.xpa)
        row["crps_k"] = crps(norm_pmf(g.I - g.H1, g.mkt_sd), y2)
        if base is not None:
            row["crps_b"] = crps(norm_pmf(*base), y2); row["mu_b"] = base[0]
        rows.append(row)
    D = pd.DataFrame(rows)
    D["grp"] = np.where(D.split == "DEV", "DEV", "EVAL")

    def summarize(d, cols):
        o = {"n": int(len(d))}
        for k, c in cols.items():
            o[k] = {"mean": r(d[c].mean(), 3), "ci": [r(v, 3) for v in boot(d[c])]}
        return o

    def pair(d, a, b):
        x = (d[a] - d[b]).dropna()
        return {"mean": r(x.mean(), 3), "ci": [r(v, 3) for v in boot(x)], "n": int(len(x))}

    res_pub, res_priv = {}, {}
    for grp, d in (("DEV", D[D.grp == "DEV"]), ("EVAL", D[D.grp == "EVAL"]), ("ALL", D)):
        db = d.dropna(subset=["crps_b"])
        d = d.assign(err_m=d.mu - (d.F), err_b=np.nan)
        res_pub[grp] = {"machine": summarize(d, {"crps": "crps_m"}), "baseline_n": int(len(db)),
                        "baseline": summarize(db, {"crps": "crps_b"}) if len(db) else None,
                        "machine_minus_baseline_crps": pair(db, "crps_m", "crps_b") if len(db) else None,
                        "bias_pts": {"mean": r((d.mu - d.F).mean(), 2), "ci": [r(v, 2) for v in boot(d.mu - d.F)]},
                        "mae_pts": {"machine": r((d.mu - d.F).abs().mean(), 2)},
                        "z_sd": r(((d.F - d.mu) / d.sd).std(), 3), "coverage_q05_q95": None}
        # interval coverage (public): share of finals inside MACHINE q05..q95
        qd = {x["id"]: x["m"]["q"] for x in pub}
        cov = np.mean([qd[i][0] <= f <= qd[i][4] for i, f in zip(d.id, d.F)]) if len(d) else float("nan")
        res_pub[grp]["coverage_q05_q95"] = r(cov, 3)
        res_priv[grp] = {"crps_market": summarize(d, {"crps": "crps_k"}), "machine_minus_market_crps": pair(d, "crps_m", "crps_k"),
                         "mae_market": r((d.I - d.F).abs().mean(), 2), "mae_machine": r((d.mu - d.F).abs().mean(), 2),
                         "bias_market": r((d.I - d.F).mean(), 2), "bias_machine": r((d.mu - d.F).mean(), 2),
                         "corr_model_market": r(np.corrcoef(d.mu, d.I)[0, 1], 3)}
        if len(db):
            res_priv[grp]["market_minus_baseline_crps"] = pair(db.assign(crps_k=db.crps_k), "crps_k", "crps_b")
    # ---- public: calibration of P(F < K) for model-centred strikes (K = round(mu)+off+.5)
    cal_rows = []
    pubd = {x["id"]: x for x in pub}
    for x in pub:
        pm = np.array(x["m"]["pmf"]); cdf = np.cumsum(pm); mu = x["m"]["mu"]
        for off in (-20, -15, -10, -5, 0, 5, 10, 15, 20):
            K = math.floor(mu) + off + 0.5
            k2 = int(K - x["S"] - 0.5)                     # P(2H points <= k2) = P(F < K)
            p = float(cdf[min(max(k2 - LO, 0), len(cdf) - 1)])
            cal_rows.append(dict(id=x["id"], grp="DEV" if x["sp"] == "DEV" else "EVAL", off=off, p=p, y=int(x["F"] < K)))
    C = pd.DataFrame(cal_rows)
    bins = [0, .05, .15, .3, .5, .7, .85, .95, 1.0001]
    C["bin"] = pd.cut(C.p, bins, right=False, labels=False)
    cal = {}
    for grp, d in (("DEV", C[C.grp == "DEV"]), ("EVAL", C[C.grp == "EVAL"])):
        cal[grp] = [{"bin": int(b), "lo": bins[int(b)], "hi": bins[int(b) + 1], "n": int(len(q)), "p": r(q.p.mean(), 3), "freq": r(q.y.mean(), 3),
                     "games": int(q.id.nunique())} for b, q in d.groupby("bin")]
        # game-clustered CI of the frequency
        for row in cal[grp]:
            q = d[d.bin == row["bin"]]
            gm = q.groupby("id").y.agg(["sum", "count"])
            idx = RNG.integers(0, len(gm), (1000, len(gm)))
            fr = gm["sum"].values[idx].sum(1) / np.maximum(gm["count"].values[idx].sum(1), 1)
            row["ci"] = [r(np.quantile(fr, .025), 3), r(np.quantile(fr, .975), 3)]
    res_pub["calibration"] = cal
    # luck terciles vs model residual (public)
    D["resid"] = D.F - D.mu
    D["lk_bin"] = pd.cut(D.luck, [-99, -10, -3, 3, 10, 99], labels=["<=-10", "-10..-3", "-3..3", "3..10", ">=10"])
    res_pub["luck_resid"] = [{"bin": str(b), "n": int(len(q)), "resid": r(q.resid.mean(), 2), "ci": [r(v, 2) for v in boot(q.resid)]} for b, q in D.groupby("lk_bin", observed=True)]
    # public: model gap bands
    D["mg_bin"] = pd.cut(D.mgap, [-1, -.05, .05, .1, .15, 5], labels=["<-5%", "-5..5%", "5..10%", "10..15%", ">=15%"])
    res_pub["mgap_resid"] = [{"bin": str(b), "n": int(len(q)), "resid": r(q.resid.mean(), 2), "ci": [r(v, 2) for v in boot(q.resid)]} for b, q in D.groupby("mg_bin", observed=True)]
    # ---- private: strike-level Brier / log loss, MACHINE vs market mid vs market normal (moneyness vs market line)
    sr = []
    for gid, pr in priv.items():
        x = pubd.get(gid)
        if x is None: continue
        cdf = np.cumsum(np.array(x["m"]["pmf"]))
        for K, nb, na, win, *_ in pr["lad"]:
            k2 = int(K - x["S"] - 0.5)
            pm_ = float(cdf[min(max(k2 - LO, 0), len(cdf) - 1)])
            mid = (nb + na) / 200.0
            sr.append(dict(id=gid, grp="DEV" if x["sp"] == "DEV" else "EVAL", dist=abs(K - pr["I"]), p_m=pm_, p_k=mid, y=win))
    S = pd.DataFrame(sr)
    S["db"] = pd.cut(S.dist, [0, 5, 10, 20, 100], labels=["0-5", "5-10", "10-20", "20+"], right=False)
    cl = lambda p: np.clip(p, .01, .99)
    S["b_m"] = (S.p_m - S.y) ** 2; S["b_k"] = (S.p_k - S.y) ** 2
    S["l_m"] = -(S.y * np.log(cl(S.p_m)) + (1 - S.y) * np.log(1 - cl(S.p_m))); S["l_k"] = -(S.y * np.log(cl(S.p_k)) + (1 - S.y) * np.log(1 - cl(S.p_k)))
    res_priv["strikes"] = {}
    for grp, d in (("DEV", S[S.grp == "DEV"]), ("EVAL", S[S.grp == "EVAL"])):
        out = []
        for b, q in d.groupby("db", observed=True):
            gm = q.groupby("id")[["b_m", "b_k", "l_m", "l_k"]].mean()
            diff = (gm.b_m - gm.b_k).values; diffl = (gm.l_m - gm.l_k).values
            out.append({"dist": str(b), "n": int(len(q)), "games": int(len(gm)), "brier_m": r(q.b_m.mean(), 4), "brier_k": r(q.b_k.mean(), 4),
                        "dbrier": r(diff.mean(), 4), "dbrier_ci": [r(v, 4) for v in boot(diff)], "dlog": r(diffl.mean(), 4), "dlog_ci": [r(v, 4) for v in boot(diffl)]})
        res_priv["strikes"][grp] = out
    # ---- private: gap decay slopes, final - I by gap band (recomputed here from the frozen parquet)
    Gm = G[G.poss.notna()].set_index("espn_id")
    gps = GP.join(G.set_index("espn_id")[["gap"]], how="inner")
    sl = {}
    for m in (15, 10, 5, 2):
        z = gps[["gap", f"gap_L{m}"]].dropna()
        sl[str(m)] = {"slope": r(np.polyfit(z.gap, z[f"gap_L{m}"], 1)[0], 3), "n": int(len(z))}
    res_priv["gap_slopes"] = sl
    hi = G[G.gap >= 0.5]
    res_priv["gap50"] = {"n": int(len(hi)), "miss": r(hi.miss.mean(), 2), "ci": [r(v, 2) for v in boot(hi.miss)], "luck": r(hi.luck_pts.mean(), 1), "luck_n": int(hi.luck_pts.notna().sum()),
                         "all_miss": r(G.miss.mean(), 2)}
    # model-vs-market gap
    D["mvm_pts"] = D.mu - D.I; D["mvm_sig"] = D.mvm_pts / D.sd
    res_priv["model_vs_market"] = {"pts": r(D.mvm_pts.mean(), 2), "sd_pts": r(D.mvm_pts.std(), 2), "sd_sig": r(D.mvm_sig.std(), 2)}
    # ---- write
    meta = {"version": VERSION, "data_through": str(G.date.max()), "games_total": int(len(G)), "games_with_box": len(pub),
            "machine": {"package": "ncaab/machine (ncaab_machine)", "kernel": "ncaab-machine-kernel-0.1.0", "contract": "ncaab-machine-results/0.1", "rules": "ncaab/rules 2026-27 (canonical adapter)",
                        "maturity": "v0 scaffold, team-level, PROVISIONAL college coefficients, no home-court term, validated on synthetic data only; "
                                    "run here from archived halftime states, classification retrospective_research",
                        "config": {k: (None if v is None else float(v)) for k, v in cfg.items()}, "grid": {"n_configs": len(gj["grid"]), "selected_on": gj["selected_on"], "best": gj["best"]}},
            "inputs": "observed first-half ESPN box (shooting, free throws, possessions) shrunk toward PIT prior-date league rates; no market input; fouls reset at the half by the rules engine",
            "split": {"DEV": "chronological development games (config chosen here)", "EVAL": "later games, never used to choose"}}
    pub_pack = {"meta": {**meta, "layer": "public"}, "games": pub, "results": res_pub}
    (L.HERE / "export").mkdir(exist_ok=True)
    (L.HERE / "export/pack_public.json").write_text(json.dumps(pub_pack, separators=(",", ":")))
    (L.ARCHIVE / "private").mkdir(parents=True, exist_ok=True)
    # private: reuse each public game for the games list; add market fields keyed by id, plus all-games rows without a MACHINE run
    nobox = [dict(id=g.espn_id, d=g.date, sp=g.split, S=int(g.H1), F=int(g.final_total), ot=int(bool(g.ot)), nobox=1) for _, g in G[~G.espn_id.isin(pubd)].iterrows()]
    priv_pack = {"meta": {**meta, "layer": "private", "warning": "Kalshi-derived market data. Never publish; never commit."}, "market": priv, "nobox_games": nobox, "results": res_priv}
    (L.ARCHIVE / "private/pack_private.json").write_text(json.dumps(priv_pack, separators=(",", ":")))
    print("public games", len(pub), "private", len(priv), json.dumps(res_pub["EVAL"])[:600])
    print(json.dumps(res_priv["EVAL"])[:900])


if __name__ == "__main__":
    main()
