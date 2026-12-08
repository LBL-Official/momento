"""Paired validation of the live pace / efficiency tilt on a small EVAL subsample (research). IN-SAMPLE: the persistence coefficients (sim/live_tilt.py
`estimate`) were fitted on ALL finished 2026-27 games (DEV + EVAL pooled), and these EVAL games (already scored once) are among them. Same contract, same
calibration, same seeds (common random numbers) in every arm; only the Tilt differs. Checkpoints: halftime and the first observed 2H media timeout.
Usage: python -m sim.validate_live_tilt run --limit 100 [--stride 3] [--n 3000]; python -m sim.validate_live_tilt report  (writes docs/sim/LIVE_TILT.md)
"""
from __future__ import annotations
import argparse, json, os, sys, time, pathlib
import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "backend"))
from sim import api, contract as C, kernel as K, fit as F, live_tilt as LT  # noqa: E402
from sim.validate import crps, reg_scores, DB, D  # noqa: E402

OUT = D + "val/live_tilt_eval_sub.jsonl"
LAM_FILE = LT.LAMBDA_FILE
DOC = ROOT / "docs" / "sim" / "LIVE_TILT.md"
ARMS = {"base": (0.0, 0.0), "pace": None, "pace+eff": "both"}      # pace: shipped coefficients; pace+eff: both measured slopes (eff not shipped)


def run(a):
    from ncaab_machine import checkpoints as CP
    lam = json.loads(LAM_FILE.read_text())
    lp, le = lam["pace"]["lambda"], lam["eff"]["lambda"]
    arms = {"base": (0.0, 0.0), "pace": (lam["pace"]["lambda"] if lam["ship"]["lambda_pace"] else 0.0, 0.0), "pace+eff": (lp, le)}
    if arms["pace"] == (0.0, 0.0):
        arms["pace"] = (lp, 0.0)                    # still run the arm with the measured slope so the numbers are shown
    seg = pd.read_parquet(D + "segments.parquet")
    gm = pd.read_parquet(D + "games.parquet")
    gm["date_et"] = gm.date_et.astype(str)
    form = C.Form(C.team_games(seg, gm))
    C.fit_cal(form, gm, "2026-11-08", F.DEV_END)
    model = api.load_model()
    sel = gm[gm.date_et > F.DEV_END].sort_values(["date_et", "game_id"])
    rs = reg_scores(list(sel.game_id))
    done = set()
    if os.path.exists(OUT):
        for l in open(OUT):
            r = json.loads(l); done.add((r["gid"], r["cp"]))
    out = open(OUT, "a")
    t0, proc = time.time(), 0
    for k, g in enumerate(sel.itertuples()):
        if k % a.stride:
            continue
        if proc >= a.limit:
            break
        c = form.at(g.date_et, g.home, g.away, bool(g.neutral))
        if c is None or min(c["n_home"], c["n_away"]) < 1 or g.game_id not in rs:
            continue
        proc += 1
        snaps = CP.snapshots_for(DB, g.game_id)["snapshots"]
        base, _ = api.calibrate(model, c["mu_home_points"], c["mu_away_points"], c["pace_poss_per_team"], n=2000, eff_sigma=api.EFF_SIGMA, eff_common=api.EFF_COMMON)
        reg = rs[g.game_id]
        for cp in ("halftime", "media_2h"):
            if (g.game_id, cp) in done:
                continue
            sn = snaps[cp]
            if sn["status"] != "ok":
                continue
            st = api.start_from_state(sn["state"])
            y = (reg[0] - st.home) + (reg[1] - st.away)
            rec = {"gid": g.game_id, "date": g.date_et, "cp": cp, "y_reg": y, "arms": {}}
            for name, (l_p, l_e) in arms.items():
                t, d = LT.live_tilt(base, sn["state"], c, lambda_pace=l_p, lambda_eff=l_e, return_diag=True)
                P = api.run(model, st, t, seed=int(g.game_id) % (2 ** 31) + 7, n=a.n)
                tot = (P.home_reg + P.away_reg - st.home - st.away)
                rec["arms"][name] = {"m": float(tot.mean()), "s": float(tot.std()), "crps": crps(tot[:4000], y), "pit": float((tot < y).mean() + 0.5 * (tot == y).mean()),
                                     "d_pace": d.get("d_pace", 0.0), "d_eff": d.get("d_eff", 0.0), "r_pace": d.get("r_pace"), "r_eff": d.get("r_eff"), "ds": t.dur_scale}
            out.write(json.dumps(rec) + "\n"); out.flush()
        if proc % 10 == 0:
            print(proc, round(time.time() - t0), "s", flush=True)


