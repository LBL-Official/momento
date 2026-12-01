"""Run MACHINE-NCAAB from every archived halftime state.

  python run_machine.py grid    # DEV-only config grid (chronological: selection uses DEV games only), writes ~/MomentoArchive/gap/grid.json
  python run_machine.py final   # chosen config (+ DEV-measured pace shock) on every game with an ESPN box -> runs.pkl

The grid is small and declared up front (ratio of 2H to 1H possessions, weight on the observed 1H pace, shrink of the
observed 1H shooting). The choice is made on DEV by mean CRPS of the 2H-points forecast; EVAL1/EVAL2 are never used to choose.
"""
import itertools, json, pickle, sys, time
from multiprocessing import Pool
import numpy as np, pandas as pd
import gap_lib as L

LO, HI = 20, 200
GRID = [dict(ratio=r, w=w, K=K) for r, w, K in itertools.product([1.00, 1.05, 1.10], [0.6, 1.0], [0.0, 400.0, 1e9])]
G = None


def _init():
    global G, GP
    G = L.load_games()
    GP = pd.read_parquet(L.NB / "data/gap_paths_1h.parquet").set_index("espn_id")


def crps_pmf(p, y):
    cdf = np.cumsum(p)
    k = np.arange(LO, HI + 1)
    return float(((cdf - (y <= k)) ** 2).sum())


def one(args):
    i, cfg, n = args
    r = G.iloc[i]
    pr = L.league_prior(G, r.date)
    res, inp, tg, dsc, (h, a) = L.run_halftime(r, pr, cfg, n)
    p = L.pmf_2h(res, h, a, LO, HI)
    y = r.final_total - r.H1
    mean = float((np.arange(LO, HI + 1) * p).sum())
    var = float(((np.arange(LO, HI + 1) - mean) ** 2 * p).sum())
    return dict(i=i, crps=crps_pmf(p, y), mean=mean, var=var, y=float(y))


def usable():
    g = L.load_games()
    return g.index[g.poss.notna() & g.fga.notna() & g.margin.notna()].tolist()


def grid():
    g = L.load_games()
    dev = [i for i in usable() if g.split[i] == "DEV"]
    out = []
    part = L.ARCHIVE / "grid_partial.jsonl"                     # resumable: finished configs are appended here
    done = [json.loads(x) for x in part.read_text().splitlines()] if part.exists() else []
    out = list(done)
    key = lambda c: (c["ratio"], c["w"], c["K"])
    have = {key(c) for c in done}
    with Pool(4, initializer=_init, maxtasksperchild=200) as P:
        for cfg in GRID:
            if key(cfg) in have or (cfg["ratio"] >= 1.10 and (cfg["K"] == 0.0 or (cfg["w"] == 1.0 and cfg["K"] > 1e8))):    # raw-shooting (K=0) was dominated at ratio 1.00 and 1.05 on DEV; and w=1.0 with K=inf dropped at 1.10 (compute); worker pool shrunk after jetsam killed workers on the loaded machine
                continue
            t = time.time()
            rs = P.map(one, [(i, cfg, 1000) for i in dev], chunksize=8)
            d = pd.DataFrame(rs)
            row = {**cfg, "n": len(d), "crps": float(d.crps.mean()), "bias": float((d["mean"] - d.y).mean()), "rmse": float(np.sqrt(((d["mean"] - d.y) ** 2).mean())),
                   "mean_var": float(d["var"].mean()), "resid_var": float(((d.y - d["mean"]) ** 2).mean())}
            out.append(row); print(row, round(time.time() - t, 1), "s", flush=True)
            with part.open("a") as fh: fh.write(json.dumps(row) + "\n")
    best = min(out, key=lambda r: r["crps"])
    L.ARCHIVE.mkdir(parents=True, exist_ok=True)
    (L.ARCHIVE / "grid.json").write_text(json.dumps({"grid": out, "best": best, "selected_on": "DEV only, mean CRPS of 2H points"}, indent=1))
    print("BEST", best)


def final():
    gj = json.loads((L.ARCHIVE / "grid.json").read_text())
    b = gj["best"]
    # pace shock: excess of DEV residual variance over the model variance, as a fraction of mean 2H points (kernel: sigma on log pace)
    exc = max(0.0, b["resid_var"] - b["mean_var"])
    g = L.load_games(); dev = g[(g.split == "DEV") & g.poss.notna()]
    sigma = float(np.sqrt(exc) / (dev.final_total - dev.H1).mean())
    cfg = dict(ratio=b["ratio"], w=b["w"], K=b["K"], sigma=sigma)
    print("config", cfg, flush=True)
    idx = usable()
    with Pool(4, initializer=_init, maxtasksperchild=200) as P:
        rs = P.map(full, [(i, cfg) for i in idx], chunksize=8)
    pickle.dump({"cfg": cfg, "grid_best": b, "runs": rs}, open(L.ARCHIVE / "runs.pkl", "wb"))
    print(len(rs), "games")


MARKS = [15, 10, 5, 2]


def full(args):
    i, cfg = args
    r = G.iloc[i]
    pr = L.league_prior(G, r.date)
    res, inp, tg, dsc, (h, a) = L.run_halftime(r, pr, cfg, 4000)
    M = L.machine(); SM = M["SM"]
    p = L.pmf_2h(res, h, a, LO, HI)
    tot = (res.home_final + res.away_final).astype(float)
    out = SM.build(res, M["rules"], {"gid": r.espn_id, "home": "home", "away": "away", "date_et": r.date}, {"classification": "retrospective_research"})
    per = {x["period"]: x for x in out["periods"]}
    tk = {s: out["teams"][s]["trip_kinds"] for s in ("home", "away")}
    # conditional expectation of the final total given the realised total score at each game-clock mark (kernel paths, +-w points)
    cond = {}
    gp = GP.loc[r.espn_id] if r.espn_id in GP.index else None
    if gp is not None:
        gstep = res.grid.sum(axis=2).astype(float)
        for m in MARKS:
            S, I_mkt_free = gp[f"S_L{m}"], None
            gi = int(round((2400 - 60 * m) / 30.0))
            col = gstep[:, gi]
            have = col >= 0
            for w in (3, 5, 8, 12):
                sel = have & (np.abs(col - S) <= w)
                if sel.sum() >= 150:
                    break
            if sel.sum() >= 30:
                e = float(tot[sel].mean())
                cond[m] = dict(S=float(S), n=int(sel.sum()), w=w, E=e, sd=float(tot[sel].std()),
                               gap=float(((e - S) / m) / (S / (40 - m)) - 1))
    return dict(i=i, espn_id=r.espn_id, cfg=cfg, inp=inp, target_poss=tg, dur_scale=dsc, start=(h, a), pmf_lo=LO, pmf=p.tolist(),
                mean=float(tot.mean()), sd=float(tot.std()), p_ot=float((res.n_ot > 0).mean()), poss2h=float(res.n_poss[res.n_ot == 0].mean()),
                q={k: float(np.quantile(tot, v)) for k, v in (("q05", .05), ("q25", .25), ("q50", .5), ("q75", .75), ("q95", .95))},
                trips=tk, common_fouls={s: out["teams"][s]["common_fouls_per_game"] for s in ("home", "away")},
                cond=cond, prior=pr["source"], n_prior=pr["n_prior"],
                classification="retrospective_research", rules=out["rules"], contract=out["contract"])


if __name__ == "__main__":
    {"grid": grid, "final": final}[sys.argv[1]]()
