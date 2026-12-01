"""Tests for the deep-ITM study: fill model and Normal-model calibration. Run: python deep_itm_v1/tests/test_deep.py  (or pytest)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "code"))
import numpy as np, pandas as pd
import deep_model as M
from deep_common import fill_info

def prints(rows): a = np.array(rows, float); return (a[:, 0], a[:, 1], a[:, 2])   # (time s, NO price c, qty)
def test_strict_needs_a_sweep_optimistic_does_not():
    tr = prints([(10, 80, 50), (20, 79, 30)])               # a print AT 80 then one strictly BELOW 80, our bid 80
    fi = fill_info(tr, 0.0, 80.0, 300.0)
    assert fi["t_o"] == 10 and fi["q300_o"] == 80          # at-or-through fills us from the first print, partial volume adds up
    assert fi["t_s"] == 20 and fi["q300_s"] == 30          # strictly through only from the second print
def test_latency_and_horizon():
    tr = prints([(0.5, 70, 100), (301, 70, 100)]); fi = fill_info(tr, 0.0, 80.0, 400.0)
    assert fi["q300_o"] == 0 and fi["qend_o"] == 100       # print inside the 1 s latency is ignored; print after 300 s counts only to the end
    assert np.isnan(fill_info(tr, 0.0, 60.0, 400.0)["t_o"])  # nothing trades at or below 60
def test_price_improvement_changes_fill():
    tr = prints([(5, 80, 40)]); a = fill_info(tr, 0.0, 80.0, 300.0); b = fill_info(tr, 0.0, 81.0, 300.0)
    assert a["q300_s"] == 0 and a["q300_o"] == 40           # at 80: only optimistic
    assert b["q300_s"] == 40                                 # bid+1 = 81 is swept by a print at 80
def test_normal_model_recovers_sigma_and_is_calibrated():
    rng = np.random.default_rng(0); n = 4000; left = 12.0
    gw = pd.DataFrame(dict(espn_id=np.arange(n).astype(str), window="2H12", date="2026-11-10", S=rng.normal(95, 10, n), left0=left, e0=40 - left, margin=np.abs(rng.normal(0, 9, n)), H1=rng.normal(70, 8, n), I0=130.0, pre_total=rng.normal(148, 8, n)))
    mu_true = 3.2 * left + 0.1 * (gw.pre_total - 148); sig = 8.0; gw["final_total"] = gw.S + mu_true + rng.normal(0, sig, n)
    models = M.fit(gw.iloc[:2000]); assert abs(models["2H12"]["sigma"] - sig) < 0.5
    te = gw.iloc[2000:].reset_index(drop=True); P = M.predict(models, te); K = (te.S + P.mu + 4.0).round() + 0.5            # strikes 4 points above the model mean
    p = M.p_under(K, te.S, P.mu, P.sigma); y = (te.final_total <= K).astype(float); assert abs(p.mean() - y.mean()) < 0.03        # calibrated on normal data
    pe = M.p_under(K, te.S, P.mu, P.sigma, models, "2H12", empirical=True); assert abs(pe.mean() - y.mean()) < 0.03
    assert M.normality(models).excess_kurtosis.abs().iloc[0] < 0.5
def test_normality_flags_heavy_right_tail():
    rng = np.random.default_rng(1); n = 3000; left = 3.0
    gw = pd.DataFrame(dict(espn_id=np.arange(n).astype(str), window="2H3", date="2026-11-10", S=rng.normal(130, 10, n), left0=left, e0=40 - left, margin=np.abs(rng.normal(0, 9, n)), H1=rng.normal(70, 8, n), I0=135.0, pre_total=rng.normal(148, 8, n)))
    gw["final_total"] = gw.S + 6 + rng.normal(0, 3, n) + rng.exponential(4, n) * (rng.random(n) < 0.15)     # fouling / OT style right tail
    N = M.normality(M.fit(gw)); assert N.excess_kurtosis.iloc[0] > 1.0
if __name__ == "__main__":
    for k, v in list(globals().items()):
        if k.startswith("test_"): v(); print("ok", k)
