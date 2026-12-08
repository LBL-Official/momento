"""[STRYKE-NCAAB fork of stryke/features/possession.py (NBA, read-only reference).] College rules: halves, team rebounds /
team turnovers are team-attributed, foul-drawing = FT trips credited to the shooter (no who-drew-the-foul on
non-shooting fouls), bonus from the half's team-foul count (1-and-1 from the 7th, double from the 10th), priors fitted
from the 2026-27 data in scope (PIT) instead of NBA constants.

Family C — possession & scoring efficiency: SCEV, ORRP, FGI, TSM, POE, TACR. Team-level quantities come from the
team frame; player-level quantities from the player's offensive possession frame (while on court / credited)."""
from __future__ import annotations

import math
from collections import Counter, defaultdict

import numpy as np

from . import db
from . import fam_common as FC
from . import frames as F
from . import stats as S
from .scope import Scope

TOV_TYPES = ("live_steal", "bad_pass", "lost_ball", "traveling", "offensive_foul", "out_of_bounds", "shot_clock", "other_dead")


_q = FC.q_label

_PRIOR_CACHE: dict[str, dict] = {}


def league_priors(scope: Scope) -> dict:
    """College priors FITTED on the scope's games (2026-27, PIT): league FT%, its between-player prior strength,
    league live-OREB rate and prior strength (team-level), foul-trip rate per offensive minute and its gamma prior
    strength (per player), and the second-chance prior strength. Each carries `fitted` (False = the documented
    fallback was used because the sample was too small)."""
    sc = scope.require("possessions")
    k = sc.key()
    if k in _PRIOR_CACHE:
        return _PRIOR_CACHE[k]
    gw, gp = sc.game_where("g")
    out = {"ft_pct": 0.70, "ft_kappa": 60.0, "orrp": 0.30, "orrp_kappa": 60.0, "trip_rate": 0.10, "trip_prior_min": 30.0, "scev_kappa": 40.0, "fitted": {}}
    ft = db.q(f"SELECT t.pid, sum(t.n) n, sum(t.made) k FROM ft_trips t JOIN games g USING (gid) WHERE {gw} AND t.type = 'shooting' AND t.pid IS NOT NULL GROUP BY 1", gp)
    if len(ft) >= 20 and sum(r["n"] for r in ft) >= 500:
        n = np.array([r["n"] for r in ft], float); kk = np.array([r["k"] for r in ft], float)
        from .shrink import estimate_kappa
        out["ft_pct"] = float(kk.sum() / n.sum()); out["ft_kappa"] = estimate_kappa(kk, n, min_n=10); out["fitted"]["ft"] = True
    oc = FC.player_on_court(sc)
    trips = {int(r["pid"]): r["n"] for r in db.q(f"SELECT t.pid, count(*) n FROM ft_trips t JOIN games g USING (gid) WHERE {gw} AND t.type = 'shooting' AND t.pid IS NOT NULL GROUP BY 1", gp)}
    ev, ex = [], []
    for pid, r in oc.items():
        if r["secs"] >= 300:
            ev.append(trips.get(pid, 0)); ex.append(r["secs"] / 60.0)
    if len(ev) >= 20:
        ev = np.array(ev, float); ex = np.array(ex, float)
        out["trip_rate"] = float(ev.sum() / ex.sum()); out["trip_prior_min"] = float(min(max(S.prior_exposure_from_population(ev, ex, 5.0), 5.0), 400.0)); out["fitted"]["trips"] = True
    tm = db.q(f"""WITH P AS (SELECT p.off, p.gid, p.poss_idx FROM possessions p JOIN games g USING (gid) WHERE {gw}),
                       reb AS (SELECT e.gid, e.poss_idx, e.sub_type FROM events e JOIN games g USING (gid) WHERE {gw} AND e.action_type = 'rebound' AND e.sub_type IN ('offensive', 'defensive'))
                  SELECT P.off AS team, sum(CASE WHEN reb.sub_type = 'offensive' THEN 1 ELSE 0 END) k, count(*) n FROM reb JOIN P USING (gid, poss_idx) GROUP BY 1""", gp + gp)
    if len(tm) >= 20 and sum(r["n"] for r in tm) >= 500:
        from .shrink import estimate_kappa
        n = np.array([r["n"] for r in tm], float); kk = np.array([r["k"] for r in tm], float)
        out["orrp"] = float(kk.sum() / n.sum()); out["orrp_kappa"] = estimate_kappa(kk, n, min_n=10); out["fitted"]["orrp"] = True
    _PRIOR_CACHE[k] = out
    if len(_PRIOR_CACHE) > 8:
        _PRIOR_CACHE.pop(next(iter(_PRIOR_CACHE)))
    return out


