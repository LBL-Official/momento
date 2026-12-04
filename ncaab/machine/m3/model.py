"""M3-NCAAB `m3-ncaab-0.1.0-reduced`: pregame win / margin / total from each team's LAST FIVE games (sequence) + shot-zone heatmap PCA.

Transposition of the NBA M3 (paper: LSTM over last-5 per-100 box stats + PCA-20 of a 128-d CNN embedding of 48x48 shot heatmaps; dropout-MC
uncertainty; Platt/isotonic calibration). WHAT TRANSFERS: the last-5 sequence of per-100-possession game vectors for both teams, shot-location
information from STRYKE-NCAAB coordinates, a calibrated probability, an uncertainty spread, strict PIT, cold start = no forecast.
WHAT IS SUBSTITUTED (declared, not hidden; tickets in docs/models/M3.md): (1) LSTM -> small MLP on the flattened sequence (no torch in the
college runtime); (2) dropout-MC -> bootstrap ensemble of MLPs (epistemic spread = ensemble sd; still not a validated interval);
(3) CNN autoencoder on 48x48 maps -> PCA of 15 attempt-share zones (offence and defence); (4) margin/total heads are ridge regressions on the
same inputs (the NBA M3 regression head was only PLANNED). The reduction is the point of the label `reduced`: this is NOT the paper's model.
Win calibration = Platt on expanding-window out-of-fold predictions. 2026-27 data only. Both teams need >= 5 earlier games (else Unavailable).
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np

from ncaab_machine import m234_common as C
from ncaab_machine import matchup as MU
from ncaab_machine.registry import Forecast, GameInputs, NotEligible, Unavailable

VERSION = "m3-ncaab-0.1.0-reduced"
SEQ = 5
MIN_TRAIN = 250
MIN_OOF = 100
N_ENS = 10
N_PCA = 4
GV = ("ortg", "drtg", "pace", "efg", "oefg", "tov", "otov", "orb", "ftr")
PARAMS = {"fitted_on_ncaab_2026_27": ["MLP ensemble weights", "Platt calibrator", "ridge heads", "sequence standardisation", "zone PCA"],
          "from_rules_interface": ["overtime-equivalent pace scaling"], "from_ncaab_data_geometry": ["shot zones: ESPN college court coordinates folded to the nearest basket (94 ft court)"],
          "borrowed_or_assumed": ["sequence length 5 and PCA 4 (from the NBA M3 design, not NBA-fit)", "MLP size 8 / alpha 1.0 (a priori)", "possession constant 0.475*FTA", "zone band edges (6/12/19/26 ft; 6/14 ft lateral: a priori)"]}
_FIT: dict = {}
_ZONES: dict = {}


def _zones(hist: C.Hist):
    from . import zones as Z
    key = hist.fingerprint()
    if key not in _ZONES:
        _ZONES[key] = Z.load_zones(hist.db, hist.season)
    return _ZONES[key]


PRIOR_KEYS = ("ortg10", "drtg10", "pace10", "efg10", "oefg10", "tov10", "otov10", "orb10", "ftr10")


def _seq(rows, prior=None):
    """Last SEQ games (oldest->newest) as (SEQ, len(GV)+1) with a venue flag; None if fewer than SEQ. LABELLED partial rule (prior given): missing older slots are
    filled with the cold-group prior game vector (venue 0.5) - never in the served path."""
    if len(rows) < SEQ:
        if prior is None:
            return None
        pad = np.array([[prior[k] for k in PRIOR_KEYS] + [0.5]] * (SEQ - len(rows)))
        have = np.array([[C.game_vec(g, s)[k] for k in GV] + [1.0 if s == "h" else 0.0] for (g, s) in rows]).reshape(-1, len(GV) + 1)
        return np.concatenate([pad, have])
    return np.array([[game_v[k] for k in GV] + [1.0 if s == "h" else 0.0] for (g, s) in rows[-SEQ:] for game_v in [C.game_vec(g, s)]])


def _zone_vec(hist, rows, team):
    """Offence and defence attempt-share vectors over the team's last <=10 games (PIT)."""
    z = _zones(hist)
    off, dfn = np.zeros(15), np.zeros(15)
    for (g, s) in rows[-10:]:
        d = z.get(g.gid) or {}
        opp = g.away if s == "h" else g.home
        if team in d:
            off += d[team]
        if opp in d:
            dfn += d[opp]
    return off / max(off.sum(), 1.0), dfn / max(dfn.sum(), 1.0)


