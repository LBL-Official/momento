"""M5-M8 DEV selection + walk-forward EVAL on the identity games (the 677 M1 EVAL games), benchmarks and paired comparison.
DEV (<= 2026-11-17) chooses every constant. EVAL (2026-11-18..11-30) is scored once, walk-forward (refit every ET date on games dated before it).
Outputs ~/MomentoArchive/ncaab/machine/v1/mm/{m5_spec.json,preds.pkl,results.json}. Heavy: run alone (RAM small, one process)."""
from __future__ import annotations
import hashlib, json, pickle, sys, time
import numpy as np, pandas as pd
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
import mm_common as C
from mm_common import S
from ncaab_machine.mm import baselines as B, walk as W

STAGE = sys.argv[1] if len(sys.argv) > 1 else "all"
t0 = time.time()
log = lambda *a: print(f"[{time.time()-t0:6.0f}s]", *a, flush=True)
h, layer, store, dev, ev = C.setup()
m5, m6, m7, m8 = (C.load_model_module(m) for m in ("m5", "m6", "m7", "m8"))
ids = [g for g in C.identity_gids() if g in h.by_gid]
G = h.by_gid
dev_games = [g for g in h.games if g["date"] <= S.SPLIT["dev_last"]]
PRED = {}                   # model -> {gid: {...}}
META = {}
PK = C.OUT / "preds.pkl"
if PK.exists():
    PRED, META = pickle.load(open(PK, "rb"))
save = lambda: pickle.dump((PRED, META), open(PK, "wb"))
ev_games = [G[g] for g in ids]

# ---------------------------------------------------------------- benchmarks
if STAGE in ("all", "bench"):
    elo = B.fit_elo(dev_games); META["elo"] = elo
    pr = B.Elo(elo["k"], elo["hfa"]).run(h.games)
    PRED["ELO"] = {g: {"p": float(S.ndtr(pr[g] / elo["sd"])), "margin": pr[g], "sd": elo["sd"]} for g in ids}
    flat = {}
    for d in ev:
        tr = h.before(d)
        pw = float(np.mean([g["hs"] > g["as"] for g in tr])); mu = float(np.mean([g["hs"] - g["as"] for g in tr])); sd = float(np.std([g["hs"] - g["as"] for g in tr]))
        tt = float(np.mean([g["hs"] + g["as"] for g in tr])); tsd = float(np.std([g["hs"] + g["as"] for g in tr]))
        for g in h.on(d):
            flat[g["gid"]] = {"p": pw, "margin": mu, "sd": sd, "total": tt, "tsd": tsd}
    PRED["FLAT"] = {g: flat[g] for g in ids if g in flat}
    lines = B.load_lines()
    PRED["MARKET"] = {g: {"p": p} for g, p in B.market_probs(lines, dev_games, ids).items()}
    log("benchmarks", elo, {k: len(v) for k, v in PRED.items()}); save()

# ---------------------------------------------------------------- M5
if STAGE in ("all", "m5"):
    spec = m5.tune(h, layer, dev, log=lambda *a: None)
    log("M5 spec", spec.lam_r, spec.lam_h, spec.lam_c, spec.lam_t, spec.level_window_days, "gamma", spec.gamma_flat, spec.gamma_rec, "sigma", spec.sigma_g, spec.sigma_t)
    import dataclasses
    json.dump(dataclasses.asdict(spec), open(C.OUT / "m5_spec.json", "w"), indent=1)
    for variant in ("recency", "flat", "none", "recency_v100"):
        sp = dataclasses.replace(spec, variant=variant.split("_")[0], **({"sigma_k": None, "sigma_a": None} if variant.endswith("v100") else {}))
        out = {}
        for d in ev:
            day = [G[g] for g in ids if G[g]["date"] == d]
            if not day: continue
            fit = m5.Fit(h.before(d), d, sp)
            for g in day:
                seed = int(hashlib.sha256(f"m5|{g['gid']}".encode()).hexdigest()[:8], 16)
                f = m5.forecast_game(fit, sp, layer, g, seed)
                out[g["gid"]] = {"p": f["p_home"], "margin": f["margin"]["mean"], "margin_sd": f["margin"]["sd"], "total": f["total"]["mean"], "total_sd": f["total"]["sd"],
                                 "cold": f["extras"]["cold_start"], "lostH": f["extras"]["expected_lost_value_home"], "lostA": f["extras"]["expected_lost_value_away"],
                                 "avail_sd": f["uncertainty"]["availability_sd_margin"], "param_sd": f["uncertainty"]["parameter_sd_margin"]}
        PRED[f"M5:{variant}"] = out; log("M5", variant, len(out))
    PRED["M5"] = PRED["M5:recency"]; META["m5_spec"] = dataclasses.asdict(spec); save()

