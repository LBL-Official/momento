from stryke.metrics import formulas as f


def test_ts_and_efg():
    assert abs(f.ts_pct(30, 20, 10) - 30 / (2 * (20 + 4.4))) < 1e-12
    assert abs(f.efg_pct(10, 4, 20) - 0.6) < 1e-12
    assert f.ts_pct(0, 0, 0) is None
    assert f.efg_pct(0, 0, 0) is None


def test_usage_and_tov():
    assert abs(f.usg_pct(10, 5, 2, 40, 20, 8) - (10 + 2.2 + 2) / (40 + 8.8 + 8)) < 1e-12
    assert f.usg_pct(10, 5, 2, 0, 0, 0) is None
    assert abs(f.tov_pct(3, 10, 5) - 3 / (10 + 2.2 + 3)) < 1e-12
    assert f.tov_pct(0, 0, 0) is None


def test_zero_denominators_are_unavailable_not_zero():
    assert f.per_min(5, 0) is None
    assert f.per_poss(5, 0) is None
    assert f.rating(10, 0) is None
    assert f.ast_pct(5, 3, 3) is None   # teammates made zero
    assert f.fg_pct(0, 0) is None
    assert f.div(None, 5) is None


def test_rates_scale():
    assert abs(f.per_poss(50, 100, 75) - 37.5) < 1e-12
    assert abs(f.pace(100, 48) - 100) < 1e-12