def feat_fn(hist: C.Hist, home: str, away: str, date: dt.date, neutral: bool, cutoff_ns=None, partial: bool = False):
    rh, ra = hist.rows_before(home, date, cutoff_ns), hist.rows_before(away, date, cutoff_ns)
    prior = C.priors(hist, date, cutoff_ns)["cold"] if partial else None
    if partial and not prior:
        return None
    sh, sa = _seq(rh, prior), _seq(ra, prior)
    if sh is None or sa is None:
        return None
    zh, za = _zone_vec(hist, rh, home), _zone_vec(hist, ra, away)
    zv = lambda z, rows: np.r_[z[0], z[1]] if (z[0].sum() > 0 or not partial or len(rows) >= SEQ) else None      # a side with no shot data: PCA part = training mean
    modes = [("observed" if len(r) >= SEQ else ("padded" if len(r) else "prior")) for r in (rh, ra)]
    return {"seq_h": sh, "seq_a": sa, "zone_h": zv(zh, rh), "zone_a": zv(za, ra), "neutral": 1.0 if neutral else 0.0, "partial_modes": modes,
            "pace_est": 0.5 * (float(np.mean(sh[:, 2])) + float(np.mean(sa[:, 2])))}


FEATURES = tuple(f"{s}_{t}_{k}" for s in ("h", "a") for t in range(SEQ) for k in GV + ("venue",)) + tuple(f"pca{j}_{s}" for s in ("h", "a") for j in range(2 * N_PCA)) + ("neutral",)


class _Scaler:
    def __init__(self, T):
        S = np.concatenate([np.concatenate([x["seq_h"], x["seq_a"]]) for x in T["X"]])
        self.mu, self.sd = S.mean(0), S.std(0) + 1e-9
        Zs = np.array([np.r_[x["zone_h"][:15], x["zone_h"][15:]] for x in T["X"]] + [np.r_[x["zone_a"][:15], x["zone_a"][15:]] for x in T["X"]])
        self.zo_mu = Zs[:, :15].mean(0); self.zd_mu = Zs[:, 15:].mean(0)
        # PCA (SVD) on training offence / defence zone vectors, PIT: only rows of the training table
        u = np.linalg.svd(Zs[:, :15] - self.zo_mu, full_matrices=False); self.po = u[2][:N_PCA]
        u = np.linalg.svd(Zs[:, 15:] - self.zd_mu, full_matrices=False); self.pd = u[2][:N_PCA]
        P = np.concatenate([(Zs[:, :15] - self.zo_mu) @ self.po.T, (Zs[:, 15:] - self.zd_mu) @ self.pd.T], 1)
        self.p_sd = P.std(0) + 1e-9

    def vec(self, x):
        s = lambda q: ((q - self.mu) / self.sd).ravel()
        zp = lambda z: np.zeros(2 * N_PCA) if z is None else np.r_[(z[:15] - self.zo_mu) @ self.po.T, (z[15:] - self.zd_mu) @ self.pd.T] / self.p_sd
        return np.r_[s(x["seq_h"]), s(x["seq_a"]), zp(x["zone_h"]), zp(x["zone_a"]), x["neutral"]]


def design(T):
    """(Z_train, vec_fn) for baselines: the same standardised inputs the MLP ensemble sees."""
    sc = _Scaler(T)
    return np.array([sc.vec(x) for x in T["X"]]), (lambda x: sc.vec(x).reshape(1, -1))


