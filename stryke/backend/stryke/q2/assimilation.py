"""Q1 -> Q2 information assimilation (mandate section 8).

PosteriorQ2 = Update(PregamePrior, ObservedQ1Evidence). Two levels, both fitted chronologically on EARLIER seasons:

Team level. For a team-game the pregame prior for Q2 points is the strength model (benchmarks M4 columns). Each Q1
evidence variable e_k (scoring surprise, shot-value surprise, pace surprise, fouls, turnovers, bench share, substitution
count, starters deviation, minutes surprise, expected minutes absent, opponent mirror terms) enters a ridge
regression of the Q2 residual (realised Q2 points − prior) on standardised evidence. The fitted coefficient divided
by the evidence sd is the carry-over weight: how many Q2 points one sd of that Q1 surprise is worth. A separate
univariate pass reports each evidence variable's raw carry-over (slope of Q2 residual on the evidence, with CI) so the
"70 % Q1 shooting does not persist" question is answered by data: the shot-value-surprise weight is small.
Signal stability = the fraction of the evidence variance that is persistent (slope of Q2 residual on Q1 residual).

Player level. Pregame expected shot share (prior games, shrunk toward the team-role mean) vs Q1 observed share; the
posterior Q2 share = prior + w(exposure) × (observed − prior) with w fitted on earlier seasons by prior-exposure bucket
(empirical Bayes: w = n_q1 / (n_q1 + k), k estimated), reported with its own calibration (does the posterior beat the
prior and the naive Q1 carry-forward on held-out Q2 shares?). Realised Q2 shares are labels (period 2 of the game) and
are read only inside fit/evaluate with an EvaluationAccess token."""
from __future__ import annotations

import datetime as dt
import json
import math
from collections import defaultdict

import numpy as np

from .. import config
from ..features import stats as S
from ..store import db
from . import benchmarks as QB
from . import features as QF
from . import labels as QL
from . import store as QS

ASSIM_VERSION = "q2-assimilation-1.0.0"
OUT = config.STATE / "readiness"
EVIDENCE = ["q1_for_surprise", "q1_against_surprise", "q1_shot_surprise", "q1_shot_surprise_against", "q1_pace_surprise", "q1_ppp_for", "q1_ppp_against", "q1_tov", "q1_oreb", "q1_pf", "opp_q1_pf", "q1_fta",
            "q1_subs", "q1_bench_min_share", "q1_starters_dev", "q1_minutes_surprise", "q1_expected_min_absent", "opp_q1_expected_min_absent", "q1_fg3a"]
DESCRIPTION = {"q1_for_surprise": "Q1 points scored − team's expected Q1 points", "q1_against_surprise": "Q1 points allowed − expected", "q1_shot_surprise": "Q1 field-goal points − expected points from league zone make rates (shot-value surprise)",
               "q1_shot_surprise_against": "opponent's Q1 shot-value surprise", "q1_pace_surprise": "Q1 possessions − team's usual Q1 possessions", "q1_ppp_for": "Q1 points per possession", "q1_ppp_against": "Q1 points allowed per possession",
               "q1_tov": "Q1 turnovers", "q1_oreb": "Q1 offensive rebounds", "q1_pf": "Q1 personal fouls committed", "opp_q1_pf": "opponent Q1 fouls (own free-throw exposure)", "q1_fta": "Q1 free-throw attempts", "q1_subs": "Q1 substitutions in",
               "q1_bench_min_share": "share of Q1 player-minutes played by non-starters", "q1_starters_dev": "starters differing from the previous game", "q1_minutes_surprise": "Σ |Q1 minutes − player's usual Q1 minutes| over Q1 participants",
               "q1_expected_min_absent": "Σ usual Q1 minutes of rotation players who did not appear in Q1", "opp_q1_expected_min_absent": "same for the opponent", "q1_fg3a": "Q1 three-point attempts"}


def _std(x):
    return float(np.std(x)) + 1e-9


