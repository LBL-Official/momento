"""Historical early-season launch validation (pre-MACHINE mandate section 17). MACHINE launches once all 30 teams have
completed ten regular-season games; this reproduces that regime in every past season.

For each season: launch date L = the first date on which every team has >= 10 completed regular-season games (computed
from the stored games; 2019-20 uses its own schedule). Q2 forecasts for games on or after L come from:
  frozen_at_launch   models fitted on earlier seasons + this season's games before L (frozen; no later update)
  cross_season_only  models fitted on earlier seasons only (the walk-forward benchmark protocol)
  monthly_refit      chronological updates: refit every 30 days on earlier seasons + this season's games before the refit
Feature rows are point-in-time by construction (q2.features: priors from games with date < game date; previous season
fallbacks). Reported by phase of the season (min team games played: 10-15, 16-30, 31-50, 51+) with sample sizes, for
M4 (pregame), M5 (pregame + Q1) and, when the rotation / advanced enrichment exists, M7."""
from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict

import numpy as np

from .. import config
from ..q2 import benchmarks as QB
from ..q2 import features as QF
from ..q2 import store as QS
from ..store import db

OUT = config.STATE / "readiness"
EARLY_VERSION = "early-season-1.0.0"


def launch_date(season: str) -> str | None:
    rows = db.q("""WITH tg AS (SELECT g.date, t.team FROM team_game t JOIN games g USING (gid) WHERE g.season = ? AND g.stype = 'regular' AND g.final),
                     c AS (SELECT team, date, row_number() OVER (PARTITION BY team ORDER BY date) n FROM tg)
                   SELECT team, min(date) d10 FROM c WHERE n = 10 GROUP BY 1""", [season])
    if len(rows) < 30:
        return None
    return str(max(r["d10"] for r in rows))


def _fit(models: list[str], train_games: list[dict], targets: dict) -> dict:
    rows = QB.team_rows([g for g in train_games if g["gid"] in targets])
    y = {}
    for g in train_games:
        if g["gid"] in targets:
            y[(g["gid"], "home")] = targets[g["gid"]][0]; y[(g["gid"], "away")] = targets[g["gid"]][1]
    out = {}
    for m in models:
        jm = QB.JointModel(m, QB.MODELS[m]); jm.fit(rows, y); out[m] = jm
    return out


def run(seasons: list[str], models: tuple[str, ...] = ("M4_strength", "M5_q1", "M7_full"), refit_days: int = 30, persist: bool = True, progress=None) -> dict:
    access = QS.labels_access("early-season launch validation: train on games before each refit date, score later games (section 17)")
    all_s = sorted({r["season"] for r in QS.q("SELECT DISTINCT season FROM q2_features")})
    res = {"version": EARLY_VERSION, "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "models": list(models), "seasons": {}}
    pooled = defaultdict(list)
    for S_ in seasons:
        L = launch_date(S_)
        prior = [s for s in all_s if s < S_]
        if L is None or not prior:
            res["seasons"][S_] = {"unsupported": True, "reason": "no launch date (fewer than 30 teams reached 10 games)" if L is None else "no earlier season"}
            continue
        if progress:
            progress(f"early-season {S_}: launch {L}")
        games = [g for g in QF.game_rows([S_]) if g["stype"] == "regular"]
        prev_games = [g for g in QF.game_rows(prior[-3:]) if g["stype"] == "regular"]
        tgt, _ = QB._targets(access, [S_]); tgt_prev, _ = QB._targets(access, prior[-3:])
        targets = {**tgt_prev, **tgt}
        test = sorted([g for g in games if str(g["date"]) >= L and g["gid"] in tgt], key=lambda g: (str(g["date"]), g["gid"]))
        ms = [m for m in models if m in QB.MODELS]
        cross = _fit(ms, prev_games, targets)
        frozen = _fit(ms, prev_games + [g for g in games if str(g["date"]) < L], targets)
        recs = defaultdict(list)
        refit_at = dt.date.fromisoformat(L); cur = frozen
        for g in test:
            d = dt.date.fromisoformat(str(g["date"]))
            if (d - refit_at).days >= refit_days:
                cur = _fit(ms, prev_games + [x for x in games if str(x["date"]) < str(d)], targets); refit_at = d
            yh, ya, q1m = targets[g["gid"]]
            for proto, fitted in (("cross_season_only", cross), ("frozen_at_launch", frozen), ("monthly_refit", cur)):
                for m in ms:
                    rec = QB.score_game(fitted[m].predict_game(g), yh, ya, q1m); rec.update(gid=g["gid"], phase=QB.phase_of(g), season=S_)
                    recs[(proto, m)].append(rec); pooled[(proto, m)].append(rec)
        sres = {"launch_date": L, "n_test_games": len(test), "train_seasons": prior[-3:], "by": {}}
        for (proto, m), rs in recs.items():
            sres["by"][f"{proto}|{m}"] = {"all": {k: v for k, v in QB.aggregate(rs, 100).items() if k in ("crps_margin", "crps_total", "ae_margin", "ae_total", "cov80_margin", "cov80_total")},
                                          "by_phase": {ph: {"n": sum(1 for r in rs if r["phase"] == ph), **{k: (QB.aggregate([r for r in rs if r["phase"] == ph], 60).get(k) or {}).get("mean") for k in ("crps_margin", "crps_total", "cov80_margin")}}
                                                       for ph in ("games_10_15", "games_16_30", "games_31_50", "games_51_plus")}}
        sres["refit_vs_cross_season"] = {m: {k: QB.delta_vs(recs[("monthly_refit", m)], recs[("cross_season_only", m)], k) for k in ("crps_margin", "crps_total")} for m in ms}
        res["seasons"][S_] = sres
    res["pooled"] = {f"{p}|{m}": {"all": {k: v for k, v in QB.aggregate(rs, 100).items() if k in ("crps_margin", "crps_total", "ae_margin", "cov80_margin", "cov80_total")},
                                  "by_phase": {ph: {"n": sum(1 for r in rs if r["phase"] == ph), **{k: (QB.aggregate([r for r in rs if r["phase"] == ph], 60).get(k) or {}).get("mean") for k in ("crps_margin", "crps_total", "cov80_margin", "cov80_total")}}
                                               for ph in ("games_10_15", "games_16_30", "games_31_50", "games_51_plus")}} for (p, m), rs in pooled.items()}
    res["pooled_refit_vs_cross"] = {m: {k: QB.delta_vs(pooled[("monthly_refit", m)], pooled[("cross_season_only", m)], k) for k in ("crps_margin", "crps_total")} for m in models if ("monthly_refit", m) in pooled}
    res["pooled_M7_vs_M5_after_launch"] = {p: {k: QB.delta_vs(pooled[(p, "M7_full")], pooled[(p, "M5_q1")], k) for k in ("crps_margin", "crps_total")} for p in ("cross_season_only", "monthly_refit") if (p, "M7_full") in pooled}
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "early_season.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def latest() -> dict | None:
    p = OUT / "early_season.json"
    return json.loads(p.read_text()) if p.exists() else None
