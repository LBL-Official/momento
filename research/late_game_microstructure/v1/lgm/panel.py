"""Panel of grid points (HOME and AWAY orientation) with features, forward mid changes and game-event markers.

Used for unconditional baselines (martingale check), variance ratios, regressions of forward changes on book
pressure (Hypothesis B) and matched controls. Sampled every ``every_s`` seconds to limit serial overlap.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import data as D
from . import study as S

HZ = (1, 2, 5, 10, 30)
SCORING = ("2pt", "3pt", "freethrow")


def _event_times(gk: str):
    a = D.actions(gk)
    sc = a[a.action_type.isin(SCORING) & (a.shot_result == "Made")]
    poss = a[a.action_type.isin(("turnover", "steal", "rebound", "jumpball"))]
    return (np.sort(sc.time_actual_ns.dropna().to_numpy(np.int64)),
            np.sort(poss.time_actual_ns.dropna().to_numpy(np.int64)),
            np.sort(a[a.action_type == "timeout"].time_actual_ns.dropna().to_numpy(np.int64)))


def build(games: list[str], purpose: str = "dev", every_s: float = 0.5, sides=("home", "away")) -> pd.DataFrame:
    out = []
    for gk in games:
        end = S.end_ns(gk)
        sc, po, to = _event_times(gk)
        for s in S.sides(gk, purpose):
            if s.side.iloc[0] not in sides:
                continue
            ok = S.base_mask(s, end)
            m = s.mid.to_numpy(float)
            t = s.t.to_numpy(np.int64)
            won = s.won.to_numpy(bool)
            settle = np.where(won, 100.0, 0.0)
            f = pd.DataFrame({"t": t})
            for h in HZ:
                k = int(round(h / 0.1))
                fwd = np.full(len(m), np.nan)
                fwd[:-k] = m[k:]
                past_end = t + int(h * 1e9) > end + 2_000_000_000
                fwd = np.where(past_end, settle, fwd)
                f[f"fm{h}"] = fwd - m
            step = int(round(every_s / 0.1))
            sel = np.flatnonzero(ok)
            sel = sel[sel % step == 0]
            cols = ["side", "mid", "bid", "ask", "spread", "period", "late_clock", "tau", "margin", "poss_team",
                    "last_action", "rv1", "d0.5", "d1", "d2", "d5", "d10", "p0_2", "imb0", "imb3", "imb10",
                    "micro_dev", "flow1", "flow2", "flow5", "ofi1", "ofi2", "ofi5", "vol2", "ask_depl3",
                    "bid_build3", "ad0", "ad3", "bd0", "bd3", "n_upd"]
            p = s.iloc[sel][cols].reset_index(drop=True)
            p = pd.concat([p, f.iloc[sel][["t"] + [f"fm{h}" for h in HZ]].reset_index(drop=True)], axis=1)
            tt = p.t.to_numpy(np.int64)
            # last scoring action (league timeActual) before t, and the next one after t
            i = np.searchsorted(sc, tt, side="right")
            p["since_score_s"] = np.where(i > 0, (tt - sc[np.maximum(i - 1, 0)]) / 1e9, np.inf)
            p["to_next_score_s"] = np.where(i < len(sc), (sc[np.minimum(i, len(sc) - 1)] - tt) / 1e9, np.inf)
            j = np.searchsorted(po, tt, side="right")
            p["to_next_poss_s"] = np.where(j < len(po), (po[np.minimum(j, len(po) - 1)] - tt) / 1e9, np.inf)
            p["game_key"] = gk
            out.append(p)
    return pd.concat(out, ignore_index=True)
