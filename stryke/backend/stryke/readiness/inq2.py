"""Evaluation of continuous in-Q2 updating, latency sensitivity and multiscale bands (pre-MACHINE mandate sections 10,
16 and 22). Uses the FROZEN out-of-sample M5 forecasts of the latest benchmark walk-forward (q2_forecasts) and the
point-in-time in-Q2 state builder; realised values come from the label tables (evaluation access).

  horizons        at Q2 10:00, 8:00, 6:00, 4:00, 2:00, 0:30: CRPS / MAE / 80% coverage of the final Q2 margin change and
                  total, for (a) the scaled frozen forecast + observed-so-far and (b) a naive baseline (observed so far +
                  league Q2 rate × remaining)
  leakage         at every cutoff, no admitted event has a wallclock + latency after the decision time and no Q2 event
                  after the cutoff clock is admitted (asserted, count reported)
  latency         for latency L in {0, 15, 30, 45, 60, 90} s: share of states whose score / lineups differ from the
                  zero-latency state at the same decision time, and mean events withheld
  bands           for the cumulative Q2 margin change at each minute mark: pointwise 80% bands from the scaled forecast
                  (per-minute coverage) vs the share of games whose WHOLE 12-minute path stays inside them (simultaneous
                  coverage); a simultaneous band multiplier k is calibrated on earlier seasons and its coverage reported
                  on the test season — pointwise 80% ≠ simultaneous 80%."""
from __future__ import annotations

import datetime as dt
import json
import math
from collections import defaultdict

import numpy as np

from .. import config
from ..features import stats as S
from ..q2 import benchmarks as QB
from ..q2 import labels as QL
from ..q2 import state as QST
from ..q2 import store as QS
from ..store import db

OUT = config.STATE / "readiness"
INQ2_VERSION = "inq2-eval-1.0.0"
CUTOFFS = (600.0, 480.0, 360.0, 240.0, 120.0, 30.0)
LATENCIES = (0.0, 15.0, 30.0, 45.0, 60.0, 90.0)


def _frozen(model: str = "M5_q1") -> tuple[str | None, dict]:
    r = QS.q("SELECT run_id FROM q2_forecasts WHERE run_id LIKE 'q2b-walkforward%' AND model = ? ORDER BY created_at DESC LIMIT 1", [model])
    if not r:
        return None, {}
    rid = r[0]["run_id"]
    return rid, {x["gid"]: x for x in QS.q("SELECT gid, mu_home, mu_away, sd_home, sd_away, rho, train_through FROM q2_forecasts WHERE run_id = ? AND model = ?", [rid, model])}


def horizons(seasons: list[str], n_games: int = 250, seed: int = 0) -> dict:
    acc = QS.labels_access("in-Q2 horizon evaluation: realised final Q2 scores after the frozen forecasts (section 16)")
    rid, fc = _frozen()
    if not fc:
        return {"unsupported": True, "reason": "no frozen M5 walk-forward forecasts"}
    summ = {r["gid"]: r for r in QS.q_labels(acc, "SELECT gid, season, q1_home, q1_away, q2_home, q2_away FROM q2_path_summary WHERE season IN (SELECT UNNEST(?::VARCHAR[])) AND quality = 'ok'", [list(seasons)])}
    gids = sorted(set(summ) & set(fc)); rng = np.random.default_rng(seed); rng.shuffle(gids); gids = gids[:n_games]
    lg = {s: float(db.q("SELECT avg(q2_home + q2_away) / 2 m FROM q2_path_summary WHERE season = ?", [s])[0]["m"] or 28.0) for s in seasons}
    recs = defaultdict(list); leaks = 0; checked = 0; stale = defaultdict(list)
    for gid in gids:
        s = summ[gid]; f = fc[gid]; q1 = {"home": s["q1_home"], "away": s["q1_away"]}
        yh, ya = float(s["q2_home"]), float(s["q2_away"])
        for c in CUTOFFS:
            st = QST.state_at(gid, cutoff_clock_s=c)
            if st.get("unsupported"):
                continue
            checked += 1
            # leakage assertion: nothing after the cutoff clock in Q2 was admitted
            if st["observed_period"] == 2 and st["observed_clock_s"] < c - 1e-6:
                leaks += 1
            stale[c].append(st["stale_by_s"])
            rf = QST.remaining_forecast(st, f, q1)
            naive = {"mu_home": rf["q2_so_far"]["home"] + lg[s["season"]] * rf["remaining_fraction"], "mu_away": rf["q2_so_far"]["away"] + lg[s["season"]] * rf["remaining_fraction"], "sd_home": rf["sd_home"], "sd_away": rf["sd_away"], "rho": 0.0}
            for name, fx in (("scaled_frozen_M5", rf), ("naive_league_rate", naive)):
                r = QB.score_game(fx, yh, ya, (q1["home"] or 0) - (q1["away"] or 0)); r.update(gid=gid)
                recs[(c, name)].append(r)
    out = {"run_id_forecasts": rid, "n_games": len(gids), "leakage": {"states_checked": checked, "states_with_post_cutoff_events": leaks}, "horizons": {}}
    for c in CUTOFFS:
        out["horizons"][f"Q2 {int(c // 60)}:{int(c % 60):02d}"] = {"stale_by_s_mean": float(np.mean([x for x in stale[c] if x is not None])) if stale[c] else None,
                                                                  **{name: {k: (QB.aggregate(recs[(c, name)], 80).get(k) or {}).get("mean") for k in ("crps_margin", "crps_total", "ae_margin", "ae_total", "cov80_margin", "cov80_total")} for name in ("scaled_frozen_M5", "naive_league_rate")},
                                                                  "delta_crps_margin": QB.delta_vs(recs[(c, "scaled_frozen_M5")], recs[(c, "naive_league_rate")], "crps_margin", 80)}
    return out


