"""Chronological rotation-engine evaluation (mandate section 7), extending rotation.backtest with the breakdowns the
mandate requires: by season, team, player role (prior-mpg rank), injury-report status, prior sample size; joint
Q2-opening-five log loss and top-k accuracy; minutes MAE and interval coverage; lineup occupancy error; substitution
hazard calibration (predicted vs realised exits); return-to-court accuracy (players on the bench at the Q1 buzzer);
participation reliability tables. Forecasts are frozen from cutoff-eligible inputs, then the realised Q2 labels are
revealed (rotation.labels — a label module) and scored. Quarantined games (game_quality) are skipped."""
from __future__ import annotations

import datetime as dt
import json
import math
from collections import defaultdict

import numpy as np

from .. import config
from ..features import stats as S
from ..rotation import labels as LB
from ..rotation import training as RT
from ..store import db

OUT = config.STATE / "readiness"
ROT_EVAL_VERSION = "rotation-eval-1.0.0"


def _ll(y, p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


def _eligible_gids(season: str, stype: str, split: str, limit: int) -> list[str]:
    return [r["gid"] for r in db.q("""SELECT g.gid FROM games g LEFT JOIN game_quality q USING (gid) WHERE g.season = ? AND g.stype = ? AND g.final AND g.date >= ? AND coalesce(q.eligible_reconstructed, TRUE)
                                      ORDER BY g.date, g.gid LIMIT ?""", [season, stype, dt.date.fromisoformat(split), limit])]


def evaluate_season(season: str, stype: str = "regular", max_test_games: int = 120, progress=None) -> dict:
    """Use the newest in-season rotation model (trained before its split date); score the games after the split."""
    reg = RT.registry()
    cands = [(k.split("@", 1)[1], v) for k, v in reg.items() if k.startswith(f"{season}_{stype}@") and not k.endswith("@all")]
    if not cands:
        return {"unsupported": True, "reason": f"no dated rotation model for {season} {stype}"}
    split, mid = max(cands)
    m = RT.load(mid)
    gids = _eligible_gids(season, stype, split, max_test_games)
    recs = []; player_rows = []; lineup_rows = []; hazard = defaultdict(lambda: [0.0, 0.0])
    for i, gid in enumerate(gids):
        fc = RT.forecast_game(gid, model_id=mid, persist=False, include_baselines=True)
        if fc.get("unsupported") and "teams" not in fc:
            continue
        facts = LB.q2_facts(gid)
        tier = fc["tier"]
        gmeta = db.q("SELECT home, away FROM games WHERE gid = ?", [gid])[0]
        last_seg = db.q("SELECT home_lineup, away_lineup FROM segments WHERE gid = ? AND period = 2 AND end_s > start_s ORDER BY end_s DESC LIMIT 1", [gid])
        at_half = {gmeta["home"]: set((last_seg[0]["home_lineup"] or "").split("-")) if last_seg else set(), gmeta["away"]: set((last_seg[0]["away_lineup"] or "").split("-")) if last_seg else set()}
        for team, v in fc["teams"].items():
            if "forecast" not in v:
                continue
            f = v["forecast"]; lab = facts.get(team, {}); actual_open = lab.get("q2_open_lineup")
            players = f["players"]
            mpg_sorted = sorted(players, key=lambda p: -(p.get("q1_minutes") or 0))
            # joint opener distribution: top-k hit, log loss of the actual five
            tops = f["q2_opening_lineups"]
            p_actual = next((L["p"] for L in tops if L["lineup"] == actual_open), 0.0)
            rank = next((k + 1 for k, L in enumerate(tops) if L["lineup"] == actual_open), None)
            exp_sum = sum(p["expected_q2_minutes"] for p in players)
            for name, g_ in (("model", f), ("last10", v["baselines"]["last10"]), ("q1_rule", v["baselines"]["q1_rule"])):
                tops_b = g_["q2_opening_lineups"]
                pa = next((L["p"] for L in tops_b if L["lineup"] == actual_open), 0.0)
                rk = next((k + 1 for k, L in enumerate(tops_b) if L["lineup"] == actual_open), None)
                lineup_rows.append({"gid": gid, "team": team, "model": name, "tier": tier, "p_actual": pa, "logloss": -math.log(max(pa, 1e-3)), "top1": 1.0 if rk == 1 else 0.0, "top3": 1.0 if (rk and rk <= 3) else 0.0, "top5": 1.0 if (rk and rk <= 5) else 0.0, "season": season})
            # occupancy error: expected minutes of the top predicted lineups vs realised occupancy
            real_occ = defaultdict(float)
            side = "home" if gmeta["home"] == team else "away"
            for s in db.q("SELECT start_s, end_s, home_lineup, away_lineup FROM segments WHERE gid = ? AND period = 2 AND end_s > start_s", [gid]):
                real_occ[s[f"{side}_lineup"]] += (s["end_s"] - s["start_s"]) / 60
            occ_err = sum(abs(o["expected_minutes"] - real_occ.get(o["lineup"], 0.0)) for o in f["occupancy"]) + sum(v_ for k_, v_ in real_occ.items() if k_ not in {o["lineup"] for o in f["occupancy"]})
            recs.append({"gid": gid, "team": team, "tier": tier, "season": season, "p_actual_open": p_actual, "open_logloss": -math.log(max(p_actual, 1e-3)), "open_rank": rank, "occupancy_abs_err_min": occ_err, "team_minutes_err": exp_sum - sum(L["q2_minutes"] for L in lab.get("players", {}).values()),
                         "opening_entropy": f["opening_entropy_nats"]})
            # per player
            on_court_pids = {p["pid"] for p in players if p["on_court_q1_end"]}
            for idx, p in enumerate(players):
                L = lab.get("players", {}).get(str(p["pid"]), {"q2_entered": False, "q2_minutes": 0.0, "q2_opener": False, "q2_exits": 0, "q2_first_entry_s": None})
                role = "starter_q1" if p.get("q1_minutes", 0) >= 6 else "rotation" if p.get("q1_minutes", 0) > 0 else "bench_unused"
                player_rows.append({"gid": gid, "team": team, "pid": p["pid"], "tier": tier, "season": season, "role": role, "group": p["group"], "report_status": p.get("report_status") or "none", "fouls": p["fouls"],
                                    "p_enter": p["p_enter_q2"], "y_enter": 1.0 if L["q2_entered"] else 0.0, "p_open": p["p_open_q2"], "y_open": 1.0 if L["q2_opener"] else 0.0,
                                    "e_min": p["expected_q2_minutes"], "y_min": L["q2_minutes"], "lo": p["q2_minutes_80pct"][0], "hi": p["q2_minutes_80pct"][1], "p_half": p["p_on_court_at_halftime"], "exp_exits": p["expected_exits"], "y_exits": L["q2_exits"],
                                    "on_court_q1_end": bool(p["on_court_q1_end"]), "return_to_court": (not p["on_court_q1_end"]) and p.get("q1_minutes", 0) > 0, "first_entry_s": L["q2_first_entry_s"], "_half": str(p["pid"]) in at_half.get(team, set())})
                if p["on_court_q1_end"] or L["q2_entered"]:
                    hb = min(int(p["expected_exits"] * 4), 7); hazard[hb][0] += p["expected_exits"]; hazard[hb][1] += L["q2_exits"]
        if progress and i % 20 == 0:
            progress(f"{season}: {i + 1}/{len(gids)}")
    return _aggregate(season, split, mid, recs, player_rows, lineup_rows, hazard)


def _boot(rows, key, n_boot=150):
    if not rows:
        return None
    b = S.cluster_bootstrap(rows, "gid", lambda rs, k=key: float(np.mean([r[k] for r in rs])), n_boot=n_boot)
    return {"mean": b["point"], "lo": b["lo"], "hi": b["hi"], "n": len(rows)}


def _reliability(rows, pk, yk, bins=10):
    cells = defaultdict(lambda: [0, 0.0, 0.0])
    for r in rows:
        b = min(bins - 1, int(r[pk] * bins)); c = cells[b]; c[0] += 1; c[1] += r[pk]; c[2] += r[yk]
    return [{"bucket": f"{b / bins:.1f}-{(b + 1) / bins:.1f}", "n": c[0], "mean_p": c[1] / c[0], "obs": c[2] / c[0]} for b, c in sorted(cells.items())]


def _aggregate(season, split, mid, recs, prow, lrow, hazard) -> dict:
    for r in prow:
        r["brier_enter"] = (r["p_enter"] - r["y_enter"]) ** 2; r["ll_enter"] = _ll(r["y_enter"], r["p_enter"]); r["brier_open"] = (r["p_open"] - r["y_open"]) ** 2
        r["ae_min"] = abs(r["e_min"] - r["y_min"]); r["cov80"] = 1.0 if r["lo"] - 1e-9 <= r["y_min"] <= r["hi"] + 1e-9 else 0.0
    def slice_by(key):
        out = {}
        for v in sorted({r[key] for r in prow}):
            sub = [r for r in prow if r[key] == v]
            if len(sub) < 30:
                continue
            out[str(v)] = {"n": len(sub), "enter_brier": float(np.mean([r["brier_enter"] for r in sub])), "enter_obs_rate": float(np.mean([r["y_enter"] for r in sub])), "enter_mean_p": float(np.mean([r["p_enter"] for r in sub])),
                           "minutes_mae": float(np.mean([r["ae_min"] for r in sub])), "minutes_cov80": float(np.mean([r["cov80"] for r in sub]))}
        return out
    ret = [r for r in prow if r["return_to_court"]]
    out = {"version": ROT_EVAL_VERSION, "season": season, "split": split, "model_id": mid, "n_team_games": len(recs), "n_player_rows": len(prow),
           "participation": {"brier": _boot(prow, "brier_enter"), "logloss": _boot(prow, "ll_enter"), "reliability": _reliability(prow, "p_enter", "y_enter")},
           "opener_individual": {"brier": _boot(prow, "brier_open"), "reliability": _reliability(prow, "p_open", "y_open")},
           "opener_joint": {name: {"logloss": _boot([r for r in lrow if r["model"] == name], "logloss"), "top1": _boot([r for r in lrow if r["model"] == name], "top1"), "top3": _boot([r for r in lrow if r["model"] == name], "top3"), "top5": _boot([r for r in lrow if r["model"] == name], "top5"), "p_actual": _boot([r for r in lrow if r["model"] == name], "p_actual")} for name in ("model", "last10", "q1_rule")},
           "minutes": {"mae": _boot(prow, "ae_min"), "cov80": _boot(prow, "cov80"), "team_sum_err": _boot(recs, "team_minutes_err")},
           "occupancy": {"abs_err_minutes_per_team": _boot(recs, "occupancy_abs_err_min")},
           "halftime": {"brier": _boot([{**r, "b": (r["p_half"] - (1.0 if r["y_min"] > 0 and _at_half(r) else 0.0)) ** 2} for r in prow], "b") if prow else None, "note": "P(on court at halftime) vs realised final Q2 segment"},
           "substitution_hazard": {"predicted_vs_realised_exits": [{"bucket_expected_exits": f"{b / 4:.2f}-{(b + 1) / 4:.2f}", "sum_predicted": v[0], "sum_realised": v[1], "ratio": (v[1] / v[0]) if v[0] else None} for b, v in sorted(hazard.items())],
                                   "total_predicted_exits": sum(v[0] for v in hazard.values()), "total_realised_exits": sum(v[1] for v in hazard.values())},
           "return_to_court": {"n": len(ret), "brier": _boot(ret, "brier_enter"), "reliability": _reliability(ret, "p_enter", "y_enter", 5), "obs_rate": float(np.mean([r["y_enter"] for r in ret])) if ret else None},
           "by_role": slice_by("role"), "by_report_status": slice_by("report_status"), "by_group": slice_by("group"), "by_tier": slice_by("tier"),
           "by_team": {t: {"n": sum(1 for r in prow if r["team"] == t), "enter_brier": float(np.mean([r["brier_enter"] for r in prow if r["team"] == t])), "minutes_mae": float(np.mean([r["ae_min"] for r in prow if r["team"] == t]))} for t in sorted({r["team"] for r in prow})},
           "by_fouls": {str(f): {"n": sum(1 for r in prow if r["fouls"] == f), "enter_brier": float(np.mean([r["brier_enter"] for r in prow if r["fouls"] == f])), "enter_obs_rate": float(np.mean([r["y_enter"] for r in prow if r["fouls"] == f]))} for f in sorted({r["fouls"] for r in prow}) if sum(1 for r in prow if r["fouls"] == f) >= 20}}
    return out


def _at_half(r) -> bool:
    return bool(r.get("_half"))


def run(seasons: list[str], stype: str = "regular", max_test_games: int = 120, persist: bool = True, progress=None) -> dict:
    res = {"version": ROT_EVAL_VERSION, "seasons": {}, "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    for s in seasons:
        try:
            res["seasons"][s] = evaluate_season(s, stype, max_test_games, progress)
        except Exception as e:  # noqa: BLE001
            res["seasons"][s] = {"error": f"{type(e).__name__}: {e}"}
    ok = [v for v in res["seasons"].values() if not v.get("unsupported") and not v.get("error")]
    if ok:
        res["pooled"] = {"participation_brier": float(np.mean([v["participation"]["brier"]["mean"] for v in ok])), "minutes_mae": float(np.mean([v["minutes"]["mae"]["mean"] for v in ok])), "minutes_cov80": float(np.mean([v["minutes"]["cov80"]["mean"] for v in ok])),
                         "opener_top1_model": float(np.mean([v["opener_joint"]["model"]["top1"]["mean"] for v in ok])), "opener_top1_q1_rule": float(np.mean([v["opener_joint"]["q1_rule"]["top1"]["mean"] for v in ok])),
                         "opener_logloss_model": float(np.mean([v["opener_joint"]["model"]["logloss"]["mean"] for v in ok])), "opener_logloss_q1_rule": float(np.mean([v["opener_joint"]["q1_rule"]["logloss"]["mean"] for v in ok])),
                         "return_to_court_brier": float(np.mean([v["return_to_court"]["brier"]["mean"] for v in ok if v["return_to_court"]["brier"]]))}
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "rotation_evaluation.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def latest() -> dict | None:
    p = OUT / "rotation_evaluation.json"
    return json.loads(p.read_text()) if p.exists() else None
