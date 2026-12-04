"""Chronological validation of the possession simulator on finished 2026-27 games at the three SM V1 checkpoints.

For each game: the PIT contract (prior games only: `sim.contract`) -> calibrate the simulator to it (pregame, from the tip) -> simulate from the
supervisor's checkpoint state (pregame / halftime / first OBSERVED 2H media timeout; `ncaab_machine.checkpoints`, event_time basis) -> compare the
remaining-points distribution with the realised remaining points. DEV = games <= 2026-11-17 (parameters + the two latent sigmas), EVAL = >= 2026-11-18
(scored once). One JSON line per (game, checkpoint) into --out; `report.py` aggregates. Heavy: runs one process, bounded memory.
"""
from __future__ import annotations
import argparse, json, os, sys, time, pathlib
import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "backend"))
from sim import api, contract as C, kernel as K, fit as F  # noqa: E402

DB = os.path.expanduser("~/MomentoArchive/ncaab/machine/v1/db/ncaab_stryke.duckdb")
D = os.path.expanduser("~/MomentoArchive/ncaab/sim/")


def crps(samples: np.ndarray, y: float) -> float:
    """Ensemble CRPS = E|X-y| - 0.5 E|X-X'|, via the sorted-sample identity."""
    x = np.sort(samples)
    n = len(x)
    i = np.arange(1, n + 1)
    return float(np.mean(np.abs(x - y)) - np.sum((2 * i - n - 1) * x) / n ** 2)


def reg_scores(gids: list[str]) -> dict:
    import duckdb
    con = duckdb.connect(DB, read_only=True)
    con.execute("pragma memory_limit='1GB'")
    q = ("select game_id, arg_max(home_score, seq), arg_max(away_score, seq) from plays where game_id in (select unnest(?::VARCHAR[])) and period <= 2 "
         "and home_score is not null group by 1")
    out = {r[0]: (r[1], r[2]) for r in con.execute(q, [gids]).fetchall()}
    con.close()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="eval", choices=["eval", "dev"])
    ap.add_argument("--dev-from", default="2026-11-03")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--n", type=int, default=4000)
    ap.add_argument("--eff", type=float, default=0.0)
    ap.add_argument("--pace", type=float, default=0.0)
    ap.add_argument("--common", type=float, default=0.0)
    ap.add_argument("--stride", type=int, default=1)
    ap.add_argument("--params", default=None)
    ap.add_argument("--margin-from-tb", type=int, default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--start-at", type=int, default=0)
    a = ap.parse_args()
    from ncaab_machine import checkpoints as CP
    seg = pd.read_parquet(D + "segments.parquet")
    gm = pd.read_parquet(D + "games.parquet")
    gm["date_et"] = gm.date_et.astype(str)
    tg = C.team_games(seg, gm)
    form = C.Form(tg)
    cal = C.fit_cal(form, gm, "2026-11-08", F.DEV_END)
    print("contract calibration", cal, flush=True)
    model = api.load_model(a.params)
    sel = gm[(gm.date_et > F.DEV_END)] if a.split == "eval" else gm[(gm.date_et >= a.dev_from) & (gm.date_et <= F.DEV_END)]
    sel = sel.sort_values(["date_et", "game_id"])
    rs = reg_scores(list(sel.game_id))
    done = set()
    if os.path.exists(a.out):
        for l in open(a.out):
            r = json.loads(l)
            done.add((r["gid"], r["cp"]))
    out = open(a.out, "a")
    t0 = time.time()
    proc = 0
    for k, g in enumerate(sel.itertuples()):
        if k < a.start_at:
            continue
        if k % a.stride:
            continue
        if a.limit and proc >= a.limit:
            break
        c = form.at(g.date_et, g.home, g.away, bool(g.neutral))
        if c is None or min(c["n_home"], c["n_away"]) < 1:
            continue
        proc += 1
        snaps = CP.snapshots_for(DB, g.game_id)["snapshots"]
        tilt, dg = api.calibrate(model, c["mu_home_points"], c["mu_away_points"], c["pace_poss_per_team"], n=2000, eff_sigma=a.eff, pace_sigma=a.pace, eff_common=a.common)
        reg = rs.get(g.game_id)
        if reg is None:
            continue
        for cp in ("pregame", "halftime", "media_2h"):
            if (g.game_id, cp) in done:
                continue
            sn = snaps[cp]
            if sn["status"] != "ok":
                continue
            st = K.Start() if cp == "pregame" else api.start_from_state(sn["state"])
            P = api.run(model, st, tilt, seed=int(g.game_id) % (2 ** 31) + 7, n=a.n)
            s = api.summary(P)
            rem_final = (g.home_final - st.home, g.away_final - st.away)
            rem_reg = (reg[0] - st.home, reg[1] - st.away)
            sh, sa = P.home_final - st.home, P.away_final - st.away
            rh, ra = P.home_reg - st.home, P.away_reg - st.away
            tot_f, tot_r = sh + sa, rh + ra
            y_f, y_r = rem_final[0] + rem_final[1], rem_reg[0] + rem_reg[1]
            mu = float(tot_f.mean())
            strikes = [float(np.floor(mu + st.home + st.away) + d + 0.5) for d in (-12, -6, 0, 6, 12)]
            lad = api.ladder(P, strikes)
            y_tot = g.home_final + g.away_final
            rec = {"gid": g.game_id, "date": g.date_et, "cp": cp, "start": [st.period, st.clock, st.home, st.away], "ot": int(g.periods > 2),
                   "mu_c": [c["mu_home_points"], c["mu_away_points"], c["pace_poss_per_team"]], "n_form": [c["n_home"], c["n_away"]],
                   "sim": {"fin_tot": [float(tot_f.mean()), float(tot_f.std())], "reg_tot": [float(tot_r.mean()), float(tot_r.std())],
                           "home": [float(sh.mean()), float(sh.std())], "away": [float(sa.mean()), float(sa.std())],
                           "margin": [float((sh - sa).mean()), float((sh - sa).std())], "p_home": s["p_home"], "p_ot": s["p_ot"],
                           "poss": s["expected_remaining"]["box_possessions_per_team"], "q": [float(np.quantile(tot_r, q)) for q in (0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95)]},
                   "y": {"fin_tot": y_f, "reg_tot": y_r, "home": rem_final[0], "away": rem_final[1], "margin": rem_final[0] - rem_final[1]},
                   "crps_reg": crps(tot_r[:4000], y_r), "crps_fin": crps(tot_f[:4000], y_f),
                   "pit_reg": float((tot_r < y_r).mean() + 0.5 * (tot_r == y_r).mean()), "pit_fin": float((tot_f < y_f).mean() + 0.5 * (tot_f == y_f).mean()),
                   "pit_margin": float(((sh - sa) < rem_final[0] - rem_final[1]).mean() + 0.5 * ((sh - sa) == rem_final[0] - rem_final[1]).mean()),
                   "ladder": [{"k": l["strike"], "p_under": l["p_under"], "y_under": int(y_tot < l["strike"]), "mc_se": l["mc_se"]} for l in lad]}
            out.write(json.dumps(rec) + "\n")
            out.flush()
        if k % 20 == 0:
            print(k, len(sel), round(time.time() - t0), "s", flush=True)


if __name__ == "__main__":
    main()
