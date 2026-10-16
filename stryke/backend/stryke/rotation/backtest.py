"""Walk-forward rotation backtest: for each test game (date >= split) with a model trained on games before the split,
freeze forecasts at the Q2 12:00 cutoff from cutoff-eligible inputs only, then reveal the realized Q2 labels and score:
  participation   Brier / log loss of P(enter Q2) over the whole candidate universe (groups A–C, not only players who played)
  opener          individual Brier of P(open Q2); joint: probability assigned to the ACTUAL Q2-opening five (log loss, top-1 hit)
  minutes         MAE of expected Q2 minutes, 80% interval coverage, team-sum error
  halftime        Brier of P(on court at halftime) vs realized final Q2 segment
against Last10 and Q1-rule baselines; game-clustered bootstrap intervals; results persisted in rotation_validation,
split by replay tier."""
from __future__ import annotations

import datetime as dt
import json
import math
import uuid
from collections import defaultdict

import numpy as np

from ..availability import store as AS
from ..features import stats as S
from ..store import db
from . import features as RF
from . import labels as LB
from . import model as RM
from . import training as RT


def _ll(y, p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


def run(season: str, stype: str = "regular", split_date: str | None = None, max_test_games: int = 60, train: bool = True, progress=None) -> dict:
    gw = db.q("SELECT DISTINCT date FROM games WHERE season = ? AND stype = ? AND final ORDER BY date", [season, stype])
    dates = [str(r["date"]) for r in gw]
    if len(dates) < 20:
        return {"unsupported": True, "reason": "fewer than 20 game dates"}
    split = split_date or dates[int(len(dates) * 0.7)]
    mid, m = RT.eligible(season, stype, dt.datetime.fromisoformat(split + "T00:00:00+00:00"))
    if (m is None or RT.load(mid).meta.get("train_before") != split) and train:
        meta = RT.train(season, stype, before_date=split, progress=progress)
        if meta.get("unsupported"):
            return meta
        mid, m = meta["model_id"], RT.load(meta["model_id"])
    if m is None:
        return {"unsupported": True, "reason": "no model trained before the split"}
    test_gids = [r["gid"] for r in db.q("SELECT gid FROM games WHERE season = ? AND stype = ? AND final AND date >= ? ORDER BY date, gid LIMIT ?", [season, stype, dt.date.fromisoformat(split), max_test_games])]
    rows_by_game = []
    per_tier = defaultdict(lambda: defaultdict(list))
    for i, gid in enumerate(test_gids):
        fc = RT.forecast_game(gid, model_id=mid, persist=False, include_baselines=True)
        if fc.get("unsupported") and "teams" not in fc:
            continue
        facts = LB.q2_facts(gid)
        for team, v in fc["teams"].items():
            if "forecast" not in v:
                continue
            lab = facts.get(team, {})
            actual_open = lab.get("q2_open_lineup")
            for name, f in (("model", v["forecast"]), ("last10", v["baselines"]["last10"]), ("q1_rule", v["baselines"]["q1_rule"])):
                rec = {"gid": gid, "team": team, "model": name, "tier": fc["tier"]}
                e_b = e_ll = o_b = m_ae = m_cov = 0.0; n = 0; hb = 0.0; nh = 0
                exp_sum = 0.0; act_sum = 0.0
                for p in f["players"]:
                    L = lab.get("players", {}).get(str(p["pid"]), {"q2_entered": False, "q2_minutes": 0.0, "q2_opener": False})
                    y_e = 1.0 if L["q2_entered"] else 0.0; y_o = 1.0 if L["q2_opener"] else 0.0
                    e_b += (p["p_enter_q2"] - y_e) ** 2; e_ll += _ll(y_e, p["p_enter_q2"]); o_b += (p["p_open_q2"] - y_o) ** 2
                    m_ae += abs(p["expected_q2_minutes"] - L["q2_minutes"]); exp_sum += p["expected_q2_minutes"]; act_sum += L["q2_minutes"]
                    if "q2_minutes_80pct" in p:
                        lo, hi = p["q2_minutes_80pct"]; m_cov += 1.0 if lo - 1e-9 <= L["q2_minutes"] <= hi + 1e-9 else 0.0
                    if "p_on_court_at_halftime" in p:
                        hb += (p["p_on_court_at_halftime"] - (1.0 if _on_at_half(gid, team, p["pid"]) else 0.0)) ** 2; nh += 1
                    n += 1
                p_actual = next((L["p"] for L in f["q2_opening_lineups"] if L["lineup"] == actual_open), 0.0)
                rec.update(n_players=n, enter_brier=e_b / n if n else None, enter_logloss=e_ll / n if n else None, open_brier=o_b / n if n else None, minutes_mae=m_ae / n if n else None,
                           minutes_cov80=(m_cov / n) if (n and "q2_minutes_80pct" in f["players"][0]) else None, team_minutes_err=exp_sum - act_sum, actual_open_lineup=actual_open,
                           p_actual_open=p_actual, open_logloss=-math.log(max(p_actual, 1e-3)), open_top1=1.0 if (f["q2_opening_lineups"] and f["q2_opening_lineups"][0]["lineup"] == actual_open) else 0.0,
                           half_brier=(hb / nh) if nh else None)
                rows_by_game.append(rec)
                per_tier[fc["tier"]][name].append(rec)
        if progress and i % 10 == 0:
            progress(f"{i + 1}/{len(test_gids)} test games")
    run_id = f"rot-{season}-{split}-{uuid.uuid4().hex[:6]}"
    summary = {}
    for tier, by_model in per_tier.items():
        summary[tier] = {}
        for name, recs in by_model.items():
            agg = {}
            for metric in ("enter_brier", "enter_logloss", "open_brier", "minutes_mae", "minutes_cov80", "open_logloss", "open_top1", "half_brier", "p_actual_open"):
                vals = [r for r in recs if r.get(metric) is not None]
                if not vals:
                    continue
                boot = S.cluster_bootstrap(vals, "gid", lambda rs, k=metric: float(np.mean([r[k] for r in rs])), n_boot=200)
                agg[metric] = {"mean": boot["point"], "lo": boot["lo"], "hi": boot["hi"], "n": len(vals)}
                AS.insert_rows("rotation_validation", [{"run_id": run_id, "season": season, "stype": stype, "tier": tier, "model": name, "metric": metric, "value": boot["point"], "ci_lo": boot["lo"], "ci_hi": boot["hi"], "n": len(vals),
                                                        "details": json.dumps({"split": split, "model_id": mid}), "train_before": split, "ran_at": AS.now(), "version": RM.MODEL_VERSION}])
            summary[tier][name] = agg
    return {"run_id": run_id, "season": season, "stype": stype, "split": split, "model_id": mid, "n_test_games": len(test_gids), "n_team_games": len(rows_by_game) // 3, "summary": summary,
            "note": "the candidate universe is every group A–C player at the cutoff, not only players who eventually played; realized labels revealed only after forecasts were frozen"}


def _on_at_half(gid: str, team: str, pid: int) -> bool:
    r = db.q("SELECT home, away FROM games WHERE gid = ?", [gid])[0]
    side = "home" if r["home"] == team else "away"
    s = db.q(f"SELECT {side}_lineup AS L FROM segments WHERE gid = ? AND period = 2 ORDER BY end_s DESC LIMIT 1", [gid])
    return bool(s) and str(pid) in (s[0]["L"] or "").split("-")


def results(season: str | None = None) -> list[dict]:
    w, p = ["TRUE"], []
    if season:
        w.append("season = ?"); p.append(season)
    return AS.q(f"SELECT * FROM rotation_validation WHERE {' AND '.join(w)} ORDER BY ran_at DESC, tier, model, metric", p)


# ------------------------------------------------------------------ pregame availability calibration
# P(player appears in Q1 | latest official report status, hours before tip). Each observation is one (game, player,
# report slot) with the slot published before the tip: the status printed in that report is, at that moment, the
# latest known status (Tier B knowledge time = slot publication time). Estimated as a shrunk status × hours-to-tip
# table on the training seasons, scored on held-out LATER seasons (walk-forward across seasons) with Brier / log loss,
# a game-clustered bootstrap, and a reliability table by status and hours-to-tip. Baseline: status-only rates.
CALIBRATION_VERSION = "availability-calibration-1.0.0"
REPORT_STATUSES = ("out", "doubtful", "questionable", "probable", "available")
HOURS_BUCKETS = ((0.0, 1.0, "0-1h"), (1.0, 3.0, "1-3h"), (3.0, 6.0, "3-6h"), (6.0, 12.0, "6-12h"), (12.0, 24.0, "12-24h"), (24.0, 48.0, "24-48h"), (48.0, float("inf"), "48h+"))
SHRINK_N = 20.0


def hours_bucket(h: float) -> str:
    for lo, hi, name in HOURS_BUCKETS:
        if lo <= h < hi:
            return name
    return HOURS_BUCKETS[-1][2]


def pregame_observations(season: str, stype: str = "regular") -> tuple[list[dict], dict]:
    """Observation rows {gid, pid, status, hours_to_tip, bucket, y} for one season. Only report slots strictly before
    the tip are admitted; the label y = appeared in a Q1 segment lineup (rotation.labels.q1_participants)."""
    rows = AS.q(f"""SELECT o.gid, o.pid, o.status, date_diff('minute', o.slot_et, g.tip) / 60.0 AS hours_to_tip
                    FROM injury_source_observations o JOIN games g ON g.gid = o.gid
                    WHERE g.season = ? AND g.stype = ? AND g.final AND g.tip IS NOT NULL AND o.pid IS NOT NULL
                      AND o.status IN ({','.join('?' * len(REPORT_STATUSES))}) AND o.slot_et < g.tip""", [season, stype, *REPORT_STATUSES])
    meta = {"season": season, "stype": stype, "observations": len(rows),
            "games_without_tip": db.q("SELECT count(*) n FROM games WHERE season = ? AND stype = ? AND final AND tip IS NULL", [season, stype])[0]["n"]}
    if not rows:
        return [], meta
    in_q1 = LB.q1_participants(season, stype)
    out = [{"gid": r["gid"], "pid": int(r["pid"]), "status": r["status"], "hours_to_tip": float(r["hours_to_tip"]), "bucket": hours_bucket(float(r["hours_to_tip"])),
            "y": 1.0 if (r["gid"], int(r["pid"])) in in_q1 else 0.0} for r in rows]
    meta["games"] = len({r["gid"] for r in out}); meta["players"] = len({(r["gid"], r["pid"]) for r in out})
    return out, meta


def fit_availability_table(obs: list[dict]) -> dict:
    """status → {bucket → p} shrunk toward the status-only rate (pseudo-count SHRINK_N); plus the status-only rates."""
    by_s = defaultdict(lambda: [0.0, 0]); by_sb = defaultdict(lambda: [0.0, 0])
    for r in obs:
        by_s[r["status"]][0] += r["y"]; by_s[r["status"]][1] += 1
        by_sb[(r["status"], r["bucket"])][0] += r["y"]; by_sb[(r["status"], r["bucket"])][1] += 1
    overall = (sum(r["y"] for r in obs) + 1.0) / (len(obs) + 2.0) if obs else 0.5
    status_only = {s: (k + SHRINK_N * overall) / (n + SHRINK_N) for s, (k, n) in by_s.items()}
    table = {s: {} for s in status_only}
    for (s, b), (k, n) in by_sb.items():
        table[s][b] = {"p": (k + SHRINK_N * status_only[s]) / (n + SHRINK_N), "n": n, "k": int(k)}
    return {"status_only": status_only, "status_x_hours": table, "overall": overall, "n_train": len(obs), "buckets": [b[2] for b in HOURS_BUCKETS], "shrink_n": SHRINK_N}


def predict_availability(fit: dict, status: str, bucket: str, model: str = "status_x_hours") -> float:
    so = fit["status_only"].get(status, fit["overall"])
    if model == "status_only":
        return so
    return fit["status_x_hours"].get(status, {}).get(bucket, {}).get("p", so)


def score_availability(fit: dict, obs: list[dict]) -> dict:
    """Brier / log loss (game-clustered bootstrap) for the status × hours model and the status-only baseline, plus the
    reliability table (n, mean predicted, observed rate) by status and by status × hours-to-tip on these observations."""
    out = {"n": len(obs), "n_games": len({r["gid"] for r in obs}), "models": {}, "reliability": {"by_status": {}, "by_status_hours": {}}}
    if not obs:
        return out
    for model in ("status_x_hours", "status_only"):
        scored = [{"gid": r["gid"], "b": (predict_availability(fit, r["status"], r["bucket"], model) - r["y"]) ** 2, "ll": _ll(r["y"], predict_availability(fit, r["status"], r["bucket"], model))} for r in obs]
        out["models"][model] = {}
        for metric, key in (("avail_q1_brier", "b"), ("avail_q1_logloss", "ll")):
            boot = S.cluster_bootstrap(scored, "gid", lambda rs, k=key: float(np.mean([x[k] for x in rs])), n_boot=200)
            out["models"][model][metric] = {"mean": boot["point"], "lo": boot["lo"], "hi": boot["hi"], "n": len(scored)}
    cells = defaultdict(lambda: [0, 0.0, 0.0])
    for r in obs:
        p = predict_availability(fit, r["status"], r["bucket"])
        for key in ((r["status"],), (r["status"], r["bucket"])):
            c = cells[key]; c[0] += 1; c[1] += p; c[2] += r["y"]
    for key, (n, ps, ys) in cells.items():
        rec = {"n": n, "mean_predicted": ps / n, "observed_rate": ys / n}
        if len(key) == 1:
            out["reliability"]["by_status"][key[0]] = rec
        else:
            out["reliability"]["by_status_hours"].setdefault(key[0], {})[key[1]] = rec
    return out


def calibrate_pregame(train_seasons: list[str], test_seasons: list[str], stype: str = "regular", persist: bool = True, progress=None) -> dict:
    """Fit on the training seasons, score each held-out season separately (never pooled), persist one
    rotation_validation row per (test season, model, metric) with the reliability table and the fitted table in details.
    Walk-forward across seasons: every training season must precede every test season."""
    if not train_seasons or not test_seasons:
        return {"unsupported": True, "reason": "train and test seasons are both required"}
    if max(train_seasons) >= min(test_seasons):
        return {"unsupported": True, "reason": f"training seasons {train_seasons} must all precede the test seasons {test_seasons}"}
    train_obs, train_meta = [], []
    for s in train_seasons:
        obs, meta = pregame_observations(s, stype); train_obs += obs; train_meta.append(meta)
        if progress:
            progress(f"train {s}: {len(obs)} observations")
    if len(train_obs) < 500:
        return {"unsupported": True, "reason": f"only {len(train_obs)} training observations (injury reports not backfilled for {train_seasons}?)", "train": train_meta}
    fit = fit_availability_table(train_obs)
    run_id = f"avail-{'+'.join(train_seasons)}-{uuid.uuid4().hex[:6]}"
    results = {}
    for s in test_seasons:
        obs, meta = pregame_observations(s, stype)
        sc = score_availability(fit, obs)
        results[s] = {"meta": meta, **sc}
        if progress:
            progress(f"test {s}: {len(obs)} observations")
        if persist and obs:
            for model, metrics in sc["models"].items():
                for metric, v in metrics.items():
                    AS.insert_rows("rotation_validation", [{"run_id": run_id, "season": s, "stype": stype, "tier": "B", "model": model, "metric": metric, "value": v["mean"], "ci_lo": v["lo"], "ci_hi": v["hi"], "n": v["n"],
                                                            "details": json.dumps({"train_seasons": train_seasons, "test_meta": meta, "reliability": sc["reliability"] if (model == "status_x_hours" and metric == "avail_q1_brier") else None,
                                                                                   "fit": fit if (model == "status_x_hours" and metric == "avail_q1_brier") else None, "knowledge_time": "report slot publication time (Tier B)"}),
                                                            "train_before": min(test_seasons), "ran_at": AS.now(), "version": CALIBRATION_VERSION}])
    return {"run_id": run_id, "stype": stype, "train_seasons": train_seasons, "train": train_meta, "fit": fit, "test": results, "version": CALIBRATION_VERSION,
            "note": "label = appeared in a Q1 segment lineup; inputs = the status printed in a report slot published before the tip and the slot's hours to tip; reports absent for a player are not observations (absence is never inferred as healthy)"}


def calibration_results(season: str | None = None) -> list[dict]:
    w, p = ["metric LIKE 'avail_%'"], []
    if season:
        w.append("season = ?"); p.append(season)
    return AS.q(f"SELECT * FROM rotation_validation WHERE {' AND '.join(w)} ORDER BY ran_at DESC, season, model, metric", p)
