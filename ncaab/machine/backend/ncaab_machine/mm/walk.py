"""Chronological helpers shared by the classifier family: walk-forward scoring and cross-fitted (expanding-window) out-of-fold predictions."""
from __future__ import annotations

import numpy as np

from . import stats as S


def walk_forward(rows: list[dict], test_dates: list[str], fit, step: int = 1, min_train: int = 150):
    """rows: dicts with date, gid, x (np.ndarray), y. For each test date refit (every `step` dates) on rows dated strictly before it.
    fit(train_rows) -> object with .predict(X) -> dict(arrays). Returns {gid: {key: value}} and the list of train_through dates used."""
    out, used, model, k = {}, [], None, 0
    failed: list = []
    for d in test_dates:
        te = [r for r in rows if r["date"] == d]
        if not te:
            continue
        if model is None or k % step == 0:
            tr = [r for r in rows if r["date"] < d]
            if len(tr) < min_train:
                k += 1
                continue
            try:
                model = fit(tr)
            except ValueError as e:                      # not enough rows for this model yet: AWAITING_DATA, never a placeholder
                failed.append((d, str(e)[:120])); k += 1
                continue
            used.append((d, len(tr)))
        k += 1
        X = np.array([r["x"] for r in te])
        P = model.predict(X)
        for i, r in enumerate(te):
            out[r["gid"]] = {key: (float(v[i]) if np.ndim(v) else float(v)) for key, v in P.items()}
    walk_forward.failed = failed
    return out, used


def oof_blocks(n: int, min_train: int, block: int):
    """Expanding-window folds over n chronologically ordered rows: [(train_idx, test_idx), ...]. The first `min_train` rows are never predicted."""
    folds, s = [], min_train
    while s < n:
        e = min(n, s + block)
        folds.append((np.arange(0, s), np.arange(s, e)))
        s = e
    return folds


def crossfit_platt(rows: list[dict], fit_p, min_train: int, block: int, fallback_identity_below: int = 80):
    """OOF raw probabilities by expanding window (rows ordered by date), then Platt on them. fit_p(train_rows)->callable(X)->p.
    Returns (a, b, n_oof, status). Identity (a=1,b=0) with status 'IDENTITY_TOO_FEW_OOF' when fewer than `fallback_identity_below` OOF rows exist."""
    rs = sorted(rows, key=lambda r: (r["date"], r["gid"]))
    folds = oof_blocks(len(rs), min_train, block)
    p, y = [], []
    for tr, te in folds:
        f = fit_p([rs[i] for i in tr])
        p.extend(list(f(np.array([rs[i]["x"] for i in te])))); y.extend([rs[i]["y"] for i in te])
    if len(y) < fallback_identity_below or len(set(y)) < 2:
        return 1.0, 0.0, len(y), "IDENTITY_TOO_FEW_OOF"
    a, b = S.platt_fit(np.array(p), np.array(y))
    return a, b, len(y), "FITTED_ON_OOF_2026_27"
