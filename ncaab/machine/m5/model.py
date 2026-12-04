"""M5-NCAAB `ncaab-m5-eb-avail-1.0.0`.

NBA M5 (machine/m5) = per-player offensive/defensive ridge on 5v5 stint data + availability scenarios. STRYKE-NCAAB has no on-court lineups, so the
player stage cannot transfer. What transfers, honestly:
  1. TEAM STRENGTH: empirical-Bayes (ridge) net-rating and tempo/scoring effects fitted on 2026-27 games dated before the target date (PIT).
     margin_g = hfa*(1-neutral) + r_home - r_away ;  total_g = mu + t_home + t_away. Shrinkage lambdas chosen on DEV by rolling origin.
     The total level uses a recent window (days) of residual totals because the league scoring level drifted through November (M1 report: totals 4.6 low).
  2. AVAILABILITY: expected lost player value (Game-Score proxy, `mm.avail`) from participation-based p_plays; margin shift = -gamma*(L_home - L_away),
     gamma fitted on DEV (shrunk toward 0). Variants: none | flat | recency (NBA ADDENDUM_136 recency weight). Registered default: `recency`.
  3. SCENARIOS (spec 7.11-7.16 shape): parameter uncertainty (analytic ridge posterior of the matchup contrast), availability scenarios (Bernoulli by
     p_plays), outcome sigma_g (DEV: residual variance minus explicit conditional variance, so uncertainty is not counted twice). Win prob per draw =
     Phi(margin/sigma_g); overtime is absorbed in sigma_g (no separate OT model).
Not modelled: individual-player stats, minutes redistribution, in-game state. Market never an input.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field

import numpy as np

from ncaab_machine.mm import stats as S

VERSION = "ncaab-m5-eb-avail-1.1.0"     # 1.1.0: outcome sigma grows with |margin| (DEV-fitted); 1.0.0 used one constant sigma_g and saturated at p~1 on mismatches
Q = (0.05, 0.25, 0.5, 0.75, 0.95)
GAMMA_PRIOR_SD = 0.5
LAMBDA_GRID_R = (0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0)
LAMBDA_GRID_H = (1.0, 10.0, 100.0, 1000.0)
LAMBDA_GRID_C = (0.5, 2.0, 8.0, 1e6)          # 1e6 = conference level switched off
LAMBDA_GRID_T = (0.5, 2.0, 5.0, 10.0, 20.0)
LEVEL_WINDOWS = (7, 14, 10_000)
MIN_TRAIN_GAMES = 150           # below this the model refuses (NotEligible upstream), never a placeholder


@dataclass
class Spec:
    lam_r: float = 10.0
    lam_t: float = 10.0
    lam_c: float = 1e6                # ridge on conference effects (1e6 = off)
    lam_h: float = 10.0               # ridge on the home-court term (shrunk toward 0; early-season hosts are stronger than visitors)
    level_window_days: int = 14
    variant: str = "recency"            # none | flat | recency
    gamma_flat: float = 0.0
    gamma_rec: float = 0.0
    gamma_flat_se: float = 0.0
    gamma_rec_se: float = 0.0
    sigma_g: float = 11.0
    sigma_t: float = 15.0
    sigma_a: float | None = None      # 1.1.0: total predictive margin variance = sigma_a + sigma_k * margin^2 (DEV least squares); None = constant sigma_g (1.0.0)
    sigma_k: float | None = None
    n_draws: int = 400
    selection: dict = field(default_factory=dict)

    def fingerprint(self) -> str:
        d = asdict(self); d.pop("selection", None)
        return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:16]


class Fit:
    """Ridge team model through `train_through` (exclusive: games dated < `as_of`)."""

    def __init__(self, games: list[dict], as_of: str, spec: Spec):
        if len(games) < MIN_TRAIN_GAMES:
            raise ValueError(f"only {len(games)} training games before {as_of} (< {MIN_TRAIN_GAMES})")
        teams = sorted({t for g in games for t in (g["home"], g["away"])})
        confs = sorted({c for g in games for c in (g["hc"], g["ac"])})
        self.idx = {t: i for i, t in enumerate(teams)}
        self.cidx = {c: len(teams) + i for i, c in enumerate(confs)}
        n, T = len(games), len(teams)
        P = T + len(confs)                      # team + conference columns; the home term is column P
        Xm = np.zeros((n, P + 1)); Xt = np.zeros((n, T + 1))
        ym = np.zeros(n); yt = np.zeros(n)
        for k, g in enumerate(games):
            h, a = self.idx[g["home"]], self.idx[g["away"]]
            Xm[k, h] += 1; Xm[k, a] -= 1; Xm[k, P] = 0.0 if g["neutral"] else 1.0
            Xm[k, self.cidx[g["hc"]]] += 1; Xm[k, self.cidx[g["ac"]]] -= 1
            Xt[k, h] += 1; Xt[k, a] += 1; Xt[k, T] = 1.0
            ym[k] = g["hs"] - g["as"]; yt[k] = g["hs"] + g["as"]
        self.P = P
        self.T, self.as_of, self.spec = T, as_of, spec
        self.games = games
        pm = np.r_[np.full(T, spec.lam_r), np.full(len(confs), spec.lam_c), spec.lam_h]
        pt = np.r_[np.full(T, spec.lam_t), 1e-6]
        Am = Xm.T @ Xm + np.diag(pm); At = Xt.T @ Xt + np.diag(pt)
        self.bm = np.linalg.solve(Am, Xm.T @ ym); self.bt = np.linalg.solve(At, Xt.T @ yt)
        dfm = max(n - np.trace(Xm @ np.linalg.solve(Am, Xm.T)), 1.0); dft = max(n - np.trace(Xt @ np.linalg.solve(At, Xt.T)), 1.0)
        self.s2m = float(((ym - Xm @ self.bm) ** 2).sum() / dfm); self.s2t = float(((yt - Xt @ self.bt) ** 2).sum() / dft)
        self.Cm = self.s2m * np.linalg.inv(Am); self.Ct = self.s2t * np.linalg.inv(At)
        self.n_games = n
        self.prior_var_m = self.s2m / spec.lam_r; self.prior_var_t = self.s2t / spec.lam_t
        # recent-window total level: mean of (total - t_h - t_a) over the last W days of training games (falls back to the fitted intercept)
        self.mu_all = float(self.bt[T])
        last = games[-1]["date"]
        import datetime as dt
        d0 = (dt.date.fromisoformat(last) - dt.timedelta(days=spec.level_window_days)).isoformat()
        rec = [(yt[k] - self.bt[self.idx[g["home"]]] - self.bt[self.idx[g["away"]]]) for k, g in enumerate(games) if g["date"] > d0]
        self.mu_recent = float(np.mean(rec)) if len(rec) >= 60 else self.mu_all
        self.level_n = len(rec)
        self.team_conf = {}
        for g in games:
            self.team_conf[g["home"]] = g["hc"]; self.team_conf[g["away"]] = g["ac"]
        self.games_by_team: dict[str, int] = {}
        for g in games:
            for t in (g["home"], g["away"]):
                self.games_by_team[t] = self.games_by_team.get(t, 0) + 1

    def contrast(self, home: str, away: str, neutral: bool, hc=None, ac=None):
        """-> margin mean, margin param var, total mean, total param var (analytic from the ridge posterior)."""
        hc = hc or self.team_conf.get(home, "NONE"); ac = ac or self.team_conf.get(away, "NONE")
        T, P = self.T, self.P
        cm = np.zeros(P + 1); ct = np.zeros(T + 1)
        extra_m = extra_t = 0.0
        for team, sg in ((home, 1.0), (away, -1.0)):
            i = self.idx.get(team)
            if i is None:
                extra_m += self.prior_var_m; extra_t += self.prior_var_t
            else:
                cm[i] += sg; ct[i] += 1.0
        for cf, sg in ((hc, 1.0), (ac, -1.0)):
            j = self.cidx.get(cf)
            if j is not None:
                cm[j] += sg
        cm[P] = 0.0 if neutral else 1.0
        mm_ = float(cm @ self.bm); mv = float(cm @ self.Cm @ cm) + extra_m
        tm = float(ct[:T] @ self.bt[:T]) + self.mu_recent; tv = float(ct @ self.Ct @ ct) + extra_t   # intercept var approx via Ct (ct[T]=0 here)
        return mm_, mv, tm, tv


def _avail_shift(spec: Spec, Lh, La):
    if spec.variant == "none":
        return 0.0 * (np.asarray(Lh) - np.asarray(La))
    g = spec.gamma_rec if spec.variant == "recency" else spec.gamma_flat
    return -g * (np.asarray(Lh) - np.asarray(La))


def forecast_game(fit: Fit, spec: Spec, layer, g: dict, seed: int, n_draws: int | None = None) -> dict:
    """g: {gid, date, home, away, neutral}. `layer` = mm.avail.AvailLayer (or None when availability is unavailable -> variant none, labelled)."""
    S_ = n_draws or spec.n_draws
    rng = np.random.default_rng(seed)
    mm_, mv, tm, tv = fit.contrast(g["home"], g["away"], g["neutral"], g.get("hc"), g.get("ac"))
    cands = {}
    if layer is not None and spec.variant != "none":
        for side in ("home", "away"):
            cands[side] = layer.candidates(g[side], g["gid"], g["date"])
        rec = spec.variant == "recency"
        Lh = layer.draw_lost(cands["home"], rng, S_, rec); La = layer.draw_lost(cands["away"], rng, S_, rec)
        ELh = layer.expected_lost(cands["home"], rec); ELa = layer.expected_lost(cands["away"], rec)
        basis = "participation_history_no_reports"
    else:
        Lh = La = np.zeros(S_); ELh = ELa = 0.0; basis = "none_used"
    base_draw = mm_ + math.sqrt(max(mv, 0.0)) * rng.standard_normal(S_)
    margin = base_draw + _avail_shift(spec, Lh, La)
    if spec.sigma_k is not None:
        sg = math.sqrt(max(spec.sigma_a + spec.sigma_k * mm_ ** 2 - mv, 25.0))     # outcome sigma at this matchup size, net of the explicit parameter variance
    else:
        sg = spec.sigma_g
    pw = S.ndtr(margin / sg)
    outcome = margin + sg * rng.standard_normal(S_)
    tot_mean = tm + 0.0
    tot_sd_cond = math.sqrt(max(tv, 0.0))
    tot_sd = math.sqrt(tot_sd_cond ** 2 + spec.sigma_t ** 2)
    from scipy.stats import norm
    qm = {f"q{int(q*100):02d}": float(np.quantile(outcome, q)) for q in Q}
    qt = {f"q{int(q*100):02d}": float(tot_mean + tot_sd * norm.ppf(q)) for q in Q}
    nh, na = fit.games_by_team.get(g["home"], 0), fit.games_by_team.get(g["away"], 0)
    return {
        "p_home": float(pw.mean()),
        "margin": {"mean": float(margin.mean()), "sd": float(outcome.std()), **qm},
        "total": {"mean": float(tot_mean), "sd": float(tot_sd), **qt},
        "uncertainty": {
            "parameter_sd_margin": float(math.sqrt(max(mv, 0.0))), "parameter_sd_total": tot_sd_cond,
            "availability_sd_margin": float(_avail_shift(spec, Lh, La).std()), "outcome_sigma_margin": float(sg), "outcome_sigma_total": spec.sigma_t,
            "p_home_draw_q05_q50_q95": [float(np.quantile(pw, q)) for q in (0.05, 0.5, 0.95)],
            "note": "p_home = mean over draws of Phi(margin_draw / sigma_g); overtime absorbed in sigma_g; sources kept separate",
        },
        "extras": {
            "margin_base_rating_only": float(mm_), "availability_variant": spec.variant, "expected_lost_value_home": float(ELh), "expected_lost_value_away": float(ELa),
            "availability_basis": basis, "n_prior_games_home": nh, "n_prior_games_away": na,
            "cold_start": bool(nh < 5 or na < 5), "unseen_team": [t for t in (g["home"], g["away"]) if t not in fit.idx],
            "level_window_days": spec.level_window_days, "level_games": fit.level_n, "train_games": fit.n_games, "train_before": fit.as_of,
            "top_absentees": {s: sorted([{"name": c["name"], "p_play": round(c["p_play"], 3), "value": round(c["value"], 2)} for c in cands.get(s, [])
                                         if c["m_play"] >= 10 and c["p_play"] < 0.8], key=lambda x: x["p_play"])[:5] for s in ("home", "away")},
        },
    }


# ---------------------------------------------------------------------------------------------- DEV selection
def walk(hist, spec: Spec, dates: list[str], layer=None, step_days: int = 1, collect_avail: bool = False, seed: int = 7):
    """Rolling-origin predictions: for each date, fit on games dated before it and forecast that day's games. Returns rows."""
    rows = []
    for d in dates:
        train = hist.before(d)
        day = hist.on(d)
        if len(train) < MIN_TRAIN_GAMES or not day:
            continue
        fit = Fit(train, d, spec)
        for g in day:
            mm_, mv, tm, tv = fit.contrast(g["home"], g["away"], g["neutral"], g.get("hc"), g.get("ac"))
            row = {"gid": g["gid"], "date": d, "margin_base": mm_, "margin_var": mv, "total_base": tm, "total_var": tv, "act_margin": g["hs"] - g["as"],
                   "act_total": g["hs"] + g["as"], "nh": fit.games_by_team.get(g["home"], 0), "na": fit.games_by_team.get(g["away"], 0)}
            if layer is not None and collect_avail:
                f = layer.game_features(g)
                row.update(Lh_flat=f["home"]["lost_flat"], La_flat=f["away"]["lost_flat"], Lh_rec=f["home"]["lost_rec"], La_rec=f["away"]["lost_rec"])
            rows.append(row)
    return rows


