"""Run the MACHINE kernel from every archived halftime state.

  python run_machine.py grid  <league>   # DEV-only config grid (chronological: selection uses DEV games only) -> ~/MomentoArchive/gap/grid_<league>.json
  python run_machine.py final <league>   # chosen config (+ DEV-measured pace shock) on every game with a box score -> runs_<league>.pkl

league: ncaab (DEV = Nov 3-22 2026 style chronological split from the notebook) | nba (DEV = 2025-26 regular season, every 3rd game; EVAL = 2026-27).
The grid is small and declared up front (ratio of 2H to 1H possessions, weight on observed 1H pace, shrink of observed 1H shooting). The choice is made on DEV by
mean CRPS of the 2H-points forecast; EVAL is never used to choose.
"""
import itertools, json, pickle, sys, time
from multiprocessing import Pool
import numpy as np, pandas as pd
import gap_lib as L

LEAGUE = None
G = None
GP = None
CFG = None

GRIDS = {
    "ncaab": [dict(ratio=r, w=w, K=K) for r, w, K in itertools.product([1.00, 1.05, 1.10], [0.6, 1.0], [0.0, 400.0, 1e9])],
    "nba": [dict(ratio=r, w=w, K=400.0) for r, w in itertools.product([0.96, 1.00, 1.04], [0.6, 1.0])] + [dict(ratio=1.00, w=0.6, K=1e9), dict(ratio=1.04, w=0.6, K=1e9), dict(ratio=0.98, w=0.6, K=400.0)]    # 0.98 added after the first pass bracketed zero bias between 0.96 and 1.00,
}


def _init(league):
    global G, GP, LEAGUE, CFG
    LEAGUE = league; CFG = L.LEAGUES[league]
    G = L.load_games(league)
    GP = pd.read_parquet(L.NB / "data/gap_paths_1h.parquet").set_index("espn_id") if league == "ncaab" else None


def crps_pmf(p, y, lo, hi):
    cdf = np.cumsum(p)
    k = np.arange(lo, hi + 1)
    return float(((cdf - (y <= k)) ** 2).sum())


def one(args):
    i, cfg, n = args
    r = G.iloc[i]
    lo, hi = CFG["pmf_lo"], CFG["pmf_hi"]
    pr = L.league_prior(G, r.date, LEAGUE)
    res, inp, tg, dsc, (h, a) = L.run_halftime(r, pr, cfg, n, league=LEAGUE)
    p = L.pmf_2h(res, h, a, lo, hi)
    y = r.final_total - r.H1
    ks = np.arange(lo, hi + 1)
    mean = float((ks * p).sum())
    var = float(((ks - mean) ** 2 * p).sum())
    return dict(i=i, crps=crps_pmf(p, y, lo, hi), mean=mean, var=var, y=float(y))


def usable(league):
    g = L.load_games(league)
    ok = g.poss.notna() & g.fga.notna() & g.margin.notna()
    return g.index[ok].tolist(), g


def dev_idx(league):
    ids, g = usable(league)
    dev = [i for i in ids if g.split[i] == "DEV"]
    return dev if league == "ncaab" else dev[::3]


def grid(league):
    dev = dev_idx(league)
    part = L.ARCHIVE / f"grid_partial_{league}.jsonl"                 # resumable: finished configs are appended here
    done = [json.loads(x) for x in part.read_text().splitlines()] if part.exists() else []
    out = list(done)
    key = lambda c: (c["ratio"], c["w"], c["K"])
    have = {key(c) for c in done}
    L.ARCHIVE.mkdir(parents=True, exist_ok=True)
    with Pool(4, initializer=_init, initargs=(league,), maxtasksperchild=200) as P:
        for cfg in GRIDS[league]:
            if key(cfg) in have:
                continue
            if league == "ncaab" and cfg["ratio"] == 1.10 and (cfg["K"] == 0.0 or (cfg["w"] == 1.0 and cfg["K"] > 1e8)):
                continue          # raw shooting (K=0) was dominated at ratio 1.00 and 1.05; w=1.0 with K=inf dropped at 1.10 (compute on a loaded machine)
            t = time.time()
            d = pd.DataFrame(P.map(one, [(i, cfg, 1000) for i in dev], chunksize=8))
            row = {**cfg, "n": len(d), "crps": float(d.crps.mean()), "bias": float((d["mean"] - d.y).mean()), "rmse": float(np.sqrt(((d["mean"] - d.y) ** 2).mean())),
                   "mean_var": float(d["var"].mean()), "resid_var": float(((d.y - d["mean"]) ** 2).mean())}
            out.append(row); print(row, round(time.time() - t, 1), "s", flush=True)
            with part.open("a") as fh: fh.write(json.dumps(row) + "\n")
    best = min(out, key=lambda r: r["crps"])
    (L.ARCHIVE / f"grid_{league}.json").write_text(json.dumps({"grid": out, "best": best, "selected_on": "DEV only, mean CRPS of 2H points" + ("" if league == "ncaab" else " (every 3rd 2025-26 game)")}, indent=1))
    print("BEST", best)