# ------------------------------------------------------------------ FEATURE 13 — Second-Chance Expected Value
def scev(scope: Scope, pid: int | None = None, team: str | None = None, league: list[dict] | None = None) -> dict:
    """Points scored AFTER an offensive rebound within the same possession, by stratum; player view = possessions
    where the player grabbed the rebound (credited), team view = all team OREB continuations."""
    gw, gp = scope.require("possessions").game_where("g")
    who = "e.pid = ?" if pid else "p.off = ?"
    credited = "e.pid IS NOT NULL AND e.pid <> 0" if pid else "TRUE"      # team view includes team rebounds
    key = pid if pid else team
    rows = db.q(f"""
        WITH ob AS (SELECT e.gid, e.poss_idx, e.pid AS rebounder, e.elapsed_s AS t_reb, e.score_home, e.score_away, row_number() OVER (PARTITION BY e.gid, e.poss_idx ORDER BY e.elapsed_s, e.action_number) AS k
                    FROM events e JOIN games g USING (gid) JOIN possessions p ON p.gid = e.gid AND p.poss_idx = e.poss_idx
                    WHERE {gw} AND e.action_type = 'rebound' AND e.sub_type = 'offensive' AND {credited} AND {who}),
             ms AS (SELECT s.gid, s.poss_idx, s.zone, s.elapsed_s FROM shots s WHERE NOT s.made),
             fin AS (SELECT p.gid, p.poss_idx, p.pts, p.end_s, p.off, p.def, p.score_diff_start, p.off_lineup, p.def_lineup, p.period FROM possessions p)
        SELECT ob.gid, g.date, ob.poss_idx, ob.rebounder, ob.k AS continuation_idx, fin.pts AS poss_pts, fin.end_s - ob.t_reb AS remaining_s, fin.off, fin.def, fin.score_diff_start, fin.period, fin.off_lineup,
               (SELECT e2.score_home FROM events e2 WHERE e2.gid = ob.gid AND e2.poss_idx = ob.poss_idx AND e2.elapsed_s <= ob.t_reb ORDER BY e2.elapsed_s DESC, e2.action_number DESC LIMIT 1) AS sh_at,
               (SELECT e2.score_away FROM events e2 WHERE e2.gid = ob.gid AND e2.poss_idx = ob.poss_idx AND e2.elapsed_s <= ob.t_reb ORDER BY e2.elapsed_s DESC, e2.action_number DESC LIMIT 1) AS sa_at,
               (SELECT e3.score_home FROM events e3 WHERE e3.gid = ob.gid AND e3.poss_idx = ob.poss_idx ORDER BY e3.elapsed_s DESC, e3.action_number DESC LIMIT 1) AS sh_end,
               (SELECT e3.score_away FROM events e3 WHERE e3.gid = ob.gid AND e3.poss_idx = ob.poss_idx ORDER BY e3.elapsed_s DESC, e3.action_number DESC LIMIT 1) AS sa_end,
               g.home AS home_team,
               (SELECT ms.zone FROM ms WHERE ms.gid = ob.gid AND ms.poss_idx = ob.poss_idx AND ms.elapsed_s <= ob.t_reb ORDER BY ms.elapsed_s DESC LIMIT 1) AS miss_zone,
               EXISTS (SELECT 1 FROM shots s2 WHERE s2.gid = ob.gid AND s2.poss_idx = ob.poss_idx AND s2.elapsed_s >= ob.t_reb AND s2.m_putback) AS putback,
               (SELECT s3.zone FROM shots s3 WHERE s3.gid = ob.gid AND s3.poss_idx = ob.poss_idx AND s3.elapsed_s >= ob.t_reb ORDER BY s3.elapsed_s LIMIT 1) AS next_shot_zone
        FROM ob JOIN games g USING (gid) JOIN fin ON fin.gid = ob.gid AND fin.poss_idx = ob.poss_idx
        ORDER BY g.date, ob.gid, ob.poss_idx""", gp + [key])
    recs = []
    for r in rows:
        is_home = r["off"] == r["home_team"]
        after = ((r["sh_end"] or 0) - (r["sh_at"] or 0)) if is_home else ((r["sa_end"] or 0) - (r["sa_at"] or 0))
        recs.append({"gid": r["gid"], "pts_after": max(0, int(after)), "remaining_s": float(r["remaining_s"] or 0), "miss_zone": r["miss_zone"], "putback": bool(r["putback"]), "next_zone": r["next_shot_zone"], "band": F.margin_band(r["score_diff_start"]), "k": r["continuation_idx"]})
    n = len(recs)
    if n == 0:
        return {"feature": "scev", "pid": pid, "team": team, "n": 0, "unsupported": True, "reason": "no offensive-rebound continuations"}
    lg = league or []
    lg_mean = float(np.mean([x["pts_after"] for x in lg])) if lg else None
    obs = float(np.mean([x["pts_after"] for x in recs]))
    kappa = _scev_kappa(lg)
    sh = S.shrink_mean(sum(x["pts_after"] for x in recs), n, lg_mean, kappa) if lg_mean is not None else {"posterior": obs}
    by_zone = defaultdict(list)
    for x in recs:
        by_zone[x["miss_zone"] or "unknown"].append(x["pts_after"])
    boot = S.cluster_bootstrap(recs, "gid", lambda rs: float(np.mean([x["pts_after"] for x in rs])) if rs else None, n_boot=200)
    return {"feature": "scev", "pid": pid, "team": team, "n": n, "observed_pts_after_oreb": obs, "expected_pts_after_oreb": sh.get("posterior"), "league_mean": lg_mean,
            "boot_lo": boot["lo"], "boot_hi": boot["hi"], "mean_remaining_s": float(np.mean([x["remaining_s"] for x in recs])), "putback_rate": float(np.mean([x["putback"] for x in recs])),
            "next_shot_zone_mix": S.dirichlet(Counter(x["next_zone"] or "none" for x in recs), 0.5), "by_miss_zone": {z: {"n": len(v), "pts_after": float(np.mean(v))} for z, v in by_zone.items()},
            "second_continuations_share": float(np.mean([x["k"] >= 2 for x in recs])), "prior_strength": kappa, "note": "continuations are not new possessions; points after the rebound only; player view = credited rebounds (team rebounds are team-attributed and appear in the team view)", "quality": _q(n, 15, 60)}


