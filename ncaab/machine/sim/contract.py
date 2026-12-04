"""Point-in-time pregame contract (expected team points + pace) from PRIOR 2026-27 games only, for the simulator's own validation and as a
fallback when a registry Forecast carries no `live_prior`. Not a model: shrunken team form (k=8 games, same rule as lcommon.derive) + a home term
fitted on DEV games. A registry Forecast's `extras["live_prior"]` (contract ncaab-live-prior/1.0: mu_home_points, mu_away_points,
pace_poss_per_team) replaces it whenever present (`from_live_prior`).
"""
from __future__ import annotations
import numpy as np
import pandas as pd

K = 8.0
BOX_FTA = 0.44


def team_games(segments: pd.DataFrame, games: pd.DataFrame) -> pd.DataFrame:
    """One row per (game, team): date, pts for / against, box possessions (fga - oreb + tov + 0.44 fta), home flag."""
    s = segments[segments.cens == 0]
    fga = s.outcome.isin(["m2", "m3", "x2", "x3"]).astype(int)
    d = pd.DataFrame({"game_id": s.game_id, "off_home": s.off_home, "fga": fga, "oreb": s.oreb + s.ft_oreb, "tov": (s.outcome == "tov").astype(int),
                      "fta": s.nft, "pts": s.pts})
    a = d.groupby(["game_id", "off_home"]).sum().reset_index()
    a["poss"] = a.fga - a.oreb + a.tov + BOX_FTA * a.fta
    g = games.set_index("game_id")
    rows = []
    for side, tcol, ocol in ((1, "home", "away"), (0, "away", "home")):
        x = a[a.off_home == side].set_index("game_id")
        o = a[a.off_home == 1 - side].set_index("game_id")
        r = pd.DataFrame({"team": g.loc[x.index, tcol].values, "opp": g.loc[x.index, ocol].values, "pts": x.pts.values, "pts_against": o.pts.reindex(x.index).values,
                          "poss": x.poss.values, "home": side, "neutral": g.loc[x.index, "neutral"].values, "date": g.loc[x.index, "date_et"].astype(str).values}, index=x.index)
        rows.append(r.reset_index())
    return pd.concat(rows).sort_values(["date", "game_id"]).reset_index(drop=True)


class Form:
    """As-of team form. `at(date, home, away, neutral)` uses games with date STRICTLY before `date` (PIT)."""

    def __init__(self, tg: pd.DataFrame, hca: float = 0.0):
        self.tg, self.hca = tg, hca
        self.cal = {"margin": (0.0, 1.0), "total": (0.0, 1.0)}      # affine maps fitted on late-DEV games: actual = a + b * form
        self.dates = tg.date.values

    def at(self, date: str, home: str, away: str, neutral: bool = False):
        prior = self.tg[self.dates < str(date)]
        if prior.empty:
            return None
        L_pts, L_poss = prior.pts.mean(), prior.poss.mean()

        def stat(t):
            x = prior[prior.team == t]
            n = len(x)
            w = n / (n + K)
            return n, w * (x.pts.mean() - L_pts) if n else 0.0, w * (x.pts_against.mean() - L_pts) if n else 0.0, w * (x.poss.mean() - L_poss) if n else 0.0
        nh, oh, dh, ph = stat(str(home))
        na, oa, da, pa = stat(str(away))
        h = 0.0 if neutral else self.hca
        mu_h = L_pts + oh + da + h / 2
        mu_a = L_pts + oa + dh - h / 2
        am, bm = self.cal["margin"]
        at, bt = self.cal["total"]
        margin = am + bm * (mu_h - mu_a) if not neutral else bm * (mu_h - mu_a)
        total = at + bt * (mu_h + mu_a)
        mu_h, mu_a = (total + margin) / 2, (total - margin) / 2
        return {"mu_home_points": mu_h, "mu_away_points": mu_a, "pace_poss_per_team": L_poss + ph + pa, "n_home": nh, "n_away": na, "league_pts": L_pts, "league_poss": L_poss}


def fit_cal(form: Form, games: pd.DataFrame, dev_from: str, dev_end: str) -> dict:
    """Affine calibration of the form-based contract on DEV games dated dev_from..dev_end (both teams with >= 3 prior games): actual margin = a + b *
    form margin (non-neutral games; a = the home term), actual total = c + d * form total. Applied unchanged to EVAL. This calibrates the CONTRACT,
    not the simulator; a registry Forecast's own live_prior replaces it."""
    xm, ym, xt, yt = [], [], [], []
    for g in games.itertuples():
        d = str(g.date_et)
        if d < dev_from or d > dev_end:
            continue
        c = form.at(d, g.home, g.away, True)
        if c is None or min(c["n_home"], c["n_away"]) < 3:
            continue
        if not g.neutral:
            xm.append(c["mu_home_points"] - c["mu_away_points"]); ym.append(g.home_final - g.away_final)
        xt.append(c["mu_home_points"] + c["mu_away_points"]); yt.append(g.home_final + g.away_final)
    bm, am = np.polyfit(xm, ym, 1)
    bt, at = np.polyfit(xt, yt, 1)
    form.cal = {"margin": (float(am), float(bm)), "total": (float(at), float(bt))}
    return {"margin": form.cal["margin"], "total": form.cal["total"], "n_margin": len(xm), "n_total": len(xt)}


def from_live_prior(lp: dict) -> dict:
    return {"mu_home_points": lp["mu_home_points"], "mu_away_points": lp["mu_away_points"], "pace_poss_per_team": lp.get("pace_poss_per_team")}
