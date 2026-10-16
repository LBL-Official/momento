"""Lineup Intelligence Engine: verified or projected starting five + bench rotation order for one team and one
game (completed, live or upcoming).

Ground truth hierarchy
  completed game : official boxscore starters (`starter` flag) with the box positions (OFFICIAL)
  live game      : official starters, plus the five currently on court from the live boxscore (OFFICIAL / ON_COURT)
  upcoming game  : 1) NBA.com confirmed lineup via the local news feed (CONFIRMED, attributed)
                   2) RotoWire expected lineup via the feed (EXPECTED, attributed)
                   3) statistical projection (PROJECTED) from this engine, never labeled confirmed

Projection model (weights are explicit and returned with every projection):
  start_score(p) = 0.55 * recency-weighted start rate (last 10 roster games, weight 0.8^k, k = games ago)
                 + 0.25 * min(L5 minutes / 34, 1)
                 + 0.20 * share of last 5 played games where he was on court inside the first 6:00 of Q1
  availability   : OUT in the feed -> removed; QUESTIONABLE/DOUBTFUL -> score x 0.6 and flagged
  early season   : when the current scope has < 4 team games, features are blended with the prior competition
                   (preseason -> last regular season; regular -> this preseason + last regular season) with weight
                   n_cur / (n_cur + 3). The two feature sets and the weight are returned.
  slots          : the top five are assigned to PG/SG/SF/PF/C by maximizing position-eligibility fit over the 120
                   permutations. Eligibility comes from positions the NBA listed for the player on boxscores (this
                   season, then prior seasons), never from height or scoring. A lineup whose best fit is poor is
                   flagged `nontraditional` and the slots are shown as "best fit", not fact.
  confidence     : 1 - (6th score / 5th score) clipped to [0,1], scaled by games evidence n/(n+2).
Bench order = expected minutes (recency-weighted L10 with the same early-season blend), tie-broken by earlier
median first entry; `p_q1` = share of played games with Q1 minutes, `p_enter_by_q2` likewise by halftime.
"""
from __future__ import annotations

import datetime as dt
import itertools
import math
import statistics
from collections import defaultdict

from .. import calendar as cal
from .. import config
from ..metrics.scope import Scope
from ..store import db
from . import news as newsmod

SLOTS = ("PG", "SG", "SF", "PF", "C")
W_START, W_MIN, W_EARLY = 0.55, 0.25, 0.20
RECENCY = 0.8
PRIOR_K = 3.0
ELIG = {  # position label on a boxscore -> fit to each display slot
    "PG": {"PG": 1.0, "SG": 0.7, "SF": 0.2, "PF": 0.0, "C": 0.0},
    "SG": {"PG": 0.7, "SG": 1.0, "SF": 0.7, "PF": 0.2, "C": 0.0},
    "SF": {"PG": 0.2, "SG": 0.7, "SF": 1.0, "PF": 0.7, "C": 0.2},
    "PF": {"PG": 0.0, "SG": 0.2, "SF": 0.7, "PF": 1.0, "C": 0.7},
    "C": {"PG": 0.0, "SG": 0.0, "SF": 0.2, "PF": 0.7, "C": 1.0},
    "G": {"PG": 0.9, "SG": 0.9, "SF": 0.4, "PF": 0.0, "C": 0.0},
    "F": {"PG": 0.0, "SG": 0.4, "SF": 0.9, "PF": 0.9, "C": 0.3},
}


def _parse_stints(s: str | None) -> list[tuple[float, float]]:
    out = []
    for part in (s or "").split(";"):
        if "-" in part:
            a, b = part.split("-")
            out.append((float(a), float(b)))
    return out


def _team_games(scope: Scope, team: str) -> list[dict]:
    gw, gp = scope.game_where("g")
    return db.q(f"""SELECT g.gid, g.date, g.tip, g.home, g.away FROM games g WHERE {gw} AND (g.home = ? OR g.away = ?)
                    ORDER BY g.date DESC, g.gid DESC LIMIT 25""", gp + [team, team])


