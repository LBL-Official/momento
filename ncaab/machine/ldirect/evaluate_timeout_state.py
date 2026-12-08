"""First second-half TV-timeout state: forecast at halftime, score at the real timeout, then a fresh settlement forecast at the timeout. v2 of the state part of
ldirect/evaluate_ladder.py (which is not touched); see ldirect/timeout_state.py and docs/live/TIMEOUT_STATE_FORECAST.md.
Fit: DEV only (games <= 2026-11-17; selection fit <= 11-10, hold-out 11-11..17, then refit on all DEV and frozen). Score: EVAL (>= 2026-11-18).
Part A (rows only): every EVAL game with a halftime and a first-2H TV-timeout checkpoint. Part B (the matched sample of evaluate_ladder, L1 paths): v1 vs v2 on the
same games, and the fresh settlement forecast (L1 ladder, L3, direct FULL, M1 prior) at halftime and at the real timeout.
    python -m ldirect.evaluate_timeout_state --n 100 --out ~/MomentoArchive/ncaab/machine/live/direct
"""
from __future__ import annotations
import argparse, json, math, pathlib, pickle, sys, time
import numpy as np
import pandas as pd
from lcommon.fit_constants import ROOT
from lcommon import ladder as LD, core
from lcommon.snapshot import freeze
from lcommon.events import triggers
from lcommon.providers import M1Provider, _backend
from lcommon.replay import sample_games, PLAY_COLS
from . import model as M, timeout_state as T
from .run import OUT as DIR, TRAIN_LAST

S_PATHS = 4000
S_DRAW = 2000


def nd_cdf(x):
    return 0.5 * math.erfc(-x / math.sqrt(2))