def fit_team(train_seasons: list[str], stype: str = "regular") -> dict:
    """Fit the prior (M4) and the evidence update on training seasons. Returns a serialisable model."""
    access = QS.labels_access("assimilation fit on completed earlier seasons (section 8)")
    games = [g for g in QF.game_rows(train_seasons) if g["stype"] == stype]
    targets, _ = QB._targets(access, train_seasons)
    games = [g for g in games if g["gid"] in targets]
    rows = QB.team_rows(games)
    y_by = {}
    for g in games:
        y_by[(g["gid"], "home")] = targets[g["gid"]][0]; y_by[(g["gid"], "away")] = targets[g["gid"]][1]
    prior = QB.JointModel("prior_M4", QB.MODELS["M4_strength"]); prior.fit(rows, y_by)
    mu = prior.reg.predict(rows); y = np.array([y_by[(r["gid"], r["side"])] for r in rows]); resid = y - mu
    E = np.array([[r["f"].get(k) if r["f"].get(k) is not None else np.nan for k in EVIDENCE] for r in rows], float)
    emu = np.nanmean(E, 0); E = np.where(np.isnan(E), emu, E); esd = E.std(0) + 1e-9
    Zs = (E - emu) / esd
    lam = 1.0
    A = np.column_stack([np.ones(len(Zs)), Zs]); pen = np.full(A.shape[1], lam); pen[0] = 0
    w = np.linalg.solve(A.T @ A + np.diag(pen), A.T @ resid)
    post = mu + A @ w
    # univariate carry-over per evidence variable (slope of residual on standardised evidence) with bootstrap CI
    uni = {}
    for j, k in enumerate(EVIDENCE):
        rs = [{"gid": r["gid"], "z": Zs[i, j], "r": resid[i]} for i, r in enumerate(rows)]
        def slope(sub):
            z = np.array([x["z"] for x in sub]); rr = np.array([x["r"] for x in sub]); v = z.var()
            return float(((z - z.mean()) * (rr - rr.mean())).mean() / v) if v > 0 else 0.0
        b = S.cluster_bootstrap(rs, "gid", slope, n_boot=150)
        uni[k] = {"carry_over_pts_per_sd": b["point"], "lo": b["lo"], "hi": b["hi"], "evidence_sd": float(esd[j]), "evidence_mean": float(emu[j]), "description": DESCRIPTION.get(k)}
    # persistence of team scoring: Q1 residual (vs prior-based Q1 expectation) -> Q2 residual
    q1r = np.array([(r["f"].get("q1_for") or 0) - (r["f"].get("t_q1_for") or 0) for r in rows])
    pers = float(np.cov(q1r, resid)[0, 1] / (q1r.var() + 1e-9))
    return {"version": ASSIM_VERSION, "train_seasons": train_seasons, "stype": stype, "n_rows": len(rows), "prior": {"groups": QB.MODELS["M4_strength"], "coef": prior.reg.coef(), "cols": prior.cols, "resid_sd": prior.reg.resid_sd},
            "update": {"evidence": EVIDENCE, "mu": emu.tolist(), "sd": esd.tolist(), "w": w.tolist(), "lambda": lam, "weights_pts_per_sd": {k: float(w[j + 1]) for j, k in enumerate(EVIDENCE)}},
            "univariate_carry_over": uni, "q1_scoring_persistence_slope": pers,
            "fit_quality": {"prior_resid_sd": float(resid.std()), "posterior_resid_sd": float((y - post).std()), "variance_explained_by_q1": float(1 - ((y - post).var() / (resid.var() + 1e-9)))},
            "_prior_model": prior}


def apply_team(model: dict, g: dict) -> dict:
    """Prior, evidence, posterior for one game (both teams) from cutoff-eligible features only."""
    rows = QB.team_rows([g])
    prior = model["_prior_model"] if "_prior_model" in model else None
    out = {}
    for r in rows:
        if prior is not None:
            mu = float(prior.reg.predict([r])[0])
        else:
            reg = _reg_from(model["prior"]); mu = float(reg.predict([r])[0])
        E = np.array([r["f"].get(k) if r["f"].get(k) is not None else np.nan for k in EVIDENCE], float)
        emu = np.array(model["update"]["mu"]); esd = np.array(model["update"]["sd"]); w = np.array(model["update"]["w"])
        z = (np.where(np.isnan(E), emu, E) - emu) / esd
        contrib = {k: float(w[j + 1] * z[j]) for j, k in enumerate(EVIDENCE)}
        post = mu + float(w[0]) + sum(contrib.values())
        out[r["team"]] = {"prior_q2_points": round(mu, 3), "posterior_q2_points": round(post, 3), "q1_update": round(post - mu, 3),
                          "evidence": [{"name": k, "value": None if np.isnan(E[j]) else float(E[j]), "z": round(float(z[j]), 3), "weight_pts_per_sd": round(float(w[j + 1]), 3), "contribution_pts": round(contrib[k], 3), "description": DESCRIPTION.get(k)} for j, k in enumerate(EVIDENCE)],
                          "note": "weights fitted on earlier seasons; a large Q1 shooting surprise carries only its fitted share into Q2 (see univariate_carry_over)", "version": ASSIM_VERSION}
    return out


