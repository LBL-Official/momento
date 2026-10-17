"""KnowledgeSnapshot: what STRYKE could know about a game at a cutoff, built by one function for historical replay
and live operation alike (the only difference is where observations come from and the clock).

Cutoff kinds: 'pregame' (cutoff <= tip) and 'q1_end' (Q2 12:00: all Q1 events with wallclock + latency <= cutoff).
Replay tiers (reported, never silently mixed):
  A  strict observed-as-of     every input has a receipt record at or before the cutoff (live archive)
  B  verified publication      injury reports by their published slot time; Q1 events by feed wallclock + latency
  C  reconstructed             no injury-report coverage for the game: availability from Q1 observation + priors only
  oracle (diagnostic)          final box-score participation supplied as hindsight — never for production

Player groups at Q2 12:00 (section 4 of the mandate):
  A confirmed_q1_participant   appeared in Q1 (events / lineups)
  B confirmed_eligible_unused  eligible by cutoff-eligible evidence (report says available/probable, or on the confirmed
                               roster through a timely source) but no Q1 appearance
  C plausible_unconfirmed      on the team's recent-game roster (prior completed games only) without confirmation
  D confirmed_unavailable      report OUT / suspension / not with team / G League at the latest slot <= cutoff
  E unknown                    nothing resolvable
The final box score availability fields (status, not-playing reason, minutes) are NEVER read here; they feed labels only (rotation.labels)."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from collections import defaultdict

from ..metrics import pit
from ..metrics.scope import Scope
from ..store import db
from . import injury_reports as IR
from . import store as AS

SNAPSHOT_VERSION = "snapshot-1.1.0"   # 1.1.0: group-C eligibility = fitted P(active | not in Q1, report status, recent played rate) trained on earlier seasons (availability.targets); fixed multipliers only as a labelled fallback
Q1_END_S = 720.0
LATENCY = pit.LATENCY
UNAVAILABLE_STATUSES = ("out", "suspension", "not_with_team", "g_league")


def game_meta(gid: str) -> dict | None:
    r = db.q("SELECT gid, season, stype, date, tip, home, away, final, final_at, source_pbp FROM games WHERE gid = ?", [gid])
    return r[0] if r else None


def q1_cutoff(gid: str) -> dt.datetime | None:
    """The Q2 12:00 cutoff for a stored game: wallclock of the last Q1 event + feed latency (the moment the end of Q1 was
    observable). None when the feed has no wallclocks."""
    r = db.q("SELECT max(try_cast(time_actual AS TIMESTAMPTZ)) t FROM events WHERE gid = ? AND period = 1 AND time_actual IS NOT NULL", [gid])
    return (r[0]["t"] + LATENCY) if r and r[0]["t"] else None


def prior_roster(team: str, season: str, before: dt.datetime, n_games: int = 15) -> dict[int, dict]:
    """Players who appeared for the team in its last `n_games` completed games BEFORE the cutoff (knowledge time =
    the game's final_at), with recency / role evidence. No future game is read."""
    rows = db.q("""SELECT pg.pid, max(pg.name) AS name, count(*) AS gp, sum(CASE WHEN pg.min > 0 THEN 1 ELSE 0 END) AS played,
                          sum(CASE WHEN pg.starter THEN 1 ELSE 0 END) AS starts, avg(pg.min) AS mpg, max(g.date) AS last_date, max(pg.pos) AS pos
                   FROM player_game pg JOIN games g USING (gid)
                   WHERE pg.team = ? AND g.season = ? AND g.final AND coalesce(g.final_at, g.tip) < ?
                     AND g.gid IN (SELECT gid FROM games WHERE (home = ? OR away = ?) AND season = ? AND final AND coalesce(final_at, tip) < ? ORDER BY date DESC LIMIT ?)
                   GROUP BY 1""", [team, season, before, team, team, season, before, n_games])
    return {int(r["pid"]): {"name": r["name"], "gp": r["gp"], "played": r["played"], "starts": r["starts"], "mpg": float(r["mpg"] or 0), "last_date": str(r["last_date"]), "pos": r["pos"]} for r in rows}


def q1_state(gid: str, cutoff: dt.datetime, mode: str = "reconstructed_intragame") -> dict:
    """Observed Q1 facts from events with wallclock + latency <= cutoff (and elapsed <= 720 s): stints, minutes,
    fouls, lineups, score, substitutions, on-court five at the Q1 buzzer."""
    ev = db.q("""SELECT action_number, period, clock_s, elapsed_s, team, pid, action_type, sub_type, score_home, score_away, home_lineup, away_lineup, time_actual
                 FROM events WHERE gid = ? AND period = 1 AND (time_actual IS NULL OR try_cast(time_actual AS TIMESTAMPTZ) + INTERVAL 45 SECOND <= ?) ORDER BY elapsed_s, action_number""", [gid, cutoff])
    g = game_meta(gid)
    home, away = g["home"], g["away"]
    subs, fouls, appeared = [], defaultdict(int), {home: set(), away: set()}
    score = {"home": 0, "away": 0}
    last_lineup = {"home": None, "away": None}
    for e in ev:
        if e["action_type"] == "substitution":
            subs.append({"t": e["elapsed_s"], "team": e["team"], "pid": e["pid"], "dir": e["sub_type"]})
        if e["action_type"] == "foul" and e["pid"] and (e["sub_type"] or "") not in ("technical",):
            fouls[int(e["pid"])] += 1
        if e["score_home"] is not None:
            score = {"home": e["score_home"], "away": e["score_away"]}
        for side in ("home", "away"):
            L = e.get(f"{side}_lineup")
            if L:
                last_lineup[side] = L
                for p in L.split("-"):
                    if p:
                        appeared[home if side == "home" else away].add(int(p))
    # minutes and stints from segments (Q1 only, up to the observed horizon)
    segs = db.q("SELECT start_s, end_s, home_lineup, away_lineup FROM segments WHERE gid = ? AND period = 1 ORDER BY start_s", [gid])
    horizon = max([e["elapsed_s"] for e in ev], default=0.0)
    mins = defaultdict(float); stint_entry = {}; last_exit = {}
    for s in segs:
        a, b = s["start_s"], min(s["end_s"], horizon)
        if b <= a:
            continue
        for side in ("home", "away"):
            for p in (s[f"{side}_lineup"] or "").split("-"):
                if p:
                    p = int(p); mins[p] += (b - a) / 60
                    if p not in stint_entry or last_exit.get(p, -1) >= stint_entry[p]:
                        stint_entry[p] = a
        on = {int(p) for side in ("home", "away") for p in (s[f"{side}_lineup"] or "").split("-") if p}
        for p in list(stint_entry):
            if p not in on and last_exit.get(p, -1) < b:
                last_exit[p] = b
    on_court = {home: [int(p) for p in (last_lineup["home"] or "").split("-") if p], away: [int(p) for p in (last_lineup["away"] or "").split("-") if p]}
    return {"n_events": len(ev), "horizon_s": horizon, "complete": horizon >= Q1_END_S - 0.5, "score": score, "subs": subs, "fouls": dict(fouls), "minutes": {str(k): round(v, 2) for k, v in mins.items()},
            "appeared": {t: sorted(v) for t, v in appeared.items()}, "on_court_at_horizon": on_court, "stint_entry_s": {str(k): v for k, v in stint_entry.items()}, "last_exit_s": {str(k): v for k, v in last_exit.items()},
            "information_cutoff": cutoff.isoformat(), "latency_s": LATENCY.total_seconds()}


def classify_players(gid: str, cutoff: dt.datetime, q1: dict | None, oracle: bool = False) -> tuple[dict, str, list[str]]:
    """Groups A–E per team from cutoff-eligible evidence only. Returns (groups, tier, limitations)."""
    g = game_meta(gid)
    tip = g["tip"]
    season = g["season"]
    before = min(cutoff, tip) if tip else cutoff
    statuses = IR.status_as_of(gid, cutoff)
    has_reports = bool(statuses)
    limitations = []
    tier = "B" if has_reports else "C"
    if not has_reports:
        limitations.append("no official injury-report rows for this game before the cutoff: availability from Q1 observation and prior-game rosters only (Tier C)")
    out = {}
    for team in (g["home"], g["away"]):
        roster = prior_roster(team, season, before)
        appeared = set((q1 or {}).get("appeared", {}).get(team, []))
        groups = {"A_confirmed_q1_participant": [], "B_confirmed_eligible_unused": [], "C_plausible_unconfirmed": [], "D_confirmed_unavailable": [], "E_unknown": []}
        pids = set(roster) | appeared | {p for p, s in statuses.items() if s["team"] == team}
        names = {p: roster[p]["name"] for p in roster}
        for p, st_ in statuses.items():
            if st_["team"] == team and p not in names:
                names[p] = None
        if appeared - set(names):
            extra = db.q(f"SELECT pid, max(name) AS name FROM player_game WHERE pid IN ({','.join('?' * len(appeared - set(names)))}) GROUP BY 1", list(appeared - set(names)))
            names.update({int(r["pid"]): r["name"] for r in extra})
        missing = [p for p in pids if not names.get(p)]
        if missing:
            extra = db.q(f"SELECT pid, max(name) AS name FROM player_game WHERE pid IN ({','.join('?' * len(missing))}) GROUP BY 1", list(missing))
            names.update({int(r["pid"]): r["name"] for r in extra})
        for p in sorted(pids):
            st = statuses.get(p)
            rec = {"pid": p, "name": names.get(p), "report_status": st["status"] if st else None, "report_reason": st["reason"] if st else None, "report_known_at": st["known_at"] if st else None,
                   "prior": roster.get(p), "q1_minutes": (q1 or {}).get("minutes", {}).get(str(p), 0.0), "q1_fouls": (q1 or {}).get("fouls", {}).get(p, 0)}
            if p in appeared:
                groups["A_confirmed_q1_participant"].append(rec)
            elif st and st["status"] in UNAVAILABLE_STATUSES:
                groups["D_confirmed_unavailable"].append(rec)
            elif st and st["status"] in ("available", "probable"):
                groups["B_confirmed_eligible_unused"].append(rec)
            elif p in roster:
                rec["eligibility_prior"], rec["eligibility_source"], rec["availability_targets"] = _fitted_eligibility(roster[p], st, season, has_reports)
                groups["C_plausible_unconfirmed"].append(rec)
            else:
                groups["E_unknown"].append(rec)
        out[team] = groups
    if oracle:
        tier = "oracle"
        limitations.append("ORACLE DIAGNOSTIC: final box-score participation supplied as hindsight; never a production input")
    return out, tier, limitations


def _fitted_eligibility(prior: dict, st: dict | None, season: str, has_reports: bool) -> tuple[float, str, dict | None]:
    """Target-specific probabilities for an unconfirmed bench player (group C) at Q2 12:00, from tables fitted on EARLIER
    seasons: P(active | not in Q1, status, played-rate bucket) is the eligibility prior; P(enters Q2 | not in Q1, ...)
    is reported alongside. Falls back to the legacy fixed multipliers (labelled) when no fitted table exists."""
    from . import targets as AT
    mdl = AT.model_for(season)
    status = (st or {}).get("status") or ("none" if has_reports else "no_report_coverage")
    if status not in AT.STATUSES and status != "no_report_coverage":
        status = "other"
    if mdl and "active_not_q1" in (mdl.get("model") or {}):
        rate_b = AT._rate_b((prior.get("played", 0) or 0) / max(1, prior.get("gp", 0) or 1))
        m = mdl["model"]
        p_act = AT.predict(m, "active_not_q1", status, rate_b); p_q2 = AT.predict(m, "enters_q2_not_q1", status, rate_b) if "enters_q2_not_q1" in m else None
        return round(min(max(p_act, 0.01), 0.99), 4), f"fitted:{AT.TARGETS_VERSION}:train_through={mdl.get('train_through')}", {"p_active_given_not_q1": round(p_act, 4), "p_enters_q2_given_not_q1": round(p_q2, 4) if p_q2 is not None else None, "status_key": status, "played_rate_bucket": rate_b}
    return _eligibility_prior(prior, st), "legacy_fixed_multipliers (no fitted table for this season)", None


def _eligibility_prior(prior: dict, st: dict | None) -> float:
    """P(eligible for this game | prior appearances, latest report status): shrunk appearance rate in the team's
    recent games, scaled down by a questionable / doubtful report."""
    base = (prior["played"] + 1.0) / (prior["gp"] + 2.0) if prior else 0.3
    if st:
        base *= {"questionable": 0.55, "doubtful": 0.2, "probable": 0.9}.get(st["status"], 1.0)
    return round(min(max(base, 0.02), 0.98), 3)


def build(gid: str, cutoff_kind: str = "q1_end", cutoff: dt.datetime | None = None, mode: str = "reconstructed_intragame", oracle: bool = False, persist: bool = True) -> dict:
    """The knowledge snapshot. cutoff defaults to the game's Q2 12:00 (last Q1 wallclock + latency) or the tip."""
    g = game_meta(gid)
    if not g:
        return {"gid": gid, "unsupported": True, "reason": "unknown game"}
    if cutoff is None:
        cutoff = q1_cutoff(gid) if cutoff_kind == "q1_end" else g["tip"]
    if cutoff is None:
        return {"gid": gid, "unsupported": True, "reason": "no wallclocks in the feed: Q2 12:00 cutoff cannot be placed", "tier": None}
    q1 = q1_state(gid, cutoff, mode) if cutoff_kind == "q1_end" else None
    groups, tier, limitations = classify_players(gid, cutoff, q1, oracle=oracle)
    if cutoff_kind == "q1_end" and q1 and not q1["complete"]:
        limitations.append(f"Q1 not fully observed at the cutoff (horizon {q1['horizon_s']} s)")
    reports = IR.history(gid)
    snap = {"schema": SNAPSHOT_VERSION, "gid": gid, "season": g["season"], "stype": g["stype"], "date": str(g["date"]), "tip": g["tip"].isoformat() if g["tip"] else None, "home": g["home"], "away": g["away"],
            "cutoff": cutoff.isoformat(), "cutoff_kind": cutoff_kind, "mode": mode, "tier": tier, "limitations": limitations, "q1": q1, "players": groups,
            "injury_report_rows_before_cutoff": sum(1 for r in reports if r["known_at"] <= cutoff), "injury_report_rows_total": len(reports),
            "sources": ["stryke store events/segments (liveData or ESPN reconstruction)", "official NBA injury-report PDFs (published slot time)", "prior completed games (final_at < cutoff)"] + (["oracle: final box score"] if oracle else []),
            "excluded": ["final box-score availability fields (status, not-playing reason, minutes)", "events after the cutoff (Q2 onward)", "later injury reports and corrections", "future roster changes", "any model trained past the cutoff"]}
    snap["snapshot_id"] = hashlib.sha1(json.dumps({k: v for k, v in snap.items() if k not in ("sources",)}, sort_keys=True, default=str).encode()).hexdigest()[:16]
    if persist and not oracle:
        try:
            AS.delete_where("replay_manifests", "snapshot_id = ?", [snap["snapshot_id"]])
            AS.insert_rows("replay_manifests", [{"snapshot_id": snap["snapshot_id"], "gid": gid, "cutoff": cutoff, "cutoff_kind": cutoff_kind, "tier": tier, "mode": mode, "sources": json.dumps(snap["sources"]),
                                                 "observation_ids": json.dumps([r["obs_id"] for r in reports if r["known_at"] <= cutoff]), "limitations": json.dumps(limitations), "feature_version": SNAPSHOT_VERSION, "model_version": None, "created_at": AS.now(), "fingerprint": snap["snapshot_id"]}])
        except Exception as e:  # noqa: BLE001
            snap["persist_error"] = f"{type(e).__name__}: {e}"
    return snap


FORBIDDEN_SNAPSHOT_FIELDS = ("q2_minutes", "final_minutes", "box_status", "not_playing_reason", "q2_open_lineup_actual", "actual_q2", "game_minutes", "q2_opener", "labels")


def validate(snapshot: dict) -> dict:
    """Reject snapshots carrying realized-future fields; check group disjointness and cutoff consistency."""
    problems = []
    def walk(o, path=""):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in FORBIDDEN_SNAPSHOT_FIELDS:
                    problems.append(f"forbidden future field at {path}/{k}")
                walk(v, f"{path}/{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o[:50]):
                walk(v, f"{path}[{i}]")
    walk(snapshot)
    for team, groups in (snapshot.get("players") or {}).items():
        seen = {}
        for gname, members in groups.items():
            for m in members:
                if m["pid"] in seen:
                    problems.append(f"{team}: player {m['pid']} in {seen[m['pid']]} and {gname}")
                seen[m["pid"]] = gname
    q1 = snapshot.get("q1")
    if q1 and snapshot.get("cutoff") and q1.get("information_cutoff") != snapshot["cutoff"]:
        problems.append("q1 information cutoff differs from snapshot cutoff")
    if snapshot.get("tier") == "oracle":
        problems.append("oracle snapshots are diagnostic only and cannot be served to MACHINE")
    return {"valid": not problems, "problems": problems, "schema": SNAPSHOT_VERSION}
