"""Build the two data packs and the scoring results from MACHINE runs + the pace-gap notebook's frozen parquet files.

  python build_packs.py <ncaab|nba>  ->  export/pack_public_<league>.json   (committed; box score + rules + MACHINE only, no market input)
                                          ~/MomentoArchive/gap/private/pack_private_<league>.json   (NEVER in the repo; Kalshi-derived)

Everything numeric is deterministic given runs.pkl (same seed -> same pmfs).
"""
import json, math, pickle, sys
import numpy as np, pandas as pd
from math import erf, sqrt
import gap_lib as L

LO, HI, KS = 20, 200, np.arange(20, 201)      # reset per league in main()
RNG = np.random.default_rng(20261130)
VERSION = "gap-2.0.0"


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


def fee_c(p, maker=True, n=100):
    return math.ceil(round((0.0175 if maker else 0.07) * n * p * (1 - p) * 100, 6)) / n if 0 < p < 1 else 0.0


def market_ncaab(G):
    """Private market records from the notebook's frozen NCAAB ladder files (read-only)."""
    E = pd.read_parquet(L.NB / "data/entries_1h.parquet")
    EM = pd.read_parquet(L.NB / "data/entry_moves_1h.parquet")
    GP = pd.read_parquet(L.NB / "data/gap_paths_1h.parquet").set_index("espn_id")
    E = E.merge(EM[["espn_id", "ticker", "bid_L15", "bid_L10", "bid_L5", "bid_L2"]], on=["espn_id", "ticker"], how="left")
    ms = L.LEAGUES["ncaab"]["marks"]
    nz = lambda v: None if pd.isna(v) else float(v)
    out = {}
    for _, g in G.iterrows():
        ent = E[E.espn_id == g.espn_id].sort_values("strike")
        gp = GP.loc[g.espn_id] if g.espn_id in GP.index else None
        out[g.espn_id] = dict(ev=str(g.event).replace("KXNCAAMBTOTAL-", ""), I=r(g.I, 2), sd=r(g.mkt_sd, 2), pre=r(g.pre_total, 1), g=r(g.gap, 4), spr=r(g.spread_med, 1), band=g.band,
                              lad=[[float(e.strike), int(e.no_bid), int(e.no_ask), int(e.no_wins), r(e.pnl_settle_c, 2), r(e.fee_in_c, 2)] + [nz(getattr(e, f"bid_L{m}")) for m in ms] for e in ent.itertuples()],
                              gp=None if gp is None else {m: [r(gp[f"S_L{m}"], 0), r(gp[f"I_L{m}"], 2), r(gp[f"gap_L{m}"], 4)] for m in ms})
    return out


def _quote_at(c, t):
    """First candle at/after t with both sides quoted (within 5 minutes), else None."""
    for ts, yb, ya in c:
        if ts >= t and yb is not None and ya is not None and ts - t <= 300:
            return yb, ya
    return None


def _median_sd(Ks, pover):
    """Market-implied median (p_over = 0.5) and sd ((K at p=.16 - K at p=.84)/2) from the ladder mids, linear interpolation on a monotone-fixed curve."""
    o = np.argsort(Ks); K = np.array(Ks)[o]; p = np.minimum.accumulate(np.array(pover)[o])
    def at(q):
        for i in range(len(K) - 1):
            if p[i] >= q >= p[i + 1] and p[i] > p[i + 1]:
                return K[i] + (p[i] - q) / (p[i] - p[i + 1]) * (K[i + 1] - K[i])
        return float("nan")
    I = at(0.5); k16, k84 = at(0.16), at(0.84)
    return I, ((k16 - k84) / 2 if np.isfinite(k16) and np.isfinite(k84) else float("nan"))


