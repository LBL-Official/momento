"""Injury / availability layer shared by M5-M8 (NCAAB).

SOURCE REALITY (measured, see docs/models/AVAILABILITY_COVERAGE.md): there is no pre-game injury report for college basketball in our feeds. The ESPN
injuries endpoint was empty in every captured snapshot, box-score DNP rows carry no reason, and no announcement feed exists. So availability is
inferred from PARTICIPATION HISTORY (`ncaab/machine/availability/`: p_plays by missed-streak / minutes-tier, fitted on 2026-27 rows strictly before the
game date). `availability_basis` is therefore always `PARTICIPATION_HISTORY_NO_REPORTS`; absence of a report is never read as availability.

Mirror of the NBA injury stack, in form: p_plays (INJURY_PPLAYS_*), a lost-player-value margin shift with an optional RECENCY weight
(INJURY_RECENCY_PROTOCOL: a player already missing from most of the team's last 10 games is already priced into team ratings), and scenario draws
that keep availability uncertainty separate from parameter and outcome uncertainty.

Player value: Hollinger Game Score per minute (published fixed weights, no tuning) above the team's own minute-weighted rate, shrunk to the team rate with
K_MIN pseudo-minutes, times the minutes he plays when he plays. It is a box-score proxy, not an on/off impact (STRYKE-NCAAB has no lineups).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np

from .hist import History

MACHINE_ROOT = Path(__file__).resolve().parents[3]
K_MIN = 100.0                  # shrinkage minutes (fixed, documented)
BASIS = "PARTICIPATION_HISTORY_NO_REPORTS"
MIN_CANDIDATE_MINUTES = 3.0    # candidates averaging fewer minutes-when-playing are ignored for value (still counted for p_plays)


def _pkg():
    name = "ncaab_availability"
    if name in sys.modules:
        return sys.modules[name]
    d = MACHINE_ROOT / "availability"
    spec = importlib.util.spec_from_file_location(name, d / "__init__.py", submodule_search_locations=[str(d)])
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def participation():
    _pkg()
    return importlib.import_module("ncaab_availability.participation")


def pplays():
    _pkg()
    return importlib.import_module("ncaab_availability.pplays")


def game_score(r: dict) -> float:
    return (r["pts"] + 0.4 * r["fgm"] - 0.7 * r["fga"] - 0.4 * (r["fta"] - r["ftm"]) + 0.7 * r["oreb"] + 0.3 * r["dreb"] + r["stl"] + 0.7 * r["ast"]
            + 0.7 * r["blk"] - 0.4 * r["pf"] - r["tov"])


class AvailLayer:
    def __init__(self, hist: History):
        self.h = hist
        part = participation()
        self.recs = part.build(hist.player_rows())            # one PIT pass: features of game g use only earlier games
        self.rec_by = {}
        for r in self.recs:
            self.rec_by.setdefault((r["game_id"], r["team_id"]), []).append(r)
        self._fit_cache: dict[str, object] = {}
        self._part = part

    # -- p_plays ------------------------------------------------------------------------------------
    def fit_pplays(self, date_et: str):
        if date_et in self._fit_cache:
            return self._fit_cache[date_et]
        train = [r for r in self.recs if r["date"] < date_et]
        with np.errstate(over="ignore"):
            m = pplays().M1().fit(train) if len(train) >= 500 else None
        self._fit_cache[date_et] = m
        return m

    # -- candidate table for (team, game) -----------------------------------------------------------
    def _records(self, team: str, gid: str, date_et: str) -> list[dict]:
        if (gid, team) in self.rec_by:
            return self.rec_by[(gid, team)]
        rows = [r for r in self.h.player_rows() if r["team_id"] == team and r["date"] < date_et]
        rows.append({"game_id": gid, "date": date_et, "team_id": team, "athlete_id": "__PLACEHOLDER__", "minutes": 0.0, "starter": False, "did_not_play": True})
        recs = self._part.build(rows)
        return [r for r in recs if r["game_id"] == gid]

    def _values(self, team: str, date_et: str) -> dict:
        """Per-athlete PIT table from the team's games dated before `date_et`: minutes-when-playing, shrunk game-score rate, missed10."""
        games = self.h.team_prior(team, date_et)
        n = len(games)
        tot_gs = tot_min = 0.0
        per: dict[str, dict] = {}
        for gi, g in enumerate(games):
            for a, r in self.h.pgames.get((g["gid"], team), {}).items():
                if r["minutes"] and r["minutes"] > 0 and not r["did_not_play"]:
                    d = per.setdefault(a, {"gs": 0.0, "min": 0.0, "idx": [], "name": r["name"]})
                    gs = game_score(r)
                    d["gs"] += gs; d["min"] += r["minutes"]; d["idx"].append(gi)
                    tot_gs += gs; tot_min += r["minutes"]
        team_rate = tot_gs / tot_min if tot_min > 0 else 0.0
        out = {}
        last10 = set(range(max(0, n - 10), n))
        for a, d in per.items():
            rate = (d["gs"] + K_MIN * team_rate) / (d["min"] + K_MIN)
            m_play = d["min"] / len(d["idx"])
            played10 = len(last10 & set(d["idx"]))
            missed10 = len(last10) - played10 if len(last10) else 0
            out[a] = {"name": d["name"], "m_play": m_play, "value": (rate - team_rate) * m_play, "missed10": missed10, "n_games": len(d["idx"]), "team_rate": team_rate}
        return out

    def candidates(self, team: str, gid: str, date_et: str) -> list[dict]:
        """[{athlete, name, p_play, value, m_play, missed10, r_recency, reg}] for the players who appeared for `team` earlier this season."""
        model = self.fit_pplays(date_et)
        recs = self._records(team, gid, date_et)
        if not recs:
            return []
        vals = self._values(team, date_et)
        if model is not None:
            p = model.predict(recs)
        else:
            p = np.full(len(recs), 0.8)
        out = []
        for r, pp in zip(recs, p):
            v = vals.get(r["athlete_id"])
            if v is None:
                continue
            nwin = max(1, min(10, int(r["n_prior_team_games"])))
            out.append({"athlete": r["athlete_id"], "name": v["name"], "p_play": float(pp), "value": float(v["value"]), "m_play": float(v["m_play"]),
                        "missed10": int(v["missed10"]), "r_recency": float(1 - v["missed10"] / nwin), "reg": bool(r["reg_flag"]),
                        "streak": float(r["missed_streak"])})
        return out

    # -- aggregation ----------------------------------------------------------------------------------
    @staticmethod
    def expected_lost(cands: list[dict], recency: bool) -> float:
        """E[lost value] = sum (1-p_play) * w * value, only for players who play meaningful minutes. recency=True applies the NBA ADDENDUM_136 weight."""
        tot = 0.0
        for c in cands:
            if c["m_play"] < MIN_CANDIDATE_MINUTES:
                continue
            w = c["r_recency"] if recency else 1.0
            tot += (1 - c["p_play"]) * w * c["value"]
        return float(tot)

    @staticmethod
    def draw_lost(cands: list[dict], rng: np.random.Generator, S: int, recency: bool) -> np.ndarray:
        """S scenario draws of lost value: each candidate independently absent with probability 1-p_play."""
        use = [c for c in cands if c["m_play"] >= MIN_CANDIDATE_MINUTES]
        if not use:
            return np.zeros(S)
        p = np.array([c["p_play"] for c in use]); v = np.array([c["value"] * (c["r_recency"] if recency else 1.0) for c in use])
        out = rng.random((S, len(use))) >= p[None, :]
        return (out * v[None, :]).sum(1)

    def game_features(self, g: dict, date_et: str | None = None) -> dict:
        """Lost-value features for both teams of one game: flat and recency-weighted expectations + coverage counters."""
        d = date_et or g["date"]
        res = {}
        for side in ("home", "away"):
            c = self.candidates(g[side], g["gid"], d)
            res[side] = {"cands": c, "lost_flat": self.expected_lost(c, False), "lost_rec": self.expected_lost(c, True),
                         "n_cand": len(c), "n_reg_low_p": sum(1 for x in c if x["reg"] and x["p_play"] < 0.5)}
        return res
