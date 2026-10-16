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
