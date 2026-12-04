"""PIT feature builder. One row per (season, team, game, pool player).

PIT rule: every feature uses only games with date_et STRICTLY BEFORE the target game's date (same-day earlier games excluded; a
conservative date-level cutoff). Labels (minutes, played, started) are outcome labels and never enter a feature of the same game.

Pool of a team game = players who appeared for the team earlier this season  UNION  (2026-27 only) the team's roster snapshot
(rosters table, fetched 2026-11-04) so freshmen / incoming transfers with no games yet are present.  Players who appear in the box score but
are in neither set are `out_of_pool`; their minutes are reported (never silently dropped) and enter the simulator as one pseudo-player OTHER.
Prior-season inputs (season-1 box rows of the same athlete, any team) are INPUT history, not training data.
"""
from __future__ import annotations

import os
import pathlib
from collections import defaultdict

import duckdb
import numpy as np
import pandas as pd

ROOT = pathlib.Path(os.environ.get("NCAAB_STRYKE_DATA", "~/MomentoArchive/ncaab/machine/v1")).expanduser()
DB = ROOT / "db" / "ncaab_stryke.duckdb"
PF_PRIOR_MIN, PF_PRIOR_RATE = 60.0, 0.09          # shrink foul rate toward ~3.6 PF/40 with a 60-minute prior
PPM_PRIOR_MIN, PPM_PRIOR_RATE = 100.0, 0.35       # points per minute prior (team ~70 pts / 200 min)
SHRINK_K = 4.0                                    # games for the within-season weight f = n/(n+K) (fixed, not tuned)
FEATURES = ["f", "mpg_all", "mpg_played", "l5", "prev_min", "prev_played", "played_share", "log1p_streak", "ps_mpg", "ps_mpg_same", "transfer_in",
            "fresh", "exp_yrs", "on_roster", "ps_start_rate", "pf40", "ppm"]


def load(db=DB, memory="2GB"):
    c = duckdb.connect(str(db), read_only=True)
    c.execute(f"pragma memory_limit='{memory}'")
    pg = c.execute("""select p.season, p.game_id, p.team_id, p.athlete_id, p.display_name as name, coalesce(p.starter,false) as starter,
                      coalesce(p.did_not_play,false) as dnp, coalesce(p.minutes,0) as minutes, coalesce(p.pf,0) as pf, coalesce(p.pts,0) as pts,
                      strftime(g.date_et,'%Y-%m-%d') date, g.periods
                      from player_game p join games g using(game_id) where g.completed""").fetchdf()
    ro = c.execute("select season, team_id, athlete_id, full_name as name, class_year, experience_years, fetched_at_ns from rosters").fetchdf()
    tg = c.execute("select t.season, t.game_id, t.team_id, strftime(g.date_et,'%Y-%m-%d') date, g.periods, t.points from team_game t join games g using(game_id) where g.completed").fetchdf()
    return pg, ro, tg


def _prev(season):
    y = int(season[:4]) - 1
    return f"{y}-{str(y + 1)[2:]}"


def prior_table(pg):
    """(season, athlete) -> prior-season role of the athlete (the last team he logged most minutes for): mpg, team, start rate, games."""
    nb = pg[pg.minutes > 0].groupby(["season", "team_id"]).game_id.nunique().rename("team_games").reset_index()
    a = pg.groupby(["season", "athlete_id", "team_id"]).agg(mins=("minutes", "sum"), starts=("starter", "sum"), apps=("minutes", lambda s: (s > 0).sum())).reset_index()
    tgames = pg.groupby(["season", "team_id"]).game_id.nunique().rename("tg").reset_index()
    a = a.merge(tgames, on=["season", "team_id"])
    a["mpg"] = a.mins / a.tg
    a["start_rate"] = a.starts / a.tg
    a = a.sort_values(["season", "athlete_id", "mins"], ascending=[True, True, False]).drop_duplicates(["season", "athlete_id"])
    return {(r.season, r.athlete_id): (r.mpg, r.team_id, r.start_rate, r.tg) for r in a.itertuples()}


