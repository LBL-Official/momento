"""Target-specific availability probabilities (pre-MACHINE mandate section 14). The pregame calibration answers
P(appears in Q1 | report status, hours to tip); that is not P(eligible), P(plays at all) or P(enters Q2). This module
fits each target separately on EARLIER seasons and scores it on later ones, against the fixed multipliers the snapshot
used for group-C eligibility ((played+1)/(gp+2) × {questionable 0.55, doubtful 0.2, probable 0.9}).

Population: for every team-game, the team's recent roster (players with a box row in the team's previous 15
completed games, knowledge time = those games' completion). Inputs (cutoff-eligible at Q2 12:00): latest official
report status published before the tip ('none' when the player is not on any report), recent played rate bucket,
whether the player appeared in Q1 of this game. Targets (training labels from PAST games' box scores / segments):
  active                box status ACTIVE (not INACTIVE) — the closest observable proxy of eligibility
  appears_game          played > 0 minutes
  appears_q1            in a Q1 lineup
  enters_q2_not_q1      enters in Q2 GIVEN not in a Q1 lineup (the group-C quantity the rotation forecast needs)
  active_not_q1         active GIVEN not in a Q1 lineup (the eligibility prior for unconfirmed bench players)
Estimates: beta-binomial cells status × played-rate bucket shrunk to the status margin (κ = 30) and the overall rate."""
from __future__ import annotations

import datetime as dt
import json
import math
from collections import defaultdict

import numpy as np

from .. import config
from ..features import stats as S
from ..store import db

TARGETS_VERSION = "availability-targets-1.0.0"
DIR = config.MODELS / "availability"
OUT = config.STATE / "readiness"
STATUSES = ("none", "available", "probable", "questionable", "doubtful", "out", "other")
KAPPA = 30.0
RATE_BINS = (0.0, 0.2, 0.4, 0.6, 0.8, 1.01)


def _rate_b(r: float) -> int:
    for i in range(len(RATE_BINS) - 1):
        if RATE_BINS[i] <= r < RATE_BINS[i + 1]:
            return i
    return len(RATE_BINS) - 2


_SQL = """
WITH g AS (SELECT gid, season, date, tip, home, away FROM games WHERE final AND stype = 'regular' AND season IN (SELECT UNNEST(?::VARCHAR[]))),
tg AS (SELECT g.gid, g.season, g.date, g.tip, t.team, row_number() OVER (PARTITION BY t.team, g.season ORDER BY g.date, g.gid) AS seq FROM g JOIN team_game t USING (gid)),
pr AS (
  SELECT a.gid, a.team, pg.pid, count(*) AS gp, sum(CASE WHEN pg.min > 0 THEN 1 ELSE 0 END) AS played
  FROM tg a JOIN tg b ON b.team = a.team AND b.season = a.season AND b.seq BETWEEN a.seq - 15 AND a.seq - 1
  JOIN player_game pg ON pg.gid = b.gid AND pg.team = a.team GROUP BY 1, 2, 3),
st AS (SELECT h.gid, h.pid, arg_max(h.status, h.known_at) AS status FROM player_availability_history h JOIN g USING (gid) WHERE h.known_at <= g.tip GROUP BY 1, 2),
q1 AS (SELECT DISTINCT s.gid, TRY_CAST(UNNEST(string_split(s.home_lineup || '-' || s.away_lineup, '-')) AS BIGINT) AS pid FROM segments s JOIN g USING (gid) WHERE s.period = 1 AND s.end_s > s.start_s),
q2 AS (SELECT DISTINCT s.gid, TRY_CAST(UNNEST(string_split(s.home_lineup || '-' || s.away_lineup, '-')) AS BIGINT) AS pid FROM segments s JOIN g USING (gid) WHERE s.period = 2 AND s.end_s > s.start_s),
cov AS (SELECT DISTINCT gid FROM player_availability_history)
SELECT pr.gid, g.season, g.date, pr.team, pr.pid, pr.gp, pr.played, coalesce(st.status, CASE WHEN cov.gid IS NULL THEN 'no_report_coverage' ELSE 'none' END) AS status,
       pg.status AS box_status, coalesce(pg.min, 0) AS min, (q1.pid IS NOT NULL) AS in_q1, (q2.pid IS NOT NULL) AS in_q2
FROM pr JOIN g USING (gid) LEFT JOIN st ON st.gid = pr.gid AND st.pid = pr.pid LEFT JOIN cov ON cov.gid = pr.gid
LEFT JOIN player_game pg ON pg.gid = pr.gid AND pg.pid = pr.pid LEFT JOIN q1 ON q1.gid = pr.gid AND q1.pid = pr.pid LEFT JOIN q2 ON q2.gid = pr.gid AND q2.pid = pr.pid
"""


def rows(seasons: list[str]) -> list[dict]:
    out = []
    for r in db.q(_SQL, [list(seasons)]):
        st = r["status"] if r["status"] in STATUSES or r["status"] == "no_report_coverage" else "other"
        out.append({"gid": r["gid"], "season": r["season"], "pid": int(r["pid"]), "status": st, "rate_b": _rate_b((r["played"] or 0) / max(1, r["gp"])), "gp": r["gp"], "played": r["played"],
                    "active": 1.0 if (r["box_status"] or "").upper() == "ACTIVE" else 0.0, "appears_game": 1.0 if (r["min"] or 0) > 0 else 0.0, "appears_q1": 1.0 if r["in_q1"] else 0.0,
                    "in_q1": bool(r["in_q1"]), "in_q2": bool(r["in_q2"]), "box_known": r["box_status"] is not None})
    return out


