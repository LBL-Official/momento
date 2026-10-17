"""Q2 outcome benchmark models (mandate section 12) with chronological, multi-era walk-forward scoring (section 13),
calibration / dependence checks (section 14) and feature-family ablations (sections 5 and 22).

Seven models, every one a ridge regression of a team's Q2 points on cutoff-eligible features (one row per team per
game; the opponent's features enter as opp_*), fitted on EARLIER seasons only, plus a joint (home, away) Gaussian whose
residual covariance (hence the home-away dependence rho) is estimated on the training residuals of the same games:
  M1 league   league mean as of the date (no fit beyond the residual scale)
  M2 team     team expanding Q2 for / against
  M3 last10   rolling last-10 Q2 for / against
  M4 strength pregame strength: full-game offence / defence PPP, pace, Q2 for / against, home, rest, previous season
  M5 q1       M4 + Q1 observation adjustment (assimilation features: scoring, shot-value surprise, pace, fouls, bench, subs, lineup deviation)
  M6 lineup   M5 + injury-report counts + rotation-forecast features (rot_*; present only on enriched games)
  M7 full     M6 + advanced feature-engine inputs (adv_*; present only on enriched games)
Ridge λ is fixed (1.0 on standardised columns), never tuned on the scored games. Missing features are imputed with the
training mean and flagged by an indicator column per group. Targets (realised Q2 points) are future labels read with an
EvaluationAccess token only inside fit/score; forecasts are frozen (persisted) before being scored.

Scoring: MAE (home / away / margin / total), CRPS of margin and total (closed-form Gaussian), bivariate Gaussian log
score, 50/80/90 % interval coverage, PIT values, Brier for P(home outscores away in Q2) and P(|margin change| >= 5),
realised vs modelled home-away residual correlation, and game-clustered bootstrap intervals of each model's
improvement over M1 — by season, replay tier, Q1-margin state, home team."""
from __future__ import annotations

import datetime as dt
import json
import math
import uuid
from collections import defaultdict

import numpy as np

from .. import config
from ..features import stats as S
from ..store import db
from . import features as QF
from . import labels as QL
from . import store as QS

BENCH_VERSION = "q2-benchmarks-1.2.0"   # 1.2.0: low-coverage columns dropped per fit (< MIN_COVERAGE non-missing training rows) and standardised values clipped to ±Z_CLIP (fixes the M6/M7 blow-up when a family is almost absent in the training seasons)   # 1.1.0: mandate families (usage / shot / efficiency / lineup / temporal), Q1 ladder, rho0 variant, quarantined games excluded from targets
OUT = config.STATE / "readiness"
LAM = 1.0