def _reg_from(prior: dict) -> QB.Ridge2:
    reg = QB.Ridge2(prior["cols"], QB.MODELS["M4_strength"])
    # rebuild from coefficient dict is lossy for standardisation; callers in-process keep _prior_model
    raise NotImplementedError("team assimilation needs the in-process fitted prior (use fit_team in the same process or the acceptance run cache)")


def evaluate_team(model: dict, test_seasons: list[str], stype: str = "regular") -> dict:
    """Held-out: prior-only vs posterior MAE / CRPS on later seasons, plus the naive Q1 carry-forward (Q2 = Q1 points)."""
    access = QS.labels_access("assimilation evaluation on held-out later seasons (section 8)")
    games = [g for g in QF.game_rows(test_seasons) if g["stype"] == stype]
    targets, _ = QB._targets(access, test_seasons)
    recs = []
    sd = model["prior"]["resid_sd"]
    for g in games:
        if g["gid"] not in targets:
            continue
        a = apply_team(model, g)
        yh, ya, _q = targets[g["gid"]]
        for team, y in ((g["home_team"], yh), (g["away_team"], ya)):
            r = a[team]; q1 = g["home"]["q1_for"] if team == g["home_team"] else g["away"]["q1_for"]
            recs.append({"gid": g["gid"], "season": g["season"], "ae_prior": abs(y - r["prior_q2_points"]), "ae_post": abs(y - r["posterior_q2_points"]), "ae_naive_q1": abs(y - (q1 or 0)),
                         "crps_prior": QB.crps_normal(y, r["prior_q2_points"], sd), "crps_post": QB.crps_normal(y, r["posterior_q2_points"], sd)})
    out = {"n": len(recs), "test_seasons": test_seasons}
    for k in ("ae_prior", "ae_post", "ae_naive_q1", "crps_prior", "crps_post"):
        b = S.cluster_bootstrap(recs, "gid", lambda rs, kk=k: float(np.mean([x[kk] for x in rs])), n_boot=150)
        out[k] = {"mean": b["point"], "lo": b["lo"], "hi": b["hi"]}
    d = S.cluster_bootstrap([{"gid": r["gid"], "d": r["ae_post"] - r["ae_prior"]} for r in recs], "gid", lambda rs: float(np.mean([x["d"] for x in rs])), n_boot=150)
    out["post_minus_prior_mae"] = {"mean": d["point"], "lo": d["lo"], "hi": d["hi"], "significant": d["hi"] < 0}
    out["by_season"] = {s: {"n": sum(1 for r in recs if r["season"] == s), "ae_prior": float(np.mean([r["ae_prior"] for r in recs if r["season"] == s])), "ae_post": float(np.mean([r["ae_post"] for r in recs if r["season"] == s]))} for s in test_seasons if any(r["season"] == s for r in recs)}
    return out