def market_nba(G):
    """Private market records from Kalshi KXNBATOTAL 1-minute candle closes (public GETs, ~/MomentoArchive/gap/nba_candles). Candle closes are NOT the book."""
    import gzip
    ms = L.LEAGUES["nba"]["marks"]; tm = L.LEAGUES["nba"]["total_min"]
    out = {}
    for _, g in G[G.season == "2026-27"].iterrows():
        f = L.ARCHIVE / "nba_candles" / f"{g.espn_id}.json.gz"
        if not f.exists():
            continue
        d = json.load(gzip.open(f)); th = d["t_half"] + 120
        q = {}
        for t, m in d["markets"].items():
            qq = _quote_at(m["c"], th)
            if qq and m["strike"] is not None and m["result"] in ("yes", "no"):
                q[t] = (float(m["strike"]), qq[0], qq[1], int(m["result"] == "no"), m["c"])
        if len(q) < 4:
            continue
        Ks = [v[0] for v in q.values()]; po = [(v[1] + v[2]) / 2 for v in q.values()]
        I, sd = _median_sd(Ks, po)
        if not np.isfinite(I):
            continue
        lad, gp = [], {}
        mq = {}
        for m in ms:
            tl = g[f"t_L{m}"]
            if pd.isna(tl):
                continue
            ks, ps, bids = [], [], {}
            for t, v in q.items():
                qq = _quote_at(v[4], tl)
                if qq:
                    ks.append(v[0]); ps.append((qq[0] + qq[1]) / 2); bids[t] = round(100 * (1 - qq[1]), 1)
            Im = _median_sd(ks, ps)[0] if len(ks) >= 4 else float("nan")
            S = g[f"S_L{m}"]
            if np.isfinite(Im) and pd.notna(S):
                gp[m] = [r(S, 0), r(Im, 2), r((((Im - S) / m) / (S / (tm - m)) - 1), 4)]
            mq[m] = bids
        for t, v in sorted(q.items(), key=lambda kv: kv[1][0]):
            nb, na = int(round(100 * (1 - v[2]))), int(round(100 * (1 - v[1])))
            if nb < 1 or na > 99 or na <= nb - 1:
                pass
            fee = fee_c(nb / 100)
            lad.append([v[0], nb, na, v[3], r(100 * v[3] - nb - fee, 2), r(fee, 2)] + [mq.get(m, {}).get(t) for m in ms])
        spr = float(np.median([x[2] - x[1] for x in lad]))
        out[g.espn_id] = dict(ev=d["event"].replace("KXNBATOTAL-", ""), I=r(I, 2), sd=r(sd, 2), pre=None, g=r(I / g.H1 - 2, 4), spr=r(spr, 1), band="", lad=lad, gp=gp or None)
    return out


