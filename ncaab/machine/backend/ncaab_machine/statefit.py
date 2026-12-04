"""Fit of the V1.2 state-class constants from 2026-27 PBP possessions (possessions.parse_game `poss_ext`): per-class ft_trip / turnover logit offsets
(relative to the all-possession rate, shrunk n/(n+K)) and per-class duration quantiles (clipped at the shot clock). Classes: model.state_class.
`shift_ft` / `shift_tov` (global logit shifts so a league-only simulation reproduces the observed rates) are added by tools/v1/fit_state.py:
the kernel generates its own foul states, so offsets alone would not reproduce league rates."""
from __future__ import annotations

import numpy as np

from .model import STATE_CLASSES, STATE_CLASSES_V2, state_class, state_class_v2

SHRINK_K = 200.0
MIN_DUR_N = 300


def _logit(p):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return float(np.log(p / (1 - p)))


def fit_state(ext: list[dict], shot_clock_s: float = 30.0, scheme: str = "v1") -> dict:
    if scheme == "v2":
        return fit_state_v2(ext, shot_clock_s)
    cls = state_class(np.array([e["def_fouls"] for e in ext]), np.array([e["start_clock"] for e in ext]), np.array([e["period"] for e in ext]))
    out_ = np.array([e["outcome"] for e in ext]); dur = np.clip(np.array([e["dur"] for e in ext], float), 0, shot_clock_s)
    ft_all, tov_all = float((out_ == "ft_trip").mean()), float((out_ == "turnover").mean())
    d_ft, d_tov, n = [], [], []
    dq = {o: [] for o in ("fga", "ft_trip", "turnover")}
    for c in range(STATE_CLASSES):
        m = cls == c
        nc = int(m.sum()); n.append(nc)
        w = nc / (nc + SHRINK_K)
        d_ft.append(w * (_logit((out_ == "ft_trip")[m].mean()) - _logit(ft_all)) if nc else 0.0)
        d_tov.append(w * (_logit((out_ == "turnover")[m].mean()) - _logit(tov_all)) if nc else 0.0)
        for o in dq:
            mo = m & (out_ == o)
            use = mo if mo.sum() >= MIN_DUR_N else (out_ == o)           # sparse class -> pooled quantiles of that outcome
            dq[o].append([float(v) for v in np.quantile(dur[use], [0.10, 0.25, 0.50, 0.75, 0.90])])
    return {"classes": "2*bucket(def team fouls: 0-6 / 7-9 / 10+) + late(<240 s of a half, or OT)", "delta_ft": d_ft, "delta_tov": d_tov,
            "duration_q": dq, "n_per_class": n, "rate_all": {"ft_trip": ft_all, "turnover": tov_all}, "shift_ft": 0.0, "shift_tov": 0.0}


def fit_state_v2(ext: list[dict], shot_clock_s: float = 30.0, k_ft: float = 150.0) -> dict:
    """V1.3 (15 classes: foul bucket x phase / endgame-by-lead): ft_trip and turnover offsets, per-class duration quantiles, and per-class FREE-THROW %
    offsets (logit, shrunk toward the pooled FT% with k_ft pseudo-attempts) from the FTs of each trip."""
    C = STATE_CLASSES_V2
    cls = state_class_v2(np.array([e["def_fouls"] for e in ext]), np.array([e["start_clock"] for e in ext]), np.array([e["period"] for e in ext]),
                         np.array([e["margin_off"] for e in ext]))
    out_ = np.array([e["outcome"] for e in ext]); dur = np.clip(np.array([e["dur"] for e in ext], float), 0, shot_clock_s)
    fta = np.array([e.get("fta", 0) for e in ext], float); ftm = np.array([e.get("ftm", 0) for e in ext], float)
    ft_all, tov_all = float((out_ == "ft_trip").mean()), float((out_ == "turnover").mean())
    ftp_all = float(ftm.sum() / max(fta.sum(), 1))
    d_ft, d_tov, d_ftp, n = [], [], [], []
    dq = {o: [] for o in ("fga", "ft_trip", "turnover")}
    for c in range(C):
        m = cls == c
        nc = int(m.sum()); n.append(nc); w = nc / (nc + SHRINK_K)
        d_ft.append(w * (_logit((out_ == "ft_trip")[m].mean()) - _logit(ft_all)) if nc else 0.0)
        d_tov.append(w * (_logit((out_ == "turnover")[m].mean()) - _logit(tov_all)) if nc else 0.0)
        fa, fm = fta[m].sum(), ftm[m].sum()
        d_ftp.append(float((fa / (fa + k_ft)) * (_logit((fm + 1e-9) / max(fa, 1)) - _logit(ftp_all))) if fa > 0 else 0.0)
        for o in dq:
            mo = m & (out_ == o)
            use = mo if mo.sum() >= MIN_DUR_N else (out_ == o)
            dq[o].append([float(v) for v in np.quantile(dur[use], [0.10, 0.25, 0.50, 0.75, 0.90])])
    return {"scheme": "v2", "classes": "5*bucket(def team fouls 0-6/7-9/10+) + {0 >4:00, 1 last 4:00, 2 endgame(<60s H2/OT) offence leads 1-8, 3 endgame trails 1-8 or tied, 4 endgame |margin|>8}",
            "delta_ft": d_ft, "delta_tov": d_tov, "ftp_adj": d_ftp, "duration_q": dq, "n_per_class": n,
            "rate_all": {"ft_trip": ft_all, "turnover": tov_all, "ftp": ftp_all}, "shift_ft": 0.0, "shift_tov": 0.0, "shift_make": 0.0}
