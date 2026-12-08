import numpy as np, pandas as pd
from ldirect import model as M


def rows(n=600, beta=0.3, seed=0):
    rng = np.random.default_rng(seed)
    pt = rng.normal(140, 8, n); pm = rng.normal(0, 5, n)
    el = np.full(n, 1200.0); rem = 1200.0
    tot = pt / 2 + rng.normal(0, 8, n)
    mar = pm / 2 + rng.normal(0, 5, n)
    rt = pt / 2 + beta * (tot - pt / 2) + rng.normal(0, 3, n)
    rm = pm / 2 + beta * (mar - pm / 2) + rng.normal(0, 3, n)
    return pd.DataFrame({"game_id": np.arange(n).astype(str), "date": "2026-11-01", "elapsed_s": el, "rem_s": rem, "total": tot, "margin": mar, "prior_total": pt, "prior_margin": pm,
                         "home_rem": (rt + rm) / 2, "away_rem": (rt - rm) / 2, "reg_tied": False, "ot_home": 0, "ot_away": 0})


def test_recovers_persistence_and_prior_only_is_prior():
    d = rows()
    m = M.HalfPersist.fit(d)
    assert abs(m.coef["b_total"] - 0.3) < 0.08 and abs(m.coef["b_margin"] - 0.3) < 0.08
    po = M.PriorOnly.fit(d)
    mh, ma = po.mean(d)
    assert np.allclose(mh + ma, d.prior_total * d.rem_s / 2400.0)
    mh, ma = m.mean(d)
    assert np.isfinite(mh).all() and np.isfinite(ma).all()


def test_existing_variants_untouched():
    assert M.FEATS["FULL"][0] == "rem_s" and set(M.FEATS) == {"FULL", "PRIOR_SCORE", "SCORE_ONLY"}
