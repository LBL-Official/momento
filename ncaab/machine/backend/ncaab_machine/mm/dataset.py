"""Point-in-time pregame feature store for the classifier family (M6, M7, M8).

Eligible prior games for team T before game g: same season (2026-27), completed, dated STRICTLY BEFORE g's ET date (never the target game or
same-day games). Cold start (fewer than `min_games`) returns None with a reason; nothing is filled or imputed.
Aggregation: shooting % = pooled made / pooled attempted over the window (not a mean of game %); counts are per-game means.
Availability features (lost value, flat and recency-weighted, home and away) come from `mm.avail` (participation history; NO injury reports exist)."""
from __future__ import annotations

import math

import numpy as np

from .hist import History

STATS20 = ["FG", "FGA", "FG%", "3P", "3PA", "3P%", "2P", "2PA", "2P%", "FT", "FTA", "FT%", "ORB", "DRB", "TRB", "AST", "STL", "BLK", "TOV", "PF"]
REST_CAP = 7.0


def window_stats(rows: list[dict]) -> dict | None:
    """rows = list of one team's box dicts. -> 20 paper predictors + helper fields; None if an attempts total is zero."""
    n = len(rows)
    s = {k: float(sum(r[k] for r in rows)) for k in ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf", "points")}
    two, twoa = s["fgm"] - s["fg3m"], s["fga"] - s["fg3a"]
    if min(s["fga"], s["fg3a"], s["fta"], twoa) <= 0:
        return None
    return {"FG": s["fgm"] / n, "FGA": s["fga"] / n, "FG%": s["fgm"] / s["fga"], "3P": s["fg3m"] / n, "3PA": s["fg3a"] / n, "3P%": s["fg3m"] / s["fg3a"],
            "2P": two / n, "2PA": twoa / n, "2P%": two / twoa, "FT": s["ftm"] / n, "FTA": s["fta"] / n, "FT%": s["ftm"] / s["fta"], "ORB": s["oreb"] / n, "DRB": s["dreb"] / n,
            "TRB": (s["oreb"] + s["dreb"]) / n, "AST": s["ast"] / n, "STL": s["stl"] / n, "BLK": s["blk"] / n, "TOV": s["tov"] / n, "PF": s["pf"] / n, "n": n,
            "PTS": s["points"] / n}


class Store:
    def __init__(self, hist: History, layer=None):
        self.h, self.layer = hist, layer
        self._avail: dict[str, dict] = {}

    def team_block(self, team: str, date: str, window: tuple, exclude_gid: str | None = None):
        kind, L, min_g = window
        prior = [g for g in self.h.team_prior(team, date) if g["gid"] != exclude_gid]
        w = prior[-L:] if kind == "roll" else prior
        info = {"n_games": len(w), "required": min_g}
        if len(w) < min_g:
            info["cold_start"] = f"{len(w)} prior 2026-27 games < {min_g}"
            return None, None, info
        st = window_stats([g["box"][team] for g in w])
        if st is None:
            info["cold_start"] = "zero attempts in window"
            return None, None, info
        rest = min(REST_CAP, (_d(date) - _d(prior[-1]["date"])).days) if prior else REST_CAP
        return st, float(rest), info

    def avail(self, g: dict) -> dict:
        if g["gid"] not in self._avail:
            if self.layer is None:
                self._avail[g["gid"]] = {"lost_flat_h": 0.0, "lost_flat_a": 0.0, "lost_rec_h": 0.0, "lost_rec_a": 0.0, "n_low_p_h": 0, "n_low_p_a": 0}
            else:
                f = self.layer.game_features(g)
                self._avail[g["gid"]] = {"lost_flat_h": f["home"]["lost_flat"], "lost_flat_a": f["away"]["lost_flat"], "lost_rec_h": f["home"]["lost_rec"],
                                         "lost_rec_a": f["away"]["lost_rec"], "n_low_p_h": f["home"]["n_reg_low_p"], "n_low_p_a": f["away"]["n_reg_low_p"]}
        return self._avail[g["gid"]]

    def game_blocks(self, g: dict, window: tuple):
        hb, hr, hi = self.team_block(g["home"], g["date"], window, g["gid"])
        ab, ar, ai = self.team_block(g["away"], g["date"], window, g["gid"])
        info = {"home": hi, "away": ai, "availability_basis": "ET_date_strictly_before"}
        if hb is None or ab is None:
            info["cold_start"] = True
            return None, info
        return {"h": hb, "a": ab, "rest_h": hr, "rest_a": ar, "nmin": min(hb["n"], ab["n"])}, info


def _d(s: str):
    import datetime as dt
    return dt.date.fromisoformat(str(s)[:10])


def diff20(b: dict) -> np.ndarray:
    return np.array([b["h"][s] - b["a"][s] for s in STATS20], float)
