"""Cutoff-eligible Q2 12:00 feature frame (mandate sections 8, 12, 13): one row per final game x team.

Knowledge rule (no exceptions): a pregame prior for game G uses only games with date < G.date (team and league
expanding means inside the season; the previous season's full-season mean as the cross-season fallback) and the
latest official injury-report status published before the tip; Q1 evidence uses only period-1 events of G. Nothing
from period 2 onward of G, no final box fields, no later games. Every row carries `knowledge` describing the prior
coverage (cold start when fewer than MIN_PRIOR_GAMES prior games exist and no previous-season prior).

Feature groups (used by benchmarks / assimilation / ablations):
  league   league expanding Q1/Q2/possession means as of the date (+ previous-season fallback)
  team     team expanding Q2 for/against, full-game offence/defence PPP, pace, last-10 Q2 for/against, home flag, rest days
  q1       Q1 evidence: points for/against, possessions, shots by value, xPTS (league zone rates as of date), FT, TOV, OREB, fouls,
           substitutions, bench minutes, starters deviation vs the previous game, Q1 minutes surprise of the rotation
  injury   latest pre-tip report: #rotation players OUT / questionable / doubtful (NULL when no report coverage)
  rot/adv  rotation-forecast and advanced-feature groups are added per game by enrich() (expensive; acceptance subset)
"""
from __future__ import annotations

import datetime as dt
import json
import math

from ..store import db
from . import store as QS

FEATURE_VERSION = "q2-features-1.0.0"
MIN_PRIOR_GAMES = 8
STYPES = ("regular", "playoffs", "playin", "cup")
ZONE_PRIOR = {"ra": 0.64, "paint": 0.43, "mid_short": 0.42, "mid_long": 0.40, "corner3": 0.38, "atb3": 0.35}
PRIOR_K = 300.0        # pseudo-shots toward the zone prior (previous season when available, else the constants above)
GROUPS = {
    "league": ["lg_q2_mean", "lg_q1_mean", "lg_poss_q_mean", "lg_q2_sd"],
    "team": ["t_q2_for", "t_q2_against", "t_off_ppp", "t_def_ppp", "t_pace", "t_l10_q2_for", "t_l10_q2_against", "is_home", "rest_days", "t_prior_games", "t_q1_for", "t_q1_against", "t_q2_for_prev", "t_q2_against_prev"],
    "q1": ["q1_for", "q1_against", "q1_poss_for", "q1_poss_against", "q1_ppp_for", "q1_ppp_against", "q1_fga", "q1_fg3a", "q1_fgm", "q1_fg3m", "q1_fta", "q1_ftm", "q1_tov", "q1_oreb", "q1_pf", "q1_xpts", "q1_xpts_against",
           "q1_shot_surprise", "q1_shot_surprise_against", "q1_subs", "q1_bench_min_share", "q1_starters_dev", "q1_minutes_surprise", "q1_expected_min_absent", "q1_for_surprise", "q1_against_surprise", "q1_pace_surprise"],
    "injury": ["inj_out_rot", "inj_quest_rot", "inj_doubt_rot", "inj_report_coverage"],
}