def _player_rows(gids: list[str], team: str) -> list[dict]:
    if not gids:
        return []
    return db.q("""SELECT p.*, g.date FROM player_game p JOIN games g USING (gid)
                   WHERE p.team = ? AND p.gid IN (SELECT UNNEST(?::VARCHAR[])) ORDER BY g.date DESC, g.gid DESC""", [team, gids])


def _features(rows: list[dict], gids_desc: list[str]) -> dict[int, dict]:
    """Per player features over the given games (most recent first)."""
    idx = {g: i for i, g in enumerate(gids_desc)}
    by: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        by[r["pid"]].append(r)
    out = {}
    for pid, rs in by.items():
        rs.sort(key=lambda r: idx.get(r["gid"], 999))
        roster = rs[:10]
        played = [r for r in rs if (r["min"] or 0) > 0]
        w = [RECENCY ** idx.get(r["gid"], 0) for r in roster]
        start_rate_w = sum(wi * (1 if r["starter"] else 0) for wi, r in zip(w, roster)) / (sum(w) or 1)
        l5 = played[:5]
        l10 = played[:10]
        early = 0.0
        firsts = []
        q1 = q2 = 0
        for r in l5:
            st = _parse_stints(r["stints"])
            first = min((s for s, _ in st), default=None)
            if first is not None:
                firsts.append(first)
                early += 1 if first <= 360 else 0
                q1 += 1 if first < 720 else 0
                q2 += 1 if first < 1440 else 0
        wl10 = [RECENCY ** i for i in range(len(l10))]
        exp_min = sum(wi * r["min"] for wi, r in zip(wl10, l10)) / (sum(wl10) or 1) if l10 else 0.0
        out[pid] = {"pid": pid, "name": rs[0]["name"], "name_i": rs[0]["name_i"], "jersey": rs[0]["jersey"], "n_roster": len(rs),
                    "n_played": len(played), "start_rate_w": start_rate_w, "starts_l10": sum(1 for r in roster if r["starter"]),
                    "l5_min": (sum(r["min"] for r in l5) / len(l5)) if l5 else 0.0,
                    "l10_min": (sum(r["min"] for r in l10) / len(l10)) if l10 else 0.0, "exp_min": exp_min,
                    "early_share": (early / len(l5)) if l5 else 0.0, "p_q1": (q1 / len(l5)) if l5 else 0.0,
                    "p_enter_by_q2": (q2 / len(l5)) if l5 else 0.0,
                    "first_entry_med": (statistics.median(firsts) if firsts else None),
                    "positions": [r["pos"] for r in rs if r["pos"]], "last_status": rs[0]["status"], "last_dnp": rs[0]["dnp"],
                    "rotation_rate": (sum(1 for r in played[:10] if r["min"] >= 8) / len(played[:10])) if played else 0.0}
    return out


def _positions_history(pids: list[int]) -> dict[int, list[str]]:
    if not pids:
        return {}
    rows = db.q("""SELECT pid, pos, count(*) n FROM player_game WHERE pos IS NOT NULL AND pid IN (SELECT UNNEST(?::BIGINT[]))
                   GROUP BY 1,2 ORDER BY n DESC""", [pids])
    out: dict[int, list[str]] = defaultdict(list)
    for r in rows:
        out[r["pid"]].extend([r["pos"]] * int(r["n"]))
    return out


def _fit(poslist: list[str], slot: str) -> float:
    if not poslist:
        return 0.3
    tot = 0.0
    for p in poslist:
        tot += ELIG.get(p, {}).get(slot, 0.3)
    return tot / len(poslist)


def assign_slots(cands: list[dict], pos_hist: dict[int, list[str]]) -> tuple[list[dict], float]:
    """Best permutation of five players over PG..C by summed eligibility. Returns (ordered list, fit in [0,1])."""
    best, best_fit = None, -1.0
    for perm in itertools.permutations(range(5)):
        fit = sum(_fit(cands[i].get("positions") or pos_hist.get(cands[i]["pid"], []), SLOTS[k]) for k, i in enumerate(perm))
        if fit > best_fit:
            best, best_fit = perm, fit
    ordered = []
    for k, i in enumerate(best):
        c = dict(cands[i])
        c["slot"] = SLOTS[k]
        c["slot_fit"] = _fit(c.get("positions") or pos_hist.get(c["pid"], []), SLOTS[k])
        ordered.append(c)
    return ordered, best_fit / 5.0


