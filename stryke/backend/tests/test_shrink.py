import numpy as np

from stryke.metrics.shrink import beta_cdf, beta_ppf, estimate_kappa, shrink
from stryke.models.zones import rate_zone


def test_shrink_moves_toward_prior_with_small_n():
    s = shrink(5, 6, 0.38, 120.0)
    assert s["observed"] > 0.8
    assert 0.38 < s["posterior"] < 0.45
    assert 0 < s["weight"] < 0.05
    assert s["lo"] < s["posterior"] < s["hi"]


def test_shrink_large_n_follows_data():
    s = shrink(200, 400, 0.38, 120.0)
    assert abs(s["posterior"] - 0.5) < 0.03
    assert s["weight"] > 0.75


def test_beta_quantiles_monotone():
    assert beta_ppf(0.05, 10, 10) < beta_ppf(0.5, 10, 10) < beta_ppf(0.95, 10, 10)
    assert abs(beta_cdf(0.5, 10, 10) - 0.5) < 1e-6


def test_kappa_bounds():
    rng = np.random.default_rng(1)
    n = rng.integers(20, 200, size=300)
    p = rng.beta(40, 60, size=300)
    k = rng.binomial(n, p)
    kap = estimate_kappa(k, n)
    assert 20 <= kap <= 5000
    assert 50 <= kap <= 400   # true prior strength is 100


def test_hot_zone_insufficient_below_min_n():
    r = rate_zone(5, 5, 0.9, 0.38, 120.0, 3)
    assert r["rating"] == "INSUFFICIENT"
    r = rate_zone(60, 35, 0.52, 0.38, 120.0, 3)
    assert r["rating"] in ("HOT", "LETHAL")
    r = rate_zone(60, 10, 0.25, 0.38, 120.0, 3)
    assert r["rating"] == "COLD"
