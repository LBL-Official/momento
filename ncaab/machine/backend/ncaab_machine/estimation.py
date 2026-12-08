"""College coefficient estimation for MACHINE-NCAAB: hierarchical (empirical-Bayes) team effects on college data ONLY.

Standing rule (owner directive 2026-11-02; NCAAB_EXPANSION_PLAN.md §5): train/calibrate on 2026-27 only —
nonconference first, chronological evaluation on conference play. Earlier seasons validate INFRASTRUCTURE, never
train: `fit()` refuses rows outside the training season unless `infrastructure_validation=True`, and then tags the
output NOT_FOR_FORECASTS. Point-in-time: a coefficient set pins `train_through`, and `check_eligible` enforces
train_through < min(game ET date, cutoff ET date) — the ET-date guard forked from machine/backend/machine/inputs.py
`machine_eligible` @ 5d8f2586 (transfer-matrix row 19: the UTC same-day leak flagged 3 early NBA runs invalid; college
plays the same US evening schedule, so the identical guard applies).

Model: for each rate r in (make2, make3, tov, ft_trip, oreb, ftp) and for pace,
    logit(r_matchup) = logit(league) + off_team + def_opponent        (pace: log scale, offence x defence relative)
with offsets shrunk toward 0 by n/(n + K) (hierarchical prior: small samples must not produce extreme estimates) and
a posterior sd ~ sqrt(p(1-p)/(n_eff + K)) kept per offset so the engine can SAMPLE coefficient uncertainty
(matrix row 26: with weeks of college data the epistemic term dominates MC error and is sampled, not just declared).

Inputs are per-team-game box rows (built later by STRYKE-NCAAB; synthetic rows in tests):
    {date, season, team, opp, home, poss, fg2a, fg2m, fg3a, fg3m, fta, ftm, ft_trips, tov, oreb_cont}
where `oreb_cont` counts offensive-rebound continuations and `ft_trips` free-throw-trip possessions.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass, field

import numpy as np

from . import context as CX
from .model import N_CLASSES, PROVISIONAL_LEAGUE, ParamTable, TeamSideParams

TRAIN_SEASON = "2026-27"
VERSION = "ncaab-estimation-1.3.0"          # 1.1.0 adds team-specific home terms + schedule covariates (inactive unless the hyper names them)
SUPPORTED_VERSIONS = ("ncaab-estimation-1.0.0", "ncaab-estimation-1.1.0", "ncaab-estimation-1.2.0", "ncaab-estimation-1.3.0", "ncaab-estimation-1.4.0")
K_RATE = {"make2": 300.0, "make3": 250.0, "tov": 400.0, "ft_trip": 400.0, "oreb": 250.0, "ftp": 150.0}   # pseudo-events
K_PACE = 5.0                                                                                             # games
RATES = ("make2", "make3", "tov", "ft_trip", "oreb", "ftp")
# V1 hierarchical-model hyperparameters: prior sd (logit scale) of team offence / defence effects per rate and of the
# log pace factor, plus the (weak) prior sd of the home-court term. PLACEHOLDER defaults; the V1 release pins the values
# chosen on the DEV block only (tools/v1/tune_dev.py -> releases/ncaab-machine-mcs1/1.0.0.json).
# `tau_drift`: random-walk prior sd of the league level's step per `block_days` block (early-season level drift is large
# in the 2026-27 data: pace 72.9 -> 67.9 possessions and 1.044 -> 1.087 points per possession over November); a forecast
# uses the LATEST block's level (carry-forward), never an extrapolated trend.
DEFAULT_HYPER = {"tau_off": {r: 0.15 for r in RATES}, "tau_def": {r: 0.10 for r in RATES}, "tau_pace": 0.05, "tau_home": 0.5,
                 "tau_drift": {**{r: 0.03 for r in RATES}, "pace": 0.02}, "block_days": 3,
                 "tau_conf": {r: 0.2 for r in RATES}}


class EstimationError(ValueError):
    pass


def _logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(np.log(p) - np.log1p(-p))


def _sigmoid(x):
    return float(1.0 / (1.0 + np.exp(-x)))


def _shrunk(successes: float, trials: float, league: float, K: float) -> tuple[float, float]:
    """(offset on the logit scale shrunk by trials/(trials+K), posterior sd of the offset)."""
    if trials <= 0:
        return 0.0, float(np.sqrt(league * (1 - league) / K)) / max(league * (1 - league), 1e-6)
    raw = _logit(successes / trials) - _logit(league)
    w = trials / (trials + K)
    sd = np.sqrt(1.0 / (max(successes, 0.5)) + 1.0 / max(trials - successes, 0.5)) * np.sqrt(1 - w)   # delta-method logit sd, shrunk
    return w * raw, float(sd)


@dataclass
class CoefficientSet:
    """Immutable fitted set: league means, per-team offensive/defensive logit offsets with posterior sds."""
    version: str
    season: str
    train_through: str                       # last game DATE (ET) included
    status: str                              # FITTED | NOT_FOR_FORECASTS
    league: dict
    teams: dict                              # team -> {"off": {rate: (offset, sd)}, "def": {...}, "pace_rel": (rel, sd), "n_games": int}
    fingerprint: str = ""
    home: dict = field(default_factory=dict)      # rate -> (h, sd): logit shift of the HOME offence (+h) / AWAY offence (-h); {} = none fitted
    hyper: dict = field(default_factory=dict)     # prior sds used (unseen teams fall back to them)
    method: str = "closed-form-eb"
    conf_of: dict = field(default_factory=dict)   # team -> conference id ("NONE" = no D1 conference: non-D1 / unknown); {} = no conference level
    conf: dict = field(default_factory=dict)      # {"off": {conf: {rate: (effect, sd)}}, "def": {...}} conference-level effects
    home_team: dict = field(default_factory=dict)  # host team -> {rate: (deviation from the league home term h, sd)}  (1.1.0)
    cov: dict = field(default_factory=dict)        # rate -> {feature: (coefficient, sd)} schedule covariates, features = context.CTX_FEATURES (1.1.0)

    def def_hash(self) -> str:
        body = json.dumps({"version": self.version, "season": self.season, "train_through": self.train_through,
                           "league": self.league, "teams": self.teams, "home": self.home, "hyper": self.hyper, "method": self.method,
                           "conf_of": self.conf_of, "conf": self.conf, "home_team": self.home_team, "cov": self.cov}, sort_keys=True, default=float)
        return hashlib.sha256(body.encode()).hexdigest()[:16]


def fit_closed_form(rows: list[dict], season: str = TRAIN_SEASON, train_through: str | None = None,
        infrastructure_validation: bool = False) -> CoefficientSet:
    """Fit league means + shrunk team offsets from team-game rows. Refuses out-of-season rows (standing rule) and rows
    after `train_through` (PIT)."""
    bad = [r for r in rows if r.get("season") != season]
    if bad and not infrastructure_validation:
        raise EstimationError(f"{len(bad)} rows outside the training season {season}: the standing rule trains on {TRAIN_SEASON} only "
                              "(earlier seasons validate infrastructure; pass infrastructure_validation=True to tag the set NOT_FOR_FORECASTS)")
    if train_through:
        late = [r for r in rows if str(r["date"]) > train_through]
        if late:
            raise EstimationError(f"{len(late)} rows after train_through {train_through} (point-in-time violation)")
    else:
        train_through = max(str(r["date"]) for r in rows) if rows else "0000-00-00"
    if not rows:
        raise EstimationError("no rows")
    # league means
    tot = {k: 0.0 for k in ("fg2a", "fg2m", "fg3a", "fg3m", "fta", "ftm", "ft_trips", "tov", "oreb_cont", "miss", "poss", "reg_minutes_games")}
    for r in rows:
        for k in ("fg2a", "fg2m", "fg3a", "fg3m", "fta", "ftm", "ft_trips", "tov", "oreb_cont", "poss"):
            tot[k] += float(r.get(k, 0))
        tot["miss"] += float(r["fg2a"] - r["fg2m"] + r["fg3a"] - r["fg3m"])
        tot["reg_minutes_games"] += 1
    fga = tot["fg2a"] + tot["fg3a"]
    league = {"make2": tot["fg2m"] / max(tot["fg2a"], 1), "make3": tot["fg3m"] / max(tot["fg3a"], 1),
              "q3": tot["fg3a"] / max(fga, 1), "tov": tot["tov"] / max(tot["poss"], 1),
              "ft_trip": tot["ft_trips"] / max(tot["poss"], 1), "oreb": tot["oreb_cont"] / max(tot["miss"], 1),
              "ftp": tot["ftm"] / max(tot["fta"], 1), "pace_per_reg": tot["poss"] / max(tot["reg_minutes_games"], 1)}
    # per-team tallies (offence = own rows; defence = opponent rows against them)
    def blank():
        return {k: [0.0, 0.0] for k in ("make2", "make3", "tov", "ft_trip", "oreb", "ftp")}
    off, deff, pace_n, pace_poss = {}, {}, {}, {}
    for r in rows:
        t, o = r["team"], r["opp"]
        for tbl, key in ((off, t), (deff, o)):
            d = tbl.setdefault(key, blank())
            d["make2"][0] += r["fg2m"]; d["make2"][1] += r["fg2a"]  # noqa: E702
            d["make3"][0] += r["fg3m"]; d["make3"][1] += r["fg3a"]  # noqa: E702
            d["tov"][0] += r["tov"]; d["tov"][1] += r["poss"]  # noqa: E702
            d["ft_trip"][0] += r["ft_trips"]; d["ft_trip"][1] += r["poss"]  # noqa: E702
            d["oreb"][0] += r["oreb_cont"]; d["oreb"][1] += (r["fg2a"] - r["fg2m"] + r["fg3a"] - r["fg3m"])  # noqa: E702
            d["ftp"][0] += r["ftm"]; d["ftp"][1] += r["fta"]  # noqa: E702
        pace_n[t] = pace_n.get(t, 0) + 1
        pace_poss[t] = pace_poss.get(t, 0.0) + float(r["poss"])
    teams = {}
    for t in sorted(set(off) | set(deff)):
        rec = {"off": {}, "def": {}, "n_games": int(pace_n.get(t, 0))}
        for side, tbl in (("off", off), ("def", deff)):
            d = tbl.get(t) or blank()
            for rate, (s, n) in d.items():
                rec[side][rate] = _shrunk(s, n, league[rate], K_RATE[rate])
        n = pace_n.get(t, 0)
        rel_raw = (pace_poss.get(t, 0.0) / max(n, 1)) / league["pace_per_reg"] if n else 1.0
        w = n / (n + K_PACE)
        rec["pace_rel"] = (1.0 + w * (rel_raw - 1.0), float(0.03 * np.sqrt(1 - w) + 1e-6))
        teams[t] = rec
    cs = CoefficientSet(version=VERSION, season=season, train_through=train_through,
                        status="NOT_FOR_FORECASTS" if (bad and infrastructure_validation) else "FITTED",
                        league=league, teams=teams)
    cs.fingerprint = cs.def_hash()
    return cs


# ------------------------------------------------------------------ V1 hierarchical (ridge-penalised) logistic fit
def _rate_counts(r: dict, rate: str) -> tuple[float, float]:
    miss = r["fg2a"] - r["fg2m"] + r["fg3a"] - r["fg3m"]
    return {"make2": (r["fg2m"], r["fg2a"]), "make3": (r["fg3m"], r["fg3a"]), "tov": (r["tov"], r["poss"]),
            "ft_trip": (r["ft_trips"], r["poss"]), "oreb": (r["oreb_cont"], miss), "ftp": (r["ftm"], r["fta"])}[rate]


def _home_x(r: dict) -> float:
    if r.get("neutral"):
        return 0.0
    return 1.0 if r.get("home") else -1.0


def _date(r: dict) -> dt.date:
    return dt.date.fromisoformat(str(r["date"])[:10])


def _blocks(rows: list[dict], anchor: dt.date, block_days: int, cap: int | None = None) -> np.ndarray:
    b = np.array([(_date(r) - anchor).days // block_days for r in rows], int)
    b = np.maximum(b, 0)
    return np.minimum(b, cap) if cap is not None else b


def _conf_index(rows: list[dict]) -> dict[str, int]:
    if not rows or "team_conf" not in rows[0]:
        return {}
    return {c: i for i, c in enumerate(sorted({str(r["team_conf"] or "NONE") for r in rows} | {str(r["opp_conf"] or "NONE") for r in rows}))}


def _row_feats(r: dict) -> list[float]:
    return CX.side_features(r.get("ctx"), bool(r.get("home")))


def _design(rows: list[dict], idx: dict[str, int], blocks: np.ndarray | None = None, n_blocks: int = 1, cidx: dict[str, int] | None = None,
            use_hteam: bool = False, use_cov: bool = False):
    """Columns: [intercept, home x, drift_1..drift_{K-1} (= 1[block >= j]), off_1..off_T, def_1..def_T, (conf_off_1..C, conf_def_1..C)].
    Conference columns exist only when `cidx` is given (rows carrying team_conf / opp_conf)."""
    T = len(idx)
    C = len(cidx or {})
    nd = max(n_blocks - 1, 0)
    P = len(CX.CTX_FEATURES)
    X = np.zeros((len(rows), 2 + nd + 2 * T + 2 * C + (T if use_hteam else 0) + (P if use_cov else 0)))
    X[:, 0] = 1.0
    for i, r in enumerate(rows):
        X[i, 1] = _home_x(r)
        if nd:
            X[i, 2:2 + int(blocks[i])] = 1.0          # columns drift_1..drift_b
        X[i, 2 + nd + idx[r["team"]]] = 1.0
        X[i, 2 + nd + T + idx[r["opp"]]] = 1.0
        if C:
            X[i, 2 + nd + 2 * T + cidx[str(r["team_conf"] or "NONE")]] = 1.0
            X[i, 2 + nd + 2 * T + C + cidx[str(r["opp_conf"] or "NONE")]] = 1.0
        base = 2 + nd + 2 * T + 2 * C
        if use_hteam:
            host = r["team"] if r.get("home") else r["opp"]
            X[i, base + idx[host]] = _home_x(r)
        if use_cov:
            X[i, base + (T if use_hteam else 0):] = _row_feats(r)
    return X


def _fit_logit_ridge(X, s, n, prec, iters: int = 25):
    """Newton / IRLS for a binomial GLM with Gaussian priors (diagonal precision `prec`). Returns (theta, posterior sd)."""
    th = np.zeros(X.shape[1])
    p0 = float(np.clip(s.sum() / max(n.sum(), 1.0), 1e-4, 1 - 1e-4))
    th[0] = np.log(p0 / (1 - p0))
    L = np.diag(prec)
    for _ in range(iters):
        eta = X @ th
        p = 1.0 / (1.0 + np.exp(-eta))
        W = n * p * (1 - p) + 1e-9
        g = X.T @ (s - n * p) - prec * th
        H = (X * W[:, None]).T @ X + L
        step = np.linalg.solve(H, g)
        th += step
        if np.abs(step).max() < 1e-7:
            break
    eta = X @ th
    p = 1.0 / (1.0 + np.exp(-eta))
    W = n * p * (1 - p) + 1e-9
    H = (X * W[:, None]).T @ X + L
    sd = np.sqrt(np.diag(np.linalg.inv(H)))
    return th, sd


def pace_rows_target(r: dict) -> float:
    """Regulation-equivalent possessions per team of one team-game (OT possessions scaled out)."""
    n_ot = max(int(r.get("periods", 2)) - 2, 0)
    return float(r["poss"]) * 40.0 / (40.0 + 5.0 * n_ot)


def fit(rows: list[dict], season: str = TRAIN_SEASON, train_through: str | None = None,
        infrastructure_validation: bool = False, hyper: dict | None = None, duration_q: dict | None = None, state: dict | None = None) -> CoefficientSet:
    """V1: hierarchical team offence/defence effects per rate (ridge-penalised binomial GLM, joint with a home-court term),
    a regulation-equivalent log-pace model, and league constants measured from the same rows. College 2026-27 rows only
    (standing rule); rows after `train_through` refused (PIT)."""
    hyper = hyper or DEFAULT_HYPER
    bad = [r for r in rows if r.get("season") != season]
    if bad and not infrastructure_validation:
        raise EstimationError(f"{len(bad)} rows outside the training season {season}: the standing rule trains on {TRAIN_SEASON} only "
                              "(earlier seasons validate infrastructure; pass infrastructure_validation=True to tag the set NOT_FOR_FORECASTS)")
    if not rows:
        raise EstimationError("no rows")
    if train_through:
        late = [r for r in rows if str(r["date"]) > train_through]
        if late:
            raise EstimationError(f"{len(late)} rows after train_through {train_through} (point-in-time violation)")
    else:
        train_through = max(str(r["date"]) for r in rows)
    teams_all = sorted({r["team"] for r in rows} | {r["opp"] for r in rows})
    idx = {t: i for i, t in enumerate(teams_all)}
    T = len(teams_all)
    anchor = min(_date(r) for r in rows)
    bd = int(hyper.get("block_days", 3))
    blk = _blocks(rows, anchor, bd)
    K = int(blk.max()) + 1
    nd = K - 1
    cidx = _conf_index(rows)
    C = len(cidx)
    use_h = "tau_hteam" in hyper
    use_c = "tau_cov" in hyper
    P = len(CX.CTX_FEATURES)
    X = _design(rows, idx, blk, K, cidx, use_h, use_c)
    league, home_fit = {}, {}
    ht_fit = {t: {} for t in teams_all} if use_h else {}
    cov_fit = {}
    conf_of = {r["team"]: str(r["team_conf"] or "NONE") for r in rows} if C else {}
    conf_fit = {"off": {c: {} for c in cidx}, "def": {c: {} for c in cidx}} if C else {}
    team_rec = {t: {"off": {}, "def": {}, "n_games": 0} for t in teams_all}
    for r in rows:
        team_rec[r["team"]]["n_games"] += 1
    for rate in RATES:
        sn = np.array([_rate_counts(r, rate) for r in rows], float)
        s_, n_ = sn[:, 0], sn[:, 1]
        td = (hyper.get("tau_drift") or {}).get(rate, 0.03)
        tc = (hyper.get("tau_conf") or {}).get(rate, 0.2)
        prec = np.concatenate([[1e-6, 1.0 / hyper["tau_home"] ** 2], np.full(nd, 1.0 / td ** 2), np.full(T, 1.0 / hyper["tau_off"][rate] ** 2),
                               np.full(T, 1.0 / hyper["tau_def"][rate] ** 2), np.full(2 * C, 1.0 / tc ** 2),
                               np.full(T if use_h else 0, 1.0 / (hyper["tau_hteam"][rate] ** 2 if use_h else 1.0)),
                               np.full(P if use_c else 0, 1.0 / (hyper["tau_cov"][rate] ** 2 if use_c else 1.0))])
        th, sd = _fit_logit_ridge(X, s_, n_, prec)
        league[rate] = float(1.0 / (1.0 + np.exp(-(th[0] + th[2:2 + nd].sum()))))     # latest block's level (carry-forward)
        home_fit[rate] = (float(th[1]), float(sd[1]))
        for t, i in idx.items():
            team_rec[t]["off"][rate] = (float(th[2 + nd + i]), float(sd[2 + nd + i]))
            team_rec[t]["def"][rate] = (float(th[2 + nd + T + i]), float(sd[2 + nd + T + i]))
        for c, j in cidx.items():
            conf_fit["off"][c][rate] = (float(th[2 + nd + 2 * T + j]), float(sd[2 + nd + 2 * T + j]))
            conf_fit["def"][c][rate] = (float(th[2 + nd + 2 * T + C + j]), float(sd[2 + nd + 2 * T + C + j]))
        b0 = 2 + nd + 2 * T + 2 * C
        if use_h:
            for t, i in idx.items():
                ht_fit[t][rate] = (float(th[b0 + i]), float(sd[b0 + i]))
        if use_c:
            b1 = b0 + (T if use_h else 0)
            cov_fit[rate] = {f: (float(th[b1 + k]), float(sd[b1 + k])) for k, f in enumerate(CX.CTX_FEATURES)}
    tot = lambda k: float(sum(float(r.get(k, 0)) for r in rows))  # noqa: E731
    fga = tot("fg2a") + tot("fg3a")
    league["q3"] = tot("fg3a") / max(fga, 1)
    P = PROVISIONAL_LEAGUE
    league["and1"] = tot("and1") / tot("made_fg") if "and1" in rows[0] and tot("made_fg") > 0 else P["and1"]
    league["p_three_shot"] = tot("trips3") / max(tot("ft_trips"), 1) if "trips3" in rows[0] else P["p_three_shot"]
    if "pf" in rows[0]:   # fouls not producing a trip; includes offensive fouls ESPN does not separate (an upper bound)
        league["p_common_foul"] = float(np.clip((tot("pf") - tot("ft_trips") - tot("and1")) / max(tot("poss"), 1), 0.0, 0.3))
    else:
        league["p_common_foul"] = P["p_common_foul"]
    # ---- pace: y = log(regulation-equivalent team possessions) = mu + p_team + p_opp ; rows weighted 1/2 (two rows per game)
    y = np.log(np.array([max(pace_rows_target(r), 1.0) for r in rows]))
    Xp = np.zeros((len(rows), 1 + nd + T))
    Xp[:, 0] = 1.0
    for i, r in enumerate(rows):
        if nd:
            Xp[i, 1:1 + int(blk[i])] = 1.0
        Xp[i, 1 + nd + idx[r["team"]]] += 1.0
        Xp[i, 1 + nd + idx[r["opp"]]] += 1.0
    tp = hyper["tau_pace"]
    tdp = (hyper.get("tau_drift") or {}).get("pace", 0.02)
    lam = np.concatenate([[1e-6], np.full(nd, 1.0 / tdp ** 2), np.full(T, 1.0 / tp ** 2)])
    w = 0.5
    sig2 = float(np.var(y)) or 1e-3
    for _ in range(6):
        A = w * Xp.T @ Xp / sig2 + np.diag(lam)
        th = np.linalg.solve(A, w * Xp.T @ y / sig2)
        res = y - Xp @ th
        sig2 = float(max((w * res @ res) / max(len(rows) * w - 1, 1), 1e-5))
    cov = np.linalg.inv(w * Xp.T @ Xp / sig2 + np.diag(lam))
    league["pace_per_reg"] = float(np.exp(th[0] + th[1:1 + nd].sum()))
    league["pace_log_sd_resid"] = float(np.sqrt(sig2))
    for t, i in idx.items():
        a = float(th[1 + nd + i])
        team_rec[t]["pace_rel"] = (float(np.exp(a)), float(np.exp(a) * np.sqrt(cov[1 + nd + i, 1 + nd + i])))
    if duration_q:
        league["duration_q"] = {k: [float(v) for v in q] for k, q in duration_q.items()}
    if state:                       # V1.2 state classes: logit offsets on the ft_trip / turnover shares per class + per-class duration quantiles
        league["state"] = state
    cs = CoefficientSet(version=VERSION, season=season, train_through=train_through,
                        status="NOT_FOR_FORECASTS" if (bad and infrastructure_validation) else "FITTED",
                        league=league, teams=team_rec, home=home_fit, hyper=hyper, method="hierarchical-logit-ridge",
                        conf_of=conf_of, conf=conf_fit, home_team=ht_fit, cov=cov_fit)
    if not (use_h or use_c or state):
        cs.version = "ncaab-estimation-1.0.0"          # identical model to 1.0.0: keep its fingerprints reproducible
    elif not state:
        cs.version = "ncaab-estimation-1.1.0"          # identical model to 1.1.0
    elif state.get("scheme") == "v2":
        cs.version = "ncaab-estimation-1.3.0"
    else:
        cs.version = "ncaab-estimation-1.2.0"
    cs.fingerprint = cs.def_hash()
    return cs


def check_eligible(cs: CoefficientSet, game_date_et: str, cutoff_date_et: str) -> tuple[bool, str]:
    """The ET-date PIT guard (matrix row 19): train_through must precede BOTH the game's ET date and the cutoff's."""
    lim = min(str(game_date_et), str(cutoff_date_et))
    ok = cs.train_through < lim
    return ok, f"train_through {cs.train_through} must precede {lim} (game / cutoff ET date)"


def _prior_sd(cs: CoefficientSet, side: str, name: str) -> float:
    return float((cs.hyper or {}).get("tau_" + side, {}).get(name, 0.0))


def _side_params(cs: CoefficientSet, off_team: str, def_team: str, draw: dict | None = None, hx: float = 0.0, host: str | None = None,
                 feats: list | None = None) -> TeamSideParams:
    """`hx` = +1 when `off_team` is the home side, -1 when away, 0 on a neutral court (home term only if one was fitted)."""
    L = cs.league
    o = cs.teams.get(off_team, {"off": {}, "def": {}, "pace_rel": (1.0, 0.1), "n_games": 0})
    d = cs.teams.get(def_team, {"off": {}, "def": {}, "pace_rel": (1.0, 0.1), "n_games": 0})
    def rate(name):
        base = _logit(L[name])
        eo, so = o["off"].get(name, (0.0, _prior_sd(cs, "off", name)))     # unseen team: prior mean 0, prior sd (not 0)
        ed, sd = d["def"].get(name, (0.0, _prior_sd(cs, "def", name)))
        if cs.conf:                                                       # + conference level (unseen team -> "NONE": no D1 conference)
            co, cso = cs.conf["off"].get(cs.conf_of.get(off_team, "NONE"), {}).get(name, (0.0, 0.0))
            cd, csd = cs.conf["def"].get(cs.conf_of.get(def_team, "NONE"), {}).get(name, (0.0, 0.0))
            eo, so = eo + co, float(np.hypot(so, cso))
            ed, sd = ed + cd, float(np.hypot(sd, csd))
        hh = (cs.home or {}).get(name, (0.0, 0.0))
        z = (draw or {}).get((off_team, def_team, name), (0.0, 0.0, 0.0))
        ht = 0.0
        if cs.home_team and hx != 0.0 and host is not None:       # team-specific home strength: deviation from the league term
            hv, hs = cs.home_team.get(host, {}).get(name, (0.0, _prior_sd(cs, "hteam", name)))
            ht = hv + float(((draw or {}).get("ht", {}) or {}).get((host, name), 0.0)) * hs
        cv = 0.0
        if cs.cov and feats is not None:                           # schedule covariates (rest, back-to-back, travel, time zone)
            for k, f in enumerate(CX.CTX_FEATURES):
                c, cs_ = cs.cov[name][f]
                cv += (c + float(((draw or {}).get("cov", {}) or {}).get((name, f), 0.0)) * cs_) * feats[k]
        return _sigmoid(base + eo + ed + z[0] * so + z[1] * sd + hx * (hh[0] + (z[2] if len(z) > 2 else 0.0) * hh[1] + ht) + cv)
    make2, make3, tovr, ftr, oreb, ftp = (rate(k) for k in ("make2", "make3", "tov", "ft_trip", "oreb", "ftp"))
    sm = (L.get("state") or {}).get("shift_make", 0.0) + L.get("level_shift_make", 0.0)   # V1.3 DEV calibration + V1.4 trailing scoring level
    if sm:
        make2, make3 = _sigmoid(_logit(make2) + sm), _sigmoid(_logit(make3) + sm)
    P = PROVISIONAL_LEAGUE
    stt = L.get("state")
    if stt:
        C = len(stt["delta_ft"])
        f = np.array([_sigmoid(_logit(ftr) + stt["delta_ft"][c] + stt.get("shift_ft", 0.0)) for c in range(C)])
        tv = np.array([_sigmoid(_logit(tovr) + stt["delta_tov"][c] + stt.get("shift_tov", 0.0)) for c in range(C)])
        t_mat = np.stack([np.maximum(1.0 - f - tv, 0.05), f, tv], axis=1)
    else:
        C = N_CLASSES
        t_mat = np.tile([max(1.0 - ftr - tovr, 0.05), ftr, tovr], (C, 1))
    return TeamSideParams(t=t_mat, q3=np.full(C, L.get("q3", P["q3"])),
                          pm=np.tile([make2, make3], (C, 1)), por=oreb, ftp=ftp,
                          and1=L.get("and1", P["and1"]), p_three_shot=L.get("p_three_shot", P["p_three_shot"]),
                          p_common_foul=L.get("p_common_foul", P["p_common_foul"]),
                          ftp_adj=(np.asarray(stt["ftp_adj"], float) if (stt and stt.get("ftp_adj")) else None))


def game_table(cs: CoefficientSet, home: str, away: str, max_possession_s: float, rng: np.random.Generator | None = None,
               neutral: bool = True, ctx: dict | None = None) -> ParamTable:
    """ParamTable for (home, away) from a coefficient set. With `rng`, one coefficient DRAW (epistemic sampling,
    matrix row 26): each offset (and the home term) is perturbed by its posterior sd. `neutral=True` (the default, as in
    v0) applies no home term; otherwise the fitted home term is applied (+h home offence, -h away offence). Duration
    quantiles come from `cs.league['duration_q']` when the fit carries them (V1), else PROVISIONAL placeholders."""
    draw = None
    if rng is not None:
        hz = {k: float(rng.standard_normal()) for k in K_RATE}
        draw = {(ot, dt_, k): (float(rng.standard_normal()), float(rng.standard_normal()), hz[k])
                for ot, dt_ in ((home, away), (away, home)) for k in K_RATE}
        if cs.home_team:
            draw["ht"] = {(home, k): float(rng.standard_normal()) for k in K_RATE}
        if cs.cov:
            draw["cov"] = {(k, f): float(rng.standard_normal()) for k in K_RATE for f in CX.CTX_FEATURES}
    hx = 0.0 if neutral else 1.0
    fh, fa = (CX.side_features(ctx, True), CX.side_features(ctx, False)) if ctx is not None else (None, None)
    sides = [_side_params(cs, home, away, draw, hx, home, fh), _side_params(cs, away, home, draw, -hx, home, fa)]
    stt = cs.league.get("state")
    dq = stt["duration_q"] if stt else cs.league.get("duration_q")
    prov = {"source": f"estimation {cs.version}", "fingerprint": cs.fingerprint, "season": cs.season,
            "train_through": cs.train_through, "status": cs.status, "epistemic_draw": rng is not None,
            "home_court": ("neutral court: no home term" if (neutral or not cs.home) else
                           ("fitted 2026-27 league home term + team-specific home strength" if cs.home_team else "fitted 2026-27 home term applied")),
            "schedule_covariates": ("applied" if (cs.cov and ctx is not None) else "none"),
            "duration_quantiles": ("fitted from 2026-27 college possession timings" if dq else
                                   "PROVISIONAL league placeholders until fitted from college possession timings"),
            "state_classes": ("6 classes: defence team-fouls bucket x late (fitted 2026-27 PBP)" if stt else "base only (no college state effects yet)")}
    return ParamTable(sides, dq or PROVISIONAL_LEAGUE["duration_q"], max_possession_s, prov)


def expected_pace(cs: CoefficientSet, home: str, away: str) -> dict:
    """Matchup possessions target. Team relative paces are ALREADY shrunk by fit() (n/(n+K_PACE)), so no second
    shrink is applied here (unlike the NBA pace.estimate, which shrinks raw boards)."""
    from .pace import F_MOD, F_REG, PACE_VERSION, STATUS
    h = cs.teams.get(home, {"pace_rel": (1.0, 0.1), "n_games": 0})
    a = cs.teams.get(away, {"pace_rel": (1.0, 0.1), "n_games": 0})
    pace = cs.league["pace_per_reg"] * h["pace_rel"][0] * a["pace_rel"][0]
    return {"version": PACE_VERSION, "status": STATUS, "expected_team_possessions": pace,
            "target_team_possessions_per_regulation": pace * F_MOD / F_REG,
            "components": {"league_level": cs.league["pace_per_reg"], "rho": {"home": h["pace_rel"][0], "away": a["pace_rel"][0]},
                           "n_games": {"home": h["n_games"], "away": a["n_games"]}, "shrunk_in_fit": True}}
