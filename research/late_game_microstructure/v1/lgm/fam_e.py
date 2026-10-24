"""Hypothesis E: delayed price discovery around game events.

1. Event-aligned paths: the scoring team's composite mid around each made basket / free throw (league timeActual
   = 0), by game-clock regime. Adjustment speed = share of the [-10 s, +30 s] move completed at each offset.
2. Shock attribution: for each shock trigger, was it caused by a scoring event already logged (timeActual in
   [t - L - 3 s, t + 1 s])? Does another scoring event follow inside the forward window (new information)?
   Continuation is compared with and without new events.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import data as D
from . import study as S

OFFS = np.round(np.arange(-10, 30.01, 0.5), 1)


def aligned_paths(games, purpose="dev"):
    rows = []
    for gk in games:
        a = D.actions(gk)
        sc = a[a.action_type.isin(("2pt", "3pt", "freethrow")) & (a.shot_result == "Made")].dropna(
            subset=["time_actual_ns"])
        g = D.games().loc[gk]
        sd = {s.side.iloc[0]: s for s in S.sides(gk, purpose)}
        for _, e in sc.iterrows():
            side = "home" if e.team == g.home else "away"
            s = sd[side]
            t = s.t.to_numpy(np.int64)
            m = s.mid.to_numpy(float)
            sp = (s.ask - s.bid).to_numpy(float)
            tt = int(e.time_actual_ns) + (OFFS * 1e9).astype(np.int64)
            j = np.searchsorted(t, tt, side="right") - 1
            if j.min() < 0 or j.max() >= len(t):
                continue
            path = m[j]
            if not np.isfinite(path).all() or np.nanmax(sp[j]) > 5:
                continue
            i0 = np.searchsorted(t, int(e.time_actual_ns), side="right") - 1
            rows.append({"game_key": gk, "side": side, "t": int(e.time_actual_ns), "type": e.action_type,
                         "points": {"2pt": 2, "3pt": 3, "freethrow": 1}[e.action_type],
                         "period": e.period, "late_clock": s.late_clock.to_numpy()[i0],
                         "margin_before": s.margin.to_numpy()[max(i0 - 30, 0)], "p_before": path[0],
                         "seen_lag_s": (e.first_seen_ns - e.time_actual_ns) / 1e9,
                         **{f"o{o}": v - path[0] for o, v in zip(OFFS, path)}})
    return pd.DataFrame(rows)


def adjustment_profile(df: pd.DataFrame, cols_from: float = -10, to: float = 30) -> pd.DataFrame:
    tot = df[f"o{to}"].to_numpy(float)
    out = {}
    for o in OFFS:
        out[o] = np.nanmean(df[f"o{o}"]) / np.nanmean(tot) if np.nanmean(tot) != 0 else np.nan
    return pd.Series(out)


def attribute(ev: pd.DataFrame, L: float, horizons=(2, 5, 10)) -> pd.DataFrame:
    """Tag shock triggers with the game events around them (league timeActual, ex post).

    caused: a made basket / free throw by the rising team, or a turnover/steal/defensive rebound, logged in
            [t - L - 3 s, t + 0.5 s] (the shock already reflects a known event);
    new_h:  any scoring action logged in (t + 0.5 s, t + h] (fresh information arriving inside the window)."""
    out = ev.copy()
    g = D.games()
    caused = np.zeros(len(out), bool)
    news = {h: np.zeros(len(out), bool) for h in horizons}
    for gk, idx in out.groupby("game_key").groups.items():
        a = D.actions(gk)
        home = g.loc[gk, "home"]
        sc = a[a.action_type.isin(("2pt", "3pt", "freethrow")) & (a.shot_result == "Made")].dropna(
            subset=["time_actual_ns"])
        ch = a[a.action_type.isin(("turnover", "steal")) | ((a.action_type == "rebound") & (a.sub_type == "defensive"))]
        for i in idx:
            t = int(out.at[i, "t"])
            team = home if out.at[i, "side"] == "home" else g.loc[gk, "away"]
            w0, w1 = t - int((L + 3) * 1e9), t + 500_000_000
            c1 = ((sc.time_actual_ns >= w0) & (sc.time_actual_ns <= w1) & (sc.team == team)).any()
            c2 = ((ch.time_actual_ns >= w0) & (ch.time_actual_ns <= w1)).any()
            caused[out.index.get_loc(i)] = c1 or c2
            for h in horizons:
                news[h][out.index.get_loc(i)] = ((sc.time_actual_ns > w1) & (sc.time_actual_ns <= t + int(h * 1e9))).any()
    out["caused"] = caused
    for h in horizons:
        out[f"new_{h}"] = news[h]
    return out