def v1_draw(Pdev, ht, grid, gid, st_home, st_away, S=S_PATHS):
    """The v1 recipe: clock from the DEV empirical first-2H-timeout distribution, score from the halftime L1 paths at that clock (30-s grid, nearest point),
    team fouls = the DEV empirical mean (a point mass)."""
    rng = np.random.default_rng(int(gid) % 2 ** 31)
    idx = rng.integers(0, len(Pdev), S)
    t = Pdev.t.to_numpy(float)[idx]
    gi = np.clip(np.rint((1200.0 + t) / 30.0).astype(int), 0, grid.shape[1] - 1)
    sc = grid[np.arange(S), gi]
    ok = sc[:, 0] >= 0
    return {"t": t[ok], "y_h": (sc[ok, 0] - st_home).astype(float), "y_a": (sc[ok, 1] - st_away).astype(float),
            "f_h": np.full(ok.sum(), Pdev.f_h.mean()), "f_a": np.full(ok.sum(), Pdev.f_a.mean())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--out", required=True)
    ap.add_argument("--skip-l1", action="store_true")
    a = ap.parse_args()
    out = pathlib.Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    dev = pickle.load(open(DIR / "rows_dev.pkl", "rb"))
    ev = pickle.load(open(DIR / "rows_eval.pkl", "rb")).reset_index(drop=True)
    Pdev, Pev = T.pairs(dev), T.pairs(ev)
    assert Pdev.date.max() <= "2026-11-17" and Pev.date.min() >= "2026-11-18"
    train, hold = Pdev[Pdev.date <= TRAIN_LAST], Pdev[Pdev.date > TRAIN_LAST]
    res = {"data": {"dev_pairs": len(Pdev), "dev_train_pairs": len(train), "dev_hold_pairs": len(hold), "eval_pairs": len(Pev), "eval_games": int(Pev.game_id.nunique()),
                    "eval_first": str(Pev.date.min()), "eval_last": str(Pev.date.max())}}
    sel = T.select_options(train, hold)
    res["selection"] = sel
    opts = {k: sel[k] for k in ("clock_cond", "foul_cond", "beta_pace", "beta_ppp")}
    chosen = T.TimeoutState.fit(Pdev, **opts)                       # refit on all DEV, frozen
    prior = T.TimeoutState.fit(Pdev, beta_pace=0.0, beta_ppp=0.0, clock_cond=False, foul_cond=False)
    emp = T.TimeoutState.fit(Pdev, beta_pace=0.0, beta_ppp=0.0, clock_cond=False, foul_cond=False, use_prior=False)
    free = T.TimeoutState.fit(Pdev, clock_cond=opts["clock_cond"], foul_cond=opts["foul_cond"], free=True)
    res["frozen"] = {"options": opts, "meta": chosen.meta}
    res["free_meta"] = free.meta
    # ---- Part A: all EVAL games, rows only
    A = {}
    for name, m in (("V2_CHOSEN", chosen), ("PRIOR_NO_PERSIST", prior), ("EMPIRICAL_UNCONDITIONAL", emp), ("FREE_REFIT_INFORMATIONAL", free)):
        s, per = T.score_model(m, Pev, S_DRAW, seed=101)
        A[name] = s
    res["part_A_eval_all"] = A
    print("part A done", json.dumps({k: v["points_pinball_sum"] for k, v in A.items()}), flush=True)
    if a.skip_l1:
        (out / "timeout_state_eval.json").write_text(json.dumps(res, indent=1, default=float))
        return
    # ---- Part B: matched L1 sample
    import duckdb
    _backend()
    import l1, l3      # noqa: F401
    from ncaab_machine import releases as R
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend/tools/v1"))
    from common import team_rows
    from lcommon.interface import METHODS
    from lcommon.deadline import Budget
    spec = R.load("ncaab-machine-mcs1/1.0.0")
    prov = M1Provider(spec, team_rows(), 2000)
    con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True)
    con.execute("PRAGMA memory_limit='1GB'")
    dres = json.load(open(DIR / "direct_eval.json"))
    direct = M.Direct.fit(dev, "FULL", dres["selection"]["FULL"]["chosen_l2"])
    pe = Pev.set_index("game_id")
    games = sorted(sample_games(ROOT / "prep", a.n), key=lambda g: str(g["date"]))
    rng = np.random.default_rng(5)
    per = {k: [] for k in ("V1_L1_EMPIRICAL", "V2_ROWS", "V2_L1_RECENTERED", "PRIOR_NO_PERSIST_ROWS", "EMPIRICAL_UNCONDITIONAL_ROWS")}
    fresh, t0 = [], time.time()
    for gi, g in enumerate(games):
        gid, date = str(g["game_id"]), str(g["date"])[:10]
        if gid not in pe.index:
            continue
        pl = con.execute(f"SELECT {PLAY_COLS} FROM plays WHERE game_id = ? ORDER BY seq", [gid]).fetchdf().to_dict("records")
        if len(pl) < 150:
            continue
        try:
            k = prov(dict(g, date_et=date, home=str(g["home"]), away=str(g["away"])))
        except Exception:      # noqa: BLE001
            continue
        trg = triggers(pl, gid, str(g["home"]), str(g["away"]))
        ht = [t for t in trg if t["kind"] == "HALFTIME"]
        r = pe.loc[gid]
        tvs = [t for t in trg if t["kind"] == "MEDIA_TIMEOUT" and t["seq"] == int(r.seq_tv)] or [t for t in trg if t["kind"] == "MEDIA_TIMEOUT" and t["state"].period == 2][:1]
        if not ht or not tvs:
            continue
        ht, tv = ht[0], tvs[0]
        st, ts = ht["state"], tv["state"]
        cid = core.constants()["constants_id"]
        snap = freeze(st, k, ht["receipt_ns"], constants_id=cid)
        th_h, th_a, pace_t, _, _ = l1.method.tilts(snap)
        res_h = l1.method.run_paths(snap, S_PATHS, th_h, th_a, pace_t)
        grid = res_h.grid
        actual = {"t": float(r.t), "y_h": float(r.y_h), "y_a": float(r.y_a), "f_h": float(r.f_h), "f_a": float(r.f_a)}
        d = r.to_dict()
        d["game_id"] = gid
        draws = {"V1_L1_EMPIRICAL": v1_draw(Pdev, d, grid, gid, st.home, st.away),
                 "V2_ROWS": chosen.sample(d, S_DRAW, 7 + gi),
                 "V2_L1_RECENTERED": chosen.sample(d, S_PATHS, 7 + gi, l1_inc=T.l1_grid_increments(grid, st.home, st.away)),
                 "PRIOR_NO_PERSIST_ROWS": prior.sample(d, S_DRAW, 7 + gi), "EMPIRICAL_UNCONDITIONAL_ROWS": emp.sample(d, S_DRAW, 7 + gi)}
        for kname, dr in draws.items():
            per[kname].append(dict(T.score_one(dr, actual, rng), gid=gid))
        # ---- fresh settlement forecast at halftime and at the real timeout (same strikes, same final)
        final_tot = int(pl[-1]["home_score"]) + int(pl[-1]["away_score"])
        mu = k.total_mu
        strikes = [math.floor(mu) + 0.5 + dd for dd in (-10, -5, 0, 5, 10)]
        P_h = LD.paths_from_result(res_h, st.home, st.away)
        lad_h = LD.ladder(P_h, st.elapsed_s, st.rem_reg_s, strikes, spread_lines=[-0.5, 0.5])
        snap_t = freeze(ts, k, tv["receipt_ns"], constants_id=cid)
        tt_h, tt_a, tp, _, _ = l1.method.tilts(snap_t)
        res_t = l1.method.run_paths(snap_t, S_PATHS, tt_h, tt_a, tp)
        P_t = LD.paths_from_result(res_t, ts.home, ts.away)
        lad_t = LD.ladder(P_t, ts.elapsed_s, ts.rem_reg_s, strikes, spread_lines=[-0.5, 0.5])
        l3h, l3t = METHODS["L3"]().forecast(snap, Budget()), METHODS["L3"]().forecast(snap_t, Budget())
        rh = ev[(ev.game_id == gid) & (ev.kind == "HALFTIME")]
        rt = ev[(ev.game_id == gid) & (ev.seq == int(r.seq_tv))]
        dh = dt = None
        if len(rh):
            a_, b_, c_, e_ = direct.sample(rh.iloc[[0]].astype({"rem_s": float}), 4000, 5)
            dh = st.home + st.away + a_ + b_ + c_ + e_
        if len(rt):
            a_, b_, c_, e_ = direct.sample(rt.iloc[[0]].astype({"rem_s": float}), 4000, 5)
            dt = ts.home + ts.away + a_ + b_ + c_ + e_
        for rh_, rt_ in zip(lad_h["totals"], lad_t["totals"]):
            kk = rh_["strike"]
            fresh.append({"gid": gid, "strike": kk, "y": float(final_tot > kk), "went_ot": bool(pl[-1]["period"] > 2),
                          "p_l1_ht": rh_["p_over"], "p_l1_tv": rt_["p_over"],
                          "p_l3_ht": 1 - nd_cdf((kk - l3h.total_mean) / max(l3h.total_sd, 1e-6)) if l3h.status != "UNAVAILABLE" else None,
                          "p_l3_tv": 1 - nd_cdf((kk - l3t.total_mean) / max(l3t.total_sd, 1e-6)) if l3t.status != "UNAVAILABLE" else None,
                          "p_direct_ht": float(np.mean(dh > kk)) if dh is not None else None, "p_direct_tv": float(np.mean(dt > kk)) if dt is not None else None,
                          "p_prior": 1 - nd_cdf((kk - k.total_mu) / k.total_sd), "mc_se_tv": rt_["mc_se"], "elapsed_tv": ts.elapsed_s})
        print(gi + 1, "/", len(games), gid, round(time.time() - t0), "s", flush=True)
    B = {kname: T.summarise(v) for kname, v in per.items() if v}
    # v1 fouls are a point mass: interval coverage / PIT are not defined, keep the error only
    for kk in ("f_h", "f_a"):
        B["V1_L1_EMPIRICAL"][kk] = {"mae_mean": B["V1_L1_EMPIRICAL"][kk]["mae_mean"], "note": "point mass at the DEV mean; no interval"}
    B["V1_L1_EMPIRICAL"].pop("fouls_pinball_sum", None)
    res["part_B_matched_l1_sample"] = B
    # ---- fresh forecast scores
    d = pd.DataFrame(fresh)
    d["w"] = 1.0 / d.groupby("gid")["gid"].transform("count")
    cols = [c for c in d.columns if c.startswith("p_")]
    m = d.dropna(subset=cols)

    def sc(col, sub):
        p = np.clip(sub[col].to_numpy(float), 1e-4, 1 - 1e-4)
        y, w = sub.y.to_numpy(float), sub.w.to_numpy(float)
        return {"brier": float(np.sum(w * (p - y) ** 2) / w.sum()), "logloss": float(np.sum(w * -(y * np.log(p) + (1 - y) * np.log(1 - p))) / w.sum())}
    F = {"n_games": int(m.gid.nunique()), "n_rows": len(m), "went_ot_share": float(m.drop_duplicates("gid").went_ot.mean()), "scores": {c: sc(c, m) for c in cols if c != "p_prior"} | {"p_prior": sc("p_prior", m)}}
    gids = m.gid.unique()
    bs = np.random.default_rng(3)
    def boot_diff(a_, b_, n=2000):
        g = m.groupby("gid", sort=False)
        la = (-(m.y * np.log(np.clip(m[a_], 1e-4, 1 - 1e-4)) + (1 - m.y) * np.log(1 - np.clip(m[a_], 1e-4, 1 - 1e-4))))
        lb = (-(m.y * np.log(np.clip(m[b_], 1e-4, 1 - 1e-4)) + (1 - m.y) * np.log(1 - np.clip(m[b_], 1e-4, 1 - 1e-4))))
        per_g = (la - lb).groupby(m.gid).mean().to_numpy()
        bm = [per_g[bs.integers(0, len(per_g), len(per_g))].mean() for _ in range(n)]
        return {"mean_logloss_diff_a_minus_b": float(per_g.mean()), "ci95": [float(np.quantile(bm, .025)), float(np.quantile(bm, .975))]}
    F["paired_logloss_timeout_minus_halftime"] = {"L1": boot_diff("p_l1_tv", "p_l1_ht"), "L3": boot_diff("p_l3_tv", "p_l3_ht"), "direct": boot_diff("p_direct_tv", "p_direct_ht")}
    F["timeout_elapsed_mean_s"] = float(m.drop_duplicates("gid").elapsed_tv.mean())
    res["part_B_fresh_settlement_forecast"] = F
    (out / "timeout_state_eval.json").write_text(json.dumps(res, indent=1, default=float))
    (out / "timeout_state_fresh_rows.json").write_text(json.dumps(fresh, default=float))
    print(json.dumps({k: res[k] for k in ("selection", "frozen")}, indent=1, default=float)[:3000])
    print(json.dumps(B, indent=1, default=float)[:6000])
    print(json.dumps(F, indent=1, default=float))


if __name__ == "__main__":
    main()
