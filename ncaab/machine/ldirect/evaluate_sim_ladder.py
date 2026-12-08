"""Possession simulator (sim/, spec 4.3) as another source on the SAME 60 EVAL games / HALFTIME checkpoints / strikes as ldirect.evaluate_ladder.

Sources scored: sim-default (calibrate() to the M1 contract: mu_home/mu_away points = (total_mu +- margin_mu)/2, pace = contract.pace),
sim-latent (the same calibrated Tilt moved by the live Bayesian posterior of lcommon.latent), and, from the saved ladder_eval.json rows, L1, direct FULL,
L3 and the M1 pregame normal.  Remaining-total MAE / CRPS are recomputed for every source from the same checkpoints (L1 with its own seed, direct with
its own seed, as in evaluate_ladder).

Mapping of the live posterior (lat = core.prepare(snap).lat, relative ppp tilts) onto sim.kernel.Tilt, on top of the calibrated default tilt T0:
  pm_mult[i]  = T0.pm_mult[i] * (1 + eff_i_mean / 0.8)          same FG_SHARE=0.8 convention as L1 (l1.method.tilted_table): ~80 % of points are field-goal points
  dur_scale   = T0.dur_scale / (1 + pace_mean)                  same as L1 (durations divided by the pace multiplier)
  eff_sigma   = sqrt((eff_h_sd^2 + eff_a_sd^2)/2) / 0.8         posterior sd of the offence efficiency, as a log-sd of the make multiplier (per team, independent)
  eff_common  = T0.eff_common (0.05)                            environment term, not identified by the possession log; unchanged
  pace_sigma  = pace_sd                                         posterior sd of the pace multiplier (sim default has none)
Availability shifts are not applied (the frozen snapshots carry none).  The posterior is applied to the REMAINING game only: the simulator starts at the
2H opening with the real score.  The default Tilt is calibrated from the tip (sim.api.calibrate), not from the halftime state.
    python -m ldirect.evaluate_sim_ladder --n 60 [--paths 4000]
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
from .run import OUT as DIR
from .evaluate_ladder import nd_cdf

FG = 0.8
DOC = pathlib.Path(__file__).resolve().parents[1] / "docs/live/SIM_LADDER_COMPARISON.md"


def crps_samples(x, y):
    x = np.sort(np.asarray(x, float))
    n = len(x)
    i = np.arange(1, n + 1)
    return float(np.mean(np.abs(x - y)) - np.sum((2 * i - n - 1) * x) / n ** 2)


def crps_normal(mu, sd, y):
    z = (y - mu) / sd
    pdf = math.exp(-0.5 * z * z) / math.sqrt(2 * math.pi)
    return float(sd * (z * (2 * nd_cdf(z) - 1) + 2 * pdf - 1 / math.sqrt(math.pi)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--paths", type=int, default=4000)
    ap.add_argument("--out", default=str(DIR))
    ap.add_argument("--no-doc", action="store_true")
    a = ap.parse_args()
    import duckdb
    _backend()
    import l1, l3      # noqa: F401
    from ncaab_machine import releases as R
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend/tools/v1"))
    from common import team_rows
    from lcommon.interface import METHODS
    from lcommon.deadline import Budget
    from sim import api as SA, kernel as SK
    out = pathlib.Path(a.out)
    spec = R.load("ncaab-machine-mcs1/1.0.0")
    prov = M1Provider(spec, team_rows(), 2000)
    con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True)
    con.execute("PRAGMA memory_limit='1GB'")
    ev = pickle.load(open(DIR / "rows_eval.pkl", "rb")).reset_index(drop=True)
    dev = pickle.load(open(DIR / "rows_dev.pkl", "rb"))
    dres = json.load(open(DIR / "direct_eval.json"))
    direct = M.Direct.fit(dev, "FULL", dres["selection"]["FULL"]["chosen_l2"])
    saved = json.load(open(DIR / "ladder_eval.json"))
    saved_rows = {}
    for r in saved["rows"]:
        saved_rows.setdefault(r["gid"], {})[r["strike"]] = r
    model = SA.load_model()
    games = sorted(sample_games(ROOT / "prep", a.n), key=lambda g: str(g["date"]))
    rows, rem, per_game, maxdiff, strike_mismatch = [], [], [], 0.0, 0
    t0 = time.time()
    for gi, g in enumerate(games):
        gid, date = str(g["game_id"]), str(g["date"])[:10]
        if gid not in saved_rows:
            continue
        pl = con.execute(f"SELECT {PLAY_COLS} FROM plays WHERE game_id = ? ORDER BY seq", [gid]).fetchdf().to_dict("records")
        if len(pl) < 150:
            continue
        k = prov(dict(g, date_et=date, home=str(g["home"]), away=str(g["away"])))
        trg = triggers(pl, gid, str(g["home"]), str(g["away"]))
        ht = [t for t in trg if t["kind"] == "HALFTIME"][0]
        st = ht["state"]
        snap = freeze(st, k, ht["receipt_ns"], constants_id=core.constants()["constants_id"])
        cur = st.home + st.away
        final_tot = int(pl[-1]["home_score"]) + int(pl[-1]["away_score"])
        strikes = [math.floor(k.total_mu) + 0.5 + d for d in (-10, -5, 0, 5, 10)]
        if sorted(strikes) != sorted(saved_rows[gid]):
            strike_mismatch += 1
            continue
        # ---- simulator: default tilt (contract) and latent tilt
        mu_h, mu_a = (k.total_mu + k.margin_mu) / 2, (k.total_mu - k.margin_mu) / 2
        T0, dg = SA.calibrate(model, mu_h, mu_a, k.pace, n=2000)
        start = SA.start_from_state(snap.state.canon())
        seed = int(gid) % 2 ** 31
        lat = core.prepare(snap).lat
        T1 = SK.Tilt(pm_mult=(T0.pm_mult[0] * (1 + lat.eff_h[0] / FG), T0.pm_mult[1] * (1 + lat.eff_a[0] / FG)), dur_scale=T0.dur_scale / (1 + lat.pace[0]),
                     eff_sigma=math.sqrt((lat.eff_h[1] ** 2 + lat.eff_a[1] ** 2) / 2) / FG, eff_common=T0.eff_common, pace_sigma=lat.pace[1])
        res = {}
        for name, T in (("sim_default", T0), ("sim_latent", T1)):
            P = SA.run(model, start, T, seed, n=a.paths)
            lad_sim = SA.ladder(P, strikes)
            Pl = LD.paths_from_sim(P, st.home, st.away)
            lad_lcommon = LD.ladder(Pl, st.elapsed_s, st.rem_reg_s, strikes)
            ps = {r["strike"]: r["p_over"] for r in lad_sim}
            pl_ = {r["strike"]: r["p_over"] for r in lad_lcommon["totals"]}
            maxdiff = max(maxdiff, max(abs(ps[s] - pl_[s]) for s in strikes))
            tot = (P.home_final + P.away_final).astype(float)
            res[name] = {"p": ps, "rem": tot - cur, "p_ot": float(lad_lcommon["p_ot"]), "p_ot_sim_summary": SA.summary(P)["p_ot"], "mean_rem": float((tot - cur).mean())}
        # ---- recomputed remaining-total forecasts for the other sources (same seeds as evaluate_ladder)
        th_h, th_a, pace_t, _, _ = l1.method.tilts(snap)
        r1 = l1.method.run_paths(snap, a.paths, th_h, th_a, pace_t)
        rem_l1 = r1.home_final.astype(float) + r1.away_final - cur
        row = ev[(ev.game_id == gid) & (ev.kind == "HALFTIME")]
        rem_dir = None
        if len(row):
            hr, ar, oh, oa = direct.sample(row.iloc[[0]].astype({"rem_s": float}), 4000, 5)
            rem_dir = (hr + ar + oh + oa).astype(float)
        l3f = METHODS["L3"]().forecast(snap, Budget())
        y_rem = float(final_tot - cur)
        per_game.append({"gid": gid, "cur": cur, "y_rem": y_rem, "went_ot": bool(pl[-1]["period"] > 2), "p_ot_sim_default": res["sim_default"]["p_ot"],
                         "p_ot_sim_latent": res["sim_latent"]["p_ot"], "p_ot_l1": saved_rows[gid][strikes[0]]["p_ot_game"],
                         "latent": {"eff_h": lat.eff_h, "eff_a": lat.eff_a, "pace": lat.pace}, "tilt_default": {"pm": T0.pm_mult, "ds": T0.dur_scale},
                         "tilt_latent": {"pm": T1.pm_mult, "ds": T1.dur_scale, "eff_sigma": T1.eff_sigma, "pace_sigma": T1.pace_sigma},
                         "calib": {"target": dg["target"], "last_round": dg["rounds"][-1]},
                         "rem": {"sim_default": [res["sim_default"]["mean_rem"], crps_samples(res["sim_default"]["rem"], y_rem)],
                                 "sim_latent": [res["sim_latent"]["mean_rem"], crps_samples(res["sim_latent"]["rem"], y_rem)],
                                 "l1": [float(rem_l1.mean()), crps_samples(rem_l1, y_rem)],
                                 "direct": [float(rem_dir.mean()), crps_samples(rem_dir, y_rem)] if rem_dir is not None else None,
                                 "l3": [l3f.total_mean - cur, crps_normal(l3f.total_mean - cur, max(l3f.total_sd, 1e-6), y_rem)] if l3f.status != "UNAVAILABLE" else None,
                                 "m1_prior": [k.total_mu - cur, crps_normal(k.total_mu - cur, k.total_sd, y_rem)]}})
        for s in strikes:
            sr = saved_rows[gid][s]
            y = float(final_tot > s)
            assert sr["y"] == y, (gid, s)
            rows.append({"gid": gid, "strike": s, "y": y, "p_sim_default": res["sim_default"]["p"][s], "p_sim_latent": res["sim_latent"]["p"][s], "p_l1": sr["p_l1"],
                         "p_direct": sr["p_direct"], "p_l3": sr["p_l3"], "p_prior": sr["p_prior"]})
        print(gi + 1, "/", len(games), gid, round(time.time() - t0), "s", flush=True)
    import pandas as pd
    d = pd.DataFrame(rows)
    d["w"] = 1.0 / d.groupby("gid")["gid"].transform("count")
    m = d.dropna(subset=["p_direct", "p_l3"]).copy()
    srcs = ["p_sim_default", "p_sim_latent", "p_l1", "p_direct", "p_l3", "p_prior"]
    ll = lambda p, y: -(y * np.log(np.clip(p, 1e-4, 1 - 1e-4)) + (1 - y) * np.log(1 - np.clip(p, 1e-4, 1 - 1e-4)))   # noqa: E731
    br = lambda p, y: (p - y) ** 2   # noqa: E731
    y = m.y.to_numpy(float)
    sm = {"n_games": int(m.gid.nunique()), "n_rows": len(m), "strike_mismatch_games_skipped": strike_mismatch, "paths_per_game": a.paths,
          "ladder_adapter_max_abs_diff_p_over_vs_sim_api_ladder": maxdiff, "scores": {}, "paired_vs_direct_FULL": {}, "paired_vs_sim_default": {}}
    for c in srcs:
        p = m[c].to_numpy(float)
        sm["scores"][c] = {"brier": float(np.mean(br(p, y))), "logloss": float(np.mean(ll(p, y)))}
    games_arr = m.gid.to_numpy()
    for base, key in (("p_direct", "paired_vs_direct_FULL"), ("p_sim_default", "paired_vs_sim_default")):
        for c in srcs:
            if c == base:
                continue
            for nm, f in (("logloss", ll), ("brier", br)):
                dl = f(m[c].to_numpy(float), y) - f(m[base].to_numpy(float), y)
                lo, hi = boot(dl, games_arr, reps=2000)
                sm[key].setdefault(c, {})[nm] = {"mean_diff": float(dl.mean()), "ci95": [lo, hi]}
    # calibration at strikes: mean forecast vs observed over-rate
    sm["mean_p_over_vs_observed_over_rate"] = {"observed": float(y.mean()), **{c: float(m[c].mean()) for c in srcs}}
    # remaining total
    rm = {}
    for c in ("sim_default", "sim_latent", "l1", "direct", "l3", "m1_prior"):
        v = [(pg["rem"][c], pg["y_rem"]) for pg in per_game if pg["rem"][c] is not None]
        rm[c] = {"n": len(v), "mae_of_mean": float(np.mean([abs(r[0] - yy) for r, yy in v])), "bias_mean_minus_actual": float(np.mean([r[0] - yy for r, yy in v])),
                 "crps": float(np.mean([r[1] for r, _ in v]))}
    sm["remaining_total_incl_ot"] = rm
    gids = np.array([pg["gid"] for pg in per_game])
    rd = {}
    for c in ("sim_default", "sim_latent", "l1", "l3", "m1_prior"):
        dcr = np.array([pg["rem"][c][1] - pg["rem"]["direct"][1] for pg in per_game if pg["rem"]["direct"] and pg["rem"][c]])
        gg = np.array([pg["gid"] for pg in per_game if pg["rem"]["direct"] and pg["rem"][c]])
        lo, hi = boot(dcr, gg, reps=2000)
        rd[c] = {"mean_crps_diff_vs_direct": float(dcr.mean()), "ci95": [lo, hi]}
    sm["remaining_crps_paired_vs_direct"] = rd
    ot = np.array([pg["went_ot"] for pg in per_game], float)
    sm["p_ot"] = {"n_games": len(per_game), "observed_share": float(ot.mean()), "observed_n": int(ot.sum()), "sim_default_mean": float(np.mean([pg["p_ot_sim_default"] for pg in per_game])),
                  "sim_latent_mean": float(np.mean([pg["p_ot_sim_latent"] for pg in per_game])), "l1_mean": float(np.mean([pg["p_ot_l1"] for pg in per_game])),
                  "sim_default_brier": float(np.mean([(pg["p_ot_sim_default"] - pg["went_ot"]) ** 2 for pg in per_game])), "const_observed_brier": float(np.mean((ot - ot.mean()) ** 2)),
                  "note": "sim_default / sim_latent p_ot = P(tied after regulation) from the same paths; with ~3 OT games in 60 the observed share has a binomial sd of ~3 pp"}
    sm["latent_posterior_mean_over_games"] = {"eff_h_mean": float(np.mean([pg["latent"]["eff_h"][0] for pg in per_game])), "eff_a_mean": float(np.mean([pg["latent"]["eff_a"][0] for pg in per_game])),
                                              "pace_mean": float(np.mean([pg["latent"]["pace"][0] for pg in per_game])), "eff_sd_mean": float(np.mean([pg["latent"]["eff_h"][1] for pg in per_game])),
                                              "pace_sd_mean": float(np.mean([pg["latent"]["pace"][1] for pg in per_game]))}
    (out / "sim_ladder_eval.json").write_text(json.dumps({"summary": sm, "rows": rows, "per_game": per_game, "mapping": __doc__}, indent=1, default=float))
    print(json.dumps(sm, indent=1, default=float))


if __name__ == "__main__":
    main()
