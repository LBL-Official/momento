"""Final-game win-probability PREPARATION (pre-MACHINE mandate section 26). Not a win-probability model.

Data contract for a future calibrated dynamic model P(home wins the game | information at state S_t):
  wp_states  one row per eligible game x minute mark of game time (elapsed 0, 60, ..., end of regulation, plus every OT
             minute): period, game clock, score, margin, team in possession (last admitted event), team fouls in the
             period, bonus, pregame strength inputs (q2_features priors: offence / defence PPP, Q2 for/against, pace,
             home), information cutoff (feed wallclock of the last admitted event + 45 s), source tier
  wp_labels  one row per game: final home / away points, home_win, went_to_ot  — LABELS, separate table, read only
             through q2.store.labels_access (the outcome never enters a state row)
A DIAGNOSTIC logistic baseline (margin, margin/√(remaining), remaining fraction, possession, strength difference)
trained on earlier seasons and scored on a later one demonstrates the labels are usable and leakage-free; it is
labelled DIAGNOSTIC and is not served to MACHINE. Halftime-leader probabilities are not final-game win probabilities
and M5/M7 Q2 scoring distributions are not win-probability models."""
from __future__ import annotations

import datetime as dt
import json
import math

import numpy as np

from .. import config
from ..features import stats as S
from ..store import db
from . import store as QS

WP_VERSION = "wp-dataset-1.0.0"
OUT = config.STATE / "readiness"

_SQL = """
CREATE OR REPLACE TABLE wp_states AS
WITH g AS (SELECT gid, season, stype, date, home, away, periods FROM games WHERE final AND stype IN ('regular', 'playoffs', 'playin', 'cup') AND periods >= 4 AND season IN (SELECT UNNEST(?::VARCHAR[]))),
ev AS (
  SELECT e.gid, e.elapsed_s, e.order_number, e.period, e.clock_s, e.score_home, e.score_away, e.possession, e.time_actual,
         sum(CASE WHEN e.action_type = 'foul' AND e.team = g.home AND coalesce(e.sub_type, '') NOT IN ('technical', 'offensive') THEN 1 ELSE 0 END) OVER w AS home_tf,
         sum(CASE WHEN e.action_type = 'foul' AND e.team = g.away AND coalesce(e.sub_type, '') NOT IN ('technical', 'offensive') THEN 1 ELSE 0 END) OVER w AS away_tf
  FROM events e JOIN g USING (gid) WHERE e.score_home IS NOT NULL
  WINDOW w AS (PARTITION BY e.gid, e.period ORDER BY e.elapsed_s, e.order_number ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)),
marks AS (SELECT g.gid, CAST(m * 60 AS DOUBLE) AS t FROM g, range(0, 49 + 5 * 4) r(m) WHERE m * 60 <= 2880 + greatest(g.periods - 4, 0) * 300),
st AS (SELECT m.gid, m.t, e.period, e.clock_s, coalesce(e.score_home, 0) sh, coalesce(e.score_away, 0) sa, e.possession, e.time_actual, e.home_tf, e.away_tf
       FROM marks m ASOF LEFT JOIN ev e ON m.gid = e.gid AND m.t >= e.elapsed_s),
f AS (SELECT gid, is_home, payload FROM q2_features)
SELECT st.gid, g.season, g.stype, g.date, g.home, g.away, st.t AS elapsed_s, coalesce(st.period, 1) AS period, st.clock_s, st.sh AS score_home, st.sa AS score_away, st.sh - st.sa AS margin,
       st.possession, coalesce(st.home_tf, 0) AS home_team_fouls_period, coalesce(st.away_tf, 0) AS away_team_fouls_period,
       greatest(2880.0 - st.t, 0.0) AS regulation_remaining_s,
       CAST(json_extract(fh.payload, '$.features.t_off_ppp') AS DOUBLE) AS home_off_ppp, CAST(json_extract(fh.payload, '$.features.t_def_ppp') AS DOUBLE) AS home_def_ppp,
       CAST(json_extract(fa.payload, '$.features.t_off_ppp') AS DOUBLE) AS away_off_ppp, CAST(json_extract(fa.payload, '$.features.t_def_ppp') AS DOUBLE) AS away_def_ppp,
       CAST(json_extract(fh.payload, '$.features.t_prior_games') AS DOUBLE) AS home_prior_games,
       CASE WHEN st.time_actual IS NULL THEN NULL ELSE try_cast(st.time_actual AS TIMESTAMPTZ) + INTERVAL 45 SECOND END AS information_cutoff,
       ? AS dataset_version
FROM st JOIN g USING (gid) LEFT JOIN f fh ON fh.gid = st.gid AND fh.is_home LEFT JOIN f fa ON fa.gid = st.gid AND NOT fa.is_home
"""
_LABELS = """
CREATE OR REPLACE TABLE wp_labels AS
SELECT gid, home_pts, away_pts, CASE WHEN home_pts > away_pts THEN 1 ELSE 0 END AS home_win, periods > 4 AS went_to_ot, ? AS dataset_version
FROM games WHERE final AND stype IN ('regular', 'playoffs', 'playin', 'cup') AND periods >= 4 AND season IN (SELECT UNNEST(?::VARCHAR[]))
"""


def build(seasons: list[str]) -> dict:
    with db._lock:
        c = db.connect()
        c.execute(_SQL, [list(seasons), WP_VERSION])
        c.execute(_LABELS, [WP_VERSION, list(seasons)])
    n = db.q("SELECT count(*) n, count(DISTINCT gid) g FROM wp_states")[0]
    return {"states": n["n"], "games": n["g"], "version": WP_VERSION}