def league_scev(scope: Scope) -> list[dict]:
    """League continuation points: for every possession with a live offensive rebound, the offence's score change
    between the first rebound event and the possession's last event (window functions, no correlated subqueries)."""
    gw, gp = scope.require("possessions").game_where("g")
    rows = db.q(f"""
        WITH ev AS (SELECT e.gid, e.poss_idx, e.elapsed_s, e.action_number, e.score_home, e.score_away, e.action_type, e.sub_type, e.pid
                    FROM events e JOIN games g USING (gid) WHERE {gw} AND e.poss_idx IS NOT NULL),
             reb AS (SELECT gid, poss_idx, min(elapsed_s) AS t_reb, arg_min(pid, action_number) AS rpid FROM ev WHERE action_type = 'rebound' AND sub_type = 'offensive' GROUP BY 1, 2),
             at_reb AS (SELECT ev.gid, ev.poss_idx, arg_min(ev.score_home, ev.action_number) AS sh_at, arg_min(ev.score_away, ev.action_number) AS sa_at
                        FROM ev JOIN reb USING (gid, poss_idx) WHERE ev.elapsed_s >= reb.t_reb GROUP BY 1, 2),
             at_end AS (SELECT gid, poss_idx, arg_max(score_home, action_number) AS sh_end, arg_max(score_away, action_number) AS sa_end FROM ev JOIN reb USING (gid, poss_idx) GROUP BY 1, 2)
        SELECT p.gid, reb.rpid, p.off = g.home AS is_home, at_reb.sh_at, at_reb.sa_at, at_end.sh_end, at_end.sa_end
        FROM reb JOIN possessions p USING (gid, poss_idx) JOIN games g ON g.gid = p.gid JOIN at_reb USING (gid, poss_idx) JOIN at_end USING (gid, poss_idx)""", gp)
    out = []
    for r in rows:
        after = ((r["sh_end"] or 0) - (r["sh_at"] or 0)) if r["is_home"] else ((r["sa_end"] or 0) - (r["sa_at"] or 0))
        out.append({"gid": r["gid"], "pid": r["rpid"], "pts_after": max(0, int(after))})
    return out