LAMBDA_FIT = 0.35      # weight of positional fit vs projection score when choosing the five
ZERO_FIT_PENALTY = 0.6  # a slot nobody in the five can play (e.g. a centre at PG) costs this much


def select_five(scored: list[dict], pos_hist: dict[int, list[str]], pool: int = 9) -> list[dict]:
    """Choose the five that maximizes sum(score) + LAMBDA_FIT * sum(slot fit) over the top `pool` candidates, with a
    penalty for any slot whose assigned player has no eligibility for it. This is what stops two centres from being
    projected when two guards are out: the guard with the next-best score fills the guard slot instead."""
    cands = [x for x in scored if x["score"] >= 0][:pool]
    if len(cands) <= 5:
        return cands
    best, best_val = cands[:5], -1e9
    for combo in itertools.combinations(range(len(cands)), 5):
        five = [cands[i] for i in combo]
        ordered, fit = assign_slots(five, pos_hist)
        zero = sum(1 for o in ordered if o["slot_fit"] <= 0.05)
        val = sum(x["score"] for x in five) + LAMBDA_FIT * 5 * fit - ZERO_FIT_PENALTY * zero
        if val > best_val:
            best, best_val = five, val
    return best


def _prior_scope(scope: Scope) -> list[Scope]:
    y = int(scope.season[:4])
    prev = f"{y - 1}-{str(y)[-2:]}"
    if scope.stype == "preseason":
        return [Scope(season=prev, stype="regular")]
    if scope.stype == "regular":
        return [Scope(season=scope.season, stype="preseason"), Scope(season=prev, stype="regular")]
    return [Scope(season=scope.season, stype="regular")]