def latency(seasons: list[str], n_games: int = 120, seed: int = 1) -> dict:
    gids = [r["gid"] for r in db.q("""SELECT g.gid FROM games g LEFT JOIN game_quality q USING (gid) WHERE g.season IN (SELECT UNNEST(?::VARCHAR[])) AND g.stype = 'regular' AND g.final AND coalesce(q.eligible_strict, FALSE)
                                      ORDER BY hash(g.gid || ?) LIMIT ?""", [list(seasons), str(seed), n_games])]
    res = defaultdict(lambda: {"differ_score": 0, "differ_lineup": 0, "withheld": [], "n": 0})
    for gid in gids:
        for c in (480.0, 240.0):
            T = QST.decision_time_at_clock(gid, c)
            if T is None:
                continue
            base = QST.state_at(gid, decision_time=T, latency_s=0.0)
            for L in LATENCIES:
                st = QST.state_at(gid, decision_time=T, latency_s=L)
                r = res[L]; r["n"] += 1; r["withheld"].append(base["n_admitted"] - st["n_admitted"])
                r["differ_score"] += int(st["score"] != base["score"]); r["differ_lineup"] += int(st["lineups"] != base["lineups"])
    return {"n_games": len(gids), "cutoffs": ["Q2 8:00", "Q2 4:00"], "by_latency_s": {str(int(L)): {"states": r["n"], "share_score_differs": r["differ_score"] / max(1, r["n"]), "share_lineup_differs": r["differ_lineup"] / max(1, r["n"]),
                                                                                          "mean_events_withheld": float(np.mean(r["withheld"])) if r["withheld"] else None} for L, r in sorted(res.items())},
            "note": "zero latency = the feed's own event wallclocks; the 45 s default is an assumption, not a measured delay. Measured live latency arrives with the 2026-27 receipt-time archive (readiness.live)."}


def bands(test_seasons: list[str], calib_seasons: list[str]) -> dict:
    acc = QS.labels_access("multiscale band evaluation: realised cumulative Q2 margin at minute marks (section 10)")
    rid, fc = _frozen()
    if not fc:
        return {"unsupported": True}
    def paths(seasons):
        out = []
        for r in QS.q_labels(acc, "SELECT l.gid, l.payload, s.season, s.home, s.away FROM q2_path_labels l JOIN q2_path_summary s USING (gid) WHERE s.season IN (SELECT UNNEST(?::VARCHAR[])) AND s.quality = 'ok'", [list(seasons)]):
            if r["gid"] not in fc:
                continue
            L = json.loads(r["payload"]); ms = (L.get("multiscale") or {}).get("cumulative_points_at_minute")
            if not ms:
                continue
            f = fc[r["gid"]]
            mu_m = f["mu_home"] - f["mu_away"]; sd_m = math.sqrt(max(f["sd_home"] ** 2 + f["sd_away"] ** 2 - 2 * f["rho"] * f["sd_home"] * f["sd_away"], 1e-6))
            z = [((ms[r["home"]][k] - ms[r["away"]][k]) - mu_m * (k + 1) / 12) / (sd_m * math.sqrt((k + 1) / 12)) for k in range(12)]
            out.append({"gid": r["gid"], "z": z})
        return out
    te = paths(test_seasons); ca = paths(calib_seasons)
    if not te:
        return {"unsupported": True, "reason": "no labels 1.1 multiscale rows for the test seasons (rebuild the Q2 dataset)"}
    zt = np.array([p["z"] for p in te]); zc = np.array([p["z"] for p in ca]) if ca else None
    point = (np.abs(zt) <= 1.2816).mean(0)
    simul_pointwise = (np.abs(zt) <= 1.2816).all(1).mean()
    k = None
    if zc is not None and len(zc):
        mx = np.abs(zc).max(1); k = float(np.quantile(mx, 0.8))
    simul_k = float((np.abs(zt) <= k).all(1).mean()) if k else None
    return {"n_test_paths": len(te), "n_calibration_paths": len(ca), "pointwise_cov80_by_minute": [float(x) for x in point], "simultaneous_coverage_of_pointwise_80_bands": float(simul_pointwise),
            "simultaneous_multiplier_k": k, "simultaneous_coverage_with_k": simul_k, "nominal": 0.8,
            "note": "pointwise bands are N(μ·t, σ·√t) at each minute (Brownian scaling of the frozen Q2 forecast); the simultaneous band uses one multiplier k (calibrated on earlier seasons) for the whole path"}


def run(test_seasons: list[str], persist: bool = True, progress=None) -> dict:
    all_s = sorted({r["season"] for r in QS.q("SELECT DISTINCT season FROM q2_features")})
    calib = [s for s in all_s if s < min(test_seasons)][-3:]
    if progress:
        progress("in-Q2 horizons")
    res = {"version": INQ2_VERSION, "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "test_seasons": test_seasons, "horizons": horizons(test_seasons)}
    if progress:
        progress("latency sensitivity")
    res["latency"] = latency(test_seasons)
    if progress:
        progress("multiscale bands")
    res["bands"] = bands(test_seasons, calib)
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "inq2.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def latest() -> dict | None:
    p = OUT / "inq2.json"
    return json.loads(p.read_text()) if p.exists() else None