def _scev_kappa(lg: list[dict]) -> float:
    """Prior strength (continuations) from the between-rebounder variance of points-after in the league sample."""
    by = defaultdict(list)
    for x in lg or []:
        if x.get("pid"):
            by[x["pid"]].append(x["pts_after"])
    grp = [v for v in by.values() if len(v) >= 4]
    if len(grp) < 15:
        return 40.0
    allv = np.concatenate([np.array(v, float) for v in grp]); within = float(np.mean([np.var(v, ddof=1) for v in grp]))
    means = np.array([np.mean(v) for v in grp]); ns = np.array([len(v) for v in grp], float)
    between = float(np.var(means, ddof=1) - np.mean(within / ns))
    return float(min(max(within / between, 10.0), 2000.0)) if between > 1e-6 else 2000.0


# ------------------------------------------------------------------ FEATURE 14 — Offensive Rebound Recovery Probability
def orrp(scope: Scope, pid: int | None = None, team: str | None = None) -> dict:
    """Team: live OREB / reboundable misses (missed FG not blocked out of bounds + missed last FT), split live / team /
    dead-ball. Player: credited OREB while on court / reboundable misses while on court (credited share, not chances)."""
    gw, gp = scope.require("possessions").game_where("g")
    if pid:
        on_clause = "list_contains(string_split(p.off_lineup, '-'), CAST(? AS VARCHAR))"; params = gp + [pid]
    else:
        on_clause = "p.off = ?"; params = gp + [team]
    rows = db.q(f"""
        WITH P AS (SELECT p.gid, p.poss_idx, p.off, p.off_lineup FROM possessions p JOIN games g USING (gid) WHERE {gw} AND {on_clause}),
             miss AS (SELECT s.gid, s.poss_idx, s.action_number, s.elapsed_s FROM shots s JOIN P USING (gid, poss_idx) WHERE NOT s.made),
             ftmiss AS (SELECT t.gid, t.poss_idx, t.elapsed_s FROM ft_trips t JOIN P USING (gid, poss_idx) WHERE t.made < t.n AND t.type NOT IN ('technical', 'flagrant')),
             reb AS (SELECT e.gid, e.poss_idx, e.pid, e.sub_type, e.elapsed_s, e.action_number FROM events e JOIN P USING (gid, poss_idx) WHERE e.action_type = 'rebound')
        SELECT (SELECT count(*) FROM miss) AS missed_fg, (SELECT count(*) FROM ftmiss) AS missed_ft_trips,
               (SELECT count(*) FROM reb WHERE sub_type = 'offensive' AND pid IS NOT NULL AND pid <> 0) AS oreb_live,
               (SELECT count(*) FROM reb WHERE sub_type = 'offensive' AND (pid IS NULL OR pid = 0)) AS oreb_team,
               (SELECT count(*) FROM reb WHERE sub_type = 'defensive' AND pid IS NOT NULL AND pid <> 0) AS dreb_live,
               (SELECT count(*) FROM reb WHERE sub_type = 'defensive' AND (pid IS NULL OR pid = 0)) AS dreb_team,
               (SELECT count(*) FROM reb WHERE sub_type = 'offensive' AND pid = ?) AS oreb_player""", params + [pid or 0])[0]
    missed = int(rows["missed_fg"]) + int(rows["missed_ft_trips"])
    live_total = int(rows["oreb_live"]) + int(rows["dreb_live"])
    team_total = int(rows["oreb_team"]) + int(rows["dreb_team"])
    dead = max(0, missed - live_total - team_total)
    pri = league_priors(scope)
    rate = S.beta_binomial(rows["oreb_live"], live_total, pri["orrp"], pri["orrp_kappa"]) if live_total else {"posterior": None}
    out = {"feature": "orrp", "pid": pid, "team": team, "reboundable_misses": missed, "missed_fg": int(rows["missed_fg"]), "missed_ft_trips": int(rows["missed_ft_trips"]),
           "live_rebounds": live_total, "team_rebounds": team_total, "dead_ball_or_unrecorded": dead,
           "oreb_live": int(rows["oreb_live"]), "oreb_team": int(rows["oreb_team"]), "orrp_live": rows["oreb_live"] / live_total if live_total else None, "orrp_live_shrunk": rate.get("posterior"), "orrp_lo": rate.get("lo"), "orrp_hi": rate.get("hi"),
           "league_prior": pri["orrp"], "prior_strength": pri["orrp_kappa"], "prior_fitted": bool(pri["fitted"].get("orrp")), "orrp_all_misses": (int(rows["oreb_live"]) + int(rows["oreb_team"])) / missed if missed else None, "quality": _q(live_total, 40, 160)}
    if pid:
        n_opp = missed
        out["player_credited_oreb"] = int(rows["oreb_player"])
        out["player_oreb_per_reboundable_miss_on"] = rows["oreb_player"] / n_opp if n_opp else None
        out["player_share_of_team_oreb_on"] = rows["oreb_player"] / rows["oreb_live"] if rows["oreb_live"] else None
        out["denominator_note"] = "reboundable misses while the player is on court (credited rebounds; individual chances are not observable in PBP)"
    return out


