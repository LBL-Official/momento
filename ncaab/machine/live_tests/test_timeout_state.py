import sys, pathlib
ROOT = pathlib.Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
import numpy as np, pandas as pd
from ldirect import timeout_state as T
from lcommon import site_export as SE


def synth(n=300, seed=1, dev=True):
    r = np.random.default_rng(seed)
    pt, pm, pace = 145 + 8 * r.standard_normal(n), 3 * r.standard_normal(n), 70 + 3 * r.standard_normal(n)
    pos = (pace / 2)[:, None] + 2 * r.standard_normal((n, 2))
    t = np.clip(250 + 30 * r.standard_normal(n), 100, 600)
    rate = (pace / 2) / 1200 * 2.0
    q = np.rint((t * rate / 2)[:, None] + r.standard_normal((n, 2)))
    y = np.maximum(np.rint(q * 1.05 + r.standard_normal((n, 2)) * 2), 0)
    return pd.DataFrame({"game_id": [str(i) for i in range(n)], "date": "2026-11-05", "t": t, "y_h": y[:, 0], "y_a": y[:, 1], "f_h": r.poisson(1.8, n).astype(float), "f_a": r.poisson(2.0, n).astype(float),
                         "q_h": q[:, 0], "q_a": q[:, 1], "pts_h": np.rint(pt / 4 + pm / 2), "pts_a": np.rint(pt / 4 - pm / 2), "poss_h": pos[:, 0].round(), "poss_a": pos[:, 1].round(),
                         "tf_h": r.poisson(7, n).astype(float), "tf_a": r.poisson(8.5, n).astype(float), "prior_total": pt, "prior_margin": pm, "prior_pace": pace})


def test_fit_sample_and_pit():
    P = synth()
    m = T.TimeoutState.fit(P, beta_pace=0.17, beta_ppp=0.0)
    d = m.sample(P.iloc[0].to_dict(), 500, 3)
    assert all(len(d[k]) == 500 for k in ("t", "y_h", "y_a", "f_h", "f_a"))
    assert (d["y_h"] >= 0).all() and (d["f_h"] >= 0).all() and (d["t"] >= 15).all() and (d["y_h"] == np.rint(d["y_h"])).all()
    d2 = m.sample(P.iloc[0].to_dict(), 500, 3)
    assert all((d[k] == d2[k]).all() for k in d)           # same seed -> identical
    s, per = T.score_model(m, P.iloc[:100], 300)
    assert 0.3 < s["t"]["cover90"] <= 1.0 and sum(s["y_h"]["pit_hist"]) == 100


def test_persistence_moves_mean_the_right_way():
    P = synth()
    m = T.TimeoutState.fit(P, beta_pace=0.48, beta_ppp=0.0, clock_cond=False)
    base = P.iloc[0].to_dict()
    fast = dict(base, poss_h=base["poss_h"] + 6, poss_a=base["poss_a"] + 6)
    zb, zf = m._z(T.ht_features(base)), m._z(T.ht_features(fast))
    assert zf[0][0] > zb[0][0] and zf[1][0] > zb[1][0]
    m0 = T.TimeoutState.fit(P, beta_pace=0.0, beta_ppp=0.0, clock_cond=False)
    assert abs(m0._z(T.ht_features(fast))[0][0] - m0._z(T.ht_features(base))[0][0]) < 1e-9


def test_no_dev_leak_in_fit_and_l1_increments():
    P = synth()
    m = T.TimeoutState.fit(P)
    assert m.meta["train_through"] == "2026-11-05"
    grid = np.full((4, 60, 2), -1, np.int16)
    grid[:, 40, 0], grid[:, 41, 0], grid[:, 40, 1], grid[:, 41, 1] = 40, 46, 30, 33          # 1200 s = index 40
    f = T.l1_grid_increments(grid, 30, 28)
    ih, ia = f(np.full(4, 15.0))
    assert np.allclose(ih, 40 + 0.5 * 6 - 30) and np.allclose(ia, 30 + 1.5 - 28)


def test_site_block_fields():
    d = {k: np.arange(50.0) for k in ("t", "y_h", "y_a", "f_h", "f_a")}
    b = SE.timeout_state_block(d, {"t": 10, "y_h": 5, "y_a": 5, "f_h": 1, "f_a": None}, "test")
    assert set(b["fields"]) == set(SE.TIMEOUT_FIELDS) and b["labels"]["status"] == "EXPERIMENTAL" and b["labels"]["checkpoint"] == "first_2h_media_timeout"
    assert b["fields"]["team_fouls_away"]["observed"] is None and b["fields"]["elapsed_into_2h_s"]["in_90"] is True
    assert SE.timeout_state_block(d, None, "t")["labels"]["observed_available"] is False