def main(league):
    global LO, HI, KS
    C = L.LEAGUES[league]; LO, HI = C["pmf_lo"], C["pmf_hi"]; KS = np.arange(LO, HI + 1)
    G = L.load_games(league)
    run = pickle.load(open(L.ARCHIVE / f"runs_{league}.pkl", "rb"))
    cfg, runs = run["cfg"], {x["espn_id"]: x for x in run["runs"]}
    gj = json.loads((L.ARCHIVE / f"grid_{league}.json").read_text())
    ms = C["marks"]
    mk = market_ncaab(G) if league == "ncaab" else market_nba(G)
    sdref = 10.0 if league == "ncaab" else 15.0

    pub, priv, rows = [], {}, []
    for _, g in G.iterrows():
        mr = runs.get(g.espn_id)
        y2 = g.final_total - g.H1
        if g.espn_id in mk:
            priv[g.espn_id] = mk[g.espn_id]
        if mr is None:
            continue
        pm = np.array(mr["pmf"])
        mu, sd = mr["mean"], mr["sd"]
        base = pit_baseline(G, g)
        hs = mr["start"]
        rec = dict(id=g.espn_id, d=g.date, sp=g.split, S=int(g.H1), mg=int(g.margin), hs=list(hs), poss=r(g.poss, 1), fga=int(g.fga), fta=int(g.fta), ftm=int(g.ftm),
                   tpa=int(g.tpa), tpm=int(g.tpm), fh=int(g.foul_h), fa=int(g.foul_a), ppa=r(g.ppa, 3), xpa=r(g.xpa, 3), lk=r(g.luck_pts, 1),
                   F=int(g.final_total), ot=int(bool(g.ot)),
                   m=dict(mu=r(mu, 2), sd=r(sd, 2), q=[r(mr["q"][k], 1) for k in ("q05", "q25", "q50", "q75", "q95")], pmf=[round(float(v), 5) for v in pm],
                          pos2=r(mr["poss2h"], 1), pot=r(mr["p_ot"], 4),
                          tr={s_: [r(x, 2) for x in (mr["trips"][s_]["shooting"], mr["trips"][s_]["one_and_one"], mr["trips"][s_]["two"])] for s_ in ("home", "away")},
                          cf=[r(mr["common_fouls"]["home"], 2), r(mr["common_fouls"]["away"], 2)], gap=r(mu / g.H1 - 2, 4),
                          cg={str(k): [v["S"], r(v["E"], 2), r(v["gap"], 4), v["n"]] for k, v in mr["cond"].items()},
                          inp={k: r(v, 4) for k, v in mr["inp"].items() if k in ("p2", "p3", "ftp", "q3", "ft_share", "tov", "por")}),
                   pri=mr["prior"])
        pub.append(rec)
        k = priv.get(g.espn_id)
        I = k["I"] if k else float("nan"); msd = (k["sd"] if k and k["sd"] is not None else float("nan"))
        row = dict(id=g.espn_id, split=g.split, date=g.date, S=g.H1, y2=y2, F=g.final_total, mu=mu, sd=sd, mgap=mu / g.H1 - 2, luck=g.luck_pts,
                   crps_m=crps(pm, y2), I=I, mkt_sd=msd, gap=(k["g"] if k else float("nan")), ppa=g.ppa, xpa=g.xpa)
        row["crps_k"] = crps(norm_pmf(I - g.H1, msd), y2) if k and np.isfinite(msd) else float("nan")
        if base is not None:
            row["crps_b"] = crps(norm_pmf(*base), y2); row["mu_b"] = base[0]
        rows.append(row)
    D = pd.DataFrame(rows)
    D["grp"] = np.where(D.split == "DEV", "DEV", "EVAL")

    def summarize(d, cols):
        o = {"n": int(len(d))}
        for k_, c in cols.items():
            o[k_] = {"mean": r(d[c].mean(), 3), "ci": [r(v, 3) for v in boot(d[c])]}
        return o

    def pair(d, a, b):
        x = (d[a] - d[b]).dropna()
        return {"mean": r(x.mean(), 3), "ci": [r(v, 3) for v in boot(x)], "n": int(len(x))}

    res_pub, res_priv = {}, {}
    qd = {x["id"]: x["m"]["q"] for x in pub}
    for grp, d in (("DEV", D[D.grp == "DEV"]), ("EVAL", D[D.grp == "EVAL"]), ("ALL", D)):
        db = d.dropna(subset=["crps_b"])
        res_pub[grp] = {"machine": summarize(d, {"crps": "crps_m"}), "baseline_n": int(len(db)),
                        "baseline": summarize(db, {"crps": "crps_b"}) if len(db) else None,
                        "machine_minus_baseline_crps": pair(db, "crps_m", "crps_b") if len(db) else None,
                        "bias_pts": {"mean": r((d.mu - d.F).mean(), 2), "ci": [r(v, 2) for v in boot(d.mu - d.F)]},
                        "mae_pts": {"machine": r((d.mu - d.F).abs().mean(), 2)}, "z_sd": r(((d.F - d.mu) / d.sd).std(), 3),
                        "coverage_q05_q95": r(np.mean([qd[i][0] <= f <= qd[i][4] for i, f in zip(d.id, d.F)]) if len(d) else float("nan"), 3)}
        dm = d.dropna(subset=["crps_k"])
        if len(dm):
            res_priv[grp] = {"crps_market": summarize(dm, {"crps": "crps_k"}), "machine_minus_market_crps": pair(dm, "crps_m", "crps_k"),
                             "mae_market": r((dm.I - dm.F).abs().mean(), 2), "mae_machine": r((dm.mu - dm.F).abs().mean(), 2),
                             "bias_market": r((dm.I - dm.F).mean(), 2), "bias_machine": r((dm.mu - dm.F).mean(), 2),
                             "corr_model_market": r(np.corrcoef(dm.mu, dm.I)[0, 1], 3)}
            dbm = dm.dropna(subset=["crps_b"])
            if len(dbm):
                res_priv[grp]["market_minus_baseline_crps"] = pair(dbm, "crps_k", "crps_b")
    # ---- public: calibration of P(F < K) for model-centred lines (K = floor(mu) + off + .5)
    cal_rows = []
    for x in pub:
        cdf = np.cumsum(np.array(x["m"]["pmf"])); mu = x["m"]["mu"]
        for off in (-2, -1.5, -1, -.5, 0, .5, 1, 1.5, 2):
            K = math.floor(mu + off * sdref) + 0.5
            k2 = int(K - x["S"] - 0.5)
            p = float(cdf[min(max(k2 - LO, 0), len(cdf) - 1)])
            cal_rows.append(dict(id=x["id"], grp="DEV" if x["sp"] == "DEV" else "EVAL", off=off, p=p, y=int(x["F"] < K)))
    Cc = pd.DataFrame(cal_rows)
    bins = [0, .05, .15, .3, .5, .7, .85, .95, 1.0001]
    Cc["bin"] = pd.cut(Cc.p, bins, right=False, labels=False)
    cal = {}
    for grp, d in (("DEV", Cc[Cc.grp == "DEV"]), ("EVAL", Cc[Cc.grp == "EVAL"])):
        cal[grp] = [{"bin": int(b), "lo": bins[int(b)], "hi": bins[int(b) + 1], "n": int(len(q)), "p": r(q.p.mean(), 3), "freq": r(q.y.mean(), 3), "games": int(q.id.nunique())} for b, q in d.groupby("bin")]
        for row in cal[grp]:
            q = d[d.bin == row["bin"]]
            gm = q.groupby("id").y.agg(["sum", "count"])
            idx = RNG.integers(0, len(gm), (1000, len(gm)))
            fr = gm["sum"].values[idx].sum(1) / np.maximum(gm["count"].values[idx].sum(1), 1)
            row["ci"] = [r(np.quantile(fr, .025), 3), r(np.quantile(fr, .975), 3)]
    res_pub["calibration"] = cal
    D["resid"] = D.F - D.mu
    lk = [-99, -10, -3, 3, 10, 99] if league == "ncaab" else [-99, -14, -5, 5, 14, 99]
    D["lk_bin"] = pd.cut(D.luck, lk, labels=[f"<={lk[1]}", f"{lk[1]}..{lk[2]}", f"{lk[2]}..{lk[3]}", f"{lk[3]}..{lk[4]}", f">={lk[4]}"])
    res_pub["luck_resid"] = [{"bin": str(b), "n": int(len(q)), "resid": r(q.resid.mean(), 2), "ci": [r(v, 2) for v in boot(q.resid)]} for b, q in D.groupby("lk_bin", observed=True)]
    mgb = [-1, -.05, .05, .1, .15, 5] if league == "ncaab" else [-1, -.04, -.01, .02, .05, 5]
    D["mg_bin"] = pd.cut(D.mgap, mgb, labels=[f"<{mgb[1]*100:g}%", f"{mgb[1]*100:g}..{mgb[2]*100:g}%", f"{mgb[2]*100:g}..{mgb[3]*100:g}%", f"{mgb[3]*100:g}..{mgb[4]*100:g}%", f">={mgb[4]*100:g}%"])
    res_pub["mgap_resid"] = [{"bin": str(b), "n": int(len(q)), "resid": r(q.resid.mean(), 2), "ci": [r(v, 2) for v in boot(q.resid)]} for b, q in D.groupby("mg_bin", observed=True)]
    # ---- private: strike-level Brier / log loss
    pubd = {x["id"]: x for x in pub}
    sr = []
    for gid, pr in priv.items():
        x = pubd.get(gid)
        if x is None: continue
        cdf = np.cumsum(np.array(x["m"]["pmf"]))
        for K, nb, na, win, *_ in pr["lad"]:
            k2 = int(K - x["S"] - 0.5)
            sr.append(dict(id=gid, grp="DEV" if x["sp"] == "DEV" else "EVAL", dist=abs(K - pr["I"]), p_m=float(cdf[min(max(k2 - LO, 0), len(cdf) - 1)]), p_k=(nb + na) / 200.0, y=win))
    S = pd.DataFrame(sr)
    sc = 1.0 if league == "ncaab" else 1.5
    S["db"] = pd.cut(S.dist, [0, 5 * sc, 10 * sc, 20 * sc, 1000], labels=[f"0-{5*sc:g}", f"{5*sc:g}-{10*sc:g}", f"{10*sc:g}-{20*sc:g}", f"{20*sc:g}+"], right=False)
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
    # ---- private: gap decay slopes, final - I by big gap
    gps = pd.DataFrame([dict(id=i, gap=v["g"], **{f"gap_L{m}": (v["gp"] or {}).get(m, [None, None, None])[2] for m in ms}) for i, v in priv.items()])
    sl = {}
    for m in ms:
        z = gps[["gap", f"gap_L{m}"]].dropna().astype(float)
        sl[str(m)] = {"slope": r(np.polyfit(z.gap, z[f"gap_L{m}"], 1)[0], 3) if len(z) > 5 else None, "n": int(len(z))}
    res_priv["gap_slopes"] = sl
    Gm = G.set_index("espn_id")
    miss = pd.Series({i: Gm.loc[i, "final_total"] - v["I"] for i, v in priv.items()})
    lukk = pd.Series({i: Gm.loc[i, "luck_pts"] for i in priv if pd.notna(Gm.loc[i, "luck_pts"])})
    bg = C["big_gap"]
    big = [i for i, v in priv.items() if v["g"] >= bg]
    res_priv["gap50"] = {"thr": bg, "n": len(big), "miss": r(miss[big].mean(), 2) if big else None, "ci": [r(v, 2) for v in boot(miss[big])] if len(big) > 4 else [None, None],
                         "luck": r(lukk.reindex(big).mean(), 1), "luck_n": int(lukk.reindex(big).notna().sum()), "all_miss": r(miss.mean(), 2), "all_n": int(len(miss))}
    Dm = D.dropna(subset=["I"]).copy()
    Dm["mvm_pts"] = Dm.mu - Dm.I; Dm["mvm_sig"] = Dm.mvm_pts / Dm.sd
    res_priv["model_vs_market"] = {"pts": r(Dm.mvm_pts.mean(), 2), "sd_pts": r(Dm.mvm_pts.std(), 2), "sd_sig": r(Dm.mvm_sig.std(), 2), "n": int(len(Dm))}
    # ---- write
    meta = {"version": VERSION, "league": league, "league_label": C["label"], "half_min": C["half_min"], "total_min": C["total_min"], "marks": ms, "pmf_lo": LO,
            "rules_text": C["rules_text"], "machine_label": C["machine"], "data_through": str(G.date.max()), "games_total": int(len(G)), "games_with_box": len(pub),
            "machine": {"package": "ncaab/machine (ncaab_machine) kernel", "kernel": "ncaab-machine-kernel-0.1.0", "contract": "ncaab-machine-results/0.1",
                        "rules": C["rules_text"]["name"],
                        "maturity": "v0 scaffold, team-level, PROVISIONAL coefficients (never fitted on this league), no home-court term, validated on synthetic data only; "
                                    "run here from archived halftime states, classification retrospective_research",
                        "config": {k_: (None if v is None else float(v)) for k_, v in cfg.items()}, "grid": {"n_configs": len(gj["grid"]), "selected_on": gj["selected_on"], "best": gj["best"]}},
            "inputs": "observed first-half box (shooting, free throws, possessions" + (", turnovers, offensive rebounds" if league == "nba" else "") + ") shrunk toward point-in-time prior-date league rates; no market input; team fouls reset at the half by the rules",
            "split": {"DEV": "chronological development games (config chosen here)" if league == "ncaab" else "2025-26 regular season (config chosen on every 3rd game here)",
                      "EVAL": "later games, never used to choose" if league == "ncaab" else "2026-27 regular season through " + str(G.date.max()) + ", never used to choose"}}
    pub_pack = {"meta": {**meta, "layer": "public"}, "games": pub, "results": res_pub}
    (L.HERE / "export").mkdir(exist_ok=True)
    (L.HERE / f"export/pack_public_{league}.json").write_text(json.dumps(pub_pack, separators=(",", ":")))
    (L.ARCHIVE / "private").mkdir(parents=True, exist_ok=True)
    priv_pack = {"meta": {**meta, "layer": "private", "warning": "Kalshi-derived market data. Never publish; never commit."}, "market": priv, "results": res_priv}
    (L.ARCHIVE / f"private/pack_private_{league}.json").write_text(json.dumps(priv_pack, separators=(",", ":")))
    print(league, "public games", len(pub), "market games", len(priv))
    print(json.dumps(res_pub["EVAL"])[:500]); print(json.dumps(res_priv.get("EVAL"))[:700])


if __name__ == "__main__":
    main(sys.argv[1])