def load() -> pd.DataFrame:
    rows = []
    for l in open(OUT):
        r = json.loads(l)
        for n, v in r["arms"].items():
            rows.append({"gid": r["gid"], "cp": r["cp"], "arm": n, "y": r["y_reg"], **v})
    return pd.DataFrame(rows)


def summarize(df: pd.DataFrame, rng=np.random.default_rng(5)) -> dict:
    out = {}
    for cp in ("halftime", "media_2h"):
        x = df[df.cp == cp]
        b = x[x.arm == "base"].set_index("gid")
        out[cp] = {"n": int(len(b)), "arms": {}}
        for n in ARMS:
            a = x[x.arm == n].set_index("gid").loc[b.index]
            res = a.y - a.m
            z = res / a.s
            pit = a.pit
            d = b.crps - a.crps                                   # >0: tilt better
            out[cp]["arms"][n] = {"bias": float(res.mean()), "bias_se": float(res.std(ddof=1) / np.sqrt(len(a))), "rmse": float(np.sqrt((res ** 2).mean())), "z_sd": float(z.std()),
                                  "crps": float(a.crps.mean()), "cov80": float(((pit > 0.1) & (pit < 0.9)).mean()), "mean_sim_sd": float(a.s.mean()),
                                  "crps_gain_vs_base": float(d.mean()), "crps_gain_se": float(d.std(ddof=1) / np.sqrt(len(d))) if n != "base" else 0.0,
                                  "mean_d_pace": float(a.d_pace.mean()), "sd_d_pace": float(a.d_pace.std())}
        # fast / slow first-half tercile (by the realised r_pace of the pace arm) bias
        p = x[x.arm == "pace"].set_index("gid").loc[b.index]
        q = p.r_pace.quantile([1 / 3, 2 / 3]).values
        sl = {}
        for lab, m in (("slow", p.r_pace <= q[0]), ("mid", (p.r_pace > q[0]) & (p.r_pace < q[1])), ("fast", p.r_pace >= q[1])):
            sl[lab] = {"n": int(m.sum()), **{n: float((x[x.arm == n].set_index("gid").loc[b.index][m.values].pipe(lambda t: t.y - t.m)).mean()) for n in ARMS}}
        out[cp]["by_pace_tercile_bias"] = sl
    return out


