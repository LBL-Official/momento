"""Market-implied and model score distributions on one coherent parametrisation.

Final (H, A) is modelled as bivariate normal with means (mH, mA), sds (sH, sA) and correlation rho, read at the
half-point strikes (the lattice has unit spacing and strikes sit between integers, so the continuous cdf at k.5 is
the continuity-corrected lattice probability). Everything a contract needs follows from the SAME five numbers:
  T = H + A : mean mH + mA, var sH^2 + sA^2 + 2 rho sH sA
  M = H - A : mean mH - mA, var sH^2 + sA^2 - 2 rho sH sA,   cov(T, M) = sH^2 - sA^2
Identification:
  A (total + margin ladders)  -> mT, sT, mM, sM. Pins sH^2 + sA^2 and rho sH sA. NOT sH vs sA.
  B (team-total ladders)      -> mH, sH, mA, sA. NOT rho.
  C (all ladders)             -> all five.
Testable across A and B without extra assumptions: the two means (mH + mA = mT, mH - mA = mM) and ONE variance
identity, sH^2 + sA^2 = (sT^2 + sM^2) / 2. The implied rho = (sT^2 - sM^2) / (4 sH sA) needs both.
The no-tie rule (overtime) is not imposed on the normal; it only matters for strikes at |M| < 1.5.
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import least_squares
from scipy.special import ndtr, ndtri

SQ3 = np.sqrt(3.0)
PMIN, PMAX = 0.04, 0.96


def phi(z):
    return np.exp(-0.5 * z * z) / np.sqrt(2 * np.pi)


def ladder_obs(specs, bid, ask):
    """Per contract: survival P(var > k) mid and quote sd, in probability. Returns dict var -> (idx, k, p, sd)."""
    out = {}
    for var in "TMHA":
        idx, ks, ps, sds = [], [], [], []
        for j, s in enumerate(specs):
            if s.var != var or not (np.isfinite(bid[j]) and np.isfinite(ask[j])):
                continue
            b, a = bid[j] / 100, ask[j] / 100
            if s.sign < 0:
                b, a = 1 - a, 1 - b
            m = 0.5 * (a + b)
            if not (PMIN <= m <= PMAX):
                continue
            idx.append(j); ks.append(s.k); ps.append(m); sds.append(max(0.5 * (a - b), 0.005) / SQ3)
        out[var] = (np.array(idx, int), np.array(ks), np.array(ps), np.array(sds))
    return out


def fit_marginal(k, p, sd, x0=None, skew=False):
    """Weighted least squares of S(k) = Phi((mu - k)/sigma) [+ Edgeworth skew term]. Returns dict or None."""
    n = len(k)
    if n < 3 or np.ptp(k) < 3:
        return None
    if x0 is None:
        z = ndtri(np.clip(p, 1e-4, 1 - 1e-4))
        A = np.c_[np.ones(n), k]
        w = 1 / sd
        co, *_ = np.linalg.lstsq(A * w[:, None], z * w, rcond=None)
        if co[1] >= -1e-4:
            return None
        sig = -1 / co[1]; mu = co[0] * sig
        x0 = [mu, np.log(sig)]
    x0 = list(x0[:2]) + ([0.0] if skew else [])

    def res(x):
        u = (k - x[0]) / np.exp(x[1])
        s = ndtr(-u)
        if skew:
            s = s + phi(u) * (x[2] / 6) * (u * u - 1)
        return (s - p) / sd

    r = least_squares(res, x0, method="lm", max_nfev=60)
    dof = max(1, n - len(x0))
    chi2 = float(np.sum(r.fun ** 2))
    try:
        cov = np.linalg.inv(r.jac.T @ r.jac) * max(1.0, chi2 / dof)
    except np.linalg.LinAlgError:
        return None
    sig = float(np.exp(r.x[1]))
    out = dict(mu=float(r.x[0]), sigma=sig, se_mu=float(np.sqrt(cov[0, 0])), se_sigma=float(sig * np.sqrt(cov[1, 1])),
               chi2=chi2, dof=dof, n=n, resid=r.fun * sd)
    if skew:
        out["skew"] = float(r.x[2]); out["se_skew"] = float(np.sqrt(cov[2, 2]))
    return out


def tm_params(th):
    mH, mA, sH, sA, rho = th
    vT = sH * sH + sA * sA + 2 * rho * sH * sA
    vM = sH * sH + sA * sA - 2 * rho * sH * sA
    return mH + mA, np.sqrt(max(vT, 1e-6)), mH - mA, np.sqrt(max(vM, 1e-6))


def surv(th, var, k):
    """P(var > k) under the 5-parameter joint."""
    mH, mA, sH, sA, rho = th
    if var == "H":
        return ndtr((mH - k) / sH)
    if var == "A":
        return ndtr((mA - k) / sA)
    mT, sT, mM, sM = tm_params(th)
    return ndtr((mT - k) / sT) if var == "T" else ndtr((mM - k) / sM)


def fair_yes(th, specs):
    """Fair YES probability of every contract under theta."""
    out = np.empty(len(specs))
    for j, s in enumerate(specs):
        p = surv(th, s.var, s.k)
        out[j] = p if s.sign > 0 else 1 - p
    return out


def fit_joint(obs, x0):
    """All four ladders, five parameters. x0 = (mH, mA, sH, sA, rho). Returns dict or None."""
    parts = [(v, *obs[v][1:]) for v in "TMHA" if len(obs[v][1]) >= 3]
    if len(parts) < 4:
        return None

    def unpack(x):
        return (x[0], x[1], np.exp(x[2]), np.exp(x[3]), np.tanh(x[4]))

    def res(x):
        th = unpack(x)
        return np.concatenate([(surv(th, v, k) - p) / sd for v, k, p, sd in parts])

    x0t = [x0[0], x0[1], np.log(x0[2]), np.log(x0[3]), np.arctanh(np.clip(x0[4], -0.95, 0.95))]
    r = least_squares(res, x0t, method="lm", max_nfev=80)
    n = len(r.fun); dof = max(1, n - 5)
    chi2 = float(np.sum(r.fun ** 2))
    th = unpack(r.x)
    try:
        cov = np.linalg.inv(r.jac.T @ r.jac) * max(1.0, chi2 / dof)
        se = np.sqrt(np.diag(cov))
        se = np.array([se[0], se[1], th[2] * se[2], th[3] * se[3], (1 - th[4] ** 2) * se[4]])
    except np.linalg.LinAlgError:
        se = np.full(5, np.nan)
    return dict(theta=np.array(th, float), se=se, chi2=chi2, dof=dof, n=n)


def sens(th, specs, eps=1e-3):
    """d fair_yes / d (mH, mA, common sd scale as log, rho): n x 4 matrix (probability per unit)."""
    base = fair_yes(th, specs)
    cols = []
    for i, d in ((0, 0.05), (1, 0.05)):
        t2 = np.array(th, float); t2[i] += d
        cols.append((fair_yes(t2, specs) - base) / d)
    t2 = np.array(th, float); t2[2] *= 1.01; t2[3] *= 1.01
    cols.append((fair_yes(t2, specs) - base) / 0.01)
    t2 = np.array(th, float); t2[4] = np.clip(t2[4] + 0.02, -0.99, 0.99)
    cols.append((fair_yes(t2, specs) - base) / 0.02)
    return np.stack(cols, 1)


def lattice_probs(th, rep_HA):
    """Unnormalised joint mass at lattice points (bivariate normal density), ties excluded by the caller."""
    mH, mA, sH, sA, rho = th
    x = (rep_HA[:, 0] - mH) / sH; y = (rep_HA[:, 1] - mA) / sA
    q = (x * x - 2 * rho * x * y + y * y) / (1 - rho * rho)
    return np.exp(-0.5 * q)


# ---- game clock -------------------------------------------------------------------------------------------
def tau_remaining(period, clock_ms):
    """Fraction of a 48-minute regulation game remaining (overtime: remaining OT minutes / 48)."""
    p = np.asarray(period, float); c = np.asarray(clock_ms, float) / 60000.0
    reg = ((4 - np.clip(p, 1, 4)) * 12 + c) / 48.0
    ot = c / 48.0
    out = np.where(p > 4, ot, reg)
    return np.where(np.isnan(p) | (p < 1), 1.0, np.clip(out, 0.0, 1.0))


class LiveModel:
    """D: pregame-anchored live score model. Parameters are estimated on TRAINING games only (s03_calibrate).

    Remaining total   Tr ~ N(tau*(bT0*T0 + bT1*paceT),  aT + vT*tau)
    Remaining margin  Mr ~ N(tau*(bM0*M0 + bM1*paceM),  aM + vM*tau),  corr(Tr, Mr) = r
    paceT = (T_now - (1 - tau) T0) / max(1 - tau, 0.15) : points ahead of the pregame pace per unit of elapsed game.
    The pregame anchor (T0, M0) is the closing sportsbook consensus when a point-in-time capture exists, else the
    Kalshi ladder fit before the tip. It is an input at tau = 1 only; it is never assumed to stay the live mean.
    """

    def __init__(self, p: dict):
        self.p = p

    @staticmethod
    def feats(tau, T0, M0, Tn, Mn):
        el = np.maximum(1 - tau, 0.15)
        return tau * T0, tau * (Tn - (1 - tau) * T0) / el, tau * M0, tau * (Mn - (1 - tau) * M0) / el

    def theta(self, tau, T0, M0, sh, sa):
        p = self.p
        x1, x2, x3, x4 = self.feats(tau, T0, M0, sh + sa, sh - sa)
        mT = sh + sa + p["bT0"] * x1 + p["bT1"] * x2
        mM = sh - sa + p["bM0"] * x3 + p["bM1"] * x4
        vT = p["aT"] + p["vT"] * tau; vM = p["aM"] + p["vM"] * tau
        cTM = p["r"] * np.sqrt(vT * vM)
        vH = (vT + vM + 2 * cTM) / 4; vA = (vT + vM - 2 * cTM) / 4
        rho = (vT - vM) / (4 * np.sqrt(vH * vA))
        return np.array([(mT + mM) / 2, (mT - mM) / 2, np.sqrt(vH), np.sqrt(vA), float(np.clip(rho, -0.99, 0.99))])
