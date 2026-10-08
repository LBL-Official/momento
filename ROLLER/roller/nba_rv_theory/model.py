"""V1 state-conditioned margin/total model with strict leave-one-out valuation.

Latent terminal state: ``M = home - away``, ``T = home + away``. V1 treats M and T as independent
normals (``rho = 0``; documented limitation) whose parameters are:

1. **State prior** (``F_t`` from ``F_0`` and the game state): with ``f`` the fraction of regulation
   time remaining, current margin ``d`` and current points ``s``::

       mu_M^state = d + f * mu_M0          var(mu_M^state) = (f * sd_mu_M0)^2 + floor
       sigma_M^state = max(floor, sigma_M_full * sqrt(f))

   and the same for T with ``s`` and ``mu_T0``. ``mu_M0, mu_T0`` are the PREGAME_PRIOR_INPUT
   (sportsbook spread/total when available). The pregame distribution is therefore transformed by
   score and clock, never transposed unchanged.

2. **Non-target market update**: every permitted Kalshi quote with predicate ``X > K`` and
   two-sided mid ``p`` is a measurement ``K = mu - sigma * Phi^-1(p)``. A weighted least-squares
   fit of K on z gives ``mu_mkt`` (intercept) and ``sigma_mkt`` (-slope) with standard errors.
   The posterior ``mu`` is the precision-weighted combination of the state prior and the ladder
   fit; ``sigma`` is a configured blend. Sufficient statistics make leave-one-out O(1) per target.

3. **Leave-one-out**: ``fair(target)`` is computed from sums that EXCLUDE the target contract,
   the other-team contract at the same |strike| (spread), the whole winner family for a winner
   target, and the same-family external quote. The target's own price can only enter the residual,
   never the fair value (tested in tests/test_nba_rv_theory_leakage.py).

Everything is pure python floats; no numpy. The slow path calls ``fit_game`` (once per refresh);
the fast path only reads the cached ``FairValue`` objects.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from roller.nba_rv_theory import MODEL_VERSION_V1, MODEL_VERSION_V2
from roller.nba_rv_theory.config import ModelConfig
from roller.nba_rv_theory.contracts import FAMILY_SPREAD, FAMILY_TOTAL, FAMILY_WINNER, MarketSpec
from roller.nba_rv_theory.mathx import Phi, Phi_inv, clamp_p, expit, logit, phi
from roller.nba_rv_theory.schemas import GameState, Prior


# ------------------------------------------------------------------------------------ game clock
def remaining_fraction(state: GameState, cfg: ModelConfig) -> float:
    """Fraction of regulation time remaining in [0, 1]. Overtime counts its own clock."""
    if state.status == "pre":
        return 1.0
    if state.status == "post" or state.final:
        return 0.0
    per = max(1, int(state.period or 1))
    clock = state.clock_s if state.clock_s is not None else 0.0
    reg = cfg.regulation_seconds
    quarter = reg / 4.0
    if per <= 4:
        elapsed = (per - 1) * quarter + max(0.0, quarter - clock)
        remaining = max(0.0, reg - elapsed)
    else:
        remaining = max(0.0, min(float(cfg.overtime_period_seconds), clock))
    return max(0.0, min(1.0, remaining / reg))


# ---------------------------------------------------------------------------------- measurements
@dataclass(slots=True)
class LadderPoint:
    """One non-target measurement: ``P(X > k) = p`` (home-margin / total orientation)."""
    ticker: str
    variable: str            # M | T
    family: str
    k: float
    p: float
    w: float
    abs_strike: Optional[float]
    bid_e4: int
    ask_e4: int

    @property
    def z(self) -> float:
        return Phi_inv(self.p)


@dataclass(slots=True)
class Sums:
    """Weighted sufficient statistics for the regression ``K = a + b z``."""
    n: int = 0
    sw: float = 0.0
    swz: float = 0.0
    swk: float = 0.0
    swzz: float = 0.0
    swzk: float = 0.0
    swkk: float = 0.0

    def add(self, pt: LadderPoint, sign: float = 1.0) -> None:
        z = pt.z
        w = pt.w * sign
        self.n += 1 if sign > 0 else -1
        self.sw += w
        self.swz += w * z
        self.swk += w * pt.k
        self.swzz += w * z * z
        self.swzk += w * z * pt.k
        self.swkk += w * pt.k * pt.k

    def copy(self) -> "Sums":
        return Sums(self.n, self.sw, self.swz, self.swk, self.swzz, self.swzk, self.swkk)


@dataclass(slots=True)
class Fit:
    mu: float
    var_mu: float
    sigma: float
    var_sigma: float
    n_points: int
    ladder_sigma_used: bool
    mu_state: float
    sigma_state: float
    mu_mkt: Optional[float]
    sigma_mkt: Optional[float]


def active_model_version(cfg: ModelConfig) -> str:
    return MODEL_VERSION_V2 if cfg.calibration_file else MODEL_VERSION_V1


def margin_bucket(d: float) -> str:
    a = abs(d)
    if a <= 3:
        return "0-3"
    if a <= 7:
        return "4-7"
    if a <= 12:
        return "8-12"
    if a <= 20:
        return "13-20"
    return "21+"


def _state_prior(variable: str, state: GameState, prior: Prior, cfg: ModelConfig, f: float) -> tuple[float, float, float]:
    """(mu_state, var_mu_state, sigma_state). V1: sigma_full*sqrt(f). V2: sigma_full*f**exponent with
    late-game |margin| multipliers (calibrated chronologically, see research/nba_rv_theory/calibration)."""
    fe = max(f, 0.005)
    if variable == "M":
        d = state.home_score - state.away_score
        mu = d + f * prior.mu_margin
        var_mu = (f * prior.mu_margin_sd) ** 2 + 0.25
        sigma = prior.sigma_margin * fe ** cfg.margin_time_exponent
        if cfg.q4_late_margin_multipliers and 0.0 < f <= cfg.q4_late_f_max and state.status == "in":
            sigma *= cfg.q4_late_margin_multipliers.get(margin_bucket(d), 1.0)
        sigma = max(cfg.sigma_margin_floor, sigma)
    else:
        s = state.home_score + state.away_score
        mu = s + f * prior.mu_total
        var_mu = (f * prior.mu_total_sd) ** 2 + 0.5
        sigma = max(cfg.sigma_total_floor, prior.sigma_total * fe ** cfg.total_time_exponent)
    return mu, var_mu, sigma


def fit_from_sums(sums: Sums, mu_state: float, var_mu_state: float, sigma_state: float, cfg: ModelConfig,
                  sigma_floor: float) -> Fit:
    """Combine the state prior with the ladder sums. Pure function (LOO calls it with reduced sums)."""
    mu_mkt: Optional[float] = None
    sigma_mkt: Optional[float] = None
    var_mu_mkt = math.inf
    ladder_sigma_used = False
    n = sums.n
    if n >= 1 and sums.sw > 0:
        det = sums.sw * sums.swzz - sums.swz * sums.swz
        if n >= cfg.ladder_min_points and det > 1e-9:
            b = (sums.sw * sums.swzk - sums.swz * sums.swk) / det
            a = (sums.swk - b * sums.swz) / sums.sw
            sig = -b
            if sigma_floor <= sig <= 3.0 * sigma_state:
                ss = (sums.swkk - 2 * a * sums.swk - 2 * b * sums.swzk + a * a * sums.sw + 2 * a * b * sums.swz + b * b * sums.swzz)
                ss = max(ss, 0.0)
                dof = max(1.0, n - 2.0)
                s2 = ss / (sums.sw * dof / n)
                s2 = max(s2, 0.25)
                mu_mkt, sigma_mkt = a, sig
                var_mu_mkt = max(0.25, s2 * sums.swzz / det)
                ladder_sigma_used = True
        if mu_mkt is None:
            # sigma pinned to the state prior; fit mu only: K_i + sigma*z_i = mu
            mu_mkt = (sums.swk + sigma_state * sums.swz) / sums.sw
            ss = (sums.swkk + 2 * sigma_state * sums.swzk + sigma_state ** 2 * sums.swzz
                  - 2 * mu_mkt * (sums.swk + sigma_state * sums.swz) + mu_mkt ** 2 * sums.sw)
            s2 = max(max(ss, 0.0) / sums.sw, 0.25)
            var_mu_mkt = max(0.25, s2 / max(1.0, n))
    prec_s = 1.0 / var_mu_state
    prec_m = 0.0 if mu_mkt is None else 1.0 / var_mu_mkt
    mu = (prec_s * mu_state + prec_m * (mu_mkt if mu_mkt is not None else 0.0)) / (prec_s + prec_m)
    var_mu = 1.0 / (prec_s + prec_m)
    if ladder_sigma_used and sigma_mkt is not None:
        wm = cfg.sigma_market_weight
        sigma = math.sqrt(wm * sigma_mkt ** 2 + (1 - wm) * sigma_state ** 2)
    else:
        sigma = sigma_state
    sigma = max(sigma_floor, sigma)
    var_sigma = (cfg.sigma_rel_uncertainty * sigma) ** 2
    return Fit(mu, var_mu, sigma, var_sigma, n, ladder_sigma_used, mu_state, sigma_state, mu_mkt, sigma_mkt)


# ------------------------------------------------------------------------------------ fair value
@dataclass(slots=True)
class FairValue:
    ticker: str
    family: str
    variable: str
    p_fair: float
    sd_logit: float
    p_lcb: float
    p_ucb: float
    mu: float
    sigma: float
    var_mu: float
    n_points: int
    excluded: tuple
    target_price_excluded: bool
    external_same_family_excluded: bool
    prior_version: int
    external_version: Optional[int]
    game_state_version: int
    model_version: str
    computed_wall_ns: int
    fit_id: int
    phase: str
    f_remaining: float
    ladder_sigma_used: bool
    prior_source: str
    calibration_version: str = "UNCALIBRATED_PRIOR_DEFAULTS"
    calibration_hash: str = ""
    model_id: str = "STRUCTURAL_RV"      # STRUCTURAL_RV (baseline, leave-one-out ladder) | PRIOR_ONLY (ablation)


def fair_from_fit(spec: MarketSpec, fit: Fit, cfg: ModelConfig) -> tuple[float, float]:
    """(p_fair, sd_logit) for ``YES == o * (X - K_h) > 0``."""
    k_h = spec.home_threshold if spec.orientation > 0 else -spec.home_threshold
    o = spec.orientation
    z = o * (fit.mu - k_h) / fit.sigma
    p = clamp_p(Phi(z), 0.005)
    dens = phi(z)
    dp_dmu = dens / fit.sigma
    dp_dsigma = dens * abs(z) / fit.sigma
    var_p = dp_dmu * dp_dmu * fit.var_mu + dp_dsigma * dp_dsigma * fit.var_sigma
    g = 1.0 / (p * (1.0 - p))
    var_logit = var_p * g * g + cfg.model_logit_noise ** 2
    return p, math.sqrt(var_logit)


# --------------------------------------------------------------------------------- measurements
def _mid_p(bid_e4: Optional[int], ask_e4: Optional[int], cfg: ModelConfig) -> Optional[tuple[float, float]]:
    """(mid probability, weight) for a two-sided quote, or None when uninformative."""
    if bid_e4 is None or ask_e4 is None or ask_e4 <= bid_e4:
        return None
    width_c = (ask_e4 - bid_e4) / 100.0
    if width_c > cfg.ladder_max_spread_cents:
        return None
    mid = (bid_e4 + ask_e4) / 2.0 / 10_000.0
    if mid < cfg.ladder_p_min or mid > 1.0 - cfg.ladder_p_min:
        return None
    half = max(cfg.ladder_half_spread_floor, width_c / 200.0)
    return mid, 1.0 / (half * half)


def ladder_points(specs: dict, tops: dict, cfg: ModelConfig) -> list[LadderPoint]:
    """All informative Kalshi measurements for a game, home/total oriented."""
    pts: list[LadderPoint] = []
    for ticker, spec in specs.items():
        top = tops.get(ticker)
        if not top or not top.get("synced"):
            continue
        mp = _mid_p(top.get("bid_e4"), top.get("ask_e4"), cfg)
        if mp is None:
            continue
        mid, w = mp
        if spec.family == FAMILY_WINNER:
            p = mid if spec.is_home else 1.0 - mid
            pts.append(LadderPoint(ticker, "M", spec.family, 0.0, clamp_p(p, cfg.ladder_p_min), w * 0.5, None, top["bid_e4"], top["ask_e4"]))
        elif spec.family == FAMILY_SPREAD:
            if spec.is_home:
                pts.append(LadderPoint(ticker, "M", spec.family, float(spec.strike), mid, w, spec.abs_strike, top["bid_e4"], top["ask_e4"]))
            else:
                pts.append(LadderPoint(ticker, "M", spec.family, -float(spec.strike), 1.0 - mid, w, spec.abs_strike, top["bid_e4"], top["ask_e4"]))
        elif spec.family == FAMILY_TOTAL:
            pts.append(LadderPoint(ticker, "T", spec.family, float(spec.strike), mid, w, spec.abs_strike, top["bid_e4"], top["ask_e4"]))
    return pts


def excluded_for(spec: MarketSpec, points: list[LadderPoint], cfg: ModelConfig) -> list[LadderPoint]:
    """Leave-one-out exclusion set for ``spec`` (see module docstring)."""
    out = []
    for pt in points:
        if pt.ticker == spec.ticker:
            out.append(pt)
        elif spec.family == FAMILY_WINNER and pt.family == FAMILY_WINNER:
            out.append(pt)
        elif (cfg.exclude_same_abs_strike and spec.family == FAMILY_SPREAD and pt.family == FAMILY_SPREAD
              and pt.abs_strike == spec.abs_strike):
            out.append(pt)
    return out


# -------------------------------------------------------------------------------------- fit_game
@dataclass(slots=True)
class GameFit:
    fit_id: int
    fits_full: dict                # variable -> Fit (ALL points; research only, never used for a target)
    fairs: dict                    # ticker -> FairValue (leave-one-out)
    points_used: int
    computed_wall_ns: int
    phase: str
    f_remaining: float
    ablations: dict = field(default_factory=dict)   # model_id -> {ticker: FairValue}; research only, never traded


def fit_game(specs: dict, tops: dict, state: GameState, prior: Prior, cfg: ModelConfig, wall_ns: int, fit_id: int,
             external_version: Optional[int]) -> GameFit:
    f = remaining_fraction(state, cfg)
    phase = state.status
    mv = active_model_version(cfg)
    points = ladder_points(specs, tops, cfg)
    sums = {"M": Sums(), "T": Sums()}
    for pt in points:
        sums[pt.variable].add(pt)
    priors = {v: _state_prior(v, state, prior, cfg, f) for v in ("M", "T")}
    floors = {"M": cfg.sigma_margin_floor, "T": cfg.sigma_total_floor}
    fits_full = {v: fit_from_sums(sums[v], *priors[v], cfg, floors[v]) for v in ("M", "T")}
    fairs: dict = {}
    for ticker, spec in specs.items():
        v = spec.variable
        excl = excluded_for(spec, points, cfg)
        if excl:
            # Rebuild the sums from the admitted points only (not by subtraction) so that the target's
            # quote cannot leave even a floating-point trace in its own fair value.
            excl_ids = {pt.ticker for pt in excl}
            reduced = Sums()
            for pt in points:
                if pt.variable == v and pt.ticker not in excl_ids:
                    reduced.add(pt)
            fit = fit_from_sums(reduced, *priors[v], cfg, floors[v])
        else:
            fit = fits_full[v]
        p, sd = fair_from_fit(spec, fit, cfg)
        lp = logit(p)
        fairs[ticker] = FairValue(
            ticker=ticker, family=spec.family, variable=v, p_fair=p, sd_logit=sd,
            p_lcb=expit(lp - cfg.confidence_z * sd), p_ucb=expit(lp + cfg.confidence_z * sd),
            mu=fit.mu, sigma=fit.sigma, var_mu=fit.var_mu, n_points=fit.n_points,
            excluded=tuple(sorted(pt.ticker for pt in excl)), target_price_excluded=True,
            external_same_family_excluded=cfg.structural_excludes_external_same_family,
            prior_version=prior.version, external_version=external_version, game_state_version=state.version,
            model_version=mv, computed_wall_ns=wall_ns, fit_id=fit_id, phase=phase, f_remaining=f,
            ladder_sigma_used=fit.ladder_sigma_used, prior_source=f"{prior.source_margin}/{prior.source_total}",
            calibration_version=cfg.calibration_version, calibration_hash=cfg.calibration_hash, model_id="STRUCTURAL_RV",
        )
    gf = GameFit(fit_id, fits_full, fairs, len(points), wall_ns, phase, f)
    if cfg.log_ablations:
        # PRIOR_ONLY ablation: state + pregame prior, no Kalshi ladder information at all (research only)
        prior_only = {}
        empty = Sums()
        fits_po = {vv: fit_from_sums(empty, *priors[vv], cfg, floors[vv]) for vv in ("M", "T")}
        for ticker, spec in specs.items():
            p, sd = fair_from_fit(spec, fits_po[spec.variable], cfg)
            lp = logit(p)
            prior_only[ticker] = FairValue(ticker, spec.family, spec.variable, p, sd, expit(lp - cfg.confidence_z * sd), expit(lp + cfg.confidence_z * sd),
                                           fits_po[spec.variable].mu, fits_po[spec.variable].sigma, fits_po[spec.variable].var_mu, 0, (), True,
                                           cfg.structural_excludes_external_same_family, prior.version, external_version, state.version, mv, wall_ns,
                                           fit_id, phase, f, False, f"{prior.source_margin}/{prior.source_total}", cfg.calibration_version,
                                           cfg.calibration_hash, "PRIOR_ONLY")
        gf.ablations["PRIOR_ONLY"] = prior_only
        # NO_SAME_FAMILY ablation: the target's whole family is dropped from the ladder information
        # (spread target <- winner points only; total target <- nothing, i.e. the prior; winner target <- unchanged baseline)
        nsf = {}
        for ticker, spec in specs.items():
            v = spec.variable
            reduced = Sums()
            for pt in points:
                if pt.variable == v and pt.family != spec.family:
                    reduced.add(pt)
            fit = fit_from_sums(reduced, *priors[v], cfg, floors[v])
            p, sd = fair_from_fit(spec, fit, cfg)
            lp = logit(p)
            nsf[ticker] = FairValue(ticker, spec.family, v, p, sd, expit(lp - cfg.confidence_z * sd), expit(lp + cfg.confidence_z * sd),
                                    fit.mu, fit.sigma, fit.var_mu, fit.n_points, tuple(sorted(pt.ticker for pt in points if pt.variable == v and pt.family == spec.family)),
                                    True, cfg.structural_excludes_external_same_family, prior.version, external_version, state.version, mv, wall_ns,
                                    fit_id, phase, f, fit.ladder_sigma_used, f"{prior.source_margin}/{prior.source_total}", cfg.calibration_version,
                                    cfg.calibration_hash, "NO_SAME_FAMILY")
        gf.ablations["NO_SAME_FAMILY"] = nsf
    return gf


# ----------------------------------------------------------------------------------------- prior
def build_prior(external, specs: dict, tops: dict, cfg: ModelConfig, version: int) -> Prior:
    """PREGAME_PRIOR_INPUT. Sportsbook first; Kalshi non-target ladders only as a flagged fallback.

    ``external`` is an ``ExternalState`` (or None). The Kalshi fallback fits the spread ladder +
    winner for ``mu_margin`` and the total ladder for ``mu_total`` with a neutral state. The result
    records its sources so structural signals can be sliced by prior provenance.
    """
    prior = Prior(sigma_margin=cfg.sigma_margin_full, sigma_total=cfg.sigma_total_full,
                  mu_margin_sd=cfg.prior_mu_margin_sd, mu_total_sd=cfg.prior_mu_total_sd,
                  mu_total=cfg.default_total, version=version)
    if external is not None and external.status == "open":
        if external.spread_home_line is not None:
            prior.mu_margin = -float(external.spread_home_line)
            prior.source_margin = "BETONLINE_SPREAD"
            prior.external_version = external.version
            # a de-vigged spread probability away from 0.5 shifts the mean slightly (normal model)
            if external.spread_home_novig is not None and 0.05 < external.spread_home_novig < 0.95:
                prior.mu_margin += cfg.sigma_margin_full * Phi_inv(external.spread_home_novig)
        if external.total_line is not None:
            prior.mu_total = float(external.total_line)
            prior.source_total = "BETONLINE_TOTAL"
            prior.external_version = external.version
            if external.total_over_novig is not None and 0.05 < external.total_over_novig < 0.95:
                prior.mu_total += cfg.sigma_total_full * Phi_inv(external.total_over_novig)
    if prior.source_margin == "NONE" or prior.source_total == "NONE":
        neutral = GameState(status="pre")
        pts = ladder_points(specs, tops, cfg)
        for v, src_attr, mu_attr, sd_attr, floor in (("M", "source_margin", "mu_margin", "mu_margin_sd", cfg.sigma_margin_floor),
                                                     ("T", "source_total", "mu_total", "mu_total_sd", cfg.sigma_total_floor)):
            if getattr(prior, src_attr) != "NONE":
                continue
            s = Sums()
            for pt in pts:
                if pt.variable == v:
                    s.add(pt)
            if s.n < 2:
                continue
            mu_s, var_s, sig_s = _state_prior(v, neutral, prior, cfg, 1.0)
            # wide, uninformative state prior so the ladder dominates
            fit = fit_from_sums(s, mu_s, 400.0, sig_s, cfg, floor)
            setattr(prior, mu_attr, fit.mu)
            setattr(prior, sd_attr, max(getattr(prior, sd_attr), math.sqrt(fit.var_mu)))
            setattr(prior, src_attr, "KALSHI_NONTARGET_LADDER")
    return prior