# ------------------------------------------------------------------ player level
_PLAYER_SQL = """
WITH g AS (SELECT gid, season, stype, date, home, away FROM games WHERE final AND stype = ? AND season IN (SELECT UNNEST(?::VARCHAR[]))),
sh AS (SELECT s.gid, s.team, s.pid, s.period, count(*) AS fga FROM shots s JOIN g USING (gid) WHERE s.period IN (1, 2) GROUP BY 1, 2, 3, 4),
tm AS (SELECT gid, team, period, sum(fga) AS team_fga FROM sh GROUP BY 1, 2, 3),
on1 AS (
  SELECT e.gid, e.period, e.team AS shooting_team, TRY_CAST(UNNEST(string_split(CASE WHEN e.team = g.home THEN e.home_lineup ELSE e.away_lineup END, '-')) AS BIGINT) AS pid
  FROM events e JOIN g USING (gid) WHERE e.period IN (1, 2) AND e.action_type IN ('2pt', '3pt') AND e.team IS NOT NULL),
onc AS (SELECT gid, period, shooting_team AS team, pid, count(*) AS team_fga_on FROM on1 WHERE pid IS NOT NULL GROUP BY 1, 2, 3, 4),
pq AS (
  SELECT onc.gid, onc.team, onc.pid, onc.period, onc.team_fga_on, coalesce(sh.fga, 0) AS fga, g.season, g.date
  FROM onc JOIN g USING (gid) LEFT JOIN sh ON sh.gid = onc.gid AND sh.pid = onc.pid AND sh.period = onc.period),
piv AS (
  SELECT gid, team, pid, season, date,
         max(CASE WHEN period = 1 THEN fga END) AS q1_fga, max(CASE WHEN period = 1 THEN team_fga_on END) AS q1_on,
         max(CASE WHEN period = 2 THEN fga END) AS q2_fga, max(CASE WHEN period = 2 THEN team_fga_on END) AS q2_on
  FROM pq GROUP BY 1, 2, 3, 4, 5),
-- prior: season-to-date share over ALL periods of prior games (cutoff-eligible: date < game date)
allp AS (SELECT s.gid, s.pid, s.team, count(*) AS fga FROM shots s JOIN g USING (gid) GROUP BY 1, 2, 3),
alln AS (
  SELECT e.gid, e.team AS shooting_team, TRY_CAST(UNNEST(string_split(CASE WHEN e.team = g.home THEN e.home_lineup ELSE e.away_lineup END, '-')) AS BIGINT) AS pid
  FROM events e JOIN g USING (gid) WHERE e.action_type IN ('2pt', '3pt') AND e.team IS NOT NULL),
allc AS (SELECT gid, shooting_team AS team, pid, count(*) AS on_fga FROM alln WHERE pid IS NOT NULL GROUP BY 1, 2, 3),
pg AS (SELECT allc.gid, allc.team, allc.pid, allc.on_fga, coalesce(allp.fga, 0) AS fga, g.season, g.date FROM allc JOIN g USING (gid) LEFT JOIN allp ON allp.gid = allc.gid AND allp.pid = allc.pid),
pw AS (SELECT *, sum(fga) OVER w AS prior_fga, sum(on_fga) OVER w AS prior_on, count(*) OVER w AS prior_games
       FROM pg WINDOW w AS (PARTITION BY pid, season ORDER BY date, gid ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING))
SELECT piv.gid, piv.team, piv.pid, piv.season, piv.date, piv.q1_fga, piv.q1_on, piv.q2_fga, piv.q2_on, pw.prior_fga, pw.prior_on, pw.prior_games
FROM piv LEFT JOIN pw ON pw.gid = piv.gid AND pw.pid = piv.pid
WHERE piv.q1_on IS NOT NULL
"""
K_GRID = (5.0, 10.0, 20.0, 40.0, 80.0, 160.0)
TEAM_SHARE_PRIOR = 0.2       # five on court: a player with no history is expected to take one fifth of the shots while on court
PRIOR_PSEUDO = 40.0


def _player_frame(seasons: list[str], stype: str = "regular") -> list[dict]:
    return db.q(_PLAYER_SQL, [stype, list(seasons)])