TEAM_BASE = ["is_home", "rest_days"]
GROUP_COLS = {
    "league": ["lg_q2_mean"],
    "team": ["t_q2_for", "opp_t_q2_against"],
    "last10": ["t_l10_q2_for", "opp_t_l10_q2_against"],
    "strength": ["t_off_ppp", "opp_t_def_ppp", "t_pace", "opp_t_pace", "t_q2_for_prev", "opp_t_q2_against_prev", "t_q1_for", "opp_t_q1_against"],
    "q1_score": ["q1_for", "q1_against", "q1_for_surprise", "q1_against_surprise"],
    "q1_box": ["q1_poss_for", "q1_fga", "q1_fg3a", "q1_fta", "q1_tov", "q1_oreb", "q1_pf", "opp_q1_pf"],
    "q1": ["q1_for", "q1_against", "q1_for_surprise", "q1_against_surprise", "q1_shot_surprise", "q1_shot_surprise_against", "q1_ppp_for", "q1_ppp_against", "q1_pace_surprise", "q1_poss_for",
           "q1_fga", "q1_fg3a", "q1_fta", "q1_tov", "q1_oreb", "q1_pf", "opp_q1_pf", "q1_subs", "q1_bench_min_share", "q1_starters_dev", "q1_minutes_surprise", "q1_expected_min_absent", "opp_q1_expected_min_absent"],
    "injury": ["inj_out_rot", "inj_quest_rot", "opp_inj_out_rot", "inj_report_coverage"],
    "rotation": ["rot_exp_scoring_rate", "rot_bench_share", "rot_foul_trouble", "rot_open_entropy", "opp_rot_exp_scoring_rate", "opp_rot_foul_trouble"],
    "lineup": ["rot_opener_strength", "rot_top_open_p", "opp_rot_opener_strength"],
    "usage": ["adv_usage_entropy", "opp_adv_usage_entropy"],
    "shot": ["adv_xsv_openers", "opp_adv_xsv_openers"],
    "efficiency": ["adv_xppp_openers", "opp_adv_xppp_openers", "adv_tov_rate_openers", "adv_ft_rate_openers", "adv_oreb_rate", "opp_adv_xppp_openers"],
    "temporal": ["t_form_for", "t_form_against"],
}
MODELS = {
    "M1_league": [],
    "M2_team": ["team"],
    "M3_last10": ["last10"],
    "M4_strength": ["league", "team", "strength"],
    "M4b_score": ["league", "team", "strength", "q1_score"],
    "M4c_box": ["league", "team", "strength", "q1_score", "q1_box"],
    "M5_q1": ["league", "team", "strength", "q1"],
    "M6_lineup_injury": ["league", "team", "strength", "q1", "injury", "rotation", "lineup"],
    "M7_full": ["league", "team", "strength", "q1", "injury", "rotation", "lineup", "usage", "shot", "efficiency", "temporal"],
}
FORCE_RHO0 = {"M5_q1_rho0": "M5_q1"}   # same fit as the base model, joint distribution with ρ = 0 (independence test)
ADVANCED_FAMILIES = ("usage", "shot", "efficiency", "lineup", "temporal")
Z = {0.5: 0.6745, 0.8: 1.2816, 0.9: 1.6449}


# ------------------------------------------------------------------ design
def team_rows(game_rows: list[dict]) -> list[dict]:
    """Two rows per game (home, away) with own features and opp_* features."""
    out = []
    for g in game_rows:
        for side, other in (("home", "away"), ("away", "home")):
            f = dict(g[side]); f.update({f"opp_{k}": v for k, v in g[other].items()})
            # temporal family: recent form deviation (last-10 minus expanding season mean), prior games only
            f["t_form_for"] = (f.get("t_l10_q2_for") - f.get("t_q2_for")) if (f.get("t_l10_q2_for") is not None and f.get("t_q2_for") is not None) else None
            f["t_form_against"] = (f.get("t_l10_q2_against") - f.get("t_q2_against")) if (f.get("t_l10_q2_against") is not None and f.get("t_q2_against") is not None) else None
            out.append({"gid": g["gid"], "season": g["season"], "stype": g["stype"], "date": g["date"], "side": side, "team": g[f"{side}_team"], "f": f, "knowledge": g.get(f"{side}_knowledge") or {}})
    return out


def _cols(groups: list[str]) -> list[str]:
    cols = list(TEAM_BASE)
    for gname in groups:
        cols += GROUP_COLS[gname]
    return cols


MIN_COVERAGE = 0.30   # a column observed in fewer training rows than this is dropped from the fit (its family indicator stays)
Z_CLIP = 6.0           # standardised values outside ±Z_CLIP are clipped (out-of-range test inputs cannot extrapolate without bound)