# ------------------------------------------------------------------ FEATURE 15 — Foul-Generation Intensity
def fgi(scope: Scope, pid: int, poss: list[dict] | None = None, ctx: dict | None = None, league_rate: float | None = None) -> dict:
    from .usage import _filter, exposure
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    sub = _filter(poss, ctx)
    ex = exposure(sub)
    trips = sum(r["p_trips"] - r["p_trips_tech"] for r in sub); tech = sum(r["p_trips_tech"] for r in sub)
    fta = sum(r["p_fta"] for r in sub); ftm = sum(r["p_ftm"] for r in sub); and1 = sum(r["p_and1"] for r in sub); fga = sum(r["p_fga"] for r in sub)
    team_trips = sum(r["team_trips"] for r in sub); team_unassigned = sum(r["team_trips_unassigned"] for r in sub)
    t = ex["off_minutes"]
    pri = league_priors(scope)
    rate = S.gamma_poisson(trips, t, league_rate if league_rate is not None else pri["trip_rate"], pri["trip_prior_min"])
    ftp = S.beta_binomial(ftm, fta, pri["ft_pct"], pri["ft_kappa"]) if fta else {"posterior": pri["ft_pct"]}
    bonus = _bonus_trips(scope, pid, sub)
    return {"feature": "fgi", "pid": pid, "context": ctx or {}, "exposure": ex, "trips": int(trips), "technical_or_flagrant_trips": int(tech), "fta": int(fta), "ftm": int(ftm), "and_ones": int(and1), "fga": int(fga),
            "trips_per_off_min": rate["posterior"], "trips_per_off_min_raw": rate["raw"], "trips_lo": rate["lo"], "trips_hi": rate["hi"], "trips_per_100_poss": 100 * trips / ex["team_poss"] if ex["team_poss"] else None,
            "trips_per_fga_plus_trip": trips / (fga + trips) if (fga + trips) else None, "and_one_rate_per_fgm": and1 / max(1, sum(r["p_fgm"] for r in sub)) if sub else None,
            "fta_per_trip": fta / trips if trips else None, "ft_pct_shrunk": ftp.get("posterior"), "expected_ft_points": trips * (fta / trips if trips else 0) * (ftp.get("posterior") or pri["ft_pct"]),
            "team_trips_while_on": int(team_trips), "team_trips_unassigned": int(team_unassigned), "bonus": bonus, "league_trip_rate": pri["trip_rate"], "league_ft_pct": pri["ft_pct"], "prior_exposure_min": pri["trip_prior_min"], "priors_fitted": pri["fitted"],
            "foul_drawing_basis": "FT trips credited to the shooter (shooting fouls + and-ones); the feed does not name who drew a non-shooting foul", "quality": _q(ex["team_poss"], 60, 250)}