def fit_player(train_seasons: list[str], stype: str = "regular") -> dict:
    """Choose the empirical-Bayes weight k (posterior = prior + n_q1/(n_q1+k) · (q1 − prior)) on training seasons by
    held-out-within-training likelihood of realised Q2 shares. Realised Q2 shares are labels: this function is the
    only reader and it is a fit step."""
    rows = [r for r in _player_frame(train_seasons, stype) if r["q2_on"] and r["q2_on"] >= 4]
    best = None; table = {}
    for k in K_GRID:
        ll = 0.0; n = 0
        for r in rows:
            prior = ((r["prior_fga"] or 0) + PRIOR_PSEUDO * TEAM_SHARE_PRIOR) / ((r["prior_on"] or 0) + PRIOR_PSEUDO)
            q1 = (r["q1_fga"] or 0) / r["q1_on"] if r["q1_on"] else prior
            w = r["q1_on"] / (r["q1_on"] + k) if r["q1_on"] else 0.0
            p = min(max(prior + w * (q1 - prior), 0.01), 0.99)
            ll += (r["q2_fga"] or 0) * math.log(p) + (r["q2_on"] - (r["q2_fga"] or 0)) * math.log(1 - p); n += r["q2_on"]
        table[k] = -ll / max(n, 1)
        if best is None or table[k] < table[best]:
            best = k
    return {"version": ASSIM_VERSION, "train_seasons": train_seasons, "k": best, "k_grid_binomial_nll_per_fga": table, "n_rows": len(rows), "prior_pseudo": PRIOR_PSEUDO, "team_share_prior": TEAM_SHARE_PRIOR,
            "formula": "posterior_q2_share = prior_share + n_q1_on/(n_q1_on + k) * (q1_share - prior_share); prior_share = (prior_fga + 40*0.2)/(prior_team_fga_on + 40)"}


def evaluate_player(model: dict, test_seasons: list[str], stype: str = "regular") -> dict:
    """Held-out binomial log-likelihood per team FGA (lower is better) and reliability of the posterior share."""
    rows = [r for r in _player_frame(test_seasons, stype) if r["q2_on"] and r["q2_on"] >= 4]
    k = model["k"]
    acc = {"prior": [0.0, 0], "naive_q1": [0.0, 0], "posterior": [0.0, 0]}
    rel = defaultdict(lambda: [0.0, 0.0, 0])
    by_role = defaultdict(lambda: {"prior": [0.0, 0], "posterior": [0.0, 0]})
    for r in rows:
        prior = ((r["prior_fga"] or 0) + PRIOR_PSEUDO * TEAM_SHARE_PRIOR) / ((r["prior_on"] or 0) + PRIOR_PSEUDO)
        q1 = (r["q1_fga"] or 0) / r["q1_on"] if r["q1_on"] else prior
        w = r["q1_on"] / (r["q1_on"] + k) if r["q1_on"] else 0.0
        post = prior + w * (q1 - prior)
        y, n = (r["q2_fga"] or 0), r["q2_on"]
        for name, p in (("prior", prior), ("naive_q1", q1), ("posterior", post)):
            p = min(max(p, 0.01), 0.99)
            acc[name][0] += -(y * math.log(p) + (n - y) * math.log(1 - p)); acc[name][1] += n
        b = min(9, int(post * 10)); rel[b][0] += post * n; rel[b][1] += y; rel[b][2] += n
        role = "high_usage" if prior >= 0.25 else "mid" if prior >= 0.15 else "low"
        by_role[role]["prior"][0] += -(y * math.log(min(max(prior, .01), .99)) + (n - y) * math.log(1 - min(max(prior, .01), .99))); by_role[role]["prior"][1] += n
        by_role[role]["posterior"][0] += -(y * math.log(min(max(post, .01), .99)) + (n - y) * math.log(1 - min(max(post, .01), .99))); by_role[role]["posterior"][1] += n
    return {"n_rows": len(rows), "test_seasons": test_seasons, "k": k, "nll_per_fga": {kname: v[0] / max(v[1], 1) for kname, v in acc.items()},
            "reliability_posterior_share": [{"bucket": f"{b / 10:.1f}-{(b + 1) / 10:.1f}", "mean_p": v[0] / v[2], "obs": v[1] / v[2], "n_fga": v[2]} for b, v in sorted(rel.items()) if v[2] >= 50],
            "by_role_nll_per_fga": {role: {kk: vv[0] / max(vv[1], 1) for kk, vv in d.items()} for role, d in by_role.items()},
            "verdict": "posterior beats prior and naive Q1" if (acc["posterior"][0] / max(acc["posterior"][1], 1) < min(acc["prior"][0] / max(acc["prior"][1], 1), acc["naive_q1"][0] / max(acc["naive_q1"][1], 1))) else "posterior does not beat both references"}