class Ridge2:
    """Standardised ridge with mean imputation + per-group missing indicators. Columns observed in fewer than
    MIN_COVERAGE of the training rows are dropped for that fit; standardised inputs are clipped to ±Z_CLIP."""

    def __init__(self, cols: list[str], groups: list[str], lam: float = LAM):
        self.cols, self.groups, self.lam = cols, groups, lam
        self.ind_groups = [g for g in groups if g in ("injury", "rotation", "lineup", "usage", "shot", "efficiency", "temporal", "q1", "q1_box", "q1_score", "strength")]

    def _X(self, rows: list[dict], fit: bool = False) -> np.ndarray:
        raw = np.array([[r["f"].get(c) if r["f"].get(c) is not None else np.nan for c in self.cols] for r in rows], float).reshape(len(rows), len(self.cols))
        if fit:
            cov = (~np.isnan(raw)).mean(0) if len(rows) else np.zeros(len(self.cols))
            self.keep = cov >= MIN_COVERAGE
            self.coverage = {c: float(v) for c, v in zip(self.cols, cov)}
            with np.errstate(all="ignore"):
                self.mu = np.nanmean(raw, 0) if len(rows) else np.zeros(len(self.cols))
            self.mu = np.where(np.isnan(self.mu), 0.0, self.mu)
        raw = np.where(self.keep[None, :], raw, 0.0) if hasattr(self, "keep") else raw
        ind = []
        for gname in self.ind_groups:
            idx = [self.cols.index(c) for c in GROUP_COLS[gname] if c in self.cols]
            ind.append(np.isnan(raw[:, idx]).all(1).astype(float) if idx else np.zeros(len(rows)))
        X = np.where(np.isnan(raw), np.where(self.keep, self.mu, 0.0), raw)
        if ind:
            X = np.column_stack([X] + ind)
        if fit:
            self.xm = X.mean(0); sd = X.std(0)
            self.sd = np.where(sd > 1e-6, sd, 1.0)          # constant columns contribute nothing instead of exploding
        return np.clip((X - self.xm) / self.sd, -Z_CLIP, Z_CLIP)

    def fit(self, rows: list[dict], y: np.ndarray):
        X = self._X(rows, fit=True)
        Zx = np.column_stack([np.ones(len(X)), X])
        pen = np.full(Zx.shape[1], self.lam); pen[0] = 0.0
        self.w = np.linalg.solve(Zx.T @ Zx + np.diag(pen), Zx.T @ y)
        r = y - Zx @ self.w
        self.resid_sd = float(r.std()) if len(r) > 2 else 7.5
        return r

    def predict(self, rows: list[dict]) -> np.ndarray:
        if not rows:
            return np.zeros(0)
        X = self._X(rows)
        return np.column_stack([np.ones(len(X)), X]) @ self.w

    def coef(self) -> dict:
        names = ["intercept"] + self.cols + [f"missing_{g}" for g in self.ind_groups]
        out = {n: float(v) for n, v in zip(names, self.w)}
        dropped = [c for c, k in zip(self.cols, getattr(self, "keep", [])) if not k]
        if dropped:
            out["_dropped_low_coverage"] = dropped
        return out


class JointModel:
    """Team-points ridge + bivariate Gaussian joint (home, away) from training residuals of the same game."""

    def __init__(self, name: str, groups: list[str], force_rho0: bool = False):
        self.name, self.groups, self.force_rho0 = name, groups, force_rho0
        self.cols = _cols(groups)
        self.reg = Ridge2(self.cols, groups) if groups else None
        self.meta = {}

    def fit(self, trows: list[dict], y_by: dict[tuple[str, str], float]) -> dict:
        rows = [r for r in trows if (r["gid"], r["side"]) in y_by]
        y = np.array([y_by[(r["gid"], r["side"])] for r in rows])
        if self.reg is not None:
            resid = self.reg.fit(rows, y)
        else:
            mu = np.array([r["f"].get("lg_q2_mean") or 28.0 for r in rows]); resid = y - mu
        # pair residuals by game
        by = defaultdict(dict)
        for r, e in zip(rows, resid):
            by[r["gid"]][r["side"]] = e
        pairs = np.array([[v["home"], v["away"]] for v in by.values() if "home" in v and "away" in v])
        cov = np.cov(pairs.T) if len(pairs) > 10 else np.diag([49.0, 49.0])
        self.cov = cov; self.rho = float(cov[0, 1] / math.sqrt(cov[0, 0] * cov[1, 1]))
        self.meta = {"n_rows": len(rows), "n_games": len(pairs), "sd_home": float(math.sqrt(cov[0, 0])), "sd_away": float(math.sqrt(cov[1, 1])), "rho": self.rho, "cols": self.cols, "coef": self.reg.coef() if self.reg else None}
        return self.meta

    def predict_game(self, g: dict) -> dict:
        rows = team_rows([g])
        if self.reg is not None:
            mu = self.reg.predict(rows)
        else:
            mu = np.array([r["f"].get("lg_q2_mean") or 28.0 for r in rows])
        return {"mu_home": float(mu[0]), "mu_away": float(mu[1]), "sd_home": self.meta["sd_home"], "sd_away": self.meta["sd_away"], "rho": 0.0 if self.force_rho0 else self.rho}


