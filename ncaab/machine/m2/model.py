"""M2-NCAAB `m2-ncaab-0.1.0`: gradient-boosted pregame model on home-minus-away rolling team form (the "pregame extension" of the NBA M2).

Transposition of the NBA M2 (Ouyang et al. 2024 XGBoost family): XGBoost-style boosted trees -> sklearn GradientBoosting (depth 2, shrinkage,
subsampling; xgboost is not in the college runtime), win head = boosted classifier + Platt calibrator fitted on OUT-OF-FOLD past predictions
(expanding-window, chronological), margin and total heads = boosted regressors whose predictive spread = empirical out-of-fold residuals,
model uncertainty = bootstrap ensemble spread of the calibrated win probability (NOT a confidence interval).

0.2.0 adds opponent-adjusted form (anet10, anet5, amargin10: each game's net rating plus the opponent's prior mean net, PIT) - raw rolling means were blind to schedule strength.
NOT transposed: the period-end (H2/H3 -> halftime) box-indicator cut is a LIVE cut (ticket M2-ncaab-halftime-cut); market-informed variant
(uses_market=False; ticket M2-ncaab-market-variant).

Rules: 2026-27 data only; train rows = games dated strictly before the target ET date and PIT-known at the cutoff; cold start (< 3 earlier games
for either team) -> Unavailable, never a filled value; too few training games -> NotEligible (the trigger waits). Deterministic given inputs.seed.
Availability enters as the participation proxy (m234_common.miss_shares): there are NO pre-game injury reports for NCAAB.
"""
from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path

import numpy as np

from ncaab_machine import m234_common as C
from ncaab_machine import matchup as MU
from ncaab_machine.registry import Forecast, GameInputs, NotEligible, Unavailable

VERSION = "m2-ncaab-0.2.0"
MIN_TRAIN = 300           # games (cold-start filtered) before a fit is trusted
MIN_OOF = 120
N_BOOT = 10
FEATURES = C.M2_FEATURES
feat_fn = C.pregame_features
PARAMS = {"fitted_on_ncaab_2026_27": ["boosted trees, Platt calibrator, residual quantiles, bootstrap ensemble"], "from_rules_interface": ["overtime-equivalent pace scaling (regulation minutes, OT length)"],
          "borrowed_or_assumed": ["GBM hyper-parameters (depth 2, 80 rounds, lr 0.05: fixed a priori, NOT NBA-fit)", "rolling windows 5/10", "MIN_GAMES 3, PARTIAL_K 3", "possession estimate 0.475*FTA (Dean Oliver constant)", "regular-player threshold 15 min"]}
GBM = dict(n_estimators=80, max_depth=2, learning_rate=0.05, subsample=0.8, min_samples_leaf=20)
_FIT: dict = {}           # (data fingerprint, train_through) -> fitted bundle


def design(T):
    X = C.matrix(T["X"], FEATURES)
    return X, (lambda x: C.matrix([x], FEATURES))


def _gbc(seed):
    from sklearn.ensemble import GradientBoostingClassifier
    return GradientBoostingClassifier(random_state=seed, **GBM)


def _gbr(seed):
    from sklearn.ensemble import GradientBoostingRegressor
    return GradientBoostingRegressor(random_state=seed, **GBM)


def fit_bundle(T: dict, seed: int = 0) -> dict:
    """Fit all heads on a training table (chronological). Pure function of (T, seed)."""
    X = C.matrix(T["X"], FEATURES)
    order = np.argsort(np.array([d.toordinal() for d in T["dates"]]), kind="stable")
    X, yw, ym, yt = X[order], T["y_win"][order], T["y_margin"][order], T["y_total"][order]
    n = len(X)
    if n < MIN_TRAIN:
        raise NotEligible(f"M2-NCAAB needs >= {MIN_TRAIN} cold-start-filtered training games before the target date; have {n}")
    # expanding-window out-of-fold predictions over 5 chronological blocks (block 0 is only ever training data)
    edges = np.linspace(0, n, 6).astype(int)
    oof_p, oof_m, oof_t, oof_y, oof_ym, oof_yt = [], [], [], [], [], []
    for k in range(1, 5):
        tr, te = slice(0, edges[k]), slice(edges[k], edges[k + 1])
        if len(set(yw[tr])) < 2:
            continue
        oof_p.append(_gbc(seed).fit(X[tr], yw[tr]).predict_proba(X[te])[:, 1])
        oof_m.append(_gbr(seed).fit(X[tr], ym[tr]).predict(X[te]))
        oof_t.append(_gbr(seed).fit(X[tr], yt[tr]).predict(X[te]))
        oof_y.append(yw[te]); oof_ym.append(ym[te]); oof_yt.append(yt[te])
    oof_p, oof_m, oof_t = map(np.concatenate, (oof_p, oof_m, oof_t))
    oof_y, oof_ym, oof_yt = map(np.concatenate, (oof_y, oof_ym, oof_yt))
    if len(oof_p) < MIN_OOF:
        raise NotEligible(f"M2-NCAAB has {len(oof_p)} out-of-fold games for calibration, needs {MIN_OOF}")
    a, b = C.platt_fit(oof_p, oof_y)
    clf = _gbc(seed).fit(X, yw)
    reg_m, reg_t = _gbr(seed).fit(X, ym), _gbr(seed).fit(X, yt)
    rng = np.random.RandomState(seed)
    ens = []
    for j in range(N_BOOT):
        idx = rng.randint(0, n, n)
        if len(set(yw[idx])) < 2:
            continue
        ens.append(_gbc(seed + 1 + j).fit(X[idx], yw[idx]))
    return {"clf": clf, "reg_m": reg_m, "reg_t": reg_t, "ens": ens, "platt": (a, b), "res_m": oof_ym - oof_m, "res_t": oof_yt - oof_t,
            "n_train": int(n), "n_oof": int(len(oof_p)), "base_rate": float(yw.mean()),
            "oof": {"p": oof_p, "y": oof_y, "m": oof_m, "ym": oof_ym, "t": oof_t, "yt": oof_yt}}