# ---------------------------------------------------------------- M6
if STAGE in ("all", "m6"):
    for tag, av in (("avail", True), ("base", False)):
        rows = m6.build_rows(store, h.games, av)
        pr, used = W.walk_forward(rows, ev, lambda tr: m6.Stack(seed=0).fit(tr), step=1, min_train=150)
        PRED[f"M6:{tag}"] = {g: v for g, v in pr.items() if g in set(ids)}
        META[f"m6_{tag}"] = {"fits": used, "failed": getattr(W.walk_forward, "failed", []), "xgb_backend": m6.XGB_BACKEND}
        log("M6", tag, len(PRED[f"M6:{tag}"]), "fits", len(used), "failed", len(META[f"m6_{tag}"]["failed"]))
    PRED["M6"] = PRED["M6:avail"]; save()

# ---------------------------------------------------------------- M7
if STAGE in ("all", "m7"):
    sel = {}
    for vn in m7.VARIANTS:
        rows = m7.build_rows(store, h.games, vn, True)
        drows = [r for r in rows if r["date"] <= S.SPLIT["dev_last"]]
        ddates = sorted({r["date"] for r in drows})
        for params in m7.GRID:
            pr, used = W.walk_forward(drows, ddates, lambda tr, p=params: m7.Forest(p, 0).fit(tr, calibrate=False), step=3, min_train=100)
            y = [next(r["y"] for r in drows if r["gid"] == g) for g in pr]
            ll = float(S.logloss_each([v["p_raw"] for v in pr.values()], y).mean()) if pr else float("nan")
            sel[f"{vn}|{params['max_depth']}|{params['min_samples_leaf']}"] = {"ll": ll, "n": len(pr)}
        log("M7 DEV", vn)
    best = min((k for k in sel if sel[k]["n"] > 0), key=lambda k: sel[k]["ll"]); bv, bd, bl = best.split("|")
    bp = {"max_depth": None if bd == "None" else int(bd), "min_samples_leaf": int(bl)}
    META["m7_selection"] = {"best": best, "table": sel, "dev_scored_rows_each": sel[best]["n"]}
    log("M7 best", best, sel[best])
    for vn in m7.VARIANTS:
        rows = m7.build_rows(store, h.games, vn, True)
        pr, used = W.walk_forward(rows, ev, lambda tr: m7.Forest(bp, 0).fit(tr), step=1, min_train=150)
        PRED[f"M7:{vn}"] = {g: v for g, v in pr.items() if g in set(ids)}; log("M7", vn, len(PRED[f"M7:{vn}"]))
    rows = m7.build_rows(store, h.games, bv, False)
    pr, used = W.walk_forward(rows, ev, lambda tr: m7.Forest(bp, 0).fit(tr), step=1, min_train=150)
    PRED["M7:noavail"] = {g: v for g, v in pr.items() if g in set(ids)}
    PRED["M7"] = PRED[f"M7:{bv}"]; META["m7_registered"] = {"variant": bv, "params": bp}; save()

# ---------------------------------------------------------------- M8
if STAGE in ("all", "m8"):
    sel = {}
    for pol in m8.POLICIES:
        rows = m8.build_rows(store, h.games, pol)
        drows = [r for r in rows if r["date"] <= S.SPLIT["dev_last"]]; ddates = sorted({r["date"] for r in drows})
        for icpt in (False, True):
            pr, used = W.walk_forward(drows, ddates, lambda tr, i=icpt: m8.Refit(i).fit(tr), step=1, min_train=100)
            y = [next(r["y"] for r in drows if r["gid"] == g) for g in pr]
            sel[f"{pol}|{int(icpt)}"] = {"ll": float(S.logloss_each([v["p_raw"] for v in pr.values()], y).mean()) if pr else float("nan"), "n": len(pr)}
    best = min((k for k in sel if sel[k]["n"] > 0), key=lambda k: sel[k]["ll"]); pol, ic = best.split("|")
    META["m8_selection"] = {"best": best, "table": sel}; log("M8 best", best, sel[best])
    for tag, (p_, i_) in {"registered": (pol, bool(int(ic))), **{f"{q}": (q, bool(int(ic))) for q in m8.POLICIES if q != pol}}.items():
        rows = m8.build_rows(store, h.games, p_)
        pr, used = W.walk_forward(rows, ev, lambda tr, i=i_: m8.Refit(i).fit(tr), step=1, min_train=150)
        PRED[f"M8:{tag}"] = {g: v for g, v in pr.items() if g in set(ids)}; log("M8", tag, len(PRED[f"M8:{tag}"]))
    PRED["M8"] = PRED["M8:registered"]; META["m8_registered"] = {"policy": pol, "intercept": bool(int(ic))}; save()
log("stage done", STAGE)
