"""Normal model of the remaining regulation+OT points for the deep-ITM rule (SPEC.md). Parameter-free apart from the DEV ridge fit and the DEV residual sd per window; re-runnable unchanged on any later sample.
gw frame columns: window, S, left0, e0, margin, H1, I0, pre_total, final_total."""
import math
import numpy as np, pandas as pd
FEATS = ["S", "left0", "pace", "pre_total", "m_abs", "m_gt10", "m_gt15", "H1"]
LAM = 3.0; MIN_ROWS = 40

def norm_cdf(x): return 0.5 * (1.0 + np.vectorize(math.erf)(np.asarray(x, float) / math.sqrt(2.0)))
def features(gw, pre_mean):
    X = pd.DataFrame(index=gw.index); X["S"] = gw.S; X["left0"] = gw.left0; X["pace"] = gw.S / gw.e0; X["pre_total"] = gw.pre_total.fillna(pre_mean)
    X["m_abs"] = gw.margin; X["m_gt10"] = np.maximum(gw.margin - 10, 0); X["m_gt15"] = np.maximum(gw.margin - 15, 0); X["H1"] = gw.H1.fillna(0.0); return X
class Ridge:
    def fit(s, X, y, lam=LAM):
        s.mu, s.sd = X.mean(), X.std().replace(0, 1.0); Z = np.c_[np.ones(len(X)), ((X - s.mu) / s.sd).values]; R = lam * np.eye(Z.shape[1]); R[0, 0] = 0; s.b = np.linalg.solve(Z.T @ Z + R, Z.T @ y.values); return s
    def predict(s, X): return np.c_[np.ones(len(X)), ((X - s.mu) / s.sd).values] @ s.b
def gw_frame(df):
    return df.drop_duplicates(["espn_id", "window"])[["espn_id", "window", "date", "S", "left0", "e0", "margin", "H1", "I0", "pre_total", "final_total"]].reset_index(drop=True)
def fit(gw_dev):
    pre_mean = float(gw_dev.pre_total.mean()); models = {"pre_mean": pre_mean}
    for w, g in gw_dev.groupby("window"):
        g = g[g.final_total.notna()]
        if len(g) < MIN_ROWS: continue
        X = features(g, pre_mean); y = g.final_total - g.S; m = Ridge().fit(X, y); r = (y - m.predict(X)).values
        models[w] = dict(ridge=m, sigma=float(r.std(ddof=len(FEATS) + 1)), resid_std=np.sort(r / r.std(ddof=len(FEATS) + 1)), n=len(g))
    return models
def predict(models, gw):
    mu = np.full(len(gw), np.nan); sg = np.full(len(gw), np.nan)
    for w, g in gw.groupby("window"):
        if w not in models: continue
        X = features(g, models["pre_mean"]); mu[gw.index.get_indexer(g.index)] = models[w]["ridge"].predict(X); sg[gw.index.get_indexer(g.index)] = models[w]["sigma"]
    out = gw.copy(); out["mu"] = mu; out["sigma"] = sg; out["T_model"] = out.S + out.mu; out["D_pts"] = out.I0 - out.T_model; out["D_sig"] = out.D_pts / out.sigma; return out
def p_under(strike, S, mu, sigma, models=None, window=None, empirical=False):
    """P(final <= strike) with strike = x.5. Normal by default; empirical = DEV standardised-residual CDF of that window."""
    z = (np.asarray(strike, float) - np.asarray(S, float) - np.asarray(mu, float)) / np.asarray(sigma, float)
    if not empirical: return np.clip(norm_cdf(z), 1e-6, 1 - 1e-6)
    r = models[window]["resid_std"]; return np.clip((np.searchsorted(r, z, side="right") + 0.5) / (len(r) + 1), 1e-6, 1 - 1e-6)
def normality(models):
    rows = []
    for w, m in models.items():
        if w == "pre_mean": continue
        r = m["resid_std"]; n = len(r); k = float(((r - r.mean()) ** 4).mean() / (r.var() ** 2) - 3); sk = float(((r - r.mean()) ** 3).mean() / r.std() ** 3)
        lo, hi = float((r < -1.645).mean()), float((r > 1.645).mean()); q = {p: float(np.quantile(r, p)) for p in (0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99)}
        rows.append(dict(window=w, n=n, sigma=m["sigma"], skew=sk, excess_kurtosis=k, left_tail_5pct=lo, right_tail_5pct=hi, **{f"q{int(p * 100)}": v for p, v in q.items()}))
    return pd.DataFrame(rows)
