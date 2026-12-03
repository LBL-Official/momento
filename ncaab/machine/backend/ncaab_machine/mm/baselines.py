"""Benchmarks for the identity-games comparison: FLAT (league), ELO (margin Elo, constants chosen on DEV), MARKET (pre-tip DraftKings line).

The market is NEVER a model input anywhere in M5-M8; it is only the yardstick. The line is the last pre-tip scoreboard snapshot (not a closing line;
2-4 snapshots a day) - the same caveat as the M1 report. Coverage 282 of 677 EVAL games."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from . import stats as S

LINES = Path.home() / "MomentoArchive/ncaab/machine/v1/prep/lines.parquet"


class Elo:
    """Margin-based Elo, PIT by ET date: ratings update only from games dated before the target game."""

    def __init__(self, k: float, hfa: float, cap: float = 25.0):
        self.k, self.hfa, self.cap = k, hfa, cap

    def run(self, games: list[dict], targets_dates: set[str] | None = None) -> dict[str, float]:
        """-> {gid: predicted home margin before the game}. Same-day games all use ratings as of the start of the day."""
        r: dict[str, float] = {}
        pred = {}
        i = 0
        gs = sorted(games, key=lambda g: (g["date"], g["gid"]))
        while i < len(gs):
            j = i
            while j < len(gs) and gs[j]["date"] == gs[i]["date"]:
                j += 1
            day = gs[i:j]
            for g in day:
                h = 0.0 if g["neutral"] else self.hfa
                pred[g["gid"]] = r.get(g["home"], 0.0) - r.get(g["away"], 0.0) + h
            for g in day:
                h = 0.0 if g["neutral"] else self.hfa
                e = (g["hs"] - g["as"]) - pred[g["gid"]]
                e = max(-self.cap, min(self.cap, e))
                r[g["home"]] = r.get(g["home"], 0.0) + self.k * e
                r[g["away"]] = r.get(g["away"], 0.0) - self.k * e
            i = j
        return pred


def fit_elo(dev_games: list[dict], ks=(0.01, 0.02, 0.03, 0.05, 0.08, 0.12, 0.16, 0.22, 0.3), hfas=(0.0, 2.0, 4.0, 6.0, 9.0, 12.0, 16.0, 21.0, 26.0)) -> dict:
    """k and hfa chosen JOINTLY on DEV games only (MSE of home margin, first 200 games not scored). The raw mean home margin of non-neutral games
    (~21 pts in November: hosts of buy games are far stronger than visitors) is only one grid point, not the default, so the baseline is competent."""
    best = None
    for k in ks:
        for hfa in hfas:
            pr = Elo(k, hfa).run(dev_games)
            mse = float(np.mean([((g["hs"] - g["as"]) - pr[g["gid"]]) ** 2 for g in dev_games[200:]]))
            if best is None or mse < best[2]:
                best = (k, hfa, mse)
    k, hfa, mse = best
    pr = Elo(k, hfa).run(dev_games)
    res = [(g["hs"] - g["as"]) - pr[g["gid"]] for g in dev_games[200:]]
    return {"k": k, "hfa": hfa, "sd": float(np.std(res)), "dev_mse": mse, "n_scored": len(res), "grid_k": list(ks), "grid_hfa": list(hfas)}


def load_lines() -> pd.DataFrame:
    if not LINES.exists():
        return pd.DataFrame(columns=["game_id", "home_spread", "total", "home_ml", "away_ml"])
    d = pd.read_parquet(LINES)
    d["game_id"] = d["game_id"].astype(str)
    return d


def ml_prob(h, a):
    """De-vigged moneyline probability of the home team (None when either side is missing)."""
    if h is None or a is None or pd.isna(h) or pd.isna(a):
        return None
    f = lambda m: (-m / (-m + 100)) if m < 0 else (100 / (m + 100))
    ph, pa = f(h), f(a)
    return ph / (ph + pa)


def market_probs(lines: pd.DataFrame, dev_games: list[dict], eval_gids: list[str]) -> dict[str, float]:
    """Market p_home per game: de-vigged moneyline when present, else Phi((-spread + bias) / sd) with bias and sd fitted on DEV games with a line."""
    dev = {g["gid"]: g for g in dev_games}
    m = lines.set_index("game_id")
    xs, ys = [], []
    for gid, g in dev.items():
        if gid in m.index:
            xs.append(-float(m.loc[gid, "home_spread"])); ys.append(g["hs"] - g["as"])
    if len(xs) >= 30:
        bias = float(np.mean(np.array(ys) - np.array(xs))); sd = float(np.std(np.array(ys) - np.array(xs)))
    else:
        bias, sd = 0.0, 11.4
    out = {}
    for gid in eval_gids:
        if gid not in m.index:
            continue
        row = m.loc[gid]
        p = ml_prob(row["home_ml"], row["away_ml"])
        if p is None:
            p = float(S.ndtr((-float(row["home_spread"]) + bias) / sd))
        out[gid] = float(min(max(p, 1e-4), 1 - 1e-4))
    return out