def _bonus_trips(scope: Scope, pid: int, sub: list[dict]) -> dict:
    """Trips drawn while the defence was in the college penalty. The defence's team-foul count in the half (halves
    carry into overtime) up to and including the foul that caused the trip is reconstructed from foul events: the
    7th foul starts the 1-and-1 bonus, the 10th the double bonus. Shooting-foul trips are shot regardless of the
    bonus, so these are context counts (when the defence was in the penalty), not a causal split."""
    if not sub:
        return {"trips_in_bonus": 0, "trips_total": 0}
    gids = sorted({r["gid"] for r in sub})
    gw, gp = scope.require("possessions").game_where("g")
    rows = db.q(f"""SELECT t.gid, t.poss_idx, t.period, t.elapsed_s,
                           (SELECT count(*) FROM events e WHERE e.gid = t.gid AND e.action_type = 'foul' AND e.sub_type = 'personal' AND e.team = p.def AND e.elapsed_s <= t.elapsed_s
                                   AND ((t.period <= 2 AND e.period = t.period) OR (t.period >= 3 AND e.period >= 2 AND e.period <= t.period))) AS team_fouls_in_half
                    FROM ft_trips t JOIN possessions p ON p.gid = t.gid AND p.poss_idx = t.poss_idx JOIN games g ON g.gid = t.gid
                    WHERE {gw} AND t.pid = ? AND t.type = 'shooting' AND t.gid IN (SELECT UNNEST(?::VARCHAR[]))""", gp + [pid, gids])
    n = len(rows)
    b1 = sum(1 for r in rows if (r["team_fouls_in_half"] or 0) >= 7)
    b2 = sum(1 for r in rows if (r["team_fouls_in_half"] or 0) >= 10)
    return {"trips_in_bonus": b1, "trips_in_double_bonus": b2, "trips_total": n, "share_in_bonus": b1 / n if n else None,
            "rule": "defence's team fouls in the half (incl. the causing foul) >= 7 = 1-and-1 bonus, >= 10 = double bonus; shooting-foul trips are shot regardless"}

# ------------------------------------------------------------------ FEATURE 16 — Turnover Severity Mix
def tov_type(sub_type: str | None, live: bool, description: str | None = None, offensive_foul: bool = False) -> str:
    """College turnover class. The ESPN play text names the violation; a turnover logged with a steal at the same clock
    is live; an offensive foul (a personal foul by the same player at the same clock) is its own class."""
    s = ((description or "") + " " + (sub_type or "")).lower()
    if live:
        return "live_steal"
    if offensive_foul:
        return "offensive_foul"
    if "bad pass" in s or "bad_pass" in s:
        return "bad_pass"
    if "lost ball" in s or "dribbl" in s or "palming" in s:
        return "lost_ball"
    if "travel" in s:
        return "traveling"
    if "out of bounds" in s or "out-of-bounds" in s:
        return "out_of_bounds"
    if "shot clock" in s or "3 second" in s or "5 second" in s or "10 second" in s or "backcourt" in s:
        return "shot_clock"
    return "other_dead"

def _player_turnovers(scope: Scope, pid: int) -> list[dict]:
    """The player's own turnovers (credited to him; team turnovers are team-attributed) with typing evidence."""
    gw, gp = scope.require("possessions").game_where("g")
    rows = db.q(f"""SELECT e.gid, e.action_number, e.sub_type, e.description, (e.steal_pid IS NOT NULL AND e.steal_pid <> 0) AS live,
                           EXISTS (SELECT 1 FROM events f WHERE f.gid = e.gid AND f.action_type = 'foul' AND f.sub_type = 'personal' AND f.pid = e.pid AND f.period = e.period AND abs(f.elapsed_s - e.elapsed_s) <= 1.5) AS off_foul
                    FROM events e JOIN games g USING (gid) JOIN possessions p ON p.gid = e.gid AND p.poss_idx = e.poss_idx
                    WHERE {gw} AND e.action_type = 'turnover' AND e.pid = ? AND list_contains(string_split(p.off_lineup, '-'), CAST(? AS VARCHAR))""", gp + [pid, pid])
    return rows


