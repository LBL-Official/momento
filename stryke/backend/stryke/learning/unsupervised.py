"""Unsupervised discovery: player offensive archetypes from standardized feature vectors (PCA + k-means, numpy only).
Used as (a) an inspectable description and (b) a candidate prior for players with little data: a player's archetype
mean zone distribution can replace the league prior in the selection model. Whether (b) helps is decided on the
chronological holdout by the supervisor (feature retained only if it improves the score). Clustering is never a
prediction of outcomes."""
from __future__ import annotations

import numpy as np

from ..metrics.scope import Scope
from ..models import data as D
from ..store import db

FEATS = ["usg", "fga_per_ue", "tov_per_ue", "ft_per_ue", "ast_min", "fg3ar", "fg3", "rim_share", "oreb_rate"]


def player_matrix(scope: Scope, min_min: float = 150.0) -> tuple[np.ndarray, list[int], list[str], np.ndarray]:
    from ..models.features import PlayerBaselines
    base = PlayerBaselines().fit(scope)
    gw, gp = scope.game_where("g")
    zones = db.q(f"SELECT s.pid, s.zone, count(*) n FROM shots s JOIN games g USING (gid) WHERE {gw} GROUP BY 1,2", gp)
    zc: dict[int, np.ndarray] = {}
    for r in zones:
        zc.setdefault(r["pid"], np.zeros(6))[D.ZIDX[r["zone"]]] += r["n"]
    pids, X, names = [], [], []
    nm = {r["pid"]: r["name_i"] for r in db.q("SELECT pid, any_value(name_i) AS name_i FROM player_game GROUP BY 1")}
    for pid, b in base.p.items():
        if b["min"] < min_min:
            continue
        z = zc.get(pid, np.zeros(6))
        zs = (z + 1) / (z.sum() + 6)
        X.append([b[k] for k in FEATS] + list(zs))
        pids.append(pid)
        names.append(nm.get(pid, str(pid)))
    X = np.array(X, float)
    return X, pids, names, np.array([zc.get(p, np.zeros(6)) for p in pids])


def pca(X: np.ndarray, k: int = 4):
    mu, sd = X.mean(0), X.std(0) + 1e-9
    Z = (X - mu) / sd
    U, S, Vt = np.linalg.svd(Z, full_matrices=False)
    comps = Vt[:k]
    scores = Z @ comps.T
    var = (S ** 2) / (S ** 2).sum()
    return scores, comps, var[:k], mu, sd


def kmeans(Z: np.ndarray, k: int, seed: int = 0, iters: int = 60):
    rng = np.random.default_rng(seed)
    C = Z[rng.choice(len(Z), k, replace=False)]
    for _ in range(iters):
        d = ((Z[:, None, :] - C[None, :, :]) ** 2).sum(-1)
        lab = d.argmin(1)
        newC = np.array([Z[lab == j].mean(0) if (lab == j).any() else C[j] for j in range(k)])
        if np.allclose(newC, C):
            break
        C = newC
    d = ((Z[:, None, :] - C[None, :, :]) ** 2).sum(-1)
    lab = d.argmin(1)
    inertia = float(d[np.arange(len(Z)), lab].sum())
    return lab, C, inertia


def archetypes(scope: Scope, k_range=(4, 5, 6, 7, 8), seed: int = 0) -> dict:
    X, pids, names, zc = player_matrix(scope)
    if len(pids) < 30:
        return {"n_players": len(pids), "note": "too few players"}
    scores, comps, var, mu, sd = pca(X, k=4)
    best = None
    for k in k_range:
        lab, C, inertia = kmeans(scores, k, seed)
        # simple penalized criterion (inertia + k * dims * log n): favours parsimony
        crit = inertia + k * scores.shape[1] * np.log(len(pids)) * scores.var(0).mean()
        if best is None or crit < best[0]:
            best = (crit, k, lab, C)
    crit, k, lab, C = best
    clusters = []
    for j in range(k):
        m = lab == j
        zsum = zc[m].sum(0)
        clusters.append({"id": j, "n": int(m.sum()), "members": [names[i] for i in np.where(m)[0][:12]], "feature_means": {f: float(X[m, i].mean()) for i, f in enumerate(FEATS)},
                         "zone_mix": {z: float(v) for z, v in zip(D.ZONES, (zsum + 1) / (zsum.sum() + 6))}, "label": _label(X[m].mean(0))})
    return {"n_players": len(pids), "k": k, "explained_variance": [float(v) for v in var], "clusters": clusters,
            "assignments": {str(p): int(l) for p, l in zip(pids, lab)}, "features": FEATS + [f"zone_{z}" for z in D.ZONES]}


def _label(v: np.ndarray) -> str:
    usg, fga, tov, ft, ast, fg3ar, fg3, rim, oreb = v[:9]
    parts = []
    parts.append("high-usage" if usg > 0.24 else "low-usage" if usg < 0.16 else "mid-usage")
    parts.append("playmaker" if ast > 0.15 else "")
    parts.append("rim" if rim > 0.38 else "three-heavy" if fg3ar > 0.5 else "balanced")
    parts.append("glass" if oreb > 0.08 else "")
    return " ".join(p for p in parts if p)