def report():
    lam = json.loads(LAM_FILE.read_text())
    s = summarize(load())
    json.dump(s, open(D + "val/live_tilt_eval_sub_summary.json", "w"), indent=1)
    f = lambda c: "%.3f (%.3f..%.3f)" % (c["lambda"], c["ci_game_boot"][0], c["ci_game_boot"][1])  # noqa: E731
    L = ["# Live pace / efficiency tilt (generated by sim/validate_live_tilt.py report; numbers from `python -m sim.live_tilt estimate` and the paired run)", "",
         "Research only, nothing deployed. Function: `sim/live_tilt.py::live_tilt(base_tilt, state, contract)`.", "",
         "## Persistence coefficients (no simulation)", "",
         "**%d finished 2026-27 games** with a PIT form contract (both teams >= 1 prior game; 1633 games in the store, the first games have no prior form), DEV + EVAL **pooled**. "
         "EVAL (>= 2026-11-18) was already scored once, so any effect of these coefficients on EVAL numbers is **IN-SAMPLE**; the contract's affine calibration (DEV 11-08..17) is the one validate.py uses." % lam["n_games"], "",
         "Regression (with intercept) of the second-half residual on the first-half residual vs the contract: pace = box possessions per team / (contract pace / 2) - 1; "
         "efficiency = points per box possession / contract expected ppp - 1. The intercept (2H runs faster-scoring: fouling, bonus) is the simulator's job and is not part of the tilt.", "",
         "| quantity | lambda (95% game-bootstrap CI) | OLS se | week-cluster bootstrap CI | leave-one-week-out slopes | CV skill vs intercept-only | CV loss reduction / se | distinguishable from 0 |", "|---|---|---|---|---|---|---|---|"]
    for k in ("pace", "eff"):
        r = lam[k]
        L.append("| %s | %s | %.3f | %.3f..%.3f | %s | %.4f | %.2f | %s |" % (k, f(r), r["ols_se"], r["ci_week_boot"][0], r["ci_week_boot"][1], ", ".join("%.2f" % v for v in r["cv_fold_slopes"]), r["cv_skill"],
                                                                         r["cv_loss_reduction_mean"] / max(r["cv_loss_reduction_se"], 1e-12), r["distinguishable_from_0"]))
    L += ["", "Cross terms (pace -> 2H efficiency %.3f, efficiency -> 2H pace %.3f) are ~0, so the two shifts are applied separately. By split: DEV pace lambda %.3f, EVAL %.3f; "
          "efficiency DEV %.3f, EVAL %.3f." % (lam["cross_pace_to_eff"]["lambda"], lam["cross_eff_to_pace"]["lambda"], lam["by_split"]["DEV"]["pace"]["lambda"], lam["by_split"]["EVAL"]["pace"]["lambda"],
                                              lam["by_split"]["DEV"]["eff"]["lambda"], lam["by_split"]["EVAL"]["eff"]["lambda"]), "",
          "Caveats: the data cover **4 calendar weeks** (Nov 2026), so the week-cluster bootstrap has 4 clusters and is only indicative; the leave-one-week-out slopes are the honest stability check. "
          "The earlier `val/persistence_dev.json` (0.07 +- 0.15) regressed remaining POINTS on 95 DEV games: too noisy; regressing possessions on possessions with 1223 games identifies pace.", "",
          "**Shipped defaults** (rule: both bootstrap CIs exclude 0 AND the CV loss reduction exceeds 2 se): lambda_pace = %.3f, lambda_eff = %.3f. Efficiency persistence is small (CI excludes 0 but CV skill %.1f%%, "
          "loss reduction below 2 se): kept at 0, available as an argument." % (lam["ship"]["lambda_pace"], lam["ship"]["lambda_eff"], 100 * lam["eff"]["cv_skill"]), "",
          "## Effect on the simulator (paired, same seeds, IN-SAMPLE)", ""]
    for cp, v in s.items():
        L += ["### %s (n = %d EVAL games, every 3rd; remaining regulation combined points)" % (cp, v["n"]), "", "| arm | bias (actual-sim) | RMSE | CRPS | CRPS gain vs base (se) | z sd | cov80 | sim sd | mean pace shift |", "|---|---|---|---|---|---|---|---|---|"]
        for n, a in v["arms"].items():
            L.append("| %s | %.2f +- %.2f | %.2f | %.3f | %.3f (%.3f) | %.2f | %.2f | %.1f | %+.3f |" % (n, a["bias"], a["bias_se"], a["rmse"], a["crps"], a["crps_gain_vs_base"], a["crps_gain_se"], a["z_sd"], a["cov80"], a["mean_sim_sd"], a["mean_d_pace"]))
        L += ["", "Bias by first-half pace tercile (actual - sim): " + "; ".join("%s n=%d base %.2f / pace %.2f / pace+eff %.2f" % (k, t["n"], t["base"], t["pace"], t["pace+eff"]) for k, t in v["by_pace_tercile_bias"].items()), ""]
    L += ["Mechanics: dur_scale / (1 + lambda_pace * w * r_pace); pm_mult * (1 + lambda_eff * w * r_eff / 0.75); w = min(elapsed / 1200 s, 1); shifts clipped at +-25%. Possessions are box-convention (0.44 FTA) recomputed from "
          "the checkpoint's `possessions_box_convention.components`; `poss_n` (closed possessions, ~3.8 per game below the box count) is not comparable to the contract pace and is ignored unless allow_poss_n=True."]
    DOC.write_text("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "report"])
    ap.add_argument("--limit", type=int, default=100)
    ap.add_argument("--stride", type=int, default=3)
    ap.add_argument("--n", type=int, default=3000)
    a = ap.parse_args()
    run(a) if a.cmd == "run" else report()