# ------------------------------------------------------------------ scoring
def _phi(z):
    return math.exp(-0.5 * z * z) / math.sqrt(2 * math.pi)


def _Phi(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def crps_normal(y: float, mu: float, sd: float) -> float:
    sd = max(sd, 1e-6); z = (y - mu) / sd
    return sd * (z * (2 * _Phi(z) - 1) + 2 * _phi(z) - 1 / math.sqrt(math.pi))


def score_game(fc: dict, yh: float, ya: float, q1_margin: float) -> dict:
    mh, ma, sh, sa, rho = fc["mu_home"], fc["mu_away"], fc["sd_home"], fc["sd_away"], fc["rho"]
    var_m = sh * sh + sa * sa - 2 * rho * sh * sa; var_t = sh * sh + sa * sa + 2 * rho * sh * sa
    sd_m, sd_t = math.sqrt(max(var_m, 1e-6)), math.sqrt(max(var_t, 1e-6))
    mm, mt = mh - ma, mh + ma
    ym, yt = yh - ya, yh + ya
    # bivariate normal log density
    det = sh * sh * sa * sa * (1 - rho * rho)
    dh, da = (yh - mh) / sh, (ya - ma) / sa
    q = (dh * dh - 2 * rho * dh * da + da * da) / (1 - rho * rho)
    ll = -0.5 * (q + math.log(max(det, 1e-12)) + 2 * math.log(2 * math.pi))
    out = {"ae_home": abs(yh - mh), "ae_away": abs(ya - ma), "ae_margin": abs(ym - mm), "ae_total": abs(yt - mt), "crps_margin": crps_normal(ym, mm, sd_m), "crps_total": crps_normal(yt, mt, sd_t),
           "logscore": ll, "pit_margin": _Phi((ym - mm) / sd_m), "pit_total": _Phi((yt - mt) / sd_t),
           "p_home_wins_q2": 1 - _Phi((0.5 - mm) / sd_m), "y_home_wins_q2": 1.0 if ym > 0 else 0.0,
           "p_change_ge5": (1 - _Phi((4.5 - mm) / sd_m)) + _Phi((-4.5 - mm) / sd_m), "y_change_ge5": 1.0 if abs(ym) >= 5 else 0.0,
           "resid_home": yh - mh, "resid_away": ya - ma, "sd_margin": sd_m, "sd_total": sd_t}
    for lvl, z in Z.items():
        out[f"cov{int(lvl * 100)}_margin"] = 1.0 if abs(ym - mm) <= z * sd_m else 0.0
        out[f"cov{int(lvl * 100)}_total"] = 1.0 if abs(yt - mt) <= z * sd_t else 0.0
    out["brier_home_wins"] = (out["p_home_wins_q2"] - out["y_home_wins_q2"]) ** 2
    out["brier_change_ge5"] = (out["p_change_ge5"] - out["y_change_ge5"]) ** 2
    out["q1_state"] = "close" if abs(q1_margin) <= 4 else "mid" if abs(q1_margin) <= 10 else "wide"
    return out


METRICS = ["ae_home", "ae_away", "ae_margin", "ae_total", "crps_margin", "crps_total", "logscore", "cov50_margin", "cov80_margin", "cov90_margin", "cov50_total", "cov80_total", "cov90_total", "brier_home_wins", "brier_change_ge5"]


def aggregate(recs: list[dict], n_boot: int = 200) -> dict:
    agg = {}
    for m in METRICS:
        vals = [r for r in recs if r.get(m) is not None]
        if not vals:
            continue
        boot = S.cluster_bootstrap(vals, "gid", lambda rs, k=m: float(np.mean([r[k] for r in rs])), n_boot=n_boot)
        agg[m] = {"mean": boot["point"], "lo": boot["lo"], "hi": boot["hi"], "n": len(vals)}
    if len(recs) > 10:
        rh = np.array([r["resid_home"] for r in recs]); ra = np.array([r["resid_away"] for r in recs])
        agg["realised_resid_corr"] = float(np.corrcoef(rh, ra)[0, 1])
        pm = np.array([r["pit_margin"] for r in recs]); pt = np.array([r["pit_total"] for r in recs])
        agg["pit_hist_margin"] = np.histogram(pm, bins=10, range=(0, 1))[0].tolist(); agg["pit_hist_total"] = np.histogram(pt, bins=10, range=(0, 1))[0].tolist()
        # reliability of P(home wins Q2)
        rel = defaultdict(lambda: [0, 0.0, 0.0])
        for r in recs:
            b = min(9, int(r["p_home_wins_q2"] * 10)); c = rel[b]; c[0] += 1; c[1] += r["p_home_wins_q2"]; c[2] += r["y_home_wins_q2"]
        agg["reliability_home_wins"] = [{"bucket": f"{b / 10:.1f}-{(b + 1) / 10:.1f}", "n": c[0], "mean_p": c[1] / c[0], "obs": c[2] / c[0]} for b, c in sorted(rel.items())]
    return agg


def delta_vs(recs_a: list[dict], recs_b: list[dict], metric: str, n_boot: int = 200) -> dict:
    """Game-clustered bootstrap of mean(metric_a − metric_b) over common games (negative = a better for losses)."""
    bb = {r["gid"]: r for r in recs_b}
    rows = [{"gid": r["gid"], "d": r[metric] - bb[r["gid"]][metric]} for r in recs_a if r["gid"] in bb and r.get(metric) is not None and bb[r["gid"]].get(metric) is not None]
    if not rows:
        return {"n": 0}
    boot = S.cluster_bootstrap(rows, "gid", lambda rs: float(np.mean([x["d"] for x in rs])), n_boot=n_boot)
    return {"mean": boot["point"], "lo": boot["lo"], "hi": boot["hi"], "n": len(rows), "significant": (boot["hi"] < 0) or (boot["lo"] > 0)}


# ------------------------------------------------------------------ walk-forward
def _targets(access: QS.EvaluationAccess, seasons: list[str]) -> tuple[dict, dict]:
    """(gid -> (q2_home, q2_away, q1_margin)), quality by gid — label read, evaluation access only."""
    rows = QL.frame(access, seasons)
    quar = {r["gid"] for r in db.q("SELECT gid FROM game_quality WHERE NOT eligible_reconstructed")} if _has_quality() else set()
    t = {r["gid"]: (float(r["q2_home"]), float(r["q2_away"]), float((r["q1_home"] or 0) - (r["q1_away"] or 0))) for r in rows if r["q2_home"] is not None and r["q2_away"] is not None and r["quality"] == "ok" and r["gid"] not in quar}
    return t, {r["gid"]: r["quality"] for r in rows}


PHASES = ((0, 9, "games_0_9"), (10, 15, "games_10_15"), (16, 30, "games_16_30"), (31, 50, "games_31_50"), (51, 999, "games_51_plus"))


def phase_of(g: dict) -> str:
    """Season phase by the fewer prior games of the two teams (prior completed games, cutoff-eligible)."""
    n = min(int((g.get("home") or {}).get("t_prior_games") or 0), int((g.get("away") or {}).get("t_prior_games") or 0))
    for lo, hi, name in PHASES:
        if lo <= n <= hi:
            return name
    return "games_51_plus"


def _has_quality() -> bool:
    from ..metrics.scope import quality_table_present
    return quality_table_present()


def _tier(g: dict) -> str:
    k = g.get("home_knowledge") or {}
    if k.get("cold_start"):
        return "cold_start"
    return "B" if k.get("injury_coverage") else "C"


def run(test_seasons: list[str], train_seasons: list[str] | None = None, models: list[str] | None = None, stype: str = "regular", gids: list[str] | None = None,
        within_season_warmup: float = 0.3, persist: bool = True, progress=None, label: str = "walkforward") -> dict:
    """Walk-forward: for each test season S, train on every earlier season in `train_seasons` (default: all earlier
    supported seasons with a feature frame). A season with no earlier season is scored within-season: expanding fits
    after a warm-up share of its dates (tier cold_start). Returns and persists the evidence."""
    access = QS.labels_access("benchmark training on completed earlier seasons and scoring of frozen forecasts (section 12/13)")
    models = models or (list(MODELS) + list(FORCE_RHO0))
    all_seasons = sorted({r["season"] for r in QS.q("SELECT DISTINCT season FROM q2_features")})
    run_id = f"q2b-{label}-{dt.datetime.now(dt.timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:5]}"
    results = {"run_id": run_id, "version": BENCH_VERSION, "feature_version": QF.FEATURE_VERSION, "stype": stype, "lambda": LAM, "models": {m: MODELS[FORCE_RHO0.get(m, m)] for m in models}, "seasons": {}, "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    all_recs: dict[str, list[dict]] = defaultdict(list)
    for S_ in test_seasons:
        tr_seasons = [s for s in (train_seasons or all_seasons) if s < S_]
        test_games = [g for g in QF.game_rows([S_], gids) if g["stype"] == stype]
        if progress:
            progress(f"{S_}: {len(test_games)} test games, train seasons {tr_seasons}")
        targets_test, quality = _targets(access, [S_])
        test_games = [g for g in test_games if g["gid"] in targets_test]
        season_out = {"n_test_games": len(test_games), "train_seasons": tr_seasons, "mode": "cross_season" if tr_seasons else "within_season_expanding", "models": {}, "fits": {}}
        if tr_seasons:
            train_games = [g for g in QF.game_rows(tr_seasons) if g["stype"] == stype]
            targets_tr, _ = _targets(access, tr_seasons)
            trows = team_rows([g for g in train_games if g["gid"] in targets_tr])
            y_by = {}
            for g in train_games:
                if g["gid"] in targets_tr:
                    y_by[(g["gid"], "home")] = targets_tr[g["gid"]][0]; y_by[(g["gid"], "away")] = targets_tr[g["gid"]][1]
            fitted = {}
            for m in models:
                base = FORCE_RHO0.get(m, m)
                jm = JointModel(m, MODELS[base], force_rho0=m in FORCE_RHO0); meta = jm.fit(trows, y_by); fitted[m] = jm
                season_out["fits"][m] = {k: v for k, v in meta.items() if k != "coef"} | {"train_through": max(tr_seasons), "top_coef": sorted(((k, round(v, 3)) for k, v in (meta.get("coef") or {}).items() if k != "intercept" and isinstance(v, (int, float))), key=lambda kv: -abs(kv[1]))[:12],
                                                                                                                 "dropped_low_coverage": (meta.get("coef") or {}).get("_dropped_low_coverage", [])}
            frozen = {m: {} for m in models}
            for g in test_games:
                for m in models:
                    frozen[m][g["gid"]] = fitted[m].predict_game(g)
            train_through = max(tr_seasons)
        else:
            # within-season expanding fits (cold start): refit at each date after the warm-up
            dates = sorted({str(g["date"]) for g in test_games}); cut_i = int(len(dates) * within_season_warmup)
            frozen = {m: {} for m in models}; train_through = None
            refit_every = 7; last_fit = None; fitted = {}
            for g in sorted(test_games, key=lambda x: (str(x["date"]), x["gid"])):
                d = str(g["date"])
                if d < dates[cut_i]:
                    continue
                if last_fit is None or (dt.date.fromisoformat(d) - dt.date.fromisoformat(last_fit)).days >= refit_every:
                    prior = [x for x in test_games if str(x["date"]) < d and x["gid"] in targets_test]
                    trows = team_rows(prior); y_by = {}
                    for x in prior:
                        y_by[(x["gid"], "home")] = targets_test[x["gid"]][0]; y_by[(x["gid"], "away")] = targets_test[x["gid"]][1]
                    for m in models:
                        base = FORCE_RHO0.get(m, m)
                        jm = JointModel(m, MODELS[base], force_rho0=m in FORCE_RHO0); jm.fit(trows, y_by); fitted[m] = jm
                    last_fit = d
                for m in models:
                    frozen[m][g["gid"]] = fitted[m].predict_game(g) | {"train_through": last_fit}
            season_out["warmup_until"] = dates[cut_i] if dates else None
        # persist frozen forecasts, then reveal and score
        if persist:
            rows = []
            for m in models:
                for gid, fc in frozen[m].items():
                    g = next(x for x in test_games if x["gid"] == gid)
                    rows.append({"run_id": run_id, "gid": gid, "model": m, "mu_home": fc["mu_home"], "mu_away": fc["mu_away"], "sd_home": fc["sd_home"], "sd_away": fc["sd_away"], "rho": fc["rho"], "train_through": str(fc.get("train_through") or train_through), "tier": _tier(g), "payload": None, "created_at": QS.now()})
            QS.insert_rows("q2_forecasts", rows)
        for m in models:
            recs = []
            for g in test_games:
                fc = frozen[m].get(g["gid"])
                if not fc:
                    continue
                yh, ya, q1m = targets_test[g["gid"]]
                rec = score_game(fc, yh, ya, q1m); rec.update(gid=g["gid"], season=S_, tier=_tier(g), home_team=g["home_team"], date=str(g["date"]), model=m, phase=phase_of(g))
                recs.append(rec); all_recs[m].append(rec)
            season_out["models"][m] = {"overall": aggregate(recs), "by_tier": {t: aggregate([r for r in recs if r["tier"] == t], 100) for t in sorted({r["tier"] for r in recs})},
                                       "by_q1_state": {t: aggregate([r for r in recs if r["q1_state"] == t], 100) for t in ("close", "mid", "wide")}}
        base = season_out["models"].get("M1_league")
        if base:
            season_out["improvement_vs_M1"] = {m: {k: delta_vs([r for r in all_recs[m] if r["season"] == S_], [r for r in all_recs["M1_league"] if r["season"] == S_], k) for k in ("crps_margin", "crps_total", "ae_margin", "logscore")} for m in models if m != "M1_league"}
        results["seasons"][S_] = season_out
    # pooled
    results["pooled"] = {m: aggregate(all_recs[m]) for m in models}
    results["pooled_by_tier"] = {m: {t: aggregate([r for r in all_recs[m] if r["tier"] == t], 100) for t in sorted({r["tier"] for r in all_recs[m]})} for m in models}
    results["pooled_by_phase"] = {m: {ph: {k: v for k, v in aggregate([r for r in all_recs[m] if r["phase"] == ph], 100).items() if k in ("ae_margin", "ae_total", "crps_margin", "crps_total", "cov80_margin", "cov80_total", "logscore")} | {"n": sum(1 for r in all_recs[m] if r["phase"] == ph)}
                                      for ph in [p_[2] for p_ in PHASES]} for m in models}
    results["pooled_improvement_vs_M5"] = {m: {k: delta_vs(all_recs[m], all_recs["M5_q1"], k) for k in ("crps_margin", "crps_total", "ae_margin", "logscore")} for m in models if m not in ("M5_q1",)} if "M5_q1" in all_recs else {}
    results["pooled_improvement_vs_M1"] = {m: {k: delta_vs(all_recs[m], all_recs["M1_league"], k) for k in ("crps_margin", "crps_total", "ae_margin", "ae_total", "logscore", "brier_home_wins")} for m in models if m != "M1_league"}
    results["pooled_by_home_team"] = {m: {t: {k: aggregate([r for r in all_recs[m] if r["home_team"] == t], 50).get(k, {}).get("mean") for k in ("ae_margin", "crps_margin")} for t in sorted({r["home_team"] for r in all_recs[m]})} for m in models if m in ("M1_league", "M5_q1", models[-1])}
    results["n_scored"] = {m: len(all_recs[m]) for m in models}
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"{run_id}.json").write_text(json.dumps(results, indent=1, default=str))
        ev = []
        for m in models:
            for k, v in results["pooled"][m].items():
                if isinstance(v, dict) and "mean" in v:
                    ev.append({"run_id": run_id, "kind": "q2_benchmark", "model": m, "slice_key": "pooled", "slice_value": "all", "metric": k, "value": v["mean"], "ci_lo": v["lo"], "ci_hi": v["hi"], "n": v["n"], "details": None, "ran_at": QS.now(), "version": BENCH_VERSION})
        QS.insert_rows("q2_evaluation", ev)
    results["_recs"] = {m: all_recs[m] for m in models}   # in-memory only (ablations / calibration reuse); stripped by callers persisting
    return results


def ablation(test_seasons: list[str], base_model: str = "M7_full", gids: list[str] | None = None, stype: str = "regular", persist: bool = True, progress=None) -> dict:
    """Family ablation of `base_model`: refit without each feature family (and with only that family added to M4) on the
    same games; report the change in CRPS(margin) / CRPS(total) / MAE(margin) with game-clustered bootstrap CIs."""
    groups = MODELS[base_model]
    variants = {base_model: groups}
    for g in groups:
        if g in ("league",):
            continue
        variants[f"{base_model}-minus-{g}"] = [x for x in groups if x != g]
    adv = [g for g in groups if g in ADVANCED_FAMILIES]
    if adv:
        variants[f"{base_model}-minus-all_advanced"] = [x for x in groups if x not in ADVANCED_FAMILIES]
    saved = dict(MODELS)
    try:
        MODELS.update(variants)
        res = run(test_seasons, models=["M1_league", "M4_strength", "M5_q1"] + list(variants), gids=gids, stype=stype, persist=False, progress=progress, label="ablation")
    finally:
        MODELS.clear(); MODELS.update(saved)
    recs = res["_recs"]
    out = {"base_model": base_model, "test_seasons": test_seasons, "n_games": len(recs[base_model]), "families": {}, "version": BENCH_VERSION, "ran_at": res["ran_at"]}
    for name, grp in variants.items():
        if name == base_model:
            continue
        fam = name.split("-minus-")[1]
        out["families"][fam] = {"removed_delta": {k: delta_vs(recs[name], recs[base_model], k) for k in ("crps_margin", "crps_total", "ae_margin", "logscore")},
                                "note": "positive delta = the model is worse without the family (the family adds value); CI from a game-clustered bootstrap"}
    out["base_vs_M4"] = {k: delta_vs(recs[base_model], recs["M4_strength"], k) for k in ("crps_margin", "crps_total", "ae_margin", "logscore")}
    out["base_vs_M5"] = {k: delta_vs(recs[base_model], recs["M5_q1"], k) for k in ("crps_margin", "crps_total", "ae_margin", "logscore")}
    out["per_season_base_vs_M5"] = {s_: {k: delta_vs([r for r in recs[base_model] if r["season"] == s_], [r for r in recs["M5_q1"] if r["season"] == s_], k) for k in ("crps_margin", "crps_total")} for s_ in test_seasons}
    out["base_vs_M1"] = {k: delta_vs(recs[base_model], recs["M1_league"], k) for k in ("crps_margin", "crps_total", "ae_margin", "logscore")}
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"ablation-{base_model}-{dt.datetime.now(dt.timezone.utc):%Y%m%d-%H%M%S}.json").write_text(json.dumps(out, indent=1, default=str))
    return out


def latest(prefix: str = "q2b-walkforward") -> dict | None:
    if not OUT.exists():
        return None
    files = sorted(OUT.glob(f"{prefix}*.json"))
    if not files:
        return None
    try:
        return json.loads(files[-1].read_text())
    except ValueError:
        return None
