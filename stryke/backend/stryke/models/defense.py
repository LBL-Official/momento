"""Defensive personnel model (section 20.1).

Public play-by-play has no defender assignments, so every defensive quantity is a LINEUP / PERSONNEL effect: for each
defender d, what happened on opponent possessions while d was on court, compared with the league, shrunk toward the
league by an empirical-Bayes prior strength estimated from the between-defender spread. Team-level versions give the
"defensive structure" (scheme) component. Nothing here is a matchup assignment and nothing is causal.

PREVENT (attempt share allowed) is kept separate from LOWER (make probability allowed):
    rim_prevent   log( share of opponent FGA at the rim while on court / league share )     (< 0 = fewer rim attempts)
    three_prevent log( share of opponent FGA from three / league share )
    rim_lower     logit( opponent rim FG% allowed ) - logit( league rim FG% )              (< 0 = lower accuracy)
    paint_lower, mid_lower, three_lower likewise
    tov_force     logit( opponent possessions ending in a turnover ) - logit( league )
    foul_give     logit( opponent possessions ending in a shooting-foul FT trip ) - logit( league )
    dreb          logit( defensive rebounds / opponent misses ) - logit( league )          (> 0 = ends more possessions)
Each index carries n (attempts or possessions) and a posterior sd. Lineup index = mean of its five (+ the team index
as a separate feature). A defender with no data is the league (0) with the prior sd.
"""
from __future__ import annotations

import math

import numpy as np

from ..metrics.scope import Scope
from ..metrics.shrink import estimate_kappa
from ..store import db

INDEX_KEYS = ("rim_prevent", "three_prevent", "rim_lower", "paint_lower", "mid_lower", "three_lower", "tov_force", "foul_give", "dreb")


def _logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def _shrunk_rate(k, n, lg, kappa):
    return (k + kappa * lg) / (n + kappa)


def _sd_rate(k, n, lg, kappa):
    a, b = k + kappa * lg, (n - k) + kappa * (1 - lg)
    return math.sqrt(a * b / ((a + b) ** 2 * (a + b + 1))) if a > 0 and b > 0 else None