def predict_row(bundle: dict, x: dict) -> dict:
    v = C.matrix([x], FEATURES)
    a, b = bundle["platt"]
    raw = float(bundle["clf"].predict_proba(v)[0, 1])
    p = float(C.platt_apply(np.array([raw]), a, b)[0])
    pe = np.array([float(C.platt_apply(np.array([m.predict_proba(v)[0, 1]]), a, b)[0]) for m in bundle["ens"]])
    mm, tt = float(bundle["reg_m"].predict(v)[0]), float(bundle["reg_t"].predict(v)[0])
    return {"p_home": p, "p_raw": raw, "ens_sd": float(pe.std()) if len(pe) else None, "margin": C.resid_dist(mm, bundle["res_m"]),
            "total": C.resid_dist(tt, bundle["res_t"]), "ens_p": pe.tolist()}


class M2Model:
    model_id = "M2"
    version = VERSION
    reads_availability = True
    uses_market = False
    status = "development"

    def __init__(self, hist_loader=None):
        self._hist_loader = hist_loader

    def _bundle(self, hist: C.Hist, date: dt.date, cutoff_ns: int, seed: int):
        key = (hist.fingerprint(), date.isoformat(), VERSION)
        if key not in _FIT:
            T = C.training_table(hist, date, C.pregame_features, cutoff_ns)
            _FIT[key] = fit_bundle(T, seed=0)       # fit seed fixed per (data, date): the forecast seed must not change the artifact
            if len(_FIT) > 8:
                _FIT.pop(next(iter(_FIT)))
        return _FIT[key]

    def predict(self, inputs: GameInputs) -> Forecast:
        hist = C.history_for(inputs, self._hist_loader)
        date = dt.date.fromisoformat(inputs.date_et)
        cutoff_ns = int(inputs.cutoff.timestamp() * 1e9)
        if inputs.cutoff > inputs.tip:
            raise NotEligible("cutoff after tip: not a pregame forecast")
        x = C.pregame_features(hist, inputs.home, inputs.away, date, inputs.neutral, cutoff_ns)
        rule = None
        if x is None:
            rule = C.partial_rule(Path(__file__).parent)
            if rule is None:
                raise Unavailable(f"COLD_START: a team has < {C.MIN_GAMES} earlier 2026-27 games and no measured partial-history rule is enabled")
            try:
                x = C.pregame_features(hist, inputs.home, inputs.away, date, inputs.neutral, cutoff_ns, partial_k=C.PARTIAL_K)
            except KeyError:
                x = None
            if x is None:
                raise Unavailable("COLD_START: no prior available for the partial-history rule (too little 2026-27 history)")
        b = self._bundle(hist, date, cutoff_ns, inputs.seed)
        r = predict_row(b, x)
        if rule is not None:
            r["margin"], r["total"] = C.inflate(r["margin"], rule["margin_inflation"]), C.inflate(r["total"], rule["total_inflation"])
        gate = C.season_gate(hist)
        return Forecast(
            model_id="M2", model_version=VERSION, p_home=r["p_home"], margin=r["margin"], total=r["total"], p_ot=None,
            extras={"p_raw_uncalibrated": r["p_raw"], "features": x, "n_train": b["n_train"], "n_oof_calibration": b["n_oof"], "platt": list(b["platt"]),
                    "train_base_rate_home": b["base_rate"], "pace": x["pace_est"], "partial_history": rule is not None, "matchup": MU.snapshot(hist, inputs.home, inputs.away, date, cutoff_ns),
                    "live_prior": C.live_prior(r["p_home"], r["margin"], r["total"], x["pace_est"], None)},
            uncertainty={"model_bootstrap_sd_p_home": r["ens_sd"], "model_bootstrap_n": len(r["ens_p"]),
                         "predictive_margin": "empirical out-of-fold residual quantiles", "predictive_total": "empirical out-of-fold residual quantiles",
                         "note": "bootstrap spread is model instability, not a confidence interval"},
            provenance={**C.training_provenance(hist, inputs.date_et, {"parameters": PARAMS}), "train_through_exclusive_et": inputs.date_et, "cutoff_utc": inputs.cutoff.isoformat(), "data_fingerprint": hist.fingerprint(),
                        "season": gate["season"], "season_gate": gate["status"], "gbm": GBM, "features": list(FEATURES),
                        "availability_basis": "participation_proxy (no NCAAB pre-game injury reports exist)",
                        "availability_fp": inputs.availability_fp,
                        "code_sha": C.code_fingerprint(__file__, C.__file__.replace(".pyc", ".py")),
                        "labels": {"status": "experimental", "out_of_sample": False, "evidence": "walk-forward dev eval only (docs/models/M2.md); no prospective record",
                                   **({"partial_history": {"modes": x["partial_modes"], "rule": rule["rule"], "margin_inflation": rule["margin_inflation"], "total_inflation": rule["total_inflation"],
                                                           "measured_on": rule["measured_on"]}} if rule is not None else {})}},
            not_modelled=["players/rotations", "in-game state (halftime cut is a separate ticket)", "market prices", 
                          "pre-game injury reports (none exist for NCAAB)"])
