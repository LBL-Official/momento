"""Model mechanics on synthetic data: coherence (probabilities sum to one), shrinkage behaviour, calibration metrics."""
from __future__ import annotations

import numpy as np

from stryke.models import data as D
from stryke.models.fitlib import brier, log_loss, logistic_ridge, reliability, sigmoid, softmax


def test_fitlib_basics():
    rng = np.random.default_rng(2)
    X = np.column_stack([np.ones(2000), rng.normal(size=2000)])
    y = (rng.random(2000) < sigmoid(0.3 + 1.5 * X[:, 1])).astype(float)
    b = logistic_ridge(X, y, lam=0.01)
    assert abs(b[1] - 1.5) < 0.25
    p = sigmoid(X @ b)
    assert log_loss(p, y) < log_loss(np.full(2000, y.mean()), y)
    assert brier(p, y) < 0.25
    assert abs(softmax(np.array([[1.0, 2.0, 3.0]]))[0].sum() - 1) < 1e-12
    assert reliability(p, y)
