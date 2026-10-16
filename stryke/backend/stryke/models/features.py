"""Shared offensive-side features: player baselines (shrunk), lineup composition features for a player among four
teammates, and fatigue / workload proxies computed from the reconstructed stints (all available at prediction time)."""
from __future__ import annotations

import datetime as dt
import math

import numpy as np

from ..metrics.scope import Scope
from ..store import db

K_BASE = 150.0   # usage-event pseudo-count for player baselines


class PlayerBaselines:
    """Per-player shrunk rates from training games: usage share, FGA share of usage events, TOV per usage event,
    FT trips per usage event, AST per minute (handler proxy), 3PA share and 3P% (spacing proxy), rim share, OREB rate."""

    def __init__(self):
        self.p: dict[int, dict] = {}
        self.league: dict = {}

    def fit(self, scope: Scope, date_before: str | None = None) -> "PlayerBaselines":
        gw, gp = scope.game_where("g")
        extra = ""
        if date_before:
            extra = " AND g.date < ?"
            gp = gp + [date_before]
        rows = db.q(f"""SELECT p.pid, sum(p.min) min, sum(p.fga) fga, sum(p.fta) fta, sum(p.tov) tov, sum(p.ast) ast, sum(p.fg3a) fg3a, sum(p.fg3m) fg3m,
                               sum(p.oreb) oreb, sum(p.on_fga_t) ofga, sum(p.on_fta_t) ofta, sum(p.on_tov_t) otov, sum(p.on_oreb_t) ooreb, sum(p.on_dreb_o) odreb,
                               sum(p.on_poss_t) oposs
                        FROM player_game p JOIN games g USING (gid) WHERE {gw}{extra} AND p.min > 0 GROUP BY 1""", gp)
        zone = db.q(f"""SELECT s.pid, count(*) n, sum(CASE WHEN zone = 'ra' THEN 1 ELSE 0 END) ra FROM shots s JOIN games g USING (gid) WHERE {gw}{extra} GROUP BY 1""", gp)
        zmap = {r["pid"]: r for r in zone}
        tot = {k: sum((r[k] or 0) for r in rows) for k in ("min", "fga", "fta", "tov", "ast", "fg3a", "fg3m", "oreb", "ofga", "ofta", "otov", "ooreb", "odreb")}
        ue_t = tot["fga"] + 0.44 * tot["fta"] + tot["tov"]
        lg = {"usg": 0.2, "fga_per_ue": tot["fga"] / ue_t, "tov_per_ue": tot["tov"] / ue_t, "ft_per_ue": 0.44 * tot["fta"] / ue_t,
              "ast_min": tot["ast"] / max(1, tot["min"]), "fg3ar": tot["fg3a"] / max(1, tot["fga"]), "fg3": tot["fg3m"] / max(1, tot["fg3a"]),
              "rim_share": sum(r["ra"] for r in zone) / max(1, sum(r["n"] for r in zone)), "oreb_rate": tot["oreb"] / max(1, tot["ooreb"] + tot["odreb"])}
        self.league = lg
        for r in rows:
            ue = (r["fga"] or 0) + 0.44 * (r["fta"] or 0) + (r["tov"] or 0)
            oue = (r["ofga"] or 0) + 0.44 * (r["ofta"] or 0) + (r["otov"] or 0)
            z = zmap.get(r["pid"], {"n": 0, "ra": 0})
            w = ue / (ue + K_BASE)
            mins = r["min"] or 0.0
            self.p[r["pid"]] = {
                "ue": ue, "min": mins, "n_shots": z["n"],
                "usg": (ue + K_BASE * lg["usg"]) / (oue + K_BASE) if oue else lg["usg"],
                "fga_per_ue": w * ((r["fga"] or 0) / ue if ue else lg["fga_per_ue"]) + (1 - w) * lg["fga_per_ue"],
                "tov_per_ue": w * ((r["tov"] or 0) / ue if ue else lg["tov_per_ue"]) + (1 - w) * lg["tov_per_ue"],
                "ft_per_ue": w * (0.44 * (r["fta"] or 0) / ue if ue else lg["ft_per_ue"]) + (1 - w) * lg["ft_per_ue"],
                "ast_min": (mins / (mins + 200)) * ((r["ast"] or 0) / mins if mins else lg["ast_min"]) + (200 / (mins + 200)) * lg["ast_min"],
                "fg3ar": w * ((r["fg3a"] or 0) / r["fga"] if r["fga"] else lg["fg3ar"]) + (1 - w) * lg["fg3ar"],
                "fg3": ((r["fg3m"] or 0) + 100 * lg["fg3"]) / ((r["fg3a"] or 0) + 100),
                "rim_share": (z["ra"] + 60 * lg["rim_share"]) / (z["n"] + 60),
                "oreb_rate": ((r["oreb"] or 0) + 150 * lg["oreb_rate"]) / (((r["ooreb"] or 0) + (r["odreb"] or 0)) + 150),
            }
        return self

    def get(self, pid: int) -> dict:
        return self.p.get(pid) or {"ue": 0, "min": 0, "n_shots": 0, **{k: self.league.get(k, 0.0) for k in ("usg", "fga_per_ue", "tov_per_ue", "ft_per_ue", "ast_min", "fg3ar", "fg3", "rim_share", "oreb_rate")}}

    def lineup_features(self, pid: int, five: list[int]) -> list[float]:
        """Teammate composition features for `pid` among `five` (order-free)."""
        mates = [self.get(q) for q in five if q != pid]
        if not mates:
            return [0.0] * 7
        us = np.array([m["usg"] for m in mates])
        return [float(us.sum()), float(us.max()), float((us > 0.25).sum()), float(max(m["ast_min"] for m in mates)),
                float(np.mean([m["fg3ar"] * m["fg3"] for m in mates])), float(np.mean([m["rim_share"] for m in mates])), float(np.mean([m["oreb_rate"] for m in mates]))]

    def team_offense_features(self, five: list[int]) -> list[float]:
        ps = [self.get(q) for q in five]
        if not ps:
            return [0.0] * 5
        return [float(np.mean([p["tov_per_ue"] for p in ps])), float(np.mean([p["ft_per_ue"] for p in ps])), float(np.mean([p["oreb_rate"] for p in ps])),
                float(np.mean([p["fg3ar"] * p["fg3"] for p in ps])), float(max(p["ast_min"] for p in ps))]

    def to_dict(self) -> dict:
        return {"p": {str(k): v for k, v in self.p.items()}, "league": self.league}

    @classmethod
    def from_dict(cls, d: dict) -> "PlayerBaselines":
        m = cls()
        m.p = {int(k): v for k, v in d["p"].items()}
        m.league = d["league"]
        return m