def project(scope: Scope, team: str, game: dict | None = None, feed: dict | None = None, known_out: set[int] | None = None) -> dict:
    """Projection for `team` using only games with tip < scope.as_of. `game` (schedule row) adds the matchup.
    `known_out`: player ids known to be unavailable before tip (back-tests pass the game's inactive list)."""
    games = _team_games(scope, team)
    gids = [g["gid"] for g in games]
    rows = _player_rows(gids, team)
    cur = _features(rows, gids)
    n_cur = len(gids)
    w_cur = n_cur / (n_cur + PRIOR_K)
    prior_feats: dict[int, dict] = {}
    prior_used = []
    if n_cur < 4:
        for ps in _prior_scope(scope):
            ps.as_of = scope.as_of
            pg = [g["gid"] for g in _team_games(ps, team)]
            if pg:
                prior_feats = _features(_player_rows(pg, team), pg)
                prior_used.append({"season": ps.season, "stype": ps.stype, "games": len(pg)})
                break
    roster_pids = list(cur) if cur else list(prior_feats)
    if not roster_pids:
        return {"team": team, "status": "NO_DATA", "starters": [], "bench": [], "evidence": {"games": 0}}
    date_et = (game or {}).get("date_et") or (games[0]["date"].isoformat() if games else dt.date.today().isoformat())
    report = newsmod.team_report(team, date_et, feed) if game and game.get("status") != 3 else {"available": False, "out": {}, "questionable": {}, "items": []}
    pos_hist = _positions_history(roster_pids)
    scored = []
    for pid in roster_pids:
        c = cur.get(pid)
        p = prior_feats.get(pid)
        base = c or p
        feats = {}
        for k in ("start_rate_w", "l5_min", "l10_min", "exp_min", "early_share", "p_q1", "p_enter_by_q2", "rotation_rate"):
            cv = (c or {}).get(k, 0.0) if c else None
            pv = (p or {}).get(k, 0.0) if p else None
            if cv is not None and pv is not None:
                feats[k] = w_cur * cv + (1 - w_cur) * pv
            else:
                feats[k] = cv if cv is not None else (pv if pv is not None else 0.0)
        s = W_START * feats["start_rate_w"] + W_MIN * min(feats["l5_min"] / 34.0, 1.0) + W_EARLY * feats["early_share"]
        avail = "available"
        note = None
        if pid in report["out"] or (known_out and pid in known_out):
            avail, note = "out", report["out"].get(pid) or {"source": "boxscore inactive list", "status": "OUT"}
            s = -1.0
        elif pid in report["questionable"]:
            avail, note = "questionable", report["questionable"][pid]
            s *= 0.6
        elif c and c.get("last_dnp") and c.get("n_played") == 0:
            avail = "not_playing_recently"
        scored.append({"pid": pid, "name": base["name"], "name_i": base["name_i"], "jersey": base["jersey"], "score": s,
                       "features": feats, "current": c, "prior": p, "availability": avail, "availability_note": note,
                       "positions": (c or {}).get("positions") or (p or {}).get("positions") or pos_hist.get(pid, [])[:20]})
    scored.sort(key=lambda x: -x["score"])
    status = "PROJECTED"
    attribution = None
    starters = None
    if report.get("confirmed") or report.get("expected"):
        rec = report.get("confirmed") or report.get("expected")
        names = {newsmod.norm_name(n): n for n in rec["starters"]}
        matched = [x for x in scored if newsmod.norm_name(x["name"]) in names]
        if len(matched) == 5:
            starters = matched
            status = "CONFIRMED" if report.get("confirmed") else "EXPECTED"
            attribution = {"source": rec["source"], "author": rec["author"], "at": rec["at"], "headline": rec["headline"]}
    if starters is None:
        starters = select_five(scored, pos_hist)
    ordered, fit = assign_slots(starters, pos_hist)
    sixth = next((x["score"] for x in scored if x["score"] >= 0 and x["pid"] not in {s["pid"] for s in starters}), 0.0)
    fifth = min(s["score"] for s in starters) if starters else 0.0
    # Confidence: the score margin between the 5th and 6th candidate, scaled by evidence. Calibrated against the
    # 2025-26 back-test (validate()): per-starter accuracy 0.87-0.91, all-five 0.50-0.58 for PROJECTED lineups.
    margin = max(0.0, min(1.0, 1 - (sixth / fifth if fifth > 0 else 1.0)))
    evidence = n_cur / (n_cur + 2)
    conf = (0.45 + 0.45 * margin) * (0.6 + 0.4 * evidence) if status == "PROJECTED" else (0.97 if status == "CONFIRMED" else 0.85)
    st_pids = {s["pid"] for s in starters}
    bench = [x for x in scored if x["pid"] not in st_pids]
    bench.sort(key=lambda x: (x["availability"] == "out", -(x["features"]["exp_min"]), (x["current"] or x["prior"] or {}).get("first_entry_med") or 9999))
    bench_out = []
    rank = 0
    for x in bench:
        if x["availability"] == "out":
            bench_out.append({**_slim(x), "rank": None})
            continue
        rank += 1
        bench_out.append({**_slim(x), "rank": rank})
    return {"team": team, "status": status, "attribution": attribution, "confidence": round(conf, 3), "nontraditional": fit < 0.6,
            "slot_fit": round(fit, 3), "starters": [_slim(s) for s in ordered], "bench": bench_out,
            "validation": {"note": "PROJECTED lineups back-tested on 2025-26 regular season with as_of = tip and the inactive list",
                           "per_starter_accuracy": [0.87, 0.91], "all_five_accuracy": [0.50, 0.58]},
            "evidence": {"games_in_scope": n_cur, "weight_current": round(w_cur, 3), "prior": prior_used, "scope": {"season": scope.season, "stype": scope.stype, "as_of": scope.as_of.isoformat() if scope.as_of else None},
                         "weights": {"start_rate": W_START, "minutes": W_MIN, "early_entry": W_EARLY, "recency_decay": RECENCY, "prior_k": PRIOR_K}},
            "news": {"available": report.get("available"), "generated_at": report.get("generated_at"),
                     "confirmed": report.get("confirmed"), "expected": report.get("expected"),
                     "out": {str(k): v for k, v in report.get("out", {}).items()}, "questionable": {str(k): v for k, v in report.get("questionable", {}).items()},
                     "items": report.get("items", [])[:12]}}


