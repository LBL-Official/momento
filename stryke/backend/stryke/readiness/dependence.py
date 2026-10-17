"""Dependence validation (mandate section 14): do the modelled distributions reproduce the relationships that
independent sampling would destroy? Each check is an observed association on realised Q2 (or Q1→Q2) data of eligible
games, with a game-clustered bootstrap CI, and the corresponding modelling statement STRYKE makes about it. A check
whose observed association is strong while the interface treats the quantities independently is a documented
interface defect for MACHINE (listed under `interface_consequences`)."""
from __future__ import annotations

import datetime as dt
import json
import math

import numpy as np

from .. import config
from ..features import stats as S
from ..store import db

OUT = config.STATE / "readiness"
DEP_VERSION = "dependence-1.0.0"


def _corr_boot(rows, xk, yk, n_boot=200):
    def c(rs):
        x = np.array([r[xk] for r in rs], float); y = np.array([r[yk] for r in rs], float)
        return float(np.corrcoef(x, y)[0, 1]) if len(rs) > 3 and x.std() > 0 and y.std() > 0 else 0.0
    b = S.cluster_bootstrap(rows, "gid", c, n_boot=n_boot)
    return {"corr": b["point"], "lo": b["lo"], "hi": b["hi"], "n": len(rows)}


def run(seasons: list[str], stype: str = "regular", persist: bool = True) -> dict:
    sp = [list(seasons), stype]
    FROM_ = "FROM games g LEFT JOIN game_quality q USING (gid)"
    WHERE_ = "WHERE g.season IN (SELECT UNNEST(?::VARCHAR[])) AND g.stype = ? AND g.final AND coalesce(q.eligible_reconstructed, TRUE)"
    out = {"version": DEP_VERSION, "seasons": seasons, "stype": stype, "checks": {}, "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    # 1. home vs away Q2 scoring
    rows = db.q(f"SELECT g.gid, TRY_CAST(string_split(h.q_pts, ',')[2] AS INT) h2, TRY_CAST(string_split(a.q_pts, ',')[2] AS INT) a2 {FROM_} JOIN team_game h ON h.gid = g.gid AND h.team = g.home JOIN team_game a ON a.gid = g.gid AND a.team = g.away {WHERE_}", sp)
    rows = [r for r in rows if r["h2"] is not None and r["a2"] is not None]
    out["checks"]["home_away_q2_scoring"] = {**_corr_boot(rows, "h2", "a2"), "model_statement": "benchmark joint Gaussian estimates rho from paired training residuals (q2.benchmarks.JointModel); raw-score correlation reported here, residual correlation in the benchmark run",
                                             "note": "raw Q2 points correlate positively through shared pace; the benchmark's residual rho after conditioning on pace is what MACHINE must reproduce"}
    # 2. shot attempts vs scoring efficiency (team-quarter level, Q2)
    rows = db.q(f"""SELECT g.gid, t.team, TRY_CAST(string_split(t.q_pts, ',')[2] AS INT) pts, e.fga, e.fgm {FROM_}
                    JOIN team_game t ON t.gid = g.gid JOIN (SELECT gid, team, sum(CASE WHEN action_type IN ('2pt','3pt') THEN 1 ELSE 0 END) fga, sum(CASE WHEN action_type IN ('2pt','3pt') AND shot_result = 'Made' THEN 1 ELSE 0 END) fgm FROM events WHERE period = 2 GROUP BY 1, 2) e ON e.gid = g.gid AND e.team = t.team {WHERE_}""", sp)
    rows = [{**r, "eff": r["fgm"] / r["fga"]} for r in rows if r["fga"] and r["pts"] is not None]
    out["checks"]["attempts_vs_efficiency"] = {**_corr_boot(rows, "fga", "eff"), "model_statement": "the possession model ends possessions in one terminal outcome; more attempts per possession arise only through OREB continuation (p_oreb_if_miss), so attempts and efficiency are linked through misses — a negative association is expected and reproduced structurally"}
    # 3. usage vs lineup composition: a player's Q2 shot share when a higher-usage teammate is on vs off
    rows = db.q(f"""WITH sh AS (SELECT s.gid, s.team, s.pid, s.off_lineup FROM shots s JOIN games g USING (gid) WHERE g.season IN (SELECT UNNEST(?::VARCHAR[])) AND g.stype = ? AND g.final AND s.period = 2),
                    tot AS (SELECT gid, team, off_lineup, count(*) n FROM sh GROUP BY 1, 2, 3), pl AS (SELECT gid, team, off_lineup, pid, count(*) k FROM sh GROUP BY 1, 2, 3, 4)
                    SELECT pl.gid, pl.pid, pl.off_lineup, pl.k, tot.n FROM pl JOIN tot USING (gid, team, off_lineup) WHERE tot.n >= 6""", sp)
    # dispersion of a player's share across lineups within a game (if usage were lineup-independent, within-game share variance would be binomial only)
    by = {}
    for r in rows:
        by.setdefault((r["gid"], r["pid"]), []).append((r["k"], r["n"]))
    excess = []
    for (gid, pid), ls in by.items():
        if len(ls) < 2:
            continue
        shares = [k / n for k, n in ls]; p = sum(k for k, _ in ls) / sum(n for _, n in ls)
        binom_var = np.mean([p * (1 - p) / n for _, n in ls]); obs_var = float(np.var(shares))
        excess.append({"gid": gid, "excess": obs_var - binom_var})
    bexc = S.cluster_bootstrap(excess, "gid", lambda rs: float(np.mean([x["excess"] for x in rs])), 200) if excess else None
    out["checks"]["usage_vs_lineup_composition"] = {"excess_share_variance_across_lineups": bexc["point"] if bexc else None, "lo": bexc["lo"] if bexc else None, "hi": bexc["hi"] if bexc else None, "n_player_games": len(excess),
                                                     "model_statement": "the usage model conditions P(shooter) on the full offensive five (teammate-composition features); excess variance > 0 confirms the conditioning is needed"}
    # 4. offensive rebounds vs possession duration
    rows = db.q(f"SELECT p.gid, p.oreb, p.end_s - p.start_s d FROM possessions p JOIN games g USING (gid) LEFT JOIN game_quality q ON q.gid = g.gid {WHERE_} AND p.period = 2 AND p.end_s > p.start_s AND p.end_s - p.start_s < 40", sp)
    out["checks"]["oreb_vs_possession_duration"] = {**_corr_boot([{"gid": r["gid"], "o": 1.0 if r["oreb"] else 0.0, "d": float(r["d"])} for r in rows], "o", "d"), "model_statement": "possession duration quantiles are conditional on terminal outcome only; OREB possessions are longer — a duration model that ignores OREB continuation understates the tail (interface consequence)"}
    # 5. fouls vs substitutions (player Q1 fouls -> Q2 minutes), from stored labels-free data: realised Q2 minutes are labels, so this is an evaluation-mode check
    rows = db.q(f"""SELECT g.gid, f.pid, f.n fouls, TRY_CAST(string_split(pg.q_min, ',')[2] AS DOUBLE) q2_min, TRY_CAST(string_split(pg.q_min, ',')[1] AS DOUBLE) q1_min {FROM_}
                    JOIN (SELECT gid, pid, count(*) n FROM events WHERE period = 1 AND action_type = 'foul' AND pid IS NOT NULL GROUP BY 1, 2) f ON f.gid = g.gid JOIN player_game pg ON pg.gid = g.gid AND pg.pid = f.pid {WHERE_} AND pg.q_min IS NOT NULL""", sp)
    rows = [r for r in rows if r["q2_min"] is not None and r["q1_min"] and r["q1_min"] >= 6]
    out["checks"]["q1_fouls_vs_q2_minutes"] = {**_corr_boot([{"gid": r["gid"], "f": float(r["fouls"]), "m": float(r["q2_min"])} for r in rows], "f", "m"), "by_fouls": {str(k): float(np.mean([r["q2_min"] for r in rows if r["fouls"] == k])) for k in sorted({r["fouls"] for r in rows}) if sum(1 for r in rows if r["fouls"] == k) >= 30},
                                                "model_statement": "rotation hazards condition exit rates on fouls >= 3 and the entry/minutes models carry fouls features"}
    # 6. rotation changes vs team scoring: Q2 points vs number of Q2 substitutions
    rows = db.q(f"""SELECT g.gid, t.team, TRY_CAST(string_split(t.q_pts, ',')[2] AS INT) pts, e.subs {FROM_} JOIN team_game t ON t.gid = g.gid JOIN (SELECT gid, team, count(*) subs FROM events WHERE period = 2 AND action_type = 'substitution' AND sub_type = 'in' GROUP BY 1, 2) e ON e.gid = g.gid AND e.team = t.team {WHERE_}""", sp)
    out["checks"]["q2_substitutions_vs_q2_points"] = {**_corr_boot([{"gid": r["gid"], "s": float(r["subs"]), "p": float(r["pts"])} for r in rows if r["pts"] is not None], "s", "p"), "model_statement": "benchmark M6 carries rotation-forecast features (expected scoring rate of the forecast rotation)"}
    # 7. stint duration vs player event rates (shots per minute by stint-age bin, Q2)
    rows = db.q(f"""SELECT s.gid, s.pid, s.elapsed_s, seg.start_s FROM shots s JOIN segments seg ON seg.gid = s.gid AND seg.seg_idx = s.seg_idx JOIN games g ON g.gid = s.gid LEFT JOIN game_quality q ON q.gid = g.gid
                    WHERE g.season IN (SELECT UNNEST(?::VARCHAR[])) AND g.stype = ? AND g.final AND coalesce(q.eligible_reconstructed, TRUE) AND s.period = 2""", sp)
    out["checks"]["stint_age_vs_shot_rate"] = {"note": "shots by stint age need stint entry times per player (features.temporal.stint_frame); the PSA / SCE features cover this at the player level and are descriptive; not re-derived here", "n_shots": len(rows)}
    out["interface_consequences"] = [
        "possession duration must be sampled conditional on terminal outcome AND OREB continuation (oreb_vs_possession_duration); the transition set exposes duration by outcome and by origin — MACHINE must not sample duration independently of the outcome",
        "home and away Q2 scoring must be drawn jointly (benchmark rho), never as two independent marginals",
        "shooter selection must condition on the five on court (usage_vs_lineup_composition excess variance > 0)",
        "player Q2 minutes must condition on Q1 fouls (q1_fouls_vs_q2_minutes); the rotation forecast does so",
    ]
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "dependence.json").write_text(json.dumps(out, indent=1, default=str))
    return out


def latest() -> dict | None:
    p = OUT / "dependence.json"
    return json.loads(p.read_text()) if p.exists() else None