def tsm(scope: Scope, pid: int, poss: list[dict] | None = None, severity: dict | None = None) -> dict:
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    tv = _player_turnovers(scope, pid)
    types = Counter(tov_type(r["sub_type"], bool(r["live"]), r["description"], bool(r["off_foul"])) for r in tv)
    n = sum(types.values())
    P = S.dirichlet(types, 0.5, list(TOV_TYPES))
    sev = severity or league_tov_severity(scope)
    expected = sum(P[k] * sev["severity"].get(k, sev["overall"]) for k in TOV_TYPES) if n else None
    from .usage import exposure
    ex = exposure(poss)
    return {"feature": "tsm", "pid": pid, "n_turnovers": n, "type_counts": dict(types), "type_probs": P, "live_share": (types["live_steal"] / n) if n else None,
            "severity_by_type": sev["severity"], "severity_overall": sev["overall"], "expected_opponent_pts_per_tov": expected,
            "tov_per_100_poss": 100 * n / ex["team_poss"] if ex["team_poss"] else None, "tov_per_off_min": n / ex["off_minutes"] if ex["off_minutes"] > 0 else None,
            "team_attributed_turnovers_while_on": ex.get("team_attributed_endings"),
            "severity_definition": sev["definition"], "quality": _q(n, 12, 50), "note": "severity is a modelled consequence from league possessions before the cutoff, not a causal effect; typed from the ESPN play text (the college feed has no turnover sub-type field)"}

_SEV_CACHE: dict[str, dict] = {}


def league_tov_severity(scope: Scope) -> dict:
    """E[opponent points on the next possession | turnover type] from league possessions in scope, shrunk toward the
    overall mean (prior strength = 50 turnovers: a college season has a few thousand typed turnovers per type, not
    tens of thousands; not identifiable per type from the data, so fixed and reported)."""
    k = scope.key()
    if k in _SEV_CACHE:
        return _SEV_CACHE[k]
    gw, gp = scope.require("possessions").game_where("g")
    rows = db.q(f"""
        WITH pz AS (SELECT p.gid, p.poss_idx, p.outcome, p.end_event, p.def, LEAD(p.pts) OVER w AS next_pts, LEAD(p.off) OVER w AS next_off
                    FROM possessions p JOIN games g USING (gid) WHERE {gw} WINDOW w AS (PARTITION BY p.gid ORDER BY p.poss_idx))
        SELECT e.sub_type, e.description, (e.steal_pid IS NOT NULL AND e.steal_pid <> 0) AS live, pz.next_pts,
               EXISTS (SELECT 1 FROM events f WHERE f.gid = e.gid AND f.action_type = 'foul' AND f.sub_type = 'personal' AND f.team = e.team AND f.period = e.period AND abs(f.elapsed_s - e.elapsed_s) <= 1.5) AS off_foul
        FROM pz JOIN events e ON e.gid = pz.gid AND e.action_number = pz.end_event
        WHERE pz.outcome = 'turnover' AND pz.next_off = pz.def AND pz.next_pts IS NOT NULL""", gp)
    agg = defaultdict(list)
    for r in rows:
        agg[tov_type(r["sub_type"], bool(r["live"]), r["description"], bool(r["off_foul"]))].append(float(r["next_pts"]))
    allv = [v for vs in agg.values() for v in vs]
    overall = float(np.mean(allv)) if allv else 1.0
    sev = {k2: S.shrink_mean(sum(v), len(v), overall, 50.0)["posterior"] for k2, v in agg.items()}
    out = {"severity": sev, "counts": {k2: len(v) for k2, v in agg.items()}, "overall": overall, "n": len(allv), "definition": "mean opponent points on the possession immediately following the turnover, league-wide in scope (2026-27, PIT), shrunk toward the overall mean (prior 50)"}
    _SEV_CACHE[k] = out
    return out