_SQL = r"""
WITH g AS (
  SELECT gid, season, stype, date, tip, home, away, length_s, periods,
         CAST(substr(season, 1, 4) AS INTEGER) - 1 AS py
  FROM games WHERE final AND stype IN ('regular', 'playoffs', 'playin', 'cup') AND periods >= 2),
gs AS (SELECT *, printf('%d-%02d', py, (py + 1) % 100) AS prev_season FROM g),
tg AS (
  SELECT t.gid, t.team, t.opp, t.home AS is_home, gs.season, gs.stype, gs.date, gs.tip, gs.prev_season, t.pts, t.poss, t.starters,
         TRY_CAST(string_split(t.q_pts, ',')[1] AS INTEGER) AS q1_for, TRY_CAST(string_split(t.q_pts, ',')[2] AS INTEGER) AS q2_for,
         gs.length_s
  FROM team_game t JOIN gs USING (gid)),
tg2 AS (
  SELECT a.*, b.q1_for AS q1_against, b.q2_for AS q2_against, b.pts AS pts_against, b.poss AS poss_against
  FROM tg a JOIN tg b ON a.gid = b.gid AND a.team <> b.team),
-- Q1 possessions
p1 AS (SELECT gid, off AS team, count(*) AS q1_poss FROM possessions WHERE period = 1 GROUP BY 1, 2),
-- Q1 event counts
e1 AS (
  SELECT gid, team,
         sum(CASE WHEN action_type IN ('2pt', '3pt') THEN 1 ELSE 0 END) AS q1_fga,
         sum(CASE WHEN action_type = '3pt' THEN 1 ELSE 0 END) AS q1_fg3a,
         sum(CASE WHEN action_type IN ('2pt', '3pt') AND shot_result = 'Made' THEN 1 ELSE 0 END) AS q1_fgm,
         sum(CASE WHEN action_type = '3pt' AND shot_result = 'Made' THEN 1 ELSE 0 END) AS q1_fg3m,
         sum(CASE WHEN action_type = 'freethrow' THEN 1 ELSE 0 END) AS q1_fta,
         sum(CASE WHEN action_type = 'freethrow' AND shot_result = 'Made' THEN 1 ELSE 0 END) AS q1_ftm,
         sum(CASE WHEN action_type = 'turnover' THEN 1 ELSE 0 END) AS q1_tov,
         sum(CASE WHEN action_type = 'rebound' AND sub_type = 'offensive' THEN 1 ELSE 0 END) AS q1_oreb,
         sum(CASE WHEN action_type = 'foul' AND coalesce(sub_type, '') NOT IN ('technical') THEN 1 ELSE 0 END) AS q1_pf,
         sum(CASE WHEN action_type = 'substitution' AND sub_type = 'in' THEN 1 ELSE 0 END) AS q1_subs
  FROM events WHERE period = 1 AND team IS NOT NULL GROUP BY 1, 2),
-- league zone make rates as of date (expanding within season, shrunk toward the previous season's rate)
zd AS (SELECT gs.season, gs.date, s.zone, count(*) AS n, sum(CASE WHEN s.made THEN 1 ELSE 0 END) AS m FROM shots s JOIN gs USING (gid) WHERE s.zone IS NOT NULL GROUP BY 1, 2, 3),
zc AS (SELECT season, date, zone, sum(n) OVER w AS n_cum, sum(m) OVER w AS m_cum FROM zd WINDOW w AS (PARTITION BY season, zone ORDER BY date ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)),
zp AS (SELECT season, zone, sum(n) AS n, sum(m) AS m FROM zd GROUP BY 1, 2),
s1 AS (
  SELECT s.gid, s.team, s.zone, s.is3, s.made, gs.season, gs.date, gs.prev_season FROM shots s JOIN gs USING (gid) WHERE s.period = 1 AND s.zone IS NOT NULL),
s1r AS (
  SELECT s1.gid, s1.team, s1.is3, s1.made, s1.zone, zc.n_cum, zc.m_cum, zp.n AS pn, zp.m AS pm
  FROM s1 ASOF LEFT JOIN zc ON s1.season = zc.season AND s1.zone = zc.zone AND s1.date > zc.date
  LEFT JOIN zp ON zp.season = s1.prev_season AND zp.zone = s1.zone),
x1 AS (
  SELECT gid, team, sum(CASE WHEN is3 THEN 3.0 ELSE 2.0 END * ((coalesce(m_cum, 0) + {K} * coalesce(pm / nullif(pn, 0), CASE zone WHEN 'ra' THEN 0.64 WHEN 'paint' THEN 0.43 WHEN 'mid_short' THEN 0.42 WHEN 'mid_long' THEN 0.40 WHEN 'corner3' THEN 0.38 ELSE 0.35 END)) / (coalesce(n_cum, 0) + {K}))) AS q1_xpts,
         sum(CASE WHEN is3 THEN 3.0 ELSE 2.0 END * CASE WHEN made THEN 1 ELSE 0 END) AS q1_fg_pts
  FROM s1r GROUP BY 1, 2),
-- Q1 minutes per player (box q_min string) and prior expanding Q1 minutes per player within the season
pm AS (
  SELECT pg.gid, pg.pid, pg.team, gs.season, gs.date, pg.starter, TRY_CAST(string_split(pg.q_min, ',')[1] AS DOUBLE) AS q1_min, pg.min AS game_min
  FROM player_game pg JOIN gs USING (gid)),
pmw AS (
  SELECT *, avg(q1_min) OVER w AS prior_q1_min, count(*) OVER w AS prior_n, avg(game_min) OVER w AS prior_mpg
  FROM pm WINDOW w AS (PARTITION BY pid, season ORDER BY date, gid ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)),
pms AS (
  SELECT gid, team,
         sum(CASE WHEN prior_n >= 3 AND coalesce(q1_min, 0) > 0 THEN abs(q1_min - prior_q1_min) ELSE 0 END) AS q1_minutes_surprise,
         sum(CASE WHEN prior_n >= 3 AND coalesce(q1_min, 0) = 0 AND prior_q1_min >= 4 THEN prior_q1_min ELSE 0 END) AS q1_expected_min_absent,
         sum(CASE WHEN NOT coalesce(starter, FALSE) THEN coalesce(q1_min, 0) ELSE 0 END) / nullif(sum(coalesce(q1_min, 0)), 0) AS q1_bench_min_share
  FROM pmw GROUP BY 1, 2),
-- injury: latest pre-tip status per player (season >= 2019-20 only has rows); rotation = prior mpg >= 15
inj AS (
  SELECT h.gid, h.pid, h.team, arg_max(h.status, h.known_at) AS status FROM player_availability_history h JOIN gs USING (gid) WHERE h.known_at <= gs.tip GROUP BY 1, 2, 3),
injr AS (
  SELECT i.gid, i.team, sum(CASE WHEN i.status = 'out' AND coalesce(w.prior_mpg, 0) >= 15 THEN 1 ELSE 0 END) AS inj_out_rot,
         sum(CASE WHEN i.status = 'questionable' AND coalesce(w.prior_mpg, 0) >= 15 THEN 1 ELSE 0 END) AS inj_quest_rot,
         sum(CASE WHEN i.status = 'doubtful' AND coalesce(w.prior_mpg, 0) >= 15 THEN 1 ELSE 0 END) AS inj_doubt_rot, count(*) AS inj_rows
  FROM inj i LEFT JOIN pmw w ON w.gid = i.gid AND w.pid = i.pid GROUP BY 1, 2),
injcov AS (SELECT gs.season, count(DISTINCT i.gid) AS games_with_rows, count(DISTINCT gs.gid) AS games FROM gs LEFT JOIN inj i USING (gid) GROUP BY 1),
-- team expanding priors within the season (strictly earlier dates) and last-10
base AS (
  SELECT t.*, coalesce(p1.q1_poss, 0) AS q1_poss_for, coalesce(p1o.q1_poss, 0) AS q1_poss_against, e1.q1_fga, e1.q1_fg3a, e1.q1_fgm, e1.q1_fg3m, e1.q1_fta, e1.q1_ftm, e1.q1_tov, e1.q1_oreb, e1.q1_pf, e1.q1_subs,
         x1.q1_xpts, x1.q1_fg_pts, x1o.q1_xpts AS q1_xpts_against, x1o.q1_fg_pts AS q1_fg_pts_against, pms.q1_minutes_surprise, pms.q1_expected_min_absent, pms.q1_bench_min_share,
         injr.inj_out_rot, injr.inj_quest_rot, injr.inj_doubt_rot, injr.inj_rows,
         lag(t.starters) OVER (PARTITION BY t.team, t.season ORDER BY t.date, t.gid) AS prev_starters,
         lag(t.date) OVER (PARTITION BY t.team, t.season ORDER BY t.date, t.gid) AS prev_date
  FROM tg2 t LEFT JOIN p1 ON p1.gid = t.gid AND p1.team = t.team LEFT JOIN p1 p1o ON p1o.gid = t.gid AND p1o.team = t.opp
  LEFT JOIN e1 ON e1.gid = t.gid AND e1.team = t.team LEFT JOIN x1 ON x1.gid = t.gid AND x1.team = t.team LEFT JOIN x1 x1o ON x1o.gid = t.gid AND x1o.team = t.opp
  LEFT JOIN pms ON pms.gid = t.gid AND pms.team = t.team LEFT JOIN injr ON injr.gid = t.gid AND injr.team = t.team),
tw AS (
  SELECT b.*,
         count(*) OVER wexp AS t_prior_games, avg(q2_for) OVER wexp AS t_q2_for, avg(q2_against) OVER wexp AS t_q2_against,
         avg(q1_for) OVER wexp AS t_q1_for, avg(q1_against) OVER wexp AS t_q1_against,
         sum(pts) OVER wexp / nullif(sum(poss) OVER wexp, 0) AS t_off_ppp, sum(pts_against) OVER wexp / nullif(sum(poss_against) OVER wexp, 0) AS t_def_ppp,
         avg(poss * 2880.0 / nullif(length_s, 0)) OVER wexp AS t_pace,
         avg(q2_for) OVER w10 AS t_l10_q2_for, avg(q2_against) OVER w10 AS t_l10_q2_against,
         avg(q1_poss_for) OVER wexp AS t_q1_poss_for
  FROM base b
  WINDOW wexp AS (PARTITION BY team, season ORDER BY date, gid ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING),
         w10 AS (PARTITION BY team, season ORDER BY date, gid ROWS BETWEEN 10 PRECEDING AND 1 PRECEDING)),
-- previous-season team means (full season, regular)
tprev AS (SELECT t.team, gs.season, avg(TRY_CAST(string_split(t.q_pts, ',')[2] AS INTEGER)) AS q2_for_prev, avg(o.q2a) AS q2_against_prev
          FROM team_game t JOIN gs USING (gid) JOIN (SELECT gid, team, TRY_CAST(string_split(q_pts, ',')[2] AS INTEGER) AS q2a FROM team_game) o ON o.gid = t.gid AND o.team <> t.team
          WHERE gs.stype = 'regular' GROUP BY 1, 2),
-- league daily totals and expanding means as of date (strictly before the date)
ld AS (SELECT season, date, count(*) AS n, sum(q2_for) AS q2, sum(q1_for) AS q1, sum(q1_poss_for) AS pq, sum(q2_for * q2_for) AS q2sq FROM base GROUP BY 1, 2),
lc AS (SELECT season, date, sum(n) OVER w AS n_cum, sum(q2) OVER w AS q2_cum, sum(q1) OVER w AS q1_cum, sum(pq) OVER w AS pq_cum, sum(q2sq) OVER w AS q2sq_cum FROM ld WINDOW w AS (PARTITION BY season ORDER BY date ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)),
lp AS (SELECT season, avg(q2_for) AS q2_prev, avg(q1_for) AS q1_prev, avg(q1_poss_for) AS pq_prev, stddev_samp(q2_for) AS q2_sd_prev FROM base WHERE stype = 'regular' GROUP BY 1),
fin AS (
  SELECT tw.*, lc.n_cum AS lg_n, lc.q2_cum / nullif(lc.n_cum, 0) AS lg_q2_mean_season, lc.q1_cum / nullif(lc.n_cum, 0) AS lg_q1_mean_season, lc.pq_cum / nullif(lc.n_cum, 0) AS lg_poss_q_mean_season,
         sqrt(greatest(lc.q2sq_cum / nullif(lc.n_cum, 0) - (lc.q2_cum / nullif(lc.n_cum, 0)) * (lc.q2_cum / nullif(lc.n_cum, 0)), 0)) AS lg_q2_sd_season,
         lp.q2_prev AS lg_q2_prev, lp.q1_prev AS lg_q1_prev, lp.pq_prev AS lg_pq_prev, lp.q2_sd_prev AS lg_q2_sd_prev,
         tprev.q2_for_prev AS t_q2_for_prev, tprev.q2_against_prev AS t_q2_against_prev, injcov.games_with_rows AS inj_games_with_rows, injcov.games AS inj_games
  FROM tw ASOF LEFT JOIN lc ON tw.season = lc.season AND tw.date > lc.date
  LEFT JOIN lp ON lp.season = tw.prev_season LEFT JOIN tprev ON tprev.team = tw.team AND tprev.season = tw.prev_season LEFT JOIN injcov ON injcov.season = tw.season)
SELECT * FROM fin WHERE season IN (SELECT UNNEST(?::VARCHAR[])) ORDER BY date, gid, team
"""


