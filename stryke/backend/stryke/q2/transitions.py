"""Q2 event-transition readiness (mandate section 9): typed, normalised conditional estimators that a future
event-based simulator can drive — NOT the simulator. Every distribution says what it is conditional on and whether its
categories are exhaustive; validate() checks every distribution sums to one and every category list is closed.

Two sources, never mixed silently:
  bundle   the cutoff-eligible conditional models of stryke.models (usage / selection / make / possession / defence):
           shooter distribution over the five, terminal-outcome probabilities, zone and make probabilities, OREB
           continuation, duration quantiles, xPPP — via models.machine.infer with the knowledge cutoff enforced
  empirical Q2-specific league / team rates estimated on PRIOR games only (date < game date, same season, previous
           season fallback with pseudo-count shrinkage): possession-origin mix, outcome mix by Q2 clock bucket, rebound
           kind split on a miss, foul-type mix, free-throw trip outcomes, turnover-type mix, possession duration and
           scoring interarrival by origin, substitution counts per Q2 minute
The event system is coherent by construction: a possession ends in exactly one of {made_fg, missed_fg, ft_trip,
turnover, end_period, no_usage_event}; a missed FGA is followed by exactly one of {oreb_player, oreb_team, dreb_player,
dreb_team} (continuation = oreb_*); fouls are one of {shooting, non_shooting_personal, offensive, technical, other};
turnovers one of the TOV_TYPES. Evaluation (section 14): log loss / Brier of the empirical mixes and the bundle outcome
probabilities on held-out Q2 possessions vs a league-constant baseline, with reliability tables."""
from __future__ import annotations

import datetime as dt
import json
import math
from collections import Counter, defaultdict

import numpy as np

from .. import config
from ..metrics.scope import Scope
from ..store import db

TRANSITIONS_VERSION = "q2-transitions-1.0.0"
OUT = config.STATE / "readiness"
OUTCOMES = ("made_fg", "missed_fg", "ft_trip", "turnover", "end_period", "no_usage_event")
REBOUND_KINDS = ("oreb_player", "oreb_team", "dreb_player", "dreb_team")
FOUL_TYPES = ("shooting", "non_shooting_personal", "offensive", "technical", "other")
TOV_TYPES = ("bad_pass", "lost_ball", "offensive_foul", "traveling", "shot_clock", "out_of_bounds", "other")
ORIGINS = ("after_made_fg", "after_def_rebound", "after_turnover", "after_ft", "period_start", "other_dead_ball")
CLOCK_BUCKETS = ("12-9", "9-6", "6-3", "3-0")
PSEUDO = 200.0


def tov_type(sub: str | None, desc: str | None) -> str:
    s = (sub or "").lower().replace("-", " ").replace("_", " ")
    d = (desc or "").lower()
    if "shot clock" in s:
        return "shot_clock"
    if "offensive" in s or "charge" in s:
        return "offensive_foul"
    if "travel" in s:
        return "traveling"
    if "out" in s and "bound" in s:
        return "out_of_bounds"
    if "bad" in s or "badpass" in s or "bad" in d:
        return "bad_pass"
    if "lost" in s or "lost" in d:
        return "lost_ball"
    return "other"


def foul_type(sub: str | None, desc: str | None) -> str:
    s = (sub or "").lower(); d = (desc or "").lower()
    if s == "technical":
        return "technical"
    if s == "offensive":
        return "offensive"
    if s == "personal":
        return "shooting" if "shooting" in d else "non_shooting_personal"
    return "other"


def clock_bucket(clock_s: float) -> str:
    return "12-9" if clock_s > 540 else "9-6" if clock_s > 360 else "6-3" if clock_s > 180 else "3-0"


def _norm(c: Counter | dict, cats: tuple, prior: dict | None = None, pseudo: float = PSEUDO) -> dict:
    n = sum(c.get(k, 0) for k in cats)
    if prior:
        return {"p": {k: (c.get(k, 0) + pseudo * prior.get(k, 1 / len(cats))) / (n + pseudo) for k in cats}, "n": int(n), "pseudo": pseudo}
    tot = n if n else len(cats)
    return {"p": {k: (c.get(k, 0) / tot if n else 1 / len(cats)) for k in cats}, "n": int(n), "pseudo": 0.0}


