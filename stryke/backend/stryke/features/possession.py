"""Family C — possession & scoring efficiency: SCEV, ORRP, FGI, TSM, POE, TACR. Team-level quantities come from the
team frame; player-level quantities from the player's offensive possession frame (while on court / credited)."""
from __future__ import annotations

import math
from collections import Counter, defaultdict

import numpy as np

from ..metrics.scope import Scope
from ..store import db
from . import frames as F
from . import stats as S

TOV_TYPES = ("live_steal", "bad_pass", "lost_ball", "traveling", "offensive_foul", "out_of_bounds", "shot_clock", "other_dead")


def _q(n, low, high):
    return "insufficient" if n < low * 0.5 else "low" if n < low else "moderate" if n < high else "high"


# ------------------------------------------------------------------ FEATURE 13 — Second-Chance Expected Value
def scev(scope: Scope, pid: int | None = None, team: str | None = None, league: list[dict] | None = None) -> dict:
    """Points scored AFTER an offensive rebound within the same possession, by stratum; player view = possessions
    where the player grabbed the rebound (credited), team view = all team OREB continuations."""
    gw, gp = scope.require("possessions").game_where("g")
    who = "e.pid = ?" if pid else "p.off = ?"
    key = pid if pid else team
    rows = db.q(f"""
        WITH ob AS (SELECT e.gid, e.poss_idx, e.pid AS rebounder, e.elapsed_s AS t_reb, e.score_home, e.score_away, row_number() OVER (PARTITION BY e.gid, e.poss_idx ORDER BY e.elapsed_s, e.action_number) AS k
                    FROM events e JOIN games g USING (gid) JOIN possessions p ON p.gid = e.gid AND p.poss_idx = e.poss_idx
                    WHERE {gw} AND e.action_type = 'rebound' AND e.sub_type = 'offensive' AND e.pid IS NOT NULL AND e.pid <> 0 AND {who}),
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
    sh = S.shrink_mean(sum(x["pts_after"] for x in recs), n, lg_mean, 40.0) if lg_mean is not None else {"posterior": obs}
    by_zone = defaultdict(list)
    for x in recs:
        by_zone[x["miss_zone"] or "unknown"].append(x["pts_after"])
    boot = S.cluster_bootstrap(recs, "gid", lambda rs: float(np.mean([x["pts_after"] for x in rs])) if rs else None, n_boot=200)
    return {"feature": "scev", "pid": pid, "team": team, "n": n, "observed_pts_after_oreb": obs, "expected_pts_after_oreb": sh.get("posterior"), "league_mean": lg_mean,
            "boot_lo": boot["lo"], "boot_hi": boot["hi"], "mean_remaining_s": float(np.mean([x["remaining_s"] for x in recs])), "putback_rate": float(np.mean([x["putback"] for x in recs])),
            "next_shot_zone_mix": S.dirichlet(Counter(x["next_zone"] or "none" for x in recs), 0.5), "by_miss_zone": {z: {"n": len(v), "pts_after": float(np.mean(v))} for z, v in by_zone.items()},
            "second_continuations_share": float(np.mean([x["k"] >= 2 for x in recs])), "note": "continuations are not new possessions; points after the rebound only", "quality": _q(n, 30, 120)}


def league_scev(scope: Scope) -> list[dict]:
    """League continuation points: for every possession with a live offensive rebound, the offence's score change
    between the first rebound event and the possession's last event (window functions, no correlated subqueries)."""
    gw, gp = scope.require("possessions").game_where("g")
    rows = db.q(f"""
        WITH ev AS (SELECT e.gid, e.poss_idx, e.elapsed_s, e.action_number, e.score_home, e.score_away, e.action_type, e.sub_type, e.pid
                    FROM events e JOIN games g USING (gid) WHERE {gw} AND e.poss_idx IS NOT NULL),
             reb AS (SELECT gid, poss_idx, min(elapsed_s) AS t_reb FROM ev WHERE action_type = 'rebound' AND sub_type = 'offensive' AND pid <> 0 GROUP BY 1, 2),
             at_reb AS (SELECT ev.gid, ev.poss_idx, arg_min(ev.score_home, ev.action_number) AS sh_at, arg_min(ev.score_away, ev.action_number) AS sa_at
                        FROM ev JOIN reb USING (gid, poss_idx) WHERE ev.elapsed_s >= reb.t_reb GROUP BY 1, 2),
             at_end AS (SELECT gid, poss_idx, arg_max(score_home, action_number) AS sh_end, arg_max(score_away, action_number) AS sa_end FROM ev JOIN reb USING (gid, poss_idx) GROUP BY 1, 2)
        SELECT p.gid, p.off = g.home AS is_home, at_reb.sh_at, at_reb.sa_at, at_end.sh_end, at_end.sa_end
        FROM reb JOIN possessions p USING (gid, poss_idx) JOIN games g ON g.gid = p.gid JOIN at_reb USING (gid, poss_idx) JOIN at_end USING (gid, poss_idx)""", gp)
    out = []
    for r in rows:
        after = ((r["sh_end"] or 0) - (r["sh_at"] or 0)) if r["is_home"] else ((r["sa_end"] or 0) - (r["sa_at"] or 0))
        out.append({"gid": r["gid"], "pts_after": max(0, int(after))})
    return out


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
             reb AS (SELECT e.gid, e.poss_idx, e.pid, e.sub_type, e.qualifiers, e.elapsed_s, e.action_number FROM events e JOIN P USING (gid, poss_idx) WHERE e.action_type = 'rebound')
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
    rate = S.beta_binomial(rows["oreb_live"], live_total, 0.23, 60.0) if live_total else {"posterior": None}
    out = {"feature": "orrp", "pid": pid, "team": team, "reboundable_misses": missed, "missed_fg": int(rows["missed_fg"]), "missed_ft_trips": int(rows["missed_ft_trips"]),
           "live_rebounds": live_total, "team_rebounds": team_total, "dead_ball_or_unrecorded": dead,
           "oreb_live": int(rows["oreb_live"]), "oreb_team": int(rows["oreb_team"]), "orrp_live": rows["oreb_live"] / live_total if live_total else None, "orrp_live_shrunk": rate.get("posterior"), "orrp_lo": rate.get("lo"), "orrp_hi": rate.get("hi"),
           "orrp_all_misses": (int(rows["oreb_live"]) + int(rows["oreb_team"])) / missed if missed else None, "quality": _q(live_total, 100, 400)}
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
    rate = S.gamma_poisson(trips, t, league_rate if league_rate is not None else (trips / t if t > 0 else 0.1), 30.0)
    ftp = S.beta_binomial(ftm, fta, 0.78, 50.0) if fta else {"posterior": 0.78}
    bonus = _bonus_trips(scope, pid, sub)
    return {"feature": "fgi", "pid": pid, "context": ctx or {}, "exposure": ex, "trips": int(trips), "technical_or_flagrant_trips": int(tech), "fta": int(fta), "ftm": int(ftm), "and_ones": int(and1), "fga": int(fga),
            "trips_per_off_min": rate["posterior"], "trips_per_off_min_raw": rate["raw"], "trips_lo": rate["lo"], "trips_hi": rate["hi"], "trips_per_100_poss": 100 * trips / ex["team_poss"] if ex["team_poss"] else None,
            "trips_per_fga_plus_trip": trips / (fga + trips) if (fga + trips) else None, "and_one_rate_per_fgm": and1 / max(1, sum(r["p_fgm"] for r in sub)) if sub else None,
            "fta_per_trip": fta / trips if trips else None, "ft_pct_shrunk": ftp.get("posterior"), "expected_ft_points": trips * (fta / trips if trips else 0) * (ftp.get("posterior") or 0.78),
            "team_trips_while_on": int(team_trips), "team_trips_unassigned": int(team_unassigned), "bonus": bonus, "quality": _q(ex["team_poss"], 100, 400)}


def _bonus_trips(scope: Scope, pid: int, sub: list[dict]) -> dict:
    """Trips drawn while the defence was in the penalty: team-foul count in the period before the trip >= 5 (>= 2 in
    the last 2 minutes), reconstructed from foul events. Reported as counts; a reconstruction, not a feed field."""
    if not sub:
        return {"trips_in_bonus": 0, "trips_total": 0}
    gids = sorted({r["gid"] for r in sub})
    gw, gp = scope.require("possessions").game_where("g")
    rows = db.q(f"""SELECT t.gid, t.poss_idx, t.period, t.elapsed_s, t.type, p.def AS fouling_team,
                           (SELECT count(*) FROM events e WHERE e.gid = t.gid AND e.period = t.period AND e.action_type = 'foul' AND e.team = p.def AND e.elapsed_s < t.elapsed_s AND coalesce(e.sub_type, '') NOT IN ('technical', 'offensive')) AS team_fouls_before
                    FROM ft_trips t JOIN possessions p ON p.gid = t.gid AND p.poss_idx = t.poss_idx JOIN games g ON g.gid = t.gid
                    WHERE {gw} AND t.pid = ? AND t.type NOT IN ('technical', 'flagrant') AND t.gid IN (SELECT UNNEST(?::VARCHAR[]))""", gp + [pid, gids])
    in_bonus = sum(1 for r in rows if (r["team_fouls_before"] or 0) >= 4)
    return {"trips_in_bonus": in_bonus, "trips_total": len(rows), "share_in_bonus": in_bonus / len(rows) if rows else None, "rule": "defence had >= 4 team fouls earlier in the period (5th foul = penalty)"}


# ------------------------------------------------------------------ FEATURE 16 — Turnover Severity Mix
def tov_type(sub_type: str | None, live: bool) -> str:
    s = (sub_type or "").lower()
    if live:
        return "live_steal"
    if "bad pass" in s or "bad-pass" in s or s.startswith("bad"):
        return "bad_pass"
    if "lost ball" in s or "lost" in s:
        return "lost_ball"
    if "travel" in s:
        return "traveling"
    if "offensive" in s or "charge" in s:
        return "offensive_foul"
    if "out of bounds" in s or "out-of-bounds" in s or "step" in s:
        return "out_of_bounds"
    if "shot clock" in s:
        return "shot_clock"
    return "other_dead"


def tsm(scope: Scope, pid: int, poss: list[dict] | None = None, severity: dict | None = None) -> dict:
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    tovs = [r for r in poss if r["p_tov"] > 0]
    types = Counter(tov_type(r.get("p_tov_type"), r["p_tov_live"] > 0) for r in tovs)
    n = sum(types.values())
    P = S.dirichlet(types, 0.5, list(TOV_TYPES))
    sev = severity or league_tov_severity(scope)
    expected = sum(P[k] * sev["severity"].get(k, sev["overall"]) for k in TOV_TYPES) if n else None
    from .usage import exposure
    ex = exposure(poss)
    return {"feature": "tsm", "pid": pid, "n_turnovers": n, "type_counts": dict(types), "type_probs": P, "live_share": (types["live_steal"] / n) if n else None,
            "severity_by_type": sev["severity"], "severity_overall": sev["overall"], "expected_opponent_pts_per_tov": expected,
            "tov_per_100_poss": 100 * n / ex["team_poss"] if ex["team_poss"] else None, "tov_per_off_min": n / ex["off_minutes"] if ex["off_minutes"] > 0 else None,
            "severity_definition": sev["definition"], "quality": _q(n, 20, 80), "note": "severity is a modelled consequence from league possessions before the cutoff, not a causal effect"}


_SEV_CACHE: dict[str, dict] = {}


def league_tov_severity(scope: Scope) -> dict:
    """E[opponent points on the next possession | turnover type] from league possessions in scope, shrunk toward the
    overall mean with a 100-possession prior."""
    k = scope.key()
    if k in _SEV_CACHE:
        return _SEV_CACHE[k]
    gw, gp = scope.require("possessions").game_where("g")
    rows = db.q(f"""
        WITH pz AS (SELECT p.gid, p.poss_idx, p.outcome, p.end_event, p.def, LEAD(p.pts) OVER w AS next_pts, LEAD(p.off) OVER w AS next_off
                    FROM possessions p JOIN games g USING (gid) WHERE {gw} WINDOW w AS (PARTITION BY p.gid ORDER BY p.poss_idx))
        SELECT e.sub_type, (e.steal_pid IS NOT NULL AND e.steal_pid <> 0) AS live, pz.next_pts
        FROM pz JOIN events e ON e.gid = pz.gid AND e.action_number = pz.end_event
        WHERE pz.outcome = 'turnover' AND pz.next_off = pz.def AND pz.next_pts IS NOT NULL""", gp)
    agg = defaultdict(list)
    for r in rows:
        agg[tov_type(r["sub_type"], bool(r["live"]))].append(float(r["next_pts"]))
    allv = [v for vs in agg.values() for v in vs]
    overall = float(np.mean(allv)) if allv else 1.1
    sev = {k2: S.shrink_mean(sum(v), len(v), overall, 100.0)["posterior"] for k2, v in agg.items()}
    out = {"severity": sev, "counts": {k2: len(v) for k2, v in agg.items()}, "overall": overall, "n": len(allv), "definition": "mean opponent points on the possession immediately following the turnover, league-wide in scope, shrunk toward the overall mean (prior 100)"}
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
               "three_share": sum(r["fg3a"] for r in sub) / max(1, sum(r["fga"] for r in sub)), "quality": _q(n, 40, 150)}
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
            "team_attributed_endings_while_on": ex["team_attributed_endings"], "bundle_id": xs["bundle_id"], "quality": _q(ex["team_poss"], 100, 400)}