def _f(v, d=None):
    return d if v is None else float(v)


def _shrink(team_mean, n, prior_mean, k=10.0):
    """Team expanding mean shrunk toward the cross-season / league prior with k pseudo-games."""
    if team_mean is None and prior_mean is None:
        return None
    if team_mean is None:
        return float(prior_mean)
    if prior_mean is None:
        return float(team_mean)
    n = n or 0
    return (float(team_mean) * n + float(prior_mean) * k) / (n + k)


def build(seasons: list[str], persist: bool = True, progress=None) -> dict:
    """Compute and persist the frame for the seasons (idempotent per game x team)."""
    QS.ensure()
    from ..availability import store as AS
    AS.ensure()   # player_availability_history may not exist yet on a fresh store
    sql = _SQL.replace("{K}", str(PRIOR_K))
    rows = db.q(sql, [list(seasons)])
    out = []
    import decimal
    for r in rows:
        for k, v in r.items():
            if isinstance(v, decimal.Decimal):
                r[k] = float(v)
        lg_q2 = r["lg_q2_mean_season"]; lg_prev = r["lg_q2_prev"]
        n_lg = r["lg_n"] or 0
        cold = (r["t_prior_games"] or 0) < MIN_PRIOR_GAMES and r["t_q2_for_prev"] is None
        knowledge = {"team_prior_games": int(r["t_prior_games"] or 0), "league_prior_games": int(n_lg), "has_prev_season": r["t_q2_for_prev"] is not None, "cold_start": bool(cold),
                     "injury_coverage": bool(r["inj_games_with_rows"]) and r["inj_games_with_rows"] / max(1, r["inj_games"]) > 0.5}
        # league prior as of date: expanding season mean shrunk toward the previous season (30 pseudo-games)
        lg_q2_mean = _shrink(lg_q2, n_lg, lg_prev, 30.0); lg_q1_mean = _shrink(r["lg_q1_mean_season"], n_lg, r["lg_q1_prev"], 30.0); lg_pq = _shrink(r["lg_poss_q_mean_season"], n_lg, r["lg_pq_prev"], 30.0)
        lg_sd = r["lg_q2_sd_season"] if (n_lg >= 60 and r["lg_q2_sd_season"]) else (r["lg_q2_sd_prev"] or 7.5)
        tq2f = _shrink(r["t_q2_for"], r["t_prior_games"], r["t_q2_for_prev"] if r["t_q2_for_prev"] is not None else lg_q2_mean)
        tq2a = _shrink(r["t_q2_against"], r["t_prior_games"], r["t_q2_against_prev"] if r["t_q2_against_prev"] is not None else lg_q2_mean)
        tq1f = _shrink(r["t_q1_for"], r["t_prior_games"], lg_q1_mean); tq1a = _shrink(r["t_q1_against"], r["t_prior_games"], lg_q1_mean)
        q1_for = r["q1_for"]; q1_against = r["q1_against"]
        prev_st = set((r["prev_starters"] or "").split(",")) - {""}; cur_st = set((r["starters"] or "").split(",")) - {""}
        feat = {
            # league
            "lg_q2_mean": lg_q2_mean, "lg_q1_mean": lg_q1_mean, "lg_poss_q_mean": lg_pq, "lg_q2_sd": _f(lg_sd),
            # team
            "t_q2_for": tq2f, "t_q2_against": tq2a, "t_off_ppp": _f(r["t_off_ppp"]), "t_def_ppp": _f(r["t_def_ppp"]), "t_pace": _f(r["t_pace"]),
            "t_l10_q2_for": _f(r["t_l10_q2_for"], tq2f), "t_l10_q2_against": _f(r["t_l10_q2_against"], tq2a), "is_home": 1.0 if r["is_home"] else 0.0,
            "rest_days": float(min(7, (r["date"] - r["prev_date"]).days)) if r["prev_date"] else 7.0, "t_prior_games": float(r["t_prior_games"] or 0),
            "t_q1_for": tq1f, "t_q1_against": tq1a, "t_q2_for_prev": _f(r["t_q2_for_prev"]), "t_q2_against_prev": _f(r["t_q2_against_prev"]),
            # q1 evidence
            "q1_for": _f(q1_for), "q1_against": _f(q1_against), "q1_poss_for": _f(r["q1_poss_for"]), "q1_poss_against": _f(r["q1_poss_against"]),
            "q1_ppp_for": (q1_for / r["q1_poss_for"]) if (q1_for is not None and r["q1_poss_for"]) else None, "q1_ppp_against": (q1_against / r["q1_poss_against"]) if (q1_against is not None and r["q1_poss_against"]) else None,
            "q1_fga": _f(r["q1_fga"], 0.0), "q1_fg3a": _f(r["q1_fg3a"], 0.0), "q1_fgm": _f(r["q1_fgm"], 0.0), "q1_fg3m": _f(r["q1_fg3m"], 0.0), "q1_fta": _f(r["q1_fta"], 0.0), "q1_ftm": _f(r["q1_ftm"], 0.0),
            "q1_tov": _f(r["q1_tov"], 0.0), "q1_oreb": _f(r["q1_oreb"], 0.0), "q1_pf": _f(r["q1_pf"], 0.0), "q1_subs": _f(r["q1_subs"], 0.0),
            "q1_xpts": _f(r["q1_xpts"]), "q1_xpts_against": _f(r["q1_xpts_against"]),
            "q1_shot_surprise": (r["q1_fg_pts"] - r["q1_xpts"]) if (r["q1_xpts"] is not None and r["q1_fg_pts"] is not None) else None,
            "q1_shot_surprise_against": (r["q1_fg_pts_against"] - r["q1_xpts_against"]) if (r["q1_xpts_against"] is not None and r["q1_fg_pts_against"] is not None) else None,
            "q1_bench_min_share": _f(r["q1_bench_min_share"]), "q1_starters_dev": float(len(cur_st - prev_st)) if prev_st else None,
            "q1_minutes_surprise": _f(r["q1_minutes_surprise"]), "q1_expected_min_absent": _f(r["q1_expected_min_absent"]),
            "q1_for_surprise": (q1_for - tq1f) if (q1_for is not None and tq1f is not None) else None, "q1_against_surprise": (q1_against - tq1a) if (q1_against is not None and tq1a is not None) else None,
            "q1_pace_surprise": (r["q1_poss_for"] - r["t_q1_poss_for"]) if (r["q1_poss_for"] is not None and r["t_q1_poss_for"] is not None) else None,
            # injury
            "inj_out_rot": _f(r["inj_out_rot"]) if knowledge["injury_coverage"] else None, "inj_quest_rot": _f(r["inj_quest_rot"]) if knowledge["injury_coverage"] else None,
            "inj_doubt_rot": _f(r["inj_doubt_rot"]) if knowledge["injury_coverage"] else None, "inj_report_coverage": 1.0 if (knowledge["injury_coverage"] and r["inj_rows"]) else 0.0,
        }
        feat = {k: (round(v, 6) if isinstance(v, float) else v) for k, v in feat.items()}   # deterministic payloads (DuckDB parallel sums vary in the last bit)
        out.append({"gid": r["gid"], "team": r["team"], "is_home": bool(r["is_home"]), "season": r["season"], "stype": r["stype"], "date": r["date"], "feature_version": FEATURE_VERSION,
                    "payload": QS.dumps({"features": feat, "targets_present": False, "knowledge": knowledge, "opp": r["opp"], "tip": r["tip"].isoformat() if r["tip"] else None}), "built_at": QS.now()})
    if persist:
        for i in range(0, len(out), 2000):
            chunk = out[i:i + 2000]
            QS.delete_where("q2_features", "gid IN (SELECT UNNEST(?::VARCHAR[]))", [[c["gid"] for c in chunk]])
            QS.insert_rows("q2_features", chunk)
            if progress:
                progress(f"q2 features {i + len(chunk)}/{len(out)}")
    return {"rows": len(out), "games": len({o["gid"] for o in out}), "feature_version": FEATURE_VERSION, "seasons": seasons}


