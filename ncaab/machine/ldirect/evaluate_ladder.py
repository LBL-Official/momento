"""Halftime ladder (one joint set of L1 kernel paths) and the first-2H-media-timeout state forecast, scored on real EVAL games.

Checkpoints: HALFTIME (the End-of-1st-half event, receipt time) and the first OFFICIAL TV TIMEOUT of the second half. M1 (refit as of the game date, PIT)
supplies the prior and the kernel; the ladder comes from 4000 paths; the direct model (FULL, frozen on DEV) and the L3 Gaussian are scored on the same games and
strikes. Strikes per game: the half-integers within +-10 of the M1 total mean in steps of 5 (matched across methods). Game-balanced weights.
    python -m ldirect.evaluate_ladder --n 60 --out <dir>
"""
from __future__ import annotations
import argparse, json, math, pathlib, pickle, sys, time
import numpy as np
from lcommon.fit_constants import ROOT
from lcommon import ladder as LD, core
from lcommon.snapshot import freeze
from lcommon.events import triggers
from lcommon.providers import M1Provider, _backend
from lcommon.replay import sample_games, PLAY_COLS
from lcommon.analyze import boot
from . import model as M
from .run import OUT as DIR, TRAIN_LAST
from .data import COLS

S_PATHS = 4000


def nd_cdf(x):
    return 0.5 * math.erfc(-x / math.sqrt(2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    import duckdb
    _backend()
    import l1, l3      # noqa: F401
    from ncaab_machine import releases as R
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend/tools/v1"))
    from common import team_rows
    from lcommon.interface import METHODS
    from lcommon.deadline import Budget
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    spec = R.load("ncaab-machine-mcs1/1.0.0")
    prov = M1Provider(spec, team_rows(), 2000)
    con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True)
    con.execute("PRAGMA memory_limit='1GB'")
    ev = pickle.load(open(DIR / "rows_eval.pkl", "rb")).reset_index(drop=True)
    dev = pickle.load(open(DIR / "rows_dev.pkl", "rb"))
    dres = json.load(open(DIR / "direct_eval.json"))
    direct = M.Direct.fit(dev, "FULL", dres["selection"]["FULL"]["chosen_l2"])
    # DEV empirical: first 2H TV timeout (clock, team fouls)
    f2 = dev[(dev.kind == "MEDIA_TIMEOUT") & (dev.elapsed_s > 1200) & (dev.media_timeouts == 1)]
    emp = np.column_stack([f2.elapsed_s - 1200.0, f2.tf_h, f2.tf_a]).astype(float)
    games = sorted(sample_games(ROOT / "prep", a.n), key=lambda g: str(g["date"]))
    rows, tv, checks, repro = [], [], [], []
    t0 = time.time()
    for gi, g in enumerate(games):
        gid, date = str(g["game_id"]), str(g["date"])[:10]
        pl = con.execute(f"SELECT {PLAY_COLS} FROM plays WHERE game_id = ? ORDER BY seq", [gid]).fetchdf().to_dict("records")
        if len(pl) < 150:
            continue
        try:
            k = prov(dict(g, date_et=date, home=str(g["home"]), away=str(g["away"])))
        except Exception:      # noqa: BLE001
            continue
        trg = triggers(pl, gid, str(g["home"]), str(g["away"]))
        ht = [t for t in trg if t["kind"] == "HALFTIME"]
        if not ht:
            continue
        ht = ht[0]
        st = ht["state"]
        snap = freeze(st, k, ht["receipt_ns"], constants_id=core.constants()["constants_id"])
        th_h, th_a, pace_t, _, _ = l1.method.tilts(snap)
        res = l1.method.run_paths(snap, S_PATHS, th_h, th_a, pace_t)
        P = LD.paths_from_result(res, st.home, st.away)
        mu = k.total_mu
        strikes = [math.floor(mu) + 0.5 + d for d in (-10, -5, 0, 5, 10)]
        lad = LD.ladder(P, st.elapsed_s, st.rem_reg_s, strikes, spread_lines=[-5.5, -0.5, 0.5, 5.5])
        checks.append(all(v for v in lad["checks"].values() if v is not None))
        res2 = l1.method.run_paths(snap, S_PATHS, th_h, th_a, pace_t)
        repro.append(bool((res2.home_final == res.home_final).all()))
        final_tot = int(pl[-1]["home_score"]) + int(pl[-1]["away_score"])
        # direct model + L3 on the same checkpoint / strikes
        row = ev[(ev.game_id == gid) & (ev.kind == "HALFTIME")]
        dsamp = None
        if len(row):
            hr, ar, oh, oa = direct.sample(row.iloc[[0]].astype({"rem_s": float}), 4000, 5)
            dsamp = st.home + st.away + hr + ar + oh + oa
        l3f = METHODS["L3"]().forecast(snap, Budget())
        for r in lad["totals"]:
            kk = r["strike"]
            y = float(final_tot > kk)
            rows.append({"gid": gid, "strike": kk, "y": y, "p_l1": r["p_over"], "mc_se": r["mc_se"], "need": r["additional_points_needed"], "req_min": r["required_pts_per_remaining_reg_min"],
                         "obs_rate": r["observed_pts_per_min"], "ot_contrib": r["ot_contribution_to_over"],
                         "p_direct": float(np.mean(dsamp > kk)) if dsamp is not None else None,
                         "p_l3": 1.0 - nd_cdf((kk - l3f.total_mean) / max(l3f.total_sd, 1e-6)) if l3f.status != "UNAVAILABLE" else None,
                         "p_prior": 1.0 - nd_cdf((kk - k.total_mu) / k.total_sd), "p_ot_game": lad["p_ot"], "went_ot": bool(pl[-1]["period"] > 2)})
        # ---- first 2H media timeout state forecast (clock, score since half, team fouls) from the halftime paths
        tv_t = [t for t in trg if t["kind"] == "MEDIA_TIMEOUT" and t["state"].period == 2]
        if tv_t:
            ts = tv_t[0]["state"]
            rng = np.random.default_rng(int(gid) % 2 ** 31)
            pick = emp[rng.integers(0, len(emp), S_PATHS)]
            e_abs = 1200.0 + pick[:, 0]
            gi_ = np.clip(np.rint(e_abs / 30.0).astype(int), 0, res.grid.shape[1] - 1)
            sc = res.grid[np.arange(S_PATHS), gi_]
            ok = sc[:, 0] >= 0
            ph, pa = sc[ok, 0] - st.home, sc[ok, 1] - st.away
            act_el = ts.elapsed_s - 1200.0
            act_h, act_a = ts.home - st.home, ts.away - st.away
            q = lambda x, p: float(np.quantile(x, p))      # noqa: E731
            tv.append({"gid": gid, "actual": {"elapsed_into_2h_s": act_el, "home_pts": act_h, "away_pts": act_a, "tf_h": ts.team_fouls[0], "tf_a": ts.team_fouls[1]},
                       "forecast": {"elapsed_q05_q50_q95": [q(pick[:, 0], .05), q(pick[:, 0], .5), q(pick[:, 0], .95)], "home_pts_q05_q50_q95": [q(ph, .05), q(ph, .5), q(ph, .95)],
                                    "away_pts_q05_q50_q95": [q(pa, .05), q(pa, .5), q(pa, .95)], "tf_h_mean": float(pick[:, 1].mean()), "tf_a_mean": float(pick[:, 2].mean())},
                       "cover90": {"elapsed": bool(q(pick[:, 0], .05) <= act_el <= q(pick[:, 0], .95)), "home_pts": bool(q(ph, .05) <= act_h <= q(ph, .95)), "away_pts": bool(q(pa, .05) <= act_a <= q(pa, .95))},
                       "ae": {"home_pts": abs(act_h - q(ph, .5)), "away_pts": abs(act_a - q(pa, .5)), "elapsed": abs(act_el - q(pick[:, 0], .5)), "tf_h": abs(ts.team_fouls[0] - pick[:, 1].mean()),
                              "tf_a": abs(ts.team_fouls[1] - pick[:, 2].mean())}})
        print(gi + 1, "/", len(games), gid, round(time.time() - t0), "s", flush=True)
    # ---- summary
    import pandas as pd
    d = pd.DataFrame(rows)
    d["w"] = 1.0 / d.groupby("gid")["gid"].transform("count")
    sm = {"n_games": int(d.gid.nunique()), "n_strike_rows": len(d), "ladder_checks_all_pass_share": float(np.mean(checks)), "reproducible_share": float(np.mean(repro)),
          "max_mc_se_at_displayed_strikes": float(d.mc_se.max()), "went_ot_share": float(d.drop_duplicates("gid").went_ot.mean())}
    def sc(col, sub):
        p = np.clip(sub[col].to_numpy(float), 1e-4, 1 - 1e-4)
        y = sub.y.to_numpy(float)
        w = sub.w.to_numpy(float)
        return {"brier": float(np.sum(w * (p - y) ** 2) / w.sum()), "logloss": float(np.sum(w * -(y * np.log(p) + (1 - y) * np.log(1 - p))) / w.sum())}
    m = d.dropna(subset=["p_direct", "p_l3"])
    sm["scores_matched"] = {"n_games": int(m.gid.nunique()), "n_rows": len(m), **{c: sc(c, m) for c in ("p_l1", "p_direct", "p_l3", "p_prior")}}
    sm["scores_l1_all"] = sc("p_l1", d)
    sm["ot_contribution_mean_at_strikes"] = {str(k): float(v) for k, v in d.groupby(d.strike - d.groupby("gid").strike.transform("median")).ot_contrib.mean().items()}
    if tv:
        sm["first_2h_media_timeout"] = {"n": len(tv), "cover90": {k: float(np.mean([t["cover90"][k] for t in tv])) for k in ("elapsed", "home_pts", "away_pts")},
                                        "mae": {k: float(np.mean([t["ae"][k] for t in tv])) for k in ("elapsed", "home_pts", "away_pts", "tf_h", "tf_a")},
                                        "note": "scores come from the halftime L1 paths at a clock drawn from the DEV empirical first-2H-TV-timeout distribution; team fouls are the DEV empirical mean (the kernel grid carries no foul state)"}
    (out / "ladder_eval.json").write_text(json.dumps({"summary": sm, "rows": rows, "tv": tv}, indent=1, default=float))
    print(json.dumps(sm, indent=1, default=float))


if __name__ == "__main__":
    main()
