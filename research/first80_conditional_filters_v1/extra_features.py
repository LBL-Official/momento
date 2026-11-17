"""Additional point-in-time features G1-G10 at instant t (ESPN plays known at t only; same EspnGame availability rule as
the F1-F16 features). No outcome is read.

G1_run5, G2_run10     margin change of the signalled team over the last 5 / 10 game-minutes before t (regulation)
G3_max_lead           largest margin the signalled team held before t (>= 0 floor not applied; may be negative)
G4_drawdown           G3_max_lead - current margin (lead given back; 0 = at the peak)
G5_min_margin         worst margin of the signalled team before t (largest deficit, negative or 0 side)
G6_tov_diff           opponent turnovers - signalled team turnovers (positive = team protects ball better)
G7_oreb_diff          signalled team offensive rebounds - opponent
G8_fta_diff           signalled team FTA - opponent FTA
G9_ts_diff_shrunk     signalled team TS% - opponent TS%, each shrunk to 0.57 with 20 TS attempts of prior weight
G10_poss_n            possessions so far (denominator of every rate above; see F8 method)
Missing = NaN (never imputed). Fouls/bonus, possession and lineup features are NOT built (no point-in-time source in this
engine): see FEATURE_DICTIONARY.md "not evaluable".
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

import v7common as C
import build_features as BF

REG_S = 2880.0
PRIOR_TS, PRIOR_N = 0.57, 20.0


def _secs_left(eg):
    sl = np.where(eg.per <= 4, (4 - eg.per) * 720.0 + eg.rem, np.nan)
    return sl


def extra_at(eg, t, team_is_home):
    out = {}
    i = eg.idx_at(t)
    if i < 0:
        return out
    k, o = (0, 1) if team_is_home else (1, 0)
    sgn = 1 if team_is_home else -1
    m = sgn * (eg.hs.astype(float) - eg.as_.astype(float))
    sl = _secs_left(eg)
    cur = m[i]
    out["G3_max_lead"] = float(m[: i + 1].max())
    out["G4_drawdown"] = float(m[: i + 1].max() - cur)
    out["G5_min_margin"] = float(m[: i + 1].min())
    if not math.isnan(sl[i]):
        for name, win in (("G1_run5", 300.0), ("G2_run10", 600.0)):
            tgt = sl[i] + win
            if tgt > REG_S:  # game not yet `win` seconds old
                out[name] = np.nan
                continue
            # last play at or before the moment `win` seconds earlier: secs_left >= tgt (plays are in game order)
            seg = sl[: i + 1]
            ok = np.nonzero(seg >= tgt)[0]
            out[name] = float(cur - m[ok[-1]]) if len(ok) else np.nan
    out["G6_tov_diff"] = float(int(eg.c_tov[i][o]) - int(eg.c_tov[i][k]))
    out["G7_oreb_diff"] = float(int(eg.c_oreb[i][k]) - int(eg.c_oreb[i][o]))
    out["G8_fta_diff"] = float(int(eg.c_fta[i][k]) - int(eg.c_fta[i][o]))
    pts = (int(eg.hs[i]), int(eg.as_[i]))
    pt, po = (pts[0], pts[1]) if team_is_home else (pts[1], pts[0])
    tsa_t = int(eg.c_fga[i][k]) + 0.44 * int(eg.c_fta[i][k])
    tsa_o = int(eg.c_fga[i][o]) + 0.44 * int(eg.c_fta[i][o])
    sh = lambda p, a: (p + PRIOR_TS * 2 * PRIOR_N) / (2 * a + 2 * PRIOR_N)  # shrunk TS% = pts / (2 TSA), prior weight PRIOR_N attempts
    out["G9_ts_diff_shrunk"] = float(100.0 * (sh(pt, tsa_t) - sh(po, tsa_o)))
    out["G10_poss_n"] = float(int(eg.c_fga[i].sum()) + 0.44 * int(eg.c_fta[i].sum()) - int(eg.c_oreb[i].sum()) + int(eg.c_tov[i].sum()))
    return out


def build(sig: pd.DataFrame, id_col="signal_id", t_col="trigger_ts"):
    rows = []
    for r in sig.to_dict("records"):
        eg = BF.load_eg(r.get("espn_id")) if r.get("clock_source", "espn") == "espn" else None
        d = {id_col: r[id_col]}
        if eg is not None:
            d.update(extra_at(eg, r[t_col], bool(r["is_home"])))
        rows.append(d)
    return pd.DataFrame(rows)


if __name__ == "__main__":
    for name in ("holdout", "dev"):
        sig = pd.read_parquet(C.OUT / f"signals_{name}.parquet", columns=["signal_id", "espn_id", "clock_source", "is_home", "trigger_ts"])
        df = build(sig)
        df.to_parquet(C.OUT / f"extra_features_{name}.parquet", index=False)
        print(name, len(df), {c: int(df[c].isna().sum()) for c in df.columns if c.startswith("G")}, flush=True)