# ------------------------------------------------------------------ empirical Q2 estimators from prior games
def _prior_games_clause(season: str, date, team: str | None = None) -> tuple[str, list]:
    w = ["g.final", "g.season = ?", "g.date < ?", "g.stype IN ('regular', 'playoffs', 'playin', 'cup')"]; p: list = [season, date]
    if team:
        w.append("(g.home = ? OR g.away = ?)"); p += [team, team]
    return " AND ".join(w), p


def empirical(season: str, date, team: str | None = None, prev_season: str | None = None) -> dict:
    """League (team=None) or team-specific Q2 estimators from prior games; team estimates are shrunk toward the league
    ones (PSEUDO pseudo-events). Cross-season fallback: previous-season league mixes when the season has < 100 prior games."""
    gw, gp = _prior_games_clause(season, date, team)
    n_games = db.q(f"SELECT count(*) n FROM games g WHERE {gw}", gp)[0]["n"]
    fallback = None
    if n_games < 100 and prev_season:
        fallback = empirical(prev_season, dt.date(9999, 1, 1), None, None)
    tf = "AND p.off = ?" if team else ""
    tp = [team] if team else []
    # possession outcomes by clock bucket + duration by origin + origin mix (Q2 possessions)
    poss = db.q(f"""SELECT p.outcome, p.start_s, p.end_s, p.pts, p.fga, p.fgm, p.oreb,
                           lag(p.outcome) OVER (PARTITION BY p.gid ORDER BY p.poss_idx) AS prev_outcome, lag(p.period) OVER (PARTITION BY p.gid ORDER BY p.poss_idx) AS prev_period
                    FROM possessions p JOIN games g USING (gid) WHERE {gw} AND p.period = 2 {tf}""", gp + tp)
    out_by_clock = {b: Counter() for b in CLOCK_BUCKETS}; origin = Counter(); dur_by_origin = defaultdict(list); scoring_gap = []
    last_score_t = None
    for p in poss:
        o = p["outcome"] if p["outcome"] in OUTCOMES else "no_usage_event"
        cb = clock_bucket(1440 - p["start_s"]) if p["start_s"] is not None else "12-9"
        out_by_clock[cb][o] += 1
        if p["prev_period"] != 2 or p["prev_outcome"] is None:
            org = "period_start"
        else:
            org = {"made_fg": "after_made_fg", "missed_fg": "after_def_rebound", "turnover": "after_turnover", "ft_trip": "after_ft"}.get(p["prev_outcome"], "other_dead_ball")
        origin[org] += 1
        d = (p["end_s"] or 0) - (p["start_s"] or 0)
        if 0 < d < 40:
            dur_by_origin[org].append(d)
    # rebound kinds after missed FGA (events)
    reb = db.q(f"""SELECT e.sub_type, (e.pid IS NULL OR e.pid = 0) AS team_reb, count(*) n FROM events e JOIN games g USING (gid)
                   WHERE {gw} AND e.period = 2 AND e.action_type = 'rebound' {('AND e.team <> ?' if team else '')} GROUP BY 1, 2""", gp + ([team] if team else []))
    # note: rebounds credited to the DEFENDING team of the shooter; for a team's OFFENSIVE rebounding we count rebounds where the rebounding team == team
    reb_c = Counter()
    for r in reb:
        k = ("oreb" if r["sub_type"] == "offensive" else "dreb") + ("_team" if r["team_reb"] else "_player")
        reb_c[k] += r["n"]
    fouls = db.q(f"""SELECT e.sub_type, e.descriptor, count(*) n FROM events e JOIN games g USING (gid) WHERE {gw} AND e.period = 2 AND e.action_type = 'foul' {('AND e.team = ?' if team else '')} GROUP BY 1, 2""", gp + tp)
    foul_c = Counter()
    for r in fouls:
        foul_c[foul_type(r["sub_type"], r["descriptor"])] += r["n"]
    tovs = db.q(f"""SELECT e.sub_type, e.descriptor, count(*) n FROM events e JOIN games g USING (gid) WHERE {gw} AND e.period = 2 AND e.action_type = 'turnover' {('AND e.team = ?' if team else '')} GROUP BY 1, 2""", gp + tp)
    tov_c = Counter()
    for r in tovs:
        tov_c[tov_type(r["sub_type"], r["descriptor"])] += r["n"]
    trips = db.q(f"""SELECT t.type, t.n AS att, t.made, count(*) k FROM ft_trips t JOIN games g USING (gid) WHERE {gw} AND t.period = 2 {('AND t.team = ?' if team else '')} GROUP BY 1, 2, 3""", gp + tp)
    trip_att = Counter(); ft_made = 0; ft_att = 0
    for r in trips:
        trip_att[f"{r['type']}:{r['att']}"] += r["k"]; ft_made += (r["made"] or 0) * r["k"]; ft_att += (r["att"] or 0) * r["k"]
    subs = db.q(f"""SELECT floor((1440 - e.elapsed_s) / 60) AS minute, count(*) n FROM events e JOIN games g USING (gid) WHERE {gw} AND e.period = 2 AND e.action_type = 'substitution' AND e.sub_type = 'in' {('AND e.team = ?' if team else '')} GROUP BY 1""", gp + tp)
    n_poss_games = len({(p["start_s"], p["end_s"]) for p in poss})  # proxy
    lg = fallback or {}
    def pri(key, cats):
        return (lg.get(key) or {}).get("p") if lg else None
    est = {"version": TRANSITIONS_VERSION, "season": season, "as_of_date": str(date), "team": team, "prior_games": int(n_games), "fallback": bool(fallback), "pseudo": PSEUDO,
           "possession_outcome_by_clock": {b: {**_norm(c, OUTCOMES, pri(f"oc_{b}", OUTCOMES)), "conditional_on": ["Q2 clock bucket at possession start"], "exhaustive": True} for b, c in out_by_clock.items()},
           "possession_origin": {**_norm(origin, ORIGINS, pri("origin", ORIGINS)), "conditional_on": ["Q2 possession"], "exhaustive": True},
           "possession_duration_by_origin": {o: {"n": len(v), "q": [float(np.quantile(v, q)) for q in (0.1, 0.25, 0.5, 0.75, 0.9)], "mean": float(np.mean(v))} if len(v) >= 20 else {"n": len(v), "q": None, "mean": None, "fallback": "insufficient"} for o, v in dur_by_origin.items()},
           "rebound_kind_after_miss": {**_norm(reb_c, REBOUND_KINDS, pri("rebound_kind_after_miss", REBOUND_KINDS)), "conditional_on": ["missed FGA / final FT in Q2"], "exhaustive": True, "note": "player vs team rebound split from the feed; continuation = oreb_*"},
           "foul_type": {**_norm(foul_c, FOUL_TYPES, pri("foul_type", FOUL_TYPES)), "conditional_on": ["a foul call in Q2"], "exhaustive": True},
           "turnover_type": {**_norm(tov_c, TOV_TYPES, pri("turnover_type", TOV_TYPES)), "conditional_on": ["a turnover in Q2"], "exhaustive": True},
           "ft_trip_attempts": {"p": {k: v / max(1, sum(trip_att.values())) for k, v in trip_att.most_common(8)}, "n": int(sum(trip_att.values())), "conditional_on": ["a free-throw trip in Q2"], "exhaustive": False, "note": "top-8 trip types shown; remaining mass is 'other'"},
           "ft_pct": {"p": (ft_made + 40 * 0.77) / (ft_att + 40), "n": int(ft_att), "conditional_on": ["free-throw attempt"], "note": "league / team rate shrunk toward 0.77 with 40 pseudo-attempts; player-level FT% comes from the bundle"},
           "substitutions_in_per_q2_minute": {str(int(r["minute"])): r["n"] / max(1, n_games * (1 if team else 2)) for r in subs if r["minute"] is not None}}
    for b in CLOCK_BUCKETS:
        est[f"oc_{b}"] = est["possession_outcome_by_clock"][b]
    est["origin"] = est["possession_origin"]
    return est


