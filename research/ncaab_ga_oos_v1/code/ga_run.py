"""python ga_run.py prep | real | wf | rs | null N | freeze   (DEV only; reads no row dated >= 2026-11-28)"""
import sys, json, time, hashlib, multiprocessing as mp
sys.path.insert(0, "/Users/user/Desktop/Momento/research/ncaab_ga_oos_v1/code")
from ga_core import *
OUTD = ROOT / "out"; POP, GENS, MUT, ELITE = 200, 40, 0.08, 5

def dev_data():
    df, arr = load_panel(["archive", "recorder"]); assert df.date.max() < "2026-11-28"
    df = add_history(df); df["fold"] = assign_folds(df); return Data(df, arr)

def run_ga(D, seed, view=None, fold_ok=None, mins=None, pop=POP, gens=GENS, cache=None):
    r = np.random.default_rng(seed); kw = dict(view=view, fold_ok=fold_ok, **(mins or {})); cache = {} if cache is None else cache
    def fit(g):
        v = cache.get(g)
        if v is None: v = evaluate(D, g, **kw); cache[g] = v
        return v[0]
    P = [rand_genome(r) for _ in range(pop)]
    for gen in range(gens):
        F = np.array([fit(g) for g in P]); order = np.argsort(-F); nxt = [P[i] for i in order[:ELITE]]
        while len(nxt) < pop:
            if r.random() < 0.10: nxt.append(rand_genome(r)); continue
            a = max((r.integers(pop) for _ in range(3)), key=lambda i: F[i]); b = max((r.integers(pop) for _ in range(3)), key=lambda i: F[i])
            c = [P[a][i] if r.random() < .5 else P[b][i] for i in range(len(GENES))]
            for i, k in enumerate(GENES):
                if r.random() < MUT: c[i] = int(r.integers(len(DOM[k])))
            nxt.append(tuple(c))
        P = nxt
    F = [(fit(g), g) for g in P]; best = max(F)
    return best[1], best[0], cache

def rs(D, seed, B, view=None, fold_ok=None, mins=None):
    r = np.random.default_rng(seed); kw = dict(view=view, fold_ok=fold_ok, **(mins or {})); bf, bg = -1e9, None
    for _ in range(B):
        g = rand_genome(r); f = evaluate(D, g, **kw)[0]
        if f > bf: bf, bg = f, g
    return bg, bf

def null_one(args):
    seed, = args; r = np.random.default_rng(10_000 + seed); view = DEV.perm_view(r)
    g, f, c = run_ga(DEV, 50_000 + seed, view=view); ev = c[g][1]["ev"] if c[g][1] else None
    return dict(seed=seed, best_fit=f, best_ev=ev, B=len(c))

def jaccard(a, b): a, b = set(a), set(b); return len(a & b) / max(1, len(a | b))

if __name__ == "__main__":
    mode = sys.argv[1]; t0 = time.time(); DEV = dev_data(); print("dev entries", DEV.n, "games", DEV.df.espn_id.nunique(), "folds", DEV.df.drop_duplicates("espn_id").fold.value_counts().sort_index().to_dict(), flush=True)
    if mode == "real":
        g, f, c = run_ga(DEV, 1); B = len(c); fit_, det = evaluate(DEV, g, detail=True)
        rg, rf = rs(DEV, 2, B)
        # effective number of trials: participation ratio of per-game EV vectors over 500 random evaluated genomes
        keys = [k for k, v in c.items() if v[0] > -999]; r = np.random.default_rng(3); pick = [keys[i] for i in r.choice(len(keys), min(500, len(keys)), replace=False)]
        allg = {gid: i for i, gid in enumerate(DEV.df.espn_id.unique())}; M = np.zeros((len(pick), len(allg)))
        for i, k in enumerate(pick):
            _, d = evaluate(DEV, k, detail=True)
            if d: M[i, [allg[x] for x in d["game_ids"]]] = d["game_ev"]
        lam = np.linalg.eigvalsh(M @ M.T / M.shape[1]).clip(0); neff = float(lam.sum() ** 2 / (lam ** 2).sum())
        res = dict(best_genome=jsonable(decode(g)), genome_idx=list(g), fitness=f, metrics={k: v for k, v in det.items() if k not in ("game_ev", "game_ids", "loc_entries")}, distinct_genomes_evaluated=B, valid_genomes=len(keys),
                   random_search_best_fit=rf, random_search_B=B, n_eff=neff, deflated_ev=det["ev"] - det["se"] * math.sqrt(2 * math.log(max(neff, 2))), seconds=time.time() - t0)
        json.dump(res, open(OUTD / "real.json", "w"), indent=1, default=float); print(json.dumps(res, indent=1, default=float))
        import pickle; pickle.dump({k: v for k, v in c.items() if v[0] > -999}, open(OUTD / "real_cache.pkl", "wb"))
    if mode == "wf":
        out = []
        for k in (3, 4):
            ok = np.array([f < k for f in range(5)]); g, f, c = run_ga(DEV, 100 + k, fold_ok=ok, mins=dict(mingames=40, minfolds=3))
            ok_t = np.array([f == k for f in range(5)]); ft, dt_ = evaluate(DEV, g, fold_ok=ok_t, mingames=10, minfolds=1, minfold=1, detail=True)
            tr = evaluate(DEV, g, fold_ok=ok, mingames=40, minfolds=3, detail=True)[1]
            ge = dt_["game_ev"] if dt_ else np.array([]); se = ge.std(ddof=1) / math.sqrt(len(ge)) if len(ge) > 2 else float("nan")
            out.append(dict(train_folds=f"1-{k}", test_fold=k + 1, genome=jsonable(decode(g)), train_fitness=f, train_ev=tr["ev"] if tr else None, train_games=tr["games"] if tr else None,
                            test_games=int(len(ge)), test_ev=float(ge.mean()) if len(ge) else None, test_se=float(se) if len(ge) else None, test_settle_ev=dt_["settle_ev"] if dt_ else None))
        json.dump(out, open(OUTD / "wf.json", "w"), indent=1, default=float); print(json.dumps(out, indent=1, default=float))
    if mode == "null":
        N = int(sys.argv[2]); ctx = mp.get_context("fork")
        with ctx.Pool(4) as pool: res = pool.map(null_one, [(s,) for s in range(N)])
        json.dump(res, open(OUTD / "null.json", "w"), indent=1, default=float)
        bf = np.array([x["best_fit"] for x in res]); print("null best fitness: median %.2f p95 %.2f max %.2f" % (np.median(bf), np.percentile(bf, 95), bf.max()), "seconds", time.time() - t0)
    if mode == "freeze":
        import pickle; c = pickle.load(open(OUTD / "real_cache.pkl", "rb")); items = sorted(c.items(), key=lambda kv: -kv[1][0]); chosen, sets = [], []
        for g, v in items:
            _, d = evaluate(DEV, g, detail=True)
            if not d: continue
            s = set((int(g[0]), int(x)) for x in d["loc_entries"])
            if all(jaccard(s, t) < 0.5 for t in sets):
                chosen.append(dict(genome=jsonable(decode(g)), genome_idx=list(g), dev_fitness=v[0], dev={k: v_ for k, v_ in d.items() if k not in ("game_ev", "game_ids", "loc_entries")})); sets.append(s)
            if len(chosen) == 5: break
        p = OUTD / "frozen_candidates.json"; json.dump(dict(frozen_before_any_1128_row=True, candidates=chosen), open(p, "w"), indent=1, default=float)
        print(json.dumps(chosen, indent=1, default=float)[:3000])