def _design(rows):
    X = []
    for r in rows:
        rem = max(r["regulation_remaining_s"], 0.0) / 2880.0
        m = float(r["margin"])
        sd = ((r["home_off_ppp"] or 1.1) - (r["home_def_ppp"] or 1.1)) - ((r["away_off_ppp"] or 1.1) - (r["away_def_ppp"] or 1.1))
        pos = 1.0 if r["possession"] == r["home"] else -1.0 if r["possession"] == r["away"] else 0.0
        X.append([1.0, m / 10.0, m / math.sqrt(rem * 48.0 + 0.5), rem, pos * (1 - rem), sd * 10.0 * rem, 1.0])
    return np.array(X, float)


def diagnostic(train: list[str], test: list[str]) -> dict:
    """DIAGNOSTIC logistic baseline (ridge-IRLS); proves usability of the labels. Not a MACHINE input."""
    acc = QS.labels_access("win-probability DIAGNOSTIC baseline: final outcomes of training/test games (section 26)")
    lab = {r["gid"]: r for r in QS.q_labels(acc, "SELECT gid, home_win FROM wp_labels")}
    def load(seasons):
        return [r for r in db.q("SELECT * FROM wp_states WHERE season IN (SELECT UNNEST(?::VARCHAR[])) AND stype = 'regular'", [list(seasons)]) if r["gid"] in lab]
    tr = load(train); te = load(test)
    X = _design(tr); X[:, -1] = 0.0; y = np.array([lab[r["gid"]]["home_win"] for r in tr], float)
    w = np.zeros(X.shape[1]); lam = 1.0
    for _ in range(25):
        p = 1 / (1 + np.exp(-(X @ w))); W = p * (1 - p) + 1e-9
        H = X.T @ (X * W[:, None]) + lam * np.eye(X.shape[1]); g = X.T @ (y - p) - lam * w
        step = np.linalg.solve(H, g); w += step
        if np.abs(step).max() < 1e-8:
            break
    Xt = _design(te); Xt[:, -1] = 0.0; yt = np.array([lab[r["gid"]]["home_win"] for r in te], float); pt = np.clip(1 / (1 + np.exp(-(Xt @ w))), 1e-4, 1 - 1e-4)
    base_home = float(y.mean())
    out = {"label": "DIAGNOSTIC — not MACHINE's win-probability model", "train": train, "test": test, "n_train_states": len(tr), "n_test_states": len(te), "coef": w.tolist(),
           "by_period_end": {}, "overall": {}}
    recs = [{"gid": r["gid"], "b": (p - yy) ** 2, "bb": (base_home - yy) ** 2, "l": -(yy * math.log(p) + (1 - yy) * math.log(1 - p)), "t": r["elapsed_s"], "p": p, "y": yy} for r, p, yy in zip(te, pt, yt)]
    for name, key in (("brier", "b"), ("brier_constant_home_rate", "bb"), ("logloss", "l")):
        bb = S.cluster_bootstrap(recs, "gid", lambda q, k=key: float(np.mean([x[k] for x in q])), n_boot=100); out["overall"][name] = {"mean": bb["point"], "lo": bb["lo"], "hi": bb["hi"]}
    for t in (0.0, 720.0, 1440.0, 2160.0, 2820.0):
        sub = [x for x in recs if abs(x["t"] - t) < 1e-6]
        if sub:
            out["by_period_end"][str(int(t))] = {"n": len(sub), "brier": float(np.mean([x["b"] for x in sub])), "brier_constant": float(np.mean([x["bb"] for x in sub]))}
    rel = {}
    for x in recs:
        b = min(9, int(x["p"] * 10)); c = rel.setdefault(b, [0, 0.0, 0.0]); c[0] += 1; c[1] += x["p"]; c[2] += x["y"]
    out["reliability"] = [{"bucket": f"{b / 10:.1f}", "n": c[0], "mean_p": c[1] / c[0], "obs": c[2] / c[0]} for b, c in sorted(rel.items())]
    return out


def run(seasons: list[str], persist: bool = True, progress=None) -> dict:
    if progress:
        progress("win-probability dataset")
    built = build(seasons)
    res = {"version": WP_VERSION, "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "dataset": built,
           "contract": {"state_fields": ["gid", "elapsed_s", "period", "clock_s", "score_home", "score_away", "margin", "possession", "home_team_fouls_period", "away_team_fouls_period", "regulation_remaining_s", "home_off_ppp", "home_def_ppp", "away_off_ppp", "away_def_ppp", "home_prior_games", "information_cutoff"],
                        "label_fields": ["home_win", "went_to_ot", "home_pts", "away_pts"], "rule": "labels are read only with an EvaluationAccess token and never joined into state rows; strength inputs are point-in-time priors (games before the date)",
                        "consumer": "MACHINE will map each simulated basketball state to these fields and query a calibrated model trained on earlier seasons; that model is a separate MACHINE prerequisite"}}
    all_s = sorted(seasons)
    if len(all_s) >= 4:
        res["diagnostic"] = diagnostic(all_s[-4:-1], all_s[-1:])
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "wp_dataset.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def latest() -> dict | None:
    p = OUT / "wp_dataset.json"
    return json.loads(p.read_text()) if p.exists() else None