def _mlp(seed):
    from sklearn.neural_network import MLPClassifier
    return MLPClassifier(hidden_layer_sizes=(8,), alpha=1.0, max_iter=400, random_state=seed, tol=1e-4)


def _ensemble(Z, y, n, seed):
    rng = np.random.RandomState(seed); out = []
    for j in range(n):
        idx = rng.randint(0, len(Z), len(Z))
        if len(set(y[idx])) < 2:
            continue
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            out.append(_mlp(seed + j).fit(Z[idx], y[idx]))
    return out


def _ens_p(ens, Z):
    return np.mean([m.predict_proba(Z)[:, 1] for m in ens], 0), np.array([m.predict_proba(Z)[:, 1] for m in ens])


def fit_bundle(T: dict, seed: int = 0) -> dict:
    from sklearn.linear_model import Ridge
    order = np.argsort(np.array([d.toordinal() for d in T["dates"]]), kind="stable")
    T = {k: ([v[i] for i in order] if isinstance(v, list) else v[order]) for k, v in T.items()}
    n = len(T["X"])
    if n < MIN_TRAIN:
        raise NotEligible(f"M3-NCAAB needs >= {MIN_TRAIN} training games with both teams at >= {SEQ} earlier games; have {n}")
    sc = _Scaler(T)
    Z = np.array([sc.vec(x) for x in T["X"]]); yw, ym, yt = T["y_win"], T["y_margin"], T["y_total"]
    edges = np.linspace(0, n, 6).astype(int)
    oof_p, oof_y, oof_m, oof_ym, oof_t, oof_yt = [], [], [], [], [], []
    for k in range(1, 5):
        tr, te = slice(0, edges[k]), slice(edges[k], edges[k + 1])
        if len(set(yw[tr])) < 2:
            continue
        ens = _ensemble(Z[tr], yw[tr], 3, seed)
        oof_p.append(_ens_p(ens, Z[te])[0]); oof_y.append(yw[te])
        oof_m.append(Ridge(alpha=100.0).fit(Z[tr], ym[tr]).predict(Z[te])); oof_ym.append(ym[te])
        oof_t.append(Ridge(alpha=100.0).fit(Z[tr], yt[tr]).predict(Z[te])); oof_yt.append(yt[te])
    oof_p, oof_y, oof_m, oof_ym, oof_t, oof_yt = map(np.concatenate, (oof_p, oof_y, oof_m, oof_ym, oof_t, oof_yt))
    if len(oof_p) < MIN_OOF:
        raise NotEligible(f"M3-NCAAB has {len(oof_p)} out-of-fold games for calibration, needs {MIN_OOF}")
    a, b = C.platt_fit(oof_p, oof_y)
    return {"scaler": sc, "ens": _ensemble(Z, yw, N_ENS, seed + 100), "rm": Ridge(alpha=100.0).fit(Z, ym), "rt": Ridge(alpha=100.0).fit(Z, yt), "platt": (a, b),
            "res_m": oof_ym - oof_m, "res_t": oof_yt - oof_t, "n_train": int(n), "n_oof": int(len(oof_p)), "base_rate": float(yw.mean())}


def predict_row(bundle: dict, x: dict) -> dict:
    z = bundle["scaler"].vec(x).reshape(1, -1)
    raw_m, per = _ens_p(bundle["ens"], z)
    a, b = bundle["platt"]
    p = float(C.platt_apply(raw_m, a, b)[0]); pe = C.platt_apply(per.ravel(), a, b)
    return {"p_home": p, "p_raw": float(raw_m[0]), "ens_sd": float(pe.std()), "margin": C.resid_dist(float(bundle["rm"].predict(z)[0]), bundle["res_m"]),
            "total": C.resid_dist(float(bundle["rt"].predict(z)[0]), bundle["res_t"]), "ens_p": pe.tolist()}