def tune(hist, layer, dev_dates: list[str], log=print) -> Spec:
    """Choose lam_r, lam_t, level window on DEV by rolling-origin MSE; then gamma (flat, recency) by shrunk OLS; then sigma_g / sigma_t. DEV only."""
    # every DEV game with >= MIN_TRAIN_GAMES of training history is scored, cold starts included (the live system must forecast them too)
    sel = {"lam_r": {}, "lam_t": {}, "level": {}}
    best_r = None
    for lh in LAMBDA_GRID_H:
        for lr in LAMBDA_GRID_R:
            rows = walk(hist, Spec(lam_r=lr, lam_h=lh), dev_dates)
            mse = float(np.mean([(r["act_margin"] - r["margin_base"]) ** 2 for r in rows]))
            sel["lam_r"][f"{lr}|h{lh}"] = mse; log("lam_r", lr, lh, round(mse, 3), len(rows))
            if best_r is None or mse < best_r[1]:
                best_r = (lr, mse, lh)
    best_c = (1e6, best_r[1])
    for lc in LAMBDA_GRID_C:
        rows = walk(hist, Spec(lam_r=best_r[0], lam_h=best_r[2], lam_c=lc), dev_dates)
        mse = float(np.mean([(r["act_margin"] - r["margin_base"]) ** 2 for r in rows]))
        sel["lam_r"][f"c{lc}"] = mse; log("lam_c", lc, round(mse, 3))
        if mse < best_c[1]:
            best_c = (lc, mse)
    best_r = (best_r[0], best_c[1], best_r[2], best_c[0])
    best_t = None
    for lt in LAMBDA_GRID_T:
        for w in LEVEL_WINDOWS:
            rows = walk(hist, Spec(lam_r=best_r[0], lam_h=best_r[2], lam_c=best_r[3], lam_t=lt, level_window_days=w), dev_dates)
            mse = float(np.mean([(r["act_total"] - r["total_base"]) ** 2 for r in rows]))
            sel["lam_t"][f"{lt}|{w}"] = mse; log("lam_t", lt, "w", w, round(mse, 3))
            if best_t is None or mse < best_t[2]:
                best_t = (lt, w, mse)
    spec = Spec(lam_r=best_r[0], lam_h=best_r[2], lam_c=best_r[3], lam_t=best_t[0], level_window_days=best_t[1])
    rows = walk(hist, spec, dev_dates, layer=layer, collect_avail=True)
    use = list(rows)
    res = np.array([r["act_margin"] - r["margin_base"] for r in use])
    out = {}
    for tag in ("flat", "rec"):
        x = np.array([-(r[f"Lh_{tag}"] - r[f"La_{tag}"]) for r in use])     # regress residual on -(Lh-La): coefficient = gamma
        s2 = float(np.var(res - x * 0))
        lam = s2 / GAMMA_PRIOR_SD ** 2
        g = float((x @ res) / (x @ x + lam)); se = float(math.sqrt(s2 / (x @ x + lam)))
        out[tag] = (g, se)
    spec.gamma_flat, spec.gamma_flat_se = out["flat"]; spec.gamma_rec, spec.gamma_rec_se = out["rec"]
    # sigma_g: residual variance of the margin (with registered availability shift) minus mean explicit conditional variance
    pred = np.array([r["margin_base"] - spec.gamma_rec * (r["Lh_rec"] - r["La_rec"]) for r in use])
    resid = np.array([r["act_margin"] for r in use]) - pred
    evar = float(np.mean([r["margin_var"] for r in use]))
    spec.sigma_g = float(math.sqrt(max(resid.var() - evar, 25.0)))
    rt = np.array([r["act_total"] - r["total_base"] for r in use]); tvar = float(np.mean([r["total_var"] for r in use]))
    spec.sigma_t = float(math.sqrt(max(rt.var() - tvar, 25.0)))
    # 1.1.0 heteroscedastic margin variance: res^2 ~ a + k * m^2 over all DEV games (m = base margin forecast); k floored at 0
    mb = np.array([r["margin_base"] for r in use]); X2 = np.c_[np.ones(len(mb)), mb ** 2]
    b = np.linalg.lstsq(X2, resid ** 2, rcond=None)[0]
    spec.sigma_a, spec.sigma_k = float(max(b[0], 25.0)), float(max(b[1], 0.0))
    sel["sigma_fit"] = {"a": spec.sigma_a, "k": spec.sigma_k, "dev_resid_sd_by_abs_margin": {
        f"{lo}-{hi}": float(resid[(abs(mb) >= lo) & (abs(mb) < hi)].std()) for lo, hi in ((0, 5), (5, 10), (10, 20), (20, 30), (30, 99)) if ((abs(mb) >= lo) & (abs(mb) < hi)).sum() > 5}}
    sel.update({"n_dev_games_scored": len(use), "gamma_flat": out["flat"], "gamma_recency": out["rec"], "margin_resid_sd_dev": float(resid.std()), "mean_param_var": evar,
                "total_resid_sd_dev": float(rt.std()), "total_bias_dev": float(rt.mean()), "margin_bias_dev": float(resid.mean()),
                "gamma_prior_sd": GAMMA_PRIOR_SD})
    spec.selection = sel
    return spec