class DefenseModel:
    def __init__(self):
        self.players: dict[int, dict] = {}
        self.teams: dict[str, dict] = {}
        self.league: dict = {}
        self.kappa: dict = {}
        self.by_game: dict[str, dict] = {}     # gid -> {"p": {pid: [index values]}, "t": {team: [index values]}} from games BEFORE gid

    # ------------------------------------------------------------------ fitting
    def fit(self, scope: Scope, date_before: str | None = None) -> "DefenseModel":
        gw, gp = scope.game_where("g")
        extra = ""
        if date_before:
            extra = " AND g.date < ?"
            gp = gp + [date_before]
        shots = db.q(f"""WITH sh AS (SELECT s.zone, s.made, s.is3, s.def_lineup, s.opp AS dteam FROM shots s JOIN games g USING (gid) WHERE {gw}{extra}),
                         u AS (SELECT UNNEST(string_split(def_lineup, '-')) d, dteam, zone, made, is3 FROM sh)
                         SELECT d, any_value(dteam) AS team, count(*) n,
                                sum(CASE WHEN zone = 'ra' THEN 1 ELSE 0 END) ra, sum(CASE WHEN zone = 'ra' AND made THEN 1 ELSE 0 END) ra_m,
                                sum(CASE WHEN zone = 'paint' THEN 1 ELSE 0 END) paint, sum(CASE WHEN zone = 'paint' AND made THEN 1 ELSE 0 END) paint_m,
                                sum(CASE WHEN zone IN ('mid_short','mid_long') THEN 1 ELSE 0 END) mid, sum(CASE WHEN zone IN ('mid_short','mid_long') AND made THEN 1 ELSE 0 END) mid_m,
                                sum(is3::int) three, sum(CASE WHEN is3 AND made THEN 1 ELSE 0 END) three_m
                         FROM u WHERE d <> '' GROUP BY 1""", gp)
        poss = db.q(f"""WITH po AS (SELECT p.def AS dteam, p.def_lineup, p.outcome, p.fga, p.fgm, p.oreb, p.fta FROM possessions p JOIN games g USING (gid)
                                    WHERE {gw}{extra} AND p.outcome IN ('made_fg','missed_fg','ft_trip','turnover')),
                        u AS (SELECT UNNEST(string_split(def_lineup, '-')) d, dteam, outcome, fga, fgm, oreb FROM po)
                        SELECT d, any_value(dteam) AS team, count(*) n, sum(CASE WHEN outcome = 'turnover' THEN 1 ELSE 0 END) tov,
                               sum(CASE WHEN outcome = 'ft_trip' THEN 1 ELSE 0 END) ft, sum(fga - fgm) misses, sum(oreb) orebs
                        FROM u WHERE d <> '' GROUP BY 1""", gp)
        tshots = db.q(f"""SELECT s.opp AS team, count(*) n, sum(CASE WHEN zone = 'ra' THEN 1 ELSE 0 END) ra, sum(CASE WHEN zone = 'ra' AND made THEN 1 ELSE 0 END) ra_m,
                                 sum(CASE WHEN zone = 'paint' THEN 1 ELSE 0 END) paint, sum(CASE WHEN zone = 'paint' AND made THEN 1 ELSE 0 END) paint_m,
                                 sum(CASE WHEN zone IN ('mid_short','mid_long') THEN 1 ELSE 0 END) mid, sum(CASE WHEN zone IN ('mid_short','mid_long') AND made THEN 1 ELSE 0 END) mid_m,
                                 sum(is3::int) three, sum(CASE WHEN is3 AND made THEN 1 ELSE 0 END) three_m
                          FROM shots s JOIN games g USING (gid) WHERE {gw}{extra} GROUP BY 1""", gp)
        tposs = db.q(f"""SELECT p.def AS team, count(*) n, sum(CASE WHEN outcome = 'turnover' THEN 1 ELSE 0 END) tov, sum(CASE WHEN outcome = 'ft_trip' THEN 1 ELSE 0 END) ft,
                                sum(fga - fgm) misses, sum(oreb) orebs FROM possessions p JOIN games g USING (gid)
                         WHERE {gw}{extra} AND p.outcome IN ('made_fg','missed_fg','ft_trip','turnover') GROUP BY 1""", gp)
        # league rates from the team tables (each shot counted once)
        S = {k: sum(r[k] for r in tshots) for k in ("n", "ra", "ra_m", "paint", "paint_m", "mid", "mid_m", "three", "three_m")}
        P = {k: sum(r[k] for r in tposs) for k in ("n", "tov", "ft", "misses", "orebs")}
        lg = {"rim_share": S["ra"] / max(1, S["n"]), "three_share": S["three"] / max(1, S["n"]), "rim_fg": S["ra_m"] / max(1, S["ra"]),
              "paint_fg": S["paint_m"] / max(1, S["paint"]), "mid_fg": S["mid_m"] / max(1, S["mid"]), "three_fg": S["three_m"] / max(1, S["three"]),
              "tov": P["tov"] / max(1, P["n"]), "ft": P["ft"] / max(1, P["n"]), "dreb": 1 - P["orebs"] / max(1, P["misses"])}
        self.league = lg
        specs = [  # key, numerator col, denominator col, league rate, kind, source rows
            ("rim_prevent", "ra", "n", lg["rim_share"], "share", shots), ("three_prevent", "three", "n", lg["three_share"], "share", shots),
            ("rim_lower", "ra_m", "ra", lg["rim_fg"], "rate", shots), ("paint_lower", "paint_m", "paint", lg["paint_fg"], "rate", shots),
            ("mid_lower", "mid_m", "mid", lg["mid_fg"], "rate", shots), ("three_lower", "three_m", "three", lg["three_fg"], "rate", shots),
            ("tov_force", "tov", "n", lg["tov"], "rate", poss), ("foul_give", "ft", "n", lg["ft"], "rate", poss)]
        self.players, self.teams, self.kappa = {}, {}, {}
        for key, num, den, lrate, kind, rows in specs:
            ks = np.array([r[num] for r in rows], float)
            ns = np.array([r[den] for r in rows], float)
            kappa = estimate_kappa(ks, ns, min_n=30)
            self.kappa[key] = kappa
            for r in rows:
                n, k = r[den], r[num]
                rate = _shrunk_rate(k, n, lrate, kappa)
                sd = _sd_rate(k, n, lrate, kappa)
                val = math.log(rate / lrate) if kind == "share" else _logit(rate) - _logit(lrate)
                d = self.players.setdefault(int(r["d"]), {"team": r["team"]})
                d[key] = {"v": float(val), "n": int(n), "sd": (float(sd / max(rate * (1 - rate), 1e-4)) if sd else None), "obs": (k / n) if n else None}
        # dreb from possession rows (misses -> orebs)
        ks = np.array([r["misses"] - r["orebs"] for r in poss], float)
        ns = np.array([r["misses"] for r in poss], float)
        kappa = estimate_kappa(ks, ns, min_n=30)
        self.kappa["dreb"] = kappa
        for r in poss:
            n, k = r["misses"], r["misses"] - r["orebs"]
            rate = _shrunk_rate(k, n, lg["dreb"], kappa)
            sd = _sd_rate(k, n, lg["dreb"], kappa)
            d = self.players.setdefault(int(r["d"]), {"team": r["team"]})
            d["dreb"] = {"v": float(_logit(rate) - _logit(lg["dreb"])), "n": int(n), "sd": (float(sd / max(rate * (1 - rate), 1e-4)) if sd else None), "obs": (k / n) if n else None}
        # team-level (structure), lightly shrunk (kappa / 4 of the player prior since teams have far more data)
        tmap = {r["team"]: r for r in tshots}
        pmap = {r["team"]: r for r in tposs}
        for team in set(tmap) | set(pmap):
            t = {}
            for key, num, den, lrate, kind, _ in specs:
                r = tmap.get(team) if num in ("ra", "three", "ra_m", "paint_m", "mid_m", "three_m") else pmap.get(team)
                if not r:
                    continue
                n, k = r[den], r[num]
                rate = _shrunk_rate(k, n, lrate, self.kappa[key] / 4)
                t[key] = {"v": float(math.log(rate / lrate) if kind == "share" else _logit(rate) - _logit(lrate)), "n": int(n)}
            r = pmap.get(team)
            if r:
                n, k = r["misses"], r["misses"] - r["orebs"]
                rate = _shrunk_rate(k, n, lg["dreb"], self.kappa["dreb"] / 4)
                t["dreb"] = {"v": float(_logit(rate) - _logit(lg["dreb"])), "n": int(n)}
            self.teams[team] = t
        return self

    # ------------------------------------------------------------------ expanding-window snapshots (honest training features)
    def fit_online(self, scope: Scope, date_before: str | None = None) -> "DefenseModel":
        """After fit(): build, for every game in scope, the indices a model would have had BEFORE that game (counts
        accumulated over earlier dates, same league rates and kappa). Training rows use these, so a defender's index
        never contains the outcome of the row it explains."""
        gw, gp = scope.game_where("g")
        extra = ""
        if date_before:
            extra = " AND g.date < ?"
            gp = gp + [date_before]
        shot_rows = db.q(f"""WITH sh AS (SELECT s.gid, g.date, s.zone, s.made, s.is3, s.def_lineup, s.opp AS dteam FROM shots s JOIN games g USING (gid) WHERE {gw}{extra}),
                             u AS (SELECT gid, date, UNNEST(string_split(def_lineup, '-')) d, dteam, zone, made, is3 FROM sh)
                             SELECT gid, date, d, any_value(dteam) AS team, count(*) n,
                                    sum(CASE WHEN zone = 'ra' THEN 1 ELSE 0 END) ra, sum(CASE WHEN zone = 'ra' AND made THEN 1 ELSE 0 END) ra_m,
                                    sum(CASE WHEN zone = 'paint' THEN 1 ELSE 0 END) paint, sum(CASE WHEN zone = 'paint' AND made THEN 1 ELSE 0 END) paint_m,
                                    sum(CASE WHEN zone IN ('mid_short','mid_long') THEN 1 ELSE 0 END) mid, sum(CASE WHEN zone IN ('mid_short','mid_long') AND made THEN 1 ELSE 0 END) mid_m,
                                    sum(is3::int) three, sum(CASE WHEN is3 AND made THEN 1 ELSE 0 END) three_m
                             FROM u WHERE d <> '' GROUP BY 1,2,3 ORDER BY date, gid""", gp)
        poss_rows = db.q(f"""WITH po AS (SELECT p.gid, g.date, p.def AS dteam, p.def_lineup, p.outcome, p.fga, p.fgm, p.oreb FROM possessions p JOIN games g USING (gid)
                                         WHERE {gw}{extra} AND p.outcome IN ('made_fg','missed_fg','ft_trip','turnover')),
                             u AS (SELECT gid, date, UNNEST(string_split(def_lineup, '-')) d, dteam, outcome, fga, fgm, oreb FROM po)
                             SELECT gid, date, d, any_value(dteam) AS team, count(*) n, sum(CASE WHEN outcome = 'turnover' THEN 1 ELSE 0 END) tov,
                                    sum(CASE WHEN outcome = 'ft_trip' THEN 1 ELSE 0 END) ft, sum(fga - fgm) misses, sum(oreb) orebs
                             FROM u WHERE d <> '' GROUP BY 1,2,3 ORDER BY date, gid""", gp)
        lg = self.league
        specs = [("rim_prevent", "ra", "n", lg["rim_share"], "share", "s"), ("three_prevent", "three", "n", lg["three_share"], "share", "s"),
                 ("rim_lower", "ra_m", "ra", lg["rim_fg"], "rate", "s"), ("paint_lower", "paint_m", "paint", lg["paint_fg"], "rate", "s"),
                 ("mid_lower", "mid_m", "mid", lg["mid_fg"], "rate", "s"), ("three_lower", "three_m", "three", lg["three_fg"], "rate", "s"),
                 ("tov_force", "tov", "pn", lg["tov"], "rate", "p"), ("foul_give", "ft", "pn", lg["ft"], "rate", "p"), ("dreb", "dreb_k", "misses", lg["dreb"], "rate", "p")]
        acc_p: dict[int, dict[str, float]] = {}
        acc_t: dict[str, dict[str, float]] = {}
        by_gid: dict[str, dict] = {}
        for r in poss_rows:
            r["dreb_k"] = r["misses"] - r["orebs"]
        games: dict[str, dict] = {}
        for r in shot_rows:
            games.setdefault(r["gid"], {"date": str(r["date"]), "s": [], "p": []})["s"].append(r)
        for r in poss_rows:
            games.setdefault(r["gid"], {"date": str(r["date"]), "s": [], "p": []})["p"].append(r)

        def idx_from(acc: dict, key, num, den, lrate, kind, kappa):
            n, k = acc.get(den, 0.0), acc.get(num, 0.0)
            rate = _shrunk_rate(k, n, lrate, kappa)
            return float(math.log(rate / lrate) if kind == "share" else _logit(rate) - _logit(lrate))
        for gid, g in sorted(games.items(), key=lambda kv: (kv[1]["date"], kv[0])):
            snap = {"p": {}, "t": {}}
            pids = {int(r["d"]) for r in g["s"]} | {int(r["d"]) for r in g["p"]}
            teams = {r["team"] for r in g["s"]} | {r["team"] for r in g["p"]}
            for pid in pids:
                a = acc_p.get(pid, {})
                snap["p"][pid] = [idx_from(a, key, num, den, lrate, kind, self.kappa[key]) for key, num, den, lrate, kind, _ in specs]
            for team in teams:
                a = acc_t.get(team, {})
                snap["t"][team] = [idx_from(a, key, num, den, lrate, kind, self.kappa[key] / 4) for key, num, den, lrate, kind, _ in specs]
            by_gid[gid] = snap
            cols = {"s": ("n", "ra", "ra_m", "paint", "paint_m", "mid", "mid_m", "three", "three_m"), "p": ("n", "tov", "ft", "misses", "dreb_k")}
            for src in ("s", "p"):
                for r in g[src]:
                    ap = acc_p.setdefault(int(r["d"]), {})
                    at = acc_t.setdefault(r["team"], {})
                    for col in cols[src]:
                        # shots and possessions both have an "n": keep them apart
                        name = col if src == "s" else ("pn" if col == "n" else col)
                        ap[name] = ap.get(name, 0.0) + (r[col] or 0)
                        at[name] = at.get(name, 0.0) + (r[col] or 0)
        self.by_game = by_gid
        return self

    # ------------------------------------------------------------------ queries
    def player_index(self, pid: int, key: str) -> float:
        return self.players.get(pid, {}).get(key, {}).get("v", 0.0)

    def player_sd(self, pid: int, key: str) -> float:
        d = self.players.get(pid, {}).get(key)
        if d and d.get("sd") is not None:
            return d["sd"]
        return 1.0 / math.sqrt(self.kappa.get(key, 300.0))

    def lineup(self, def_lineup: str | list, gid: str | None = None) -> dict:
        """Indices for a defensive five. With `gid` (a training row) the expanding-window snapshot BEFORE that game is
        used when available, so training features never see the row's own outcome."""
        pids = [int(x) for x in (def_lineup.split("-") if isinstance(def_lineup, str) else def_lineup) if str(x)]
        snap = self.by_game.get(gid) if gid else None
        if snap is not None:
            out = {}
            for i, key in enumerate(INDEX_KEYS):
                vals = [snap["p"].get(p, [0.0] * len(INDEX_KEYS))[i] for p in pids]
                out[key] = float(np.mean(vals)) if vals else 0.0
                out[key + "_sd"] = 1.0 / math.sqrt(self.kappa.get(key, 300.0))
                out[key + "_n"] = 0
            teams = [self.players.get(p, {}).get("team") for p in pids]
            team = max(set(t for t in teams if t), key=teams.count) if any(teams) else None
            out["team"] = team
            tv = snap["t"].get(team, [0.0] * len(INDEX_KEYS)) if team else [0.0] * len(INDEX_KEYS)
            for i, key in enumerate(INDEX_KEYS):
                out["team_" + key] = tv[i]
            return out
        out = {}
        for key in INDEX_KEYS:
            vals = [self.player_index(p, key) for p in pids]
            sds = [self.player_sd(p, key) for p in pids]
            out[key] = float(np.mean(vals)) if vals else 0.0
            out[key + "_sd"] = float(math.sqrt(sum(s * s for s in sds)) / max(1, len(sds))) if sds else 1.0
            out[key + "_n"] = int(min((self.players.get(p, {}).get(key, {}).get("n", 0) for p in pids), default=0))
        teams = [self.players.get(p, {}).get("team") for p in pids]
        team = max(set(t for t in teams if t), key=teams.count) if any(teams) else None
        out["team"] = team
        for key in INDEX_KEYS:
            out["team_" + key] = self.teams.get(team, {}).get(key, {}).get("v", 0.0) if team else 0.0
        return out

    def features(self, def_lineup, gid: str | None = None) -> list[float]:
        """Fixed-order numeric features for the fitted models."""
        L = self.lineup(def_lineup, gid)
        return [L[k] for k in INDEX_KEYS] + [L["team_" + k] for k in INDEX_KEYS]

    def to_dict(self) -> dict:
        return {"players": {str(k): v for k, v in self.players.items()}, "teams": self.teams, "league": self.league, "kappa": self.kappa}

    @classmethod
    def from_dict(cls, d: dict) -> "DefenseModel":
        m = cls()
        m.players = {int(k): v for k, v in d["players"].items()}
        m.teams, m.league, m.kappa = d["teams"], d["league"], d["kappa"]
        return m


FEATURE_NAMES = [f"def_{k}" for k in INDEX_KEYS] + [f"team_{k}" for k in INDEX_KEYS]