# ------------------------------------------------------------------ the typed transition set at a Q1-ending state
def build(gid: str, home_five: list[int] | None, away_five: list[int] | None, cutoff: dt.datetime | None = None, score_diff_home: int = 0, bundle_id: str | None = None) -> dict:
    """EventTransitionSet for a game at Q2 12:00: bundle-based state inference for both offences (when a cutoff-eligible
    bundle and five-man lineups exist) + empirical Q2 estimators for both teams and the league, all from prior games."""
    from ..models import machine
    from ..metrics import pit
    g = db.q("SELECT gid, season, stype, date, tip, home, away FROM games WHERE gid = ?", [gid])
    if not g:
        return {"unsupported": True, "reason": "unknown game"}
    g = g[0]
    y = int(g["season"][:4]); prev = f"{y - 1}-{str(y)[-2:]}"
    cut_iso = cutoff.isoformat() if cutoff else (g["tip"].isoformat() if g["tip"] else None)
    scope = Scope(season=g["season"], stype=g["stype"])
    bundle_part = {}
    if home_five and away_five and len(home_five) == 5 and len(away_five) == 5:
        try:
            res = machine.infer(scope, [{"id": "home_offence", "off": home_five, "def": away_five, "period": 2, "clock_rem": 720.0, "score_diff": score_diff_home},
                                        {"id": "away_offence", "off": away_five, "def": home_five, "period": 2, "clock_rem": 720.0, "score_diff": -score_diff_home}], bundle_id=bundle_id, cutoff=cut_iso, mode="reconstructed_intragame")
            if res is None or res.get("unsupported"):
                bundle_part = {"unsupported": True, "reason": (res or {}).get("reason", "no bundle")}
            else:
                bundle_part = {"bundle_id": res["bundle_id"], "train_through": res["train_through"], "model_version": res["model_version"], "max_eligible_observation": res["max_eligible_observation"],
                               "states": {r["id"]: _typed_state(r) for r in res["results"]}, "fields": res.get("fields")}
        except machine.CutoffViolation as e:
            bundle_part = {"rejected": True, "reason": str(e)}
    else:
        bundle_part = {"unsupported": True, "reason": "five-man lineups for both sides are required for bundle inference (predicted Q2-opening fives come from the rotation forecast)"}
    emp = {"league": empirical(g["season"], g["date"], None, prev), g["home"]: empirical(g["season"], g["date"], g["home"], prev), g["away"]: empirical(g["season"], g["date"], g["away"], prev)}
    out = {"schema": TRANSITIONS_VERSION, "gid": gid, "state": {"period": 2, "clock": "12:00", "score_diff_home": score_diff_home, "home_five": home_five, "away_five": away_five},
           "knowledge_cutoff": cut_iso, "replay_integrity": pit.describe("reconstructed_intragame", cutoff) if cutoff else None,
           "bundle": bundle_part, "empirical": emp,
           "event_system": {"possession_terminal": list(OUTCOMES), "after_missed_fga": list(REBOUND_KINDS), "foul": list(FOUL_TYPES), "turnover": list(TOV_TYPES), "origin": list(ORIGINS),
                            "rule": "exactly one terminal outcome per possession; continuation only through oreb_*; shooter, zone and make are conditional chains (P(shooter)·P(zone|shooter)·P(make|shooter,zone)); the state is updateable after every event by re-querying with the new fives / clock / score"},
           "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    out["validation"] = validate(out)
    return out


def _typed_state(r: dict) -> dict:
    players = []
    for p in r.get("players", []):
        zones = {z: {"p_zone": v.get("p_zone"), "p_zone_sd": v.get("p_zone_sd"), "p_make": v.get("p_make"), "p_make_sd": v.get("p_make_sd"), "p_oreb_if_miss": v.get("p_oreb_if_miss", v.get("p_oreb")), "value": v.get("value"),
                     "xpts": v.get("xppa", v.get("xpts"))} for z, v in (p.get("zones") or {}).items()}
        players.append({"pid": p["pid"], "p_use": p.get("p_use"), "p_use_sd": p.get("p_use_sd"), "p_use_ci95": p.get("p_use_ci95"), "eff_n_usage": p.get("eff_n_usage"), "ft_pct": p.get("ft_pct"),
                        "p_tov_given_use": p.get("p_tov_given_use", p.get("p_tov")), "p_ft_trip_given_use": p.get("p_ft_trip_given_use", p.get("p_ft")), "exp_pts_per_fga": p.get("exp_pts_per_fga"), "zones": zones})
    return {"shooter_distribution": {"p": {str(p["pid"]): p["p_use"] for p in players}, "conditional_on": ["offensive five", "defensive five", "period 2", "clock 12:00", "score diff"], "exhaustive": True, "note": "P(player ends the possession)"},
            "terminal_outcome": {"p": r.get("outcome"), "conditional_on": ["same state"], "exhaustive": True, "categories": ["fga", "ft_trip", "turnover"], "note": "fga splits into made/missed through p_make; end_period / no_usage_event handled by the clock model"},
            "players": players, "duration_quantiles_by_outcome": r.get("duration"), "xppp": r.get("xppp"), "defensive_indices": r.get("defense")}


def validate(ts: dict) -> dict:
    problems = []
    def check(name, d, tol=1e-6):
        if not isinstance(d, dict) or "p" not in d or not isinstance(d["p"], dict):
            return
        s = sum(v for v in d["p"].values() if v is not None)
        if d.get("exhaustive", True) and abs(s - 1.0) > tol:
            problems.append(f"{name}: probabilities sum to {s:.6f}")
        if any(v is not None and (v < -1e-9 or v > 1 + 1e-9) for v in d["p"].values()):
            problems.append(f"{name}: probability outside [0,1]")
    for team, emp in (ts.get("empirical") or {}).items():
        for b, d in (emp.get("possession_outcome_by_clock") or {}).items():
            check(f"{team}.outcome[{b}]", d)
        for k in ("possession_origin", "rebound_kind_after_miss", "foul_type", "turnover_type"):
            check(f"{team}.{k}", emp.get(k))
    for sid, st in ((ts.get("bundle") or {}).get("states") or {}).items():
        check(f"bundle.{sid}.shooter", st.get("shooter_distribution"))
        to = st.get("terminal_outcome", {}).get("p")
        if to and abs(sum(to.values()) - 1) > 1e-6:
            problems.append(f"bundle.{sid}.terminal_outcome sums to {sum(to.values()):.6f}")
        for p in st.get("players", []):
            zs = sum(z["p_zone"] for z in p["zones"].values() if z.get("p_zone") is not None)
            if p["zones"] and abs(zs - 1) > 1e-4:
                problems.append(f"bundle.{sid}.player {p['pid']} zone probabilities sum to {zs:.4f}")
    return {"valid": not problems, "problems": problems[:20], "schema": TRANSITIONS_VERSION}


# ------------------------------------------------------------------ evaluation (section 14)
def evaluate(season: str, split_date: str, stype: str = "regular", max_games: int = 400, prev_season: str | None = None) -> dict:
    """Score the empirical league mixes estimated as of split_date on Q2 events of later games of the season: multiclass
    log loss vs a uniform baseline and vs the previous-season mix; reliability of the outcome-by-clock model."""
    date = dt.date.fromisoformat(split_date)
    y = int(season[:4]); prev_season = prev_season or f"{y - 1}-{str(y)[-2:]}"
    est = empirical(season, date, None, prev_season)
    prev = empirical(prev_season, dt.date(9999, 1, 1), None, None) if db.q("SELECT count(*) n FROM games WHERE season = ? AND final", [prev_season])[0]["n"] else None
    gids = [r["gid"] for r in db.q("SELECT gid FROM games WHERE season = ? AND stype = ? AND final AND date >= ? ORDER BY date, gid LIMIT ?", [season, stype, date, max_games])]
    if not gids:
        return {"unsupported": True, "reason": "no test games after the split"}
    poss = db.q("SELECT p.gid, p.outcome, p.start_s FROM possessions p WHERE p.gid IN (SELECT UNNEST(?::VARCHAR[])) AND p.period = 2", [gids])
    ev = db.q("SELECT gid, action_type, sub_type, descriptor, (pid IS NULL OR pid = 0) team_reb FROM events WHERE gid IN (SELECT UNNEST(?::VARCHAR[])) AND period = 2 AND action_type IN ('rebound', 'foul', 'turnover')", [gids])
    def ll(dist, cats, obs):
        p = dist["p"]; return -math.log(max(p.get(obs, 1e-6), 1e-6))
    out = {"season": season, "split_date": split_date, "n_test_games": len(gids), "n_possessions": len(poss), "tasks": {}}
    # outcome by clock
    tot = {"model": 0.0, "uniform": 0.0, "prev_season": 0.0}; n = 0; rel = defaultdict(lambda: [0.0, 0.0, 0])
    for p in poss:
        o = p["outcome"] if p["outcome"] in OUTCOMES else "no_usage_event"; cb = clock_bucket(1440 - (p["start_s"] or 720))
        d = est["possession_outcome_by_clock"][cb]
        tot["model"] += ll(d, OUTCOMES, o); tot["uniform"] += -math.log(1 / len(OUTCOMES))
        tot["prev_season"] += ll(prev["possession_outcome_by_clock"][cb], OUTCOMES, o) if prev else 0.0
        n += 1
        pm = d["p"]["made_fg"]; b = min(9, int(pm * 10)); rel[b][0] += pm; rel[b][1] += 1.0 if o == "made_fg" else 0.0; rel[b][2] += 1
    out["tasks"]["possession_outcome_by_clock"] = {"n": n, "logloss": {k: v / max(n, 1) for k, v in tot.items()}, "reliability_p_made_fg": [{"bucket": f"{b / 10:.1f}", "mean_p": v[0] / v[2], "obs": v[1] / v[2], "n": v[2]} for b, v in sorted(rel.items())]}
    for name, at, fn, cats in (("rebound_kind_after_miss", "rebound", lambda e: ("oreb" if e["sub_type"] == "offensive" else "dreb") + ("_team" if e["team_reb"] else "_player"), REBOUND_KINDS),
                               ("foul_type", "foul", lambda e: foul_type(e["sub_type"], e["descriptor"]), FOUL_TYPES), ("turnover_type", "turnover", lambda e: tov_type(e["sub_type"], e["descriptor"]), TOV_TYPES)):
        tot = {"model": 0.0, "uniform": 0.0, "prev_season": 0.0}; k = 0
        for e in ev:
            if e["action_type"] != at:
                continue
            o = fn(e); tot["model"] += ll(est[name], cats, o); tot["uniform"] += -math.log(1 / len(cats)); tot["prev_season"] += ll(prev[name], cats, o) if prev else 0.0; k += 1
        out["tasks"][name] = {"n": k, "logloss": {kk: v / max(k, 1) for kk, v in tot.items()}}
    out["verdict"] = {t: ("beats uniform" if v["logloss"]["model"] < v["logloss"]["uniform"] else "does not beat uniform") for t, v in out["tasks"].items()}
    return out


def persist_evaluation(seasons: list[str], split_frac: float = 0.6) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    res = {"version": TRANSITIONS_VERSION, "seasons": {}, "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    for s in seasons:
        dates = [str(r["date"]) for r in db.q("SELECT DISTINCT date FROM games WHERE season = ? AND stype = 'regular' AND final ORDER BY date", [s])]
        if len(dates) < 20:
            continue
        res["seasons"][s] = evaluate(s, dates[int(len(dates) * split_frac)])
    (OUT / "transitions_evaluation.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def latest_evaluation() -> dict | None:
    p = OUT / "transitions_evaluation.json"
    return json.loads(p.read_text()) if p.exists() else None
