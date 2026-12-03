"""Small ridge-logistic fit (IRLS) -- numpy only."""
from __future__ import annotations
import numpy as np


def sigmoid(z):
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


def fit(X, y, w=None, l2=1.0, iters=50, penalise_intercept=False):
    X = np.column_stack([np.ones(len(X)), X])
    w = np.ones(len(y)) if w is None else w
    beta = np.zeros(X.shape[1])
    pen = np.full(X.shape[1], l2)
    if not penalise_intercept:
        pen[0] = 0.0
    for _ in range(iters):
        p = sigmoid(X @ beta)
        W = w * p * (1 - p) + 1e-9
        g = X.T @ (w * (p - y)) + pen * beta
        H = (X * W[:, None]).T @ X + np.diag(pen)
        step = np.linalg.solve(H, g)
        beta -= step
        if np.abs(step).max() < 1e-8:
            break
    return beta[0], beta[1:]


def logloss(p, y):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())
