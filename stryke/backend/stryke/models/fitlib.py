"""Small numpy optimizers for penalized likelihoods (no scipy / sklearn dependency)."""
from __future__ import annotations

import numpy as np


def softmax(z: np.ndarray, axis: int = -1) -> np.ndarray:
    z = z - z.max(axis=axis, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=axis, keepdims=True)


def sigmoid(z: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


def adam(grad_fn, params: dict[str, np.ndarray], steps: int = 300, lr: float = 0.05, tol: float = 1e-6) -> dict[str, np.ndarray]:
    """Adam on a dict of arrays. grad_fn(params) -> (loss, grads dict)."""
    m = {k: np.zeros_like(v) for k, v in params.items()}
    v = {k: np.zeros_like(x) for k, x in params.items()}
    b1, b2, eps = 0.9, 0.999, 1e-8
    last = None
    for t in range(1, steps + 1):
        loss, g = grad_fn(params)
        for k in params:
            m[k] = b1 * m[k] + (1 - b1) * g[k]
            v[k] = b2 * v[k] + (1 - b2) * g[k] ** 2
            mh = m[k] / (1 - b1 ** t)
            vh = v[k] / (1 - b2 ** t)
            params[k] = params[k] - lr * mh / (np.sqrt(vh) + eps)
        if last is not None and abs(last - loss) < tol * max(1.0, abs(loss)):
            break
        last = loss
    return params


def logistic_ridge(X: np.ndarray, y: np.ndarray, lam: float = 1.0, offset: np.ndarray | None = None, steps: int = 60, w: np.ndarray | None = None) -> np.ndarray:
    """Penalized logistic regression by Newton / IRLS with an optional fixed offset. Intercept is column 0 (unpenalized)."""
    n, d = X.shape
    beta = np.zeros(d)
    off = np.zeros(n) if offset is None else offset
    w = np.ones(n) if w is None else w
    pen = np.full(d, lam)
    pen[0] = 0.0
    for _ in range(steps):
        p = sigmoid(X @ beta + off)
        g = X.T @ (w * (p - y)) + pen * beta
        W = w * p * (1 - p) + 1e-9
        H = (X * W[:, None]).T @ X + np.diag(pen)
        step = np.linalg.solve(H, g)
        beta_new = beta - step
        if np.max(np.abs(beta_new - beta)) < 1e-7:
            beta = beta_new
            break
        beta = beta_new
    return beta


def log_loss(p: np.ndarray, y: np.ndarray) -> float:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())


def brier(p: np.ndarray, y: np.ndarray) -> float:
    return float(((p - y) ** 2).mean())


def reliability(p: np.ndarray, y: np.ndarray, bins: int = 10) -> list[dict]:
    edges = np.linspace(0, 1, bins + 1)
    out = []
    for i in range(bins):
        m = (p >= edges[i]) & (p < edges[i + 1] if i < bins - 1 else p <= edges[i + 1])
        if m.sum() == 0:
            continue
        out.append({"lo": float(edges[i]), "hi": float(edges[i + 1]), "n": int(m.sum()), "pred": float(p[m].mean()), "obs": float(y[m].mean())})
    return out


def multi_log_loss(P: np.ndarray, y: np.ndarray) -> float:
    p = np.clip(P[np.arange(len(y)), y], 1e-9, 1)
    return float(-np.log(p).mean())