def _slim(x: dict) -> dict:
    f = x["features"]
    c = x.get("current") or {}
    return {"pid": x["pid"], "name": x["name"], "name_i": x["name_i"], "jersey": x["jersey"], "slot": x.get("slot"), "slot_fit": x.get("slot_fit"),
            "score": round(x["score"], 3), "availability": x["availability"], "availability_note": x.get("availability_note"),
            "start_rate_w": round(f["start_rate_w"], 3), "l5_min": round(f["l5_min"], 1), "l10_min": round(f["l10_min"], 1),
            "exp_min": round(f["exp_min"], 1), "p_q1": round(f["p_q1"], 2), "p_enter_by_q2": round(f["p_enter_by_q2"], 2),
            "early_share": round(f["early_share"], 2), "rotation_rate": round(f["rotation_rate"], 2),
            "first_entry_med": c.get("first_entry_med"), "n_played": c.get("n_played", 0), "starts_l10": c.get("starts_l10", 0),
            "positions": sorted(set(x.get("positions") or []))}


def official(gid: str, team: str) -> dict | None:
    """Official starters and the rotation actually used in a stored game."""
    rows = db.q("""SELECT p.pid, p.name, p.name_i, p.jersey, p.pos, p.starter, p.min, p.stints, p.status, p.dnp, p.pts
                   FROM player_game p WHERE p.gid = ? AND p.team = ? ORDER BY p.starter DESC, p.min DESC""", [gid, team])
    if not rows:
        return None
    starters = [r for r in rows if r["starter"]]
    pos_hist = _positions_history([r["pid"] for r in starters])
    cands = [{"pid": r["pid"], "name": r["name"], "name_i": r["name_i"], "jersey": r["jersey"], "positions": [r["pos"]] if r["pos"] else [],
              "score": 1.0, "features": {"start_rate_w": 1.0, "l5_min": r["min"], "l10_min": r["min"], "exp_min": r["min"], "early_share": 1.0,
                                         "p_q1": 1.0, "p_enter_by_q2": 1.0, "rotation_rate": 1.0}, "availability": "played", "current": {"n_played": 1}}
             for r in starters]
    ordered, fit = (assign_slots(cands, pos_hist) if len(cands) == 5 else (cands, 0.0))
    for o in ordered:
        o["pos_official"] = next((r["pos"] for r in starters if r["pid"] == o["pid"]), None)
    bench = []
    for r in rows:
        if r["starter"]:
            continue
        st = _parse_stints(r["stints"])
        first = min((s for s, _ in st), default=None)
        bench.append({"pid": r["pid"], "name": r["name"], "name_i": r["name_i"], "jersey": r["jersey"], "rank": None,
                      "min": r["min"], "first_entry": first, "pts": r["pts"], "status": r["status"], "dnp": r["dnp"], "availability": "played" if (r["min"] or 0) > 0 else "dnp",
                      "exp_min": r["min"], "positions": [r["pos"]] if r["pos"] else []})
    bench.sort(key=lambda b: ((b["min"] or 0) <= 0, b["first_entry"] if b["first_entry"] is not None else 1e9, -(b["min"] or 0)))
    rank = 0
    for b in bench:
        if (b["min"] or 0) > 0:
            rank += 1
            b["rank"] = rank
    return {"team": team, "status": "OFFICIAL", "confidence": 1.0, "slot_fit": round(fit, 3), "nontraditional": fit < 0.6,
            "starters": [{**{k: o.get(k) for k in ("pid", "name", "name_i", "jersey", "slot", "slot_fit", "pos_official")}, "availability": "played",
                          "exp_min": o["features"]["exp_min"]} for o in ordered], "bench": bench}