TARGETS = {"active": (lambda r: r["box_known"], "active"), "appears_game": (lambda r: True, "appears_game"), "appears_q1": (lambda r: True, "appears_q1"),
           "enters_q2_not_q1": (lambda r: not r["in_q1"], None), "active_not_q1": (lambda r: (not r["in_q1"]) and r["box_known"], "active")}


def _y(r, target):
    if target == "enters_q2_not_q1":
        return 1.0 if r["in_q2"] else 0.0
    return r[TARGETS[target][1]]


def fit(train: list[dict]) -> dict:
    out = {}
    for t, (pop, _) in TARGETS.items():
        rs = [r for r in train if pop(r)]
        if not rs:
            continue
        overall = (sum(_y(r, t) for r in rs) + 1) / (len(rs) + 2)
        by_s = defaultdict(lambda: [0.0, 0]); by_c = defaultdict(lambda: [0.0, 0])
        for r in rs:
            y = _y(r, t); by_s[r["status"]][0] += y; by_s[r["status"]][1] += 1; by_c[(r["status"], r["rate_b"])][0] += y; by_c[(r["status"], r["rate_b"])][1] += 1
        ps = {s: (k + KAPPA * overall) / (n + KAPPA) for s, (k, n) in by_s.items()}
        pc = {f"{s}|{b}": {"p": (k + KAPPA * ps[s]) / (n + KAPPA), "n": n} for (s, b), (k, n) in by_c.items()}
        out[t] = {"overall": overall, "status": ps, "cells": pc, "n": len(rs)}
    return out


def predict(model: dict, target: str, status: str, rate_b: int) -> float:
    m = model[target]
    c = m["cells"].get(f"{status}|{rate_b}")
    return c["p"] if c else m["status"].get(status, m["overall"])


def legacy(r: dict) -> float:
    base = (r["played"] + 1.0) / (r["gp"] + 2.0)
    base *= {"questionable": 0.55, "doubtful": 0.2, "probable": 0.9}.get(r["status"], 1.0)
    return min(max(base, 0.02), 0.98)


def evaluate(model: dict, test: list[dict]) -> dict:
    out = {}
    for t, (pop, _) in TARGETS.items():
        rs = [r for r in test if pop(r)]
        if not rs or t not in model:
            continue
        recs = []
        for r in rs:
            y = _y(r, t); p = min(max(predict(model, t, r["status"], r["rate_b"]), 1e-4), 1 - 1e-4); q = legacy(r)
            recs.append({"gid": r["gid"], "y": y, "p": p, "q": q, "bp": (p - y) ** 2, "bq": (q - y) ** 2, "lp": -(y * math.log(p) + (1 - y) * math.log(1 - p)), "lq": -(y * math.log(q) + (1 - y) * math.log(1 - q))})
        d = S.cluster_bootstrap([{"gid": x["gid"], "d": x["bp"] - x["bq"]} for x in recs], "gid", lambda q_: float(np.mean([z["d"] for z in q_])), n_boot=120)
        rel = defaultdict(lambda: [0, 0.0, 0.0])
        for x in recs:
            b = min(9, int(x["p"] * 10)); c = rel[b]; c[0] += 1; c[1] += x["p"]; c[2] += x["y"]
        out[t] = {"n": len(recs), "base_rate": float(np.mean([x["y"] for x in recs])), "brier_fitted": float(np.mean([x["bp"] for x in recs])), "brier_legacy_multipliers": float(np.mean([x["bq"] for x in recs])),
                  "logloss_fitted": float(np.mean([x["lp"] for x in recs])), "logloss_legacy": float(np.mean([x["lq"] for x in recs])), "delta_brier": {"mean": d["point"], "lo": d["lo"], "hi": d["hi"], "fitted_better": d["hi"] < 0},
                  "reliability": [{"bucket": f"{b / 10:.1f}", "n": c[0], "mean_p": c[1] / c[0], "obs": c[2] / c[0]} for b, c in sorted(rel.items()) if c[0] >= 50]}
    return out


def run(test_seasons: list[str], persist: bool = True, progress=None) -> dict:
    all_s = [r["season"] for r in db.q("SELECT DISTINCT season FROM games WHERE stype = 'regular' ORDER BY season")]
    res = {"version": TARGETS_VERSION, "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "seasons": {}}
    DIR.mkdir(parents=True, exist_ok=True)
    for s in test_seasons:
        prior = [x for x in all_s if x < s][-3:]
        if not prior:
            continue
        if progress:
            progress(f"availability targets {s}")
        tr = rows(prior); te = rows([s])
        m = fit(tr)
        res["seasons"][s] = {"train_seasons": prior, "n_train": len(tr), "n_test": len(te), "evaluation": evaluate(m, te)}
        if persist:
            (DIR / f"targets_{s}.json").write_text(json.dumps({"version": TARGETS_VERSION, "season": s, "train_seasons": prior, "train_through": prior[-1], "model": m}, default=str))
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "availability_targets.json").write_text(json.dumps(res, indent=1, default=str))
    return res


_LOADED: dict = {}


def model_for(season: str) -> dict | None:
    """The fitted target tables for a season (trained on earlier seasons only), or None."""
    if season not in _LOADED:
        p = DIR / f"targets_{season}.json"
        _LOADED[season] = json.loads(p.read_text()) if p.exists() else None
    return _LOADED[season]


def latest() -> dict | None:
    p = OUT / "availability_targets.json"
    return json.loads(p.read_text()) if p.exists() else None
