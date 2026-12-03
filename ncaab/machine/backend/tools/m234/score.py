"""Scoring of walk-forward pregame predictions vs flat baseline, ridge baseline, M1 (1.1.0 eval table) and the pre-tip market line.
Inputs: list of per-game dicts {gid,date,p,raw_p?,margin,total,flat:{p,margin,total},ridge:{p,margin,total},y_win,y_margin,y_total, margin_q?, total_q?}.
Paired bootstrap (games resampled) 95% intervals on differences. Honest about n; nothing here tunes anything."""
from __future__ import annotations

import numpy as np

M1_EVAL = "/Users/user/MomentoArchive/ncaab/machine/v1/eval/eval_games_scored_1.1.0.parquet"


def load_m1_ref() -> dict:
    import duckdb
    c = duckdb.connect()
    rows = c.execute(f"SELECT game_id, p_home, m_margin, m_total, home_spread, total, mk_p, has_line FROM read_parquet('{M1_EVAL}')").fetchall()
    return {str(r[0]): {"m1_p": r[1], "m1_margin": r[2], "m1_total": r[3], "mkt_margin": (-r[4] if r[4] is not None else None), "mkt_total": r[5], "mkt_p": r[6]} for r in rows}


def brier(p, y): return float(np.mean((np.asarray(p) - np.asarray(y)) ** 2))
def logloss(p, y):
    p = np.clip(np.asarray(p), 1e-4, 1 - 1e-4); y = np.asarray(y)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))
def mae(a, y): return float(np.mean(np.abs(np.asarray(a) - np.asarray(y))))


def paired(a_loss: np.ndarray, b_loss: np.ndarray, n=2000, seed=7) -> dict:
    d = np.asarray(a_loss) - np.asarray(b_loss)
    rng = np.random.RandomState(seed)
    bs = [d[rng.randint(0, len(d), len(d))].mean() for _ in range(n)]
    return {"n": int(len(d)), "mean": float(d.mean()), "lo": float(np.quantile(bs, 0.025)), "hi": float(np.quantile(bs, 0.975))}


def coverage(rows, key, yk, lo="q05", hi="q95"):
    r = [x for x in rows if x.get(key)]
    if not r: return None
    return float(np.mean([x[key][lo] <= x[yk] <= x[key][hi] for x in r]))


def score(rows: list[dict], ref: dict | None = None) -> dict:
    ref = ref if ref is not None else load_m1_ref()
    y = np.array([r["y_win"] for r in rows]); out = {"n": len(rows)}
    if not rows:
        return out
    P = np.array([r["p"] for r in rows])
    out["win"] = {"brier": brier(P, y), "logloss": logloss(P, y), "brier_flat": brier([r["flat"]["p"] for r in rows], y),
                  "brier_ridge": brier([r["ridge"]["p"] for r in rows], y), "mean_p": float(P.mean()), "base_rate": float(y.mean()),
                  "brier_vs_flat": paired((P - y) ** 2, (np.array([r["flat"]["p"] for r in rows]) - y) ** 2),
                  "brier_vs_ridge": paired((P - y) ** 2, (np.array([r["ridge"]["p"] for r in rows]) - y) ** 2)}
    for k, yk in (("margin", "y_margin"), ("total", "y_total")):
        a = np.array([r[k] for r in rows]); yy = np.array([r[yk] for r in rows])
        out[k] = {"mae": mae(a, yy), "mae_flat": mae([r["flat"][k] for r in rows], yy), "mae_ridge": mae([r["ridge"][k] for r in rows], yy), "bias": float((a - yy).mean()),
                  "mae_vs_flat": paired(np.abs(a - yy), np.abs(np.array([r["flat"][k] for r in rows]) - yy)),
                  "mae_vs_ridge": paired(np.abs(a - yy), np.abs(np.array([r["ridge"][k] for r in rows]) - yy)),
                  "cov90": coverage(rows, k + "_q", yk), "cov50": coverage(rows, k + "_q", yk, "q25", "q75")}
    # calibration: decile-free, three bins
    bins = np.quantile(P, [0, 1/3, 2/3, 1.0]); cal = []
    for i in range(3):
        m = (P >= bins[i]) & (P <= bins[i + 1]) if i == 2 else (P >= bins[i]) & (P < bins[i + 1])
        if m.sum(): cal.append({"mean_p": float(P[m].mean()), "freq": float(y[m].mean()), "n": int(m.sum())})
    out["calibration_terciles"] = cal
    # vs M1 and market on the games they cover
    for name, key, kind in (("vs_m1", "m1", None), ("vs_market", "mkt", None)):
        sub = [(r, ref.get(r["gid"])) for r in rows if ref.get(r["gid"])]
        if name == "vs_market":
            sub = [(r, f) for r, f in sub if f.get("mkt_margin") is not None and f.get("mkt_total") is not None]
        if not sub: continue
        yy_m = np.array([r["y_margin"] for r, _ in sub]); yy_t = np.array([r["y_total"] for r, _ in sub]); yw = np.array([r["y_win"] for r, _ in sub])
        mm = np.array([r["margin"] for r, _ in sub]); tt = np.array([r["total"] for r, _ in sub]); pp = np.array([r["p"] for r, _ in sub])
        rm = np.array([f[key + "_margin"] for _, f in sub]); rt = np.array([f[key + "_total"] for _, f in sub])
        d = {"n": len(sub), "margin_mae_model": mae(mm, yy_m), "margin_mae_ref": mae(rm, yy_m), "margin_mae_model_minus_ref": paired(np.abs(mm - yy_m), np.abs(rm - yy_m)),
             "total_mae_model": mae(tt, yy_t), "total_mae_ref": mae(rt, yy_t), "total_mae_model_minus_ref": paired(np.abs(tt - yy_t), np.abs(rt - yy_t))}
        if key == "m1":
            rp = np.array([f["m1_p"] for _, f in sub]); d.update({"brier_model": brier(pp, yw), "brier_ref": brier(rp, yw), "brier_model_minus_ref": paired((pp - yw) ** 2, (rp - yw) ** 2)})
        else:
            sp = [(r, f) for r, f in sub if f.get("mkt_p") is not None]
            if sp:
                a = np.array([r["p"] for r, _ in sp]); b = np.array([f["mkt_p"] for _, f in sp]); w = np.array([r["y_win"] for r, _ in sp])
                d.update({"win_n": len(sp), "brier_model": brier(a, w), "brier_ref": brier(b, w), "brier_model_minus_ref": paired((a - w) ** 2, (b - w) ** 2)})
        out[name] = d
    return out