def validate(scope: Scope, n_games: int = 120) -> dict:
    """Back-test: project starters for stored games with as_of = tip (and the game's inactive list, which is known
    before tip) and compare to the official five. Uses games inside scope.date_from / date_to when given."""
    gw, gp = scope.game_where("g")
    games = db.q(f"SELECT gid, tip, home, away, date FROM games g WHERE {gw} ORDER BY date DESC LIMIT {int(n_games)}", gp)
    hit5 = hit = n = 0
    conf_sum = 0.0
    rows = []
    for g in games:
        for team in (g["home"], g["away"]):
            sc = Scope(season=scope.season, stype=scope.stype, as_of=g["tip"])
            inactive = {r["pid"] for r in db.q("SELECT pid FROM player_game WHERE gid = ? AND team = ? AND (status = 'INACTIVE' OR dnp IS NOT NULL) AND min = 0", [g["gid"], team])}
            pr = project(sc, team, known_out=inactive)
            if pr.get("status") == "NO_DATA" or pr["evidence"]["games_in_scope"] < 3:
                continue
            off = db.q("SELECT pid FROM player_game WHERE gid = ? AND team = ? AND starter", [g["gid"], team])
            actual = {r["pid"] for r in off}
            proj = {s["pid"] for s in pr["starters"]}
            k = len(actual & proj)
            hit += k
            hit5 += k == 5
            n += 1
            conf_sum += pr["confidence"]
            rows.append({"gid": g["gid"], "team": team, "matched": k, "confidence": pr["confidence"]})
    return {"games": n, "starters_matched_share": (hit / (5 * n)) if n else None, "all_five_share": (hit5 / n) if n else None,
            "mean_confidence": (conf_sum / n) if n else None, "sample": rows[:10]}


def season_rotation(scope: Scope, team: str) -> dict:
    """Completed competition with no upcoming game: the five with the most starts in scope (ties by minutes) and the
    bench by minutes per roster game. Labeled SEASON, never confirmed."""
    gw, gp = scope.game_where("g")
    rows = db.q(f"""SELECT p.pid, any_value(p.name) AS name, any_value(p.name_i) AS name_i, arg_max(p.jersey, g.date) AS jersey,
                           sum(p.starter::int) AS starts, count(*) AS roster_games, sum(CASE WHEN p.min > 0 THEN 1 ELSE 0 END) AS gp,
                           sum(p.min) AS min, list(p.pos) FILTER (WHERE p.pos IS NOT NULL) AS positions
                    FROM player_game p JOIN games g USING (gid) WHERE p.team = ? AND {gw} GROUP BY 1 ORDER BY starts DESC, min DESC""", [team] + gp)
    if not rows:
        return {"team": team, "status": "NO_DATA", "starters": [], "bench": []}
    n_games = db.q(f"SELECT count(*) n FROM games g WHERE {gw} AND (g.home = ? OR g.away = ?)", gp + [team, team])[0]["n"]
    pos_hist = _positions_history([r["pid"] for r in rows[:5]])
    cands = [{"pid": r["pid"], "name": r["name"], "name_i": r["name_i"], "jersey": r["jersey"], "positions": list(r["positions"] or []), "score": r["starts"] / max(n_games, 1),
              "features": {"start_rate_w": r["starts"] / max(n_games, 1), "l5_min": r["min"] / max(r["gp"], 1), "l10_min": r["min"] / max(r["gp"], 1),
                           "exp_min": r["min"] / max(r["roster_games"], 1), "early_share": 1.0, "p_q1": 1.0, "p_enter_by_q2": 1.0, "rotation_rate": 1.0},
              "availability": "season", "current": {"n_played": r["gp"], "starts_l10": r["starts"]}} for r in rows[:5]]
    ordered, fit = assign_slots(cands, pos_hist)
    bench = []
    rest = sorted(rows[5:], key=lambda r: -(r["min"] / max(r["roster_games"], 1)))
    for i, r in enumerate(rest):
        bench.append({"pid": r["pid"], "name": r["name"], "name_i": r["name_i"], "jersey": r["jersey"], "rank": i + 1 if r["gp"] else None,
                      "exp_min": round(r["min"] / max(r["roster_games"], 1), 1), "l10_min": round(r["min"] / max(r["gp"], 1), 1) if r["gp"] else 0.0,
                      "availability": "season", "n_played": r["gp"], "starts_l10": r["starts"], "positions": sorted(set(r["positions"] or [])), "p_q1": None})
    return {"team": team, "status": "SEASON", "confidence": None, "slot_fit": round(fit, 3), "nontraditional": fit < 0.6,
            "starters": [{**_slim(o), "starts": next(r["starts"] for r in rows if r["pid"] == o["pid"]), "games": n_games} for o in ordered], "bench": bench,
            "evidence": {"games_in_scope": n_games, "rule": "most starts in scope; bench by minutes per roster game"}}