def build(pg, ro, season, with_prior=True, verbose=False, extra=None):
    """Rows for `season`. Returns (rows DataFrame, out_of_pool DataFrame with the unexplained player rows)."""
    prior = prior_table(pg) if with_prior else {}
    ps = _prev(season)
    s = pg[pg.season == season].copy()
    rosters = ro[ro.season == season]
    roster_by_team = {t: g for t, g in rosters.groupby("team_id")}
    has_roster = len(rosters) > 0
    # team game list (chronological) and box rows per team game
    s = s.sort_values(["date", "game_id"])
    tgs = s.groupby(["team_id", "game_id"], sort=False).agg(date=("date", "first"), periods=("periods", "first")).reset_index().sort_values(["team_id", "date", "game_id"])
    box = {k: g for k, g in s.groupby(["team_id", "game_id"], sort=False)}
    if extra:       # virtual UPCOMING team games (no box score): features only, labels stay 0 and must never be read
        add = pd.DataFrame([dict(team_id=t, game_id=g, date=d, periods=2) for t, g, d in extra])
        tgs = pd.concat([tgs, add], ignore_index=True).sort_values(["team_id", "date", "game_id"])
    _empty = s.iloc[0:0]
    rows, oop = [], []
    for team, gl in tgs.groupby("team_id", sort=False):
        hist = defaultdict(list)      # athlete -> [(gi, minutes, started, pf, pts)] for appearances
        names = {}
        rost = roster_by_team.get(team)
        rinfo = {}
        if rost is not None:
            for r in rost.itertuples():
                rinfo[r.athlete_id] = (None if pd.isna(r.class_year) else r.class_year, r.experience_years); names[r.athlete_id] = r.name
        recent = []                   # [dict(game_idx, five set)]
        for gi, g in enumerate(gl.itertuples()):
            date = g.date
            players = box.get((team, g.game_id), _empty)
            ptab = {r.athlete_id: r for r in players.itertuples()}
            pool = set(hist) | set(rinfo)
            prevfive = recent[-1] if recent else set()
            n_tg = gi
            for a in pool:
                h = hist.get(a, [])
                tot_min = sum(x[1] for x in h)
                napp = len(h)
                last = h[-1][0] if h else -1
                streak = (gi - 1 - last) if h else gi
                l5 = sum(x[1] for x in h if x[0] >= gi - 5) / max(min(5, gi), 1) if gi else 0.0
                prev_min = next((x[1] for x in reversed(h) if x[0] == gi - 1), 0.0) if gi else 0.0
                starts = sum(1 for x in h if x[2])
                pfs = sum(x[3] for x in h); ptss = sum(x[4] for x in h)
                p = prior.get((ps, a)) if with_prior else None
                ps_mpg, ps_team, ps_sr, ps_tg = p if p else (0.0, None, 0.0, 0)
                same = ps_team == team
                cls, exp_y = rinfo.get(a, (None, None))
                pr = ptab.get(a)
                played = bool(pr is not None and pr.minutes > 0)
                f = n_tg / (n_tg + SHRINK_K)
                rows.append(dict(season=season, game_id=g.game_id, team_id=team, date=date, periods=g.periods, athlete_id=a, name=names.get(a, ""), n_tg=n_tg,
                    f=f, mpg_all=tot_min / n_tg if n_tg else 0.0, mpg_played=tot_min / napp if napp else 0.0, l5=l5, prev_min=prev_min,
                    prev_played=float(prev_min > 0), played_share=napp / n_tg if n_tg else 0.0, log1p_streak=float(min(streak, 8)) ** 0.5,
                    ps_mpg=ps_mpg, ps_mpg_same=ps_mpg if same else 0.0, transfer_in=float(bool(p) and not same and ps_mpg > 0),
                    fresh=float(cls == "Freshman" and not p), exp_yrs=0.0 if pd.isna(exp_y) else float(exp_y),
                    on_roster=float(a in rinfo), ps_start_rate=ps_sr, has_prior=float(bool(p)),
                    pf40=(pfs + PF_PRIOR_RATE * PF_PRIOR_MIN) / (tot_min + PF_PRIOR_MIN) * 40.0, ppm=(ptss + PPM_PRIOR_RATE * PPM_PRIOR_MIN) / (tot_min + PPM_PRIOR_MIN),
                    start_rate=starts / n_tg if n_tg else 0.0, prev_start=float(a in prevfive), mean_min_typ=tot_min / n_tg if n_tg else 0.0,
                    # LABELS (outcome only)
                    y_min=float(pr.minutes) if pr is not None else 0.0, y_played=float(played), y_start=float(bool(pr is not None and pr.starter and played)), y_pf=float(pr.pf) if pr is not None else 0.0,
                    y_pts=float(pr.pts) if pr is not None else 0.0))
            for a, pr in ptab.items():
                if a not in pool and pr.minutes > 0:
                    oop.append(dict(season=season, game_id=g.game_id, team_id=team, date=date, athlete_id=a, y_min=float(pr.minutes), y_start=float(pr.starter)))
            # update state AFTER the game (labels become history only for later dates)
            five = set()
            for a, pr in ptab.items():
                if pr.minutes > 0:
                    hist[a].append((gi, float(pr.minutes), bool(pr.starter), float(pr.pf), float(pr.pts)))
                    names.setdefault(a, pr.name)
                    if pr.starter: five.add(a)
            recent.append(five if len(five) >= 3 else set())
    df = pd.DataFrame(rows)
    return df, pd.DataFrame(oop)