def final(league):
    b = json.loads((L.ARCHIVE / f"grid_{league}.json").read_text())["best"]
    g = L.load_games(league); dev = g[(g.split == "DEV") & g.poss.notna()]
    exc = max(0.0, b["resid_var"] - b["mean_var"])          # pace shock: excess of DEV residual variance over model variance, as a fraction of mean 2H points
    sigma = float(np.sqrt(exc) / (dev.final_total - dev.H1).mean())
    cfg = dict(ratio=b["ratio"], w=b["w"], K=b["K"], sigma=sigma)
    print("config", cfg, flush=True)
    ids, _ = usable(league)
    with Pool(4, initializer=_init, initargs=(league,), maxtasksperchild=200) as P:
        rs = P.map(full, [(i, cfg) for i in ids], chunksize=8)
    pickle.dump({"cfg": cfg, "grid_best": b, "runs": rs, "league": league}, open(L.ARCHIVE / f"runs_{league}.pkl", "wb"))
    print(len(rs), "games")


SC = None


def marks_S(r):
    """Realised total score at every whole game minute left (1 .. total-half-1), from the per-minute score files (ESPN / NBA play-by-play only)."""
    global SC
    tm, hm = CFG["total_min"], CFG["half_min"]
    if SC is None:
        SC = json.loads((L.ARCHIVE / ("ncaab_scores.json" if LEAGUE == "ncaab" else "nba_scores.json")).read_text())
    key = str(r.event).replace("KXNCAAMBTOTAL-", "") if LEAGUE == "ncaab" else r.espn_id
    arr = SC.get(key)
    if arr is None:
        return {}
    return {m: float(arr[tm - m]) for m in range(1, tm - hm) if arr[tm - m] is not None}


def full(args):
    i, cfg = args
    r = G.iloc[i]
    lo, hi = CFG["pmf_lo"], CFG["pmf_hi"]
    pr = L.league_prior(G, r.date, LEAGUE)
    res, inp, tg, dsc, (h, a) = L.run_halftime(r, pr, cfg, 4000, league=LEAGUE)
    M = L.machine(LEAGUE); SM = M["SM"]
    p = L.pmf_2h(res, h, a, lo, hi)
    tot = (res.home_final + res.away_final).astype(float)
    out = SM.build(res, M["rules"], {"gid": r.espn_id, "home": "home", "away": "away", "date_et": r.date}, {"classification": "retrospective_research"})
    cond = {}
    gstep = res.grid.sum(axis=2).astype(float)
    tm = CFG["total_min"]
    for m, S in marks_S(r).items():                       # E[final | realised total score at the mark] from the kernel's own paths (+-w points)
        gi = int(round((tm * 60 - 60 * m) / 30.0))
        col = gstep[:, gi]
        have = col >= 0
        for w in (3, 5, 8, 12):
            sel = have & (np.abs(col - S) <= w)
            if sel.sum() >= 150:
                break
        if sel.sum() >= 30:
            e = float(tot[sel].mean())
            cond[m] = dict(S=float(S), n=int(sel.sum()), w=w, E=e, sd=float(tot[sel].std()), gap=float(((e - S) / m) / (S / (tm - m)) - 1))
    return dict(i=i, espn_id=r.espn_id, cfg=cfg, inp=inp, target_poss=tg, dur_scale=dsc, start=(h, a), pmf_lo=lo, pmf=p.tolist(),
                mean=float(tot.mean()), sd=float(tot.std()), p_ot=float((res.n_ot > 0).mean()), poss2h=float(res.n_poss[res.n_ot == 0].mean()),
                q={k: float(np.quantile(tot, v)) for k, v in (("q05", .05), ("q25", .25), ("q50", .5), ("q75", .75), ("q95", .95))},
                trips={s: out["teams"][s]["trip_kinds"] for s in ("home", "away")}, common_fouls={s: out["teams"][s]["common_fouls_per_game"] for s in ("home", "away")},
                cond=cond, prior=pr["source"], n_prior=pr["n_prior"], classification="retrospective_research", rules=out["rules"], contract=out["contract"])


if __name__ == "__main__":
    {"grid": grid, "final": final}[sys.argv[1]](sys.argv[2])