# ------------------------------------------------------------------ FEATURE 17 — Possession-Origin Efficiency
def poe(scope: Scope, pid: int | None = None, team: str | None = None, poss: list[dict] | None = None, league: dict | None = None) -> dict:
    if pid:
        poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    else:
        poss = poss if poss is not None else F.team_frame(scope, team)
    lg = league or league_origin_reference(scope)
    out = {"feature": "poe", "pid": pid, "team": team, "origins": {}, "n": len(poss)}
    for o in F.ORIGINS:
        sub = [r for r in poss if r["origin"] == o]
        n = len(sub)
        if n == 0:
            continue
        pts = sum(r["pts"] for r in sub)
        ref = lg["origins"].get(o, {})
        sh = S.shrink_mean(pts, n, ref.get("ppp"), 60.0) if ref.get("ppp") is not None else {"posterior": pts / n}
        rec = {"n": n, "share": n / len(poss), "ppp_raw": pts / n, "ppp_shrunk": sh.get("posterior"), "league_ppp": ref.get("ppp"), "duration_s": float(np.mean([r["dur"] for r in sub])),
               "fga_rate": sum(r["fga"] for r in sub) / n, "tov_rate": sum(r["tov"] for r in sub) / n, "oreb_rate": sum(r["oreb"] for r in sub) / n, "ft_trip_rate": sum(1 for r in sub if r["outcome"] == "ft_trip") / n,
               "three_share": sum(r["fg3a"] for r in sub) / max(1, sum(r["fga"] for r in sub)), "quality": _q(n, 25, 100)}
        if pid:
            rec.update(player_fga_share=sum(r["p_fga"] for r in sub) / max(1, sum(r["fga"] for r in sub)), player_ended_share=sum(1 for r in sub if r["ended_by_player"]) / n,
                       player_pts_per_poss=sum(r["p_shot_pts"] + r["p_ftm"] for r in sub) / n)
        out["origins"][o] = rec
    out["league"] = {o: v for o, v in lg["origins"].items()}
    return out


_ORIG_CACHE: dict[str, dict] = {}


def league_origin_reference(scope: Scope) -> dict:
    k = scope.key()
    if k in _ORIG_CACHE:
        return _ORIG_CACHE[k]
    rows = F.league_possessions(scope)
    agg = defaultdict(lambda: [0, 0.0, 0.0])
    for r in rows:
        a = agg[r["origin"]]; a[0] += 1; a[1] += r["pts"]; a[2] += r["dur"]
    out = {"origins": {o: {"n": a[0], "ppp": a[1] / a[0], "duration_s": a[2] / a[0]} for o, a in agg.items() if a[0]}, "n": len(rows)}
    _ORIG_CACHE[k] = out
    return out


# ------------------------------------------------------------------ FEATURE 18 — Tempo-Adjusted Creation Rate
def tacr(scope: Scope, pid: int, poss: list[dict] | None = None, shots: list[dict] | None = None, xs: dict | None = None, fg: dict | None = None) -> dict:
    from .usage import exposure
    from .shots import xsv
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    shots = shots if shots is not None else F.shot_frame(scope, pid)
    xs = xs or xsv(scope, pid, shots)
    if xs.get("unsupported"):
        return {"feature": "tacr", "pid": pid, "unsupported": True, "reason": xs.get("reason")}
    ex = exposure(poss)
    x_fga = sum(v["xpts_quality"] for v in xs["per_shot"].values())
    act_fga = sum(s["pts"] for s in shots if (s["gid"], s["action_number"]) in xs["per_shot"])
    fgr = fg or fgi(scope, pid, poss)
    x_ft = fgr["expected_ft_points"]; act_ft = fgr["ftm"]
    xv = x_fga + x_ft; av = act_fga + act_ft
    team_pts = sum(r["pts"] for r in poss)
    return {"feature": "tacr", "pid": pid, "exposure": ex, "expected_value": xv, "actual_value": av, "actual_minus_expected": av - xv,
            "tacr_per_100_poss": 100 * xv / ex["team_poss"] if ex["team_poss"] else None, "tacr_per_off_min": xv / ex["off_minutes"] if ex["off_minutes"] > 0 else None,
            "actual_per_100_poss": 100 * av / ex["team_poss"] if ex["team_poss"] else None, "team_pts_per_100_while_on": 100 * team_pts / ex["team_poss"] if ex["team_poss"] else None,
            "player_share_of_team_pts_on": av / team_pts if team_pts else None, "components": {"xpts_fga": x_fga, "xft_points": x_ft, "turnovers": sum(r["p_tov"] for r in poss)},
            "team_attributed_endings_while_on": ex["team_attributed_endings"], "bundle_id": xs["bundle_id"], "quality": _q(ex["team_poss"], 60, 250)}