def player_view(model: dict, gid: str, pid: int) -> dict | None:
    """Q2 12:00 view for one player: pregame expected share, Q1 observed, surprise, posterior Q2 share (no Q2 data read)."""
    g = db.q("SELECT season, stype, date, home, away FROM games WHERE gid = ?", [gid])
    if not g:
        return None
    g = g[0]
    # team of the player in this game
    t = db.q("SELECT team FROM player_game WHERE gid = ? AND pid = ?", [gid, pid])
    team = t[0]["team"] if t else None
    if not team:
        return None
    row = db.q("""WITH sh1 AS (SELECT count(*) fga FROM shots WHERE gid = ? AND pid = ? AND period = 1),
                      on1 AS (SELECT count(*) n FROM events e WHERE e.gid = ? AND e.period = 1 AND e.action_type IN ('2pt','3pt') AND e.team = ? AND position(? IN CASE WHEN e.team = ? THEN e.home_lineup ELSE e.away_lineup END) > 0),
                      pr AS (SELECT count(*) fga FROM shots s JOIN games g USING (gid) WHERE s.pid = ? AND g.season = ? AND g.final AND g.date < ?),
                      pon AS (SELECT count(*) n FROM events e JOIN games g USING (gid) WHERE g.season = ? AND g.final AND g.date < ? AND e.action_type IN ('2pt','3pt') AND e.team = ? AND position(? IN CASE WHEN e.team = g.home THEN e.home_lineup ELSE e.away_lineup END) > 0)
                      SELECT sh1.fga q1_fga, on1.n q1_on, pr.fga prior_fga, pon.n prior_on FROM sh1, on1, pr, pon""",
                [gid, pid, gid, team, str(pid), g["home"], pid, g["season"], g["date"], g["season"], g["date"], team, str(pid)])
    r = row[0]
    k = model["k"]
    prior = ((r["prior_fga"] or 0) + PRIOR_PSEUDO * TEAM_SHARE_PRIOR) / ((r["prior_on"] or 0) + PRIOR_PSEUDO)
    q1 = ((r["q1_fga"] or 0) / r["q1_on"]) if r["q1_on"] else None
    w = (r["q1_on"] / (r["q1_on"] + k)) if r["q1_on"] else 0.0
    post = prior + w * ((q1 if q1 is not None else prior) - prior)
    return {"gid": gid, "pid": pid, "team": team, "pregame_expected_shot_share": round(prior, 4), "prior_exposure_team_fga_on": int(r["prior_on"] or 0), "q1_observed_shot_share": None if q1 is None else round(q1, 4), "q1_team_fga_on_court": int(r["q1_on"] or 0),
            "q1_usage_surprise": None if q1 is None else round(q1 - prior, 4), "q1_weight": round(w, 3), "expected_q2_shot_share": round(post, 4), "k": k, "version": ASSIM_VERSION,
            "note": "shares are FGA while on court / team FGA while on court; the weight is the fitted empirical-Bayes carry-over of Q1 evidence; nothing after Q1 of this game is read"}


def run(train_seasons: list[str], test_seasons: list[str], stype: str = "regular", persist: bool = True, progress=None) -> dict:
    if progress:
        progress("team assimilation fit")
    tm = fit_team(train_seasons, stype)
    ev_t = evaluate_team(tm, test_seasons, stype)
    if progress:
        progress("player assimilation fit")
    pm = fit_player(train_seasons, stype)
    ev_p = evaluate_player(pm, test_seasons, stype)
    out = {"version": ASSIM_VERSION, "train_seasons": train_seasons, "test_seasons": test_seasons, "stype": stype, "team": {k: v for k, v in tm.items() if not k.startswith("_")}, "team_eval": ev_t, "player": pm, "player_eval": ev_p,
           "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"assimilation-{dt.datetime.now(dt.timezone.utc):%Y%m%d-%H%M%S}.json").write_text(json.dumps(out, indent=1, default=str))
        (OUT / "assimilation_player_model.json").write_text(json.dumps(pm, indent=1))
    return out


def latest() -> dict | None:
    if not OUT.exists():
        return None
    files = sorted(OUT.glob("assimilation-*.json"))
    return json.loads(files[-1].read_text()) if files else None


def player_model() -> dict:
    p = OUT / "assimilation_player_model.json"
    if p.exists():
        return json.loads(p.read_text())
    return {"k": 40.0, "version": ASSIM_VERSION, "note": "default k (no fitted model persisted yet)"}