class M3Model:
    model_id = "M3"
    version = VERSION
    reads_availability = False       # no availability input: the NBA M3 had none either (see docs); a hook is ticketed
    uses_market = False
    status = "development"

    def __init__(self, hist_loader=None):
        self._hist_loader = hist_loader

    def predict(self, inputs: GameInputs) -> Forecast:
        hist = C.history_for(inputs, self._hist_loader)
        if inputs.cutoff > inputs.tip:
            raise NotEligible("cutoff after tip: not a pregame forecast")
        date = dt.date.fromisoformat(inputs.date_et); cutoff_ns = int(inputs.cutoff.timestamp() * 1e9)
        x = feat_fn(hist, inputs.home, inputs.away, date, inputs.neutral, cutoff_ns)
        rule = None
        if x is None:
            rule = C.partial_rule(Path(__file__).parent)
            if rule is None:
                raise Unavailable(f"COLD_START: a team has < {SEQ} earlier 2026-27 games and no measured partial-history rule is enabled")
            try:
                x = feat_fn(hist, inputs.home, inputs.away, date, inputs.neutral, cutoff_ns, partial=True)
            except KeyError:
                x = None
            if x is None:
                raise Unavailable("COLD_START: no prior available for the partial-history rule (too little 2026-27 history)")
        key = (hist.fingerprint(), inputs.date_et, VERSION)
        if key not in _FIT:
            _FIT[key] = fit_bundle(C.training_table(hist, date, feat_fn, cutoff_ns), seed=0)
            if len(_FIT) > 6:
                _FIT.pop(next(iter(_FIT)))
        b = _FIT[key]; r = predict_row(b, x); gate = C.season_gate(hist)
        if rule is not None:
            r["margin"], r["total"] = C.inflate(r["margin"], rule["margin_inflation"]), C.inflate(r["total"], rule["total_inflation"])
        return Forecast(
            model_id="M3", model_version=VERSION, p_home=r["p_home"], margin=r["margin"], total=r["total"], p_ot=None,
            extras={"p_raw_uncalibrated": r["p_raw"], "n_train": b["n_train"], "n_oof_calibration": b["n_oof"], "platt": list(b["platt"]), "architecture": "reduced", "pace": x["pace_est"], "matchup": MU.snapshot(hist, inputs.home, inputs.away, date, cutoff_ns), "partial_history": rule is not None, "live_prior": C.live_prior(r["p_home"], r["margin"], r["total"], x["pace_est"], None),
                    "substitutions": ["LSTM->MLP", "dropout-MC->bootstrap MLP ensemble", "CNN heatmap->PCA of 15 zone shares", "margin/total heads = ridge"]},
            uncertainty={"model_ensemble_sd_p_home": r["ens_sd"], "model_ensemble_n": len(r["ens_p"]), "predictive_margin": "empirical out-of-fold residual quantiles",
                         "predictive_total": "empirical out-of-fold residual quantiles", "note": "ensemble spread is instability, not a validated interval"},
            provenance={**C.training_provenance(hist, inputs.date_et, {"parameters": PARAMS}), "train_through_exclusive_et": inputs.date_et, "cutoff_utc": inputs.cutoff.isoformat(), "data_fingerprint": hist.fingerprint(), "season": gate["season"],
                        "season_gate": gate["status"], "sequence_length": SEQ, "code_sha": C.code_fingerprint(__file__),
                        "labels": {"status": "experimental", "out_of_sample": False, "architecture": "reduced (not the paper's LSTM+CNN)",
                                   "evidence": "walk-forward dev eval only (docs/models/M3.md)",
                                   **({"partial_history": {"modes": x["partial_modes"], "rule": rule["rule"], "margin_inflation": rule["margin_inflation"], "total_inflation": rule["total_inflation"],
                                                           "measured_on": rule["measured_on"]}} if rule is not None else {})}},
            not_modelled=["players/lineups/injuries (no input)", "in-game state", "market prices", "CNN shot-map embedding", "LSTM sequence dynamics", "opponent-schedule strength"])