LINEUP_FEATURE_NAMES = ["mates_usage_sum", "mates_usage_max", "n_high_usage_mates", "best_handler_ast_min", "mates_spacing", "mates_rim_share", "mates_oreb_rate"]
TEAM_OFF_FEATURE_NAMES = ["off_tov_per_ue", "off_ft_per_ue", "off_oreb_rate", "off_spacing", "off_best_handler"]


def game_state_features(period: int, clock_rem: float, score_diff: int) -> list[float]:
    """[period>=4, close (|diff|<=5), blowout (|diff|>=16), late (Q4/OT and clock<120), last 30 s of a period]"""
    d = abs(score_diff or 0)
    return [float(period >= 4), float(d <= 5), float(d >= 16), float(period >= 4 and clock_rem < 120), float(clock_rem < 30)]


STATE_FEATURE_NAMES = ["period4", "close_le5", "blowout_ge16", "late_q4", "last30s"]


class Fatigue:
    """Seconds already played in the game at a moment (from stints), back-to-back flag and minutes in the previous game."""

    def __init__(self, scope: Scope, date_before: str | None = None):
        gw, gp = scope.game_where("g")
        extra = ""
        if date_before:
            extra = " AND g.date < ?"
            gp = gp + [date_before]
        rows = db.q(f"SELECT p.gid, p.pid, p.stints, p.min, g.date FROM player_game p JOIN games g USING (gid) WHERE {gw}{extra} AND p.min > 0", gp)
        self.stints: dict[tuple[str, int], list[tuple[float, float]]] = {}
        hist: dict[int, list[tuple[str, float]]] = {}
        for r in rows:
            st = [tuple(float(x) for x in part.split("-")) for part in (r["stints"] or "").split(";") if "-" in part]
            self.stints[(r["gid"], r["pid"])] = st
            hist.setdefault(r["pid"], []).append((str(r["date"]), r["min"]))
        self.prev: dict[tuple[int, str], tuple[int, float]] = {}
        for pid, h in hist.items():
            h.sort()
            for i, (d, m) in enumerate(h):
                if i == 0:
                    continue
                pd, pm = h[i - 1]
                gap = (dt.date.fromisoformat(d) - dt.date.fromisoformat(pd)).days
                self.prev[(pid, d)] = (gap, pm)

    def features(self, gid: str, pid: int, date: str, elapsed_s: float) -> list[float]:
        """[seconds played so far / 2880, back-to-back, previous-game minutes / 36]"""
        played = sum(min(e, elapsed_s) - s for s, e in self.stints.get((gid, pid), []) if s < elapsed_s)
        gap, pm = self.prev.get((pid, str(date)), (99, 0.0))
        return [played / 2880.0, float(gap == 1), pm / 36.0]


FATIGUE_FEATURE_NAMES = ["played_frac", "back_to_back", "prev_game_min_frac"]
