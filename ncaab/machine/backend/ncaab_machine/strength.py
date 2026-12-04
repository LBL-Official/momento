"""Opponent-adjusted team strength + tempo with partial pooling, venue, conference groups and learned previous-season carry-over (spec 3A),
and the pregame JOINT (home, away) score baseline with shared-pace dependence (spec 4.1).

Units: efficiency = points per 100 team possessions (possessions from the BOX formula fga - oreb + tov + 0.44 fta, so every season, including ones
with no play-by-play parse, is on one definition); tempo = log team possessions per regulation-equivalent game.
Model (Gaussian ridge, prior MEANS non-zero):   eff[t vs o] = mu + H*hx + off[t] + def[o],   log poss[g] = mu_p + p[t] + p[o]
    off[t] ~ N(m_t + c_conf(t), tau^2),   def[t] ~ N(n_t + d_conf(t), tau^2)      m_t = gamma_t * prev_off[t], n_t = gamma_t * prev_def[t]
    gamma_t = clip(g0 + g1 * returning_minutes_share[t], 0, 1.2)  (g0, g1, tau learned on the DEV block by rolling-origin held-out error)
prev_* come from the SAME model fitted on the COMPLETE previous season (no carry-over inside it): legitimate because the previous season ended before
the target season began; they are never used to forecast games of the season they were fitted on. A team without previous-season info carries 0.
Non-D-I opponents enter with conference "NONE" (their own group effect) and are reported separately. `rows` need: date, team, opp, home, neutral,
team_conf, opp_conf, eff (pts/100 poss), logposs (per-team regulation-equivalent), season. Every snapshot pins as_of (games strictly before) and a sha256.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass, field

import numpy as np

VERSION = "ncaab-strength-1.0.0"


def box_poss(fga, oreb, tov, fta):
    return fga - oreb + tov + 0.44 * fta


def _hx(r):
    return 0.0 if r["neutral"] else (1.0 if r["home"] else -1.0)


@dataclass
class Hyper:
    tau: float = 3.5             # team off/def prior sd (pts/100)
    tau_conf: float = 6.0        # conference-group prior sd
    tau_home: float = 3.0
    tau_pace: float = 0.04       # log tempo prior sd
    tau_pace_conf: float = 0.06
    g0: float = 0.0              # carry-over intercept
    g1: float = 0.0              # carry-over slope on returning minutes share
    gp0: float = 0.0             # tempo carry-over
    gp1: float = 0.0
    conf_carry: float = 1.0      # 0/1: carry previous-season conference-group effects as prior means


@dataclass
class Ratings:
    version: str
    as_of: str                    # games strictly before this date
    n_games: int
    mu: float
    home: float
    mu_p: float
    teams: dict                   # team -> {off, def, pace, off_sd, def_sd, pace_sd, n, conf, prior_used}
    sigma_eff: float
    sigma_logposs: float
    hyper: dict
    carry: dict                   # diagnostics of the carry-over used
    connectivity: dict
    conf_effects: dict = field(default_factory=dict)   # conf -> {off, def, pace}: the group-level components (teams[t][off] = off_team + conf effect)
    sha256: str = ""

    def seal(self):
        body = json.dumps({k: v for k, v in self.__dict__.items() if k != "sha256"}, sort_keys=True, default=float)
        self.sha256 = hashlib.sha256(body.encode()).hexdigest()
        return self


def _solve_prior(X, y, prec, m, w=None, iters=3):
    """Gaussian posterior mean with prior N(m, 1/prec) on the parameters (prec in 1/UNIT^2 of the parameter) and noise variance s2 estimated by
    iteration: minimise sum w (y - X th)^2 / s2 + sum prec (th - m)^2. Returns th, A (posterior precision), s2 (so cov = inv(A))."""
    w = np.ones(len(y)) if w is None else w
    s2 = float(np.var(y)) or 1.0
    for _ in range(iters):
        A = (X * w[:, None]).T @ X / s2 + np.diag(prec)
        th = np.linalg.solve(A, (X * w[:, None]).T @ y / s2 + prec * m)
        r = y - X @ th
        s2 = float(max((w * r * r).sum() / max(w.sum() - 1, 1), 1e-9))
    A = (X * w[:, None]).T @ X / s2 + np.diag(prec)
    th = np.linalg.solve(A, (X * w[:, None]).T @ y / s2 + prec * m)
    return th, A, s2


def connectivity(rows: list[dict]) -> dict:
    """Opponent-graph diagnostics among teams with games: largest connected share, mean distinct opponents, D-I only component."""
    adj: dict[str, set] = {}
    for r in rows:
        adj.setdefault(r["team"], set()).add(r["opp"]); adj.setdefault(r["opp"], set()).add(r["team"])
    seen, comps = set(), []
    for t in adj:
        if t in seen:
            continue
        stack, c = [t], 0
        seen.add(t)
        while stack:
            u = stack.pop(); c += 1
            for v in adj[u]:
                if v not in seen:
                    seen.add(v); stack.append(v)
        comps.append(c)
    n = len(adj)
    return {"teams": n, "components": len(comps), "largest_component_share": (max(comps) / n if n else 0.0),
            "mean_distinct_opponents": float(np.mean([len(v) for v in adj.values()])) if adj else 0.0}


def fit_ratings(rows: list[dict], as_of: str, hyper: Hyper | None = None, prev: Ratings | None = None, ret: dict | None = None) -> Ratings:
    """Fit on rows dated strictly before `as_of`. `prev` = complete previous-season Ratings; `ret` = {team: returning minutes share}."""
    h = hyper or Hyper()
    rows = [r for r in rows if str(r["date"])[:10] < as_of]
    if not rows:
        raise ValueError(f"no rows before {as_of}")
    teams = sorted({r["team"] for r in rows} | {r["opp"] for r in rows}); idx = {t: i for i, t in enumerate(teams)}; T = len(teams)
    confs = sorted({str(r["team_conf"]) for r in rows} | {str(r["opp_conf"]) for r in rows}); cix = {c: i for i, c in enumerate(confs)}; C = len(confs)
    conf_of = {r["team"]: str(r["team_conf"]) for r in rows}
    n = len(rows)
    X = np.zeros((n, 2 + 2 * T + 2 * C)); X[:, 0] = 1.0
    for i, r in enumerate(rows):
        X[i, 1] = _hx(r); X[i, 2 + idx[r["team"]]] = 1.0; X[i, 2 + T + idx[r["opp"]]] = 1.0
        X[i, 2 + 2 * T + cix[str(r["team_conf"])]] = 1.0; X[i, 2 + 2 * T + C + cix[str(r["opp_conf"])]] = 1.0
    y = np.array([r["eff"] for r in rows], float)
    # prior means from the previous season (carry-over)
    m = np.zeros(X.shape[1]); gam = {}
    for t, i in idx.items():
        g = 0.0
        if prev is not None and t in prev.teams:
            rs = (ret or {}).get(t, 0.0)
            g = float(np.clip(h.g0 + h.g1 * rs, 0.0, 1.2))
            m[2 + i] = g * prev.teams[t]["off_team"]; m[2 + T + i] = g * prev.teams[t]["def_team"]
        gam[t] = g
    if prev is not None and h.conf_carry > 0:   # group level persists strongly: prior mean = previous season's conference effect (full carry), sd tau_conf
        for c, j in cix.items():
            pc = prev.conf_effects.get(c)
            if pc:
                m[2 + 2 * T + j] = pc["off"]; m[2 + 2 * T + C + j] = pc["def"]
    prec = np.concatenate([[1e-6, 1 / h.tau_home ** 2], np.full(2 * T, 1 / h.tau ** 2), np.full(2 * C, 1 / h.tau_conf ** 2)])
    th, A, s2 = _solve_prior(X, y, prec, m)
    cov_diag = np.diag(np.linalg.inv(A))
    # tempo: per team-game row, 0.5 weight (two rows per game)
    yp = np.array([r["logposs"] for r in rows], float)
    Xp = np.zeros((n, 1 + T + C)); Xp[:, 0] = 1.0
    for i, r in enumerate(rows):
        Xp[i, 1 + idx[r["team"]]] += 1.0; Xp[i, 1 + idx[r["opp"]]] += 1.0
        Xp[i, 1 + T + cix[str(r["team_conf"])]] += 0.5; Xp[i, 1 + T + cix[str(r["opp_conf"])]] += 0.5
    mp = np.zeros(1 + T + C)
    if prev is not None:
        for t, i in idx.items():
            if t in prev.teams:
                mp[1 + i] = float(np.clip(h.gp0 + h.gp1 * (ret or {}).get(t, 0.0), 0.0, 1.2)) * prev.teams[t]["pace_team"]
        for c, j in cix.items():
            pc = prev.conf_effects.get(c)
            if pc and h.conf_carry > 0:
                mp[1 + T + j] = pc["pace"]
    precp = np.concatenate([[1e-6], np.full(T, 1 / h.tau_pace ** 2), np.full(C, 1 / h.tau_pace_conf ** 2)])
    thp, Ap, sp2 = _solve_prior(Xp, yp, precp, mp, np.full(n, 0.5))
    covp = np.diag(np.linalg.inv(Ap))
    out = {}
    for t, i in idx.items():
        c = conf_of.get(t, "NONE"); ci = cix.get(c, 0)
        out[t] = {"off": float(th[2 + i] + th[2 + 2 * T + ci]), "def": float(th[2 + T + i] + th[2 + 2 * T + C + ci]),
                  "off_team": float(th[2 + i]), "def_team": float(th[2 + T + i]), "pace_team": float(thp[1 + i]),
                  "off_sd": float(np.sqrt(cov_diag[2 + i])), "def_sd": float(np.sqrt(cov_diag[2 + T + i])),
                  "pace": float(thp[1 + i] + thp[1 + T + ci]), "pace_sd": float(np.sqrt(covp[1 + i])),
                  "n": int(sum(1 for r in rows if r["team"] == t)) if T < 50 else 0, "conf": c, "gamma": gam[t]}
    ng = {}
    for r in rows:
        ng[r["team"]] = ng.get(r["team"], 0) + 1
    for t in out:
        out[t]["n"] = ng.get(t, 0)
    rt = Ratings(version=VERSION, as_of=as_of, n_games=n // 2, mu=float(th[0]), home=float(th[1]), mu_p=float(thp[0]), teams=out,
                 sigma_eff=float(np.sqrt(s2)), sigma_logposs=float(np.sqrt(sp2)), hyper=h.__dict__.copy(),
                 carry={"prev_as_of": prev.as_of if prev else None, "mean_gamma": float(np.mean(list(gam.values()))) if gam else 0.0,
                        "teams_with_prior": int(sum(1 for g in gam.values() if g > 0))},
                 connectivity=connectivity(rows),
                 conf_effects={c: {"off": float(th[2 + 2 * T + j]), "def": float(th[2 + 2 * T + C + j]), "pace": float(thp[1 + T + j])} for c, j in cix.items()})
    return rt.seal()


def predict_means(rt: Ratings, home: str, away: str, neutral: bool, default_conf: str = "NONE") -> dict:
    """Pregame point means from a snapshot. Unseen team: league mean (off=def=0, pace 0) with the conference-group effect unknown -> 0."""
    z = {"off": 0.0, "def": 0.0, "pace": 0.0}
    h, a = rt.teams.get(home, z), rt.teams.get(away, z)
    hx = 0.0 if neutral else 1.0
    pace = float(np.exp(rt.mu_p + h["pace"] + a["pace"]))
    eff_h = rt.mu + hx * rt.home + h["off"] + a["def"]
    eff_a = rt.mu - hx * rt.home + a["off"] + h["def"]
    return {"poss": pace, "eff_home": eff_h, "eff_away": eff_a, "mu_home": pace * eff_h / 100.0, "mu_away": pace * eff_a / 100.0,
            "snapshot_sha256": rt.sha256, "as_of": rt.as_of, "n_games_home": h.get("n", 0), "n_games_away": a.get("n", 0)}


@dataclass
class JointSpec:
    """Residual structure of the joint baseline, measured on held-out DEV predictions (strength_eval.py)."""
    sigma_logposs: float          # sd of log(actual / predicted game possessions)
    sigma_eff: float              # sd of each team's efficiency residual (pts/100)
    rho_eff: float                # correlation of the two teams' efficiency residuals within a game
    bias_total: float = 0.0


def joint_samples(pm: dict, spec: JointSpec, n: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """One joint draw set for a game: shared pace P = poss * exp(sigma_P z0 - sigma_P^2/2) and correlated efficiency noise -> (home, away) points.
    The dependence between the scores comes from the shared P and from rho_eff; scores are continuous (not rounded)."""
    rng = np.random.default_rng(seed)
    z0 = rng.standard_normal(n); z1 = rng.standard_normal(n); z2 = rng.standard_normal(n)
    P = pm["poss"] * np.exp(spec.sigma_logposs * z0 - 0.5 * spec.sigma_logposs ** 2)
    zh = z1; za = spec.rho_eff * z1 + np.sqrt(1 - spec.rho_eff ** 2) * z2
    eh = pm["eff_home"] + spec.sigma_eff * zh; ea = pm["eff_away"] + spec.sigma_eff * za
    return np.maximum(P * eh / 100.0, 0.0), np.maximum(P * ea / 100.0, 0.0)