def load(seasons: list[str] | None = None, gids: list[str] | None = None) -> list[dict]:
    w, p = ["TRUE"], []
    if seasons:
        w.append("season IN (SELECT UNNEST(?::VARCHAR[]))"); p.append(list(seasons))
    if gids:
        w.append("gid IN (SELECT UNNEST(?::VARCHAR[]))"); p.append(list(gids))
    rows = QS.q(f"SELECT gid, team, is_home, season, stype, date, feature_version, payload FROM q2_features WHERE {' AND '.join(w)} ORDER BY date, gid, team", p)
    for r in rows:
        r.update(json.loads(r.pop("payload")))
    return rows


def game_rows(seasons: list[str] | None = None, gids: list[str] | None = None) -> list[dict]:
    """One row per game with home/away feature dicts (the unit the joint benchmark models work on)."""
    rows = load(seasons, gids)
    by: dict[str, dict] = {}
    for r in rows:
        g = by.setdefault(r["gid"], {"gid": r["gid"], "season": r["season"], "stype": r["stype"], "date": r["date"], "home": None, "away": None, "home_team": None, "away_team": None, "tip": r.get("tip")})
        side = "home" if r["is_home"] else "away"
        g[side] = r["features"]; g[side + "_team"] = r["team"]; g[side + "_knowledge"] = r["knowledge"]
    return [g for g in by.values() if g["home"] and g["away"]]


def update_payload(gid: str, team: str, extra: dict) -> None:
    """Add a per-game feature group (rot_* / adv_*) to a stored row (used by enrich)."""
    r = QS.q("SELECT payload FROM q2_features WHERE gid = ? AND team = ?", [gid, team])
    if not r:
        return
    pl = json.loads(r[0]["payload"]); pl["features"].update(extra)
    pl.setdefault("enriched", []).append({"keys": sorted(extra), "at": QS.now().isoformat()})
    with db._lock:
        db.connect().execute("UPDATE q2_features SET payload = ? WHERE gid = ? AND team = ?", [QS.dumps(pl), gid, team])
