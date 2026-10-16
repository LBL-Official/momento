"""One game's liveData (boxscore + actions) -> reconstructed tables.

Output of build():
    game        one row (ids, date, teams, status, periods, length, reconciliation summary)
    team_game   one row per team: official counting stats (box), play-by-play counts, possessions (feed and formula)
    player_game one row per rostered player: box line, pbp counts, minutes from stints, on-court team / opponent
                counting stats and possessions, starter / position / jersey / status, period minutes
    segments    one row per interval during which both five-man units are constant (the lineup "stint" grain):
                start / end elapsed seconds, home / away lineup keys, points for each side
    events      every action with elapsed time, both on-court lineups, segment id and possession id
    possessions one row per possession: offense, defense, start / end, outcome, ending actor, points, counts
    shots       every field-goal attempt with coordinates, primary zone, 11-zone, mechanics flags, context
    ft_trips    free-throw trips (grouped attempts) with type (shooting / and-one / technical / flagrant / ...)
    checks      reconciliation against the boxscore (minutes, points, FGA/FGM, shot-zone sums, five on court)

Rules implemented (and the fixtures in tests/ that pin them):
  * Who starts a period is not in the feed. Period 1 uses the boxscore `starter` flags; later periods use the first
    appearance of each player (any action except a sub-in means he was already on court), filled from the previous
    period's closing five when fewer than five are found. The number of fills is reported (`inferred_gaps`).
  * Substitutions at one clock timestamp are applied in feed order; a zero-length segment that carries no event is
    dropped, one that carries an event (a free throw between substitutions) is kept.
  * Possessions follow the feed's own `possession` team: a change of that team on any action opens a new
    possession; period end closes the open one. Technical free throws do not change possession; their points are
    recorded on the possession as `pts_tech_def` when scored by the defending team. An offensive rebound continues
    the possession (one possession, several attempts). And-ones are a made field goal plus a '1 of 1' free throw
    by the same shooter at the same clock, one possession whose terminal action is the made field goal (outcome made_fg).
  * The ending actor of a possession is the player of its last usage event (FGA, FT trip shooter or turnover); a
    possession with no usage event (end of period, held ball lost) has none.
  * Team rebounds / dead-ball rebounds (personId 0) are not player rebounds and are not counted in player OREB/DREB.
  * Points are taken from the feed's running score (scoreHome / scoreAway deltas), so corrections in the feed are
    honoured; player points are taken from made shots / free throws and checked against the box.
"""
from __future__ import annotations

from collections import defaultdict

from .. import config
from ..sources import livedata
from ..teams import tri as team_tri
from . import shots as shotmod
from .clock import clock_s, elapsed, minutes_iso, period_len, period_start

COUNT = ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf", "pts")
ON_COUNT = ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "tov", "pts", "poss")
BOX_MAP = {"fgm": "fieldGoalsMade", "fga": "fieldGoalsAttempted", "fg3m": "threePointersMade",
           "fg3a": "threePointersAttempted", "ftm": "freeThrowsMade", "fta": "freeThrowsAttempted",
           "oreb": "reboundsOffensive", "dreb": "reboundsDefensive", "ast": "assists", "stl": "steals",
           "blk": "blocks", "tov": "turnovers", "pf": "foulsPersonal", "pts": "points"}
NON_PRESENCE = {"substitution", "timeout", "period", "game", "instantreplay", "stoppage", "memo", "ejection"}
EXTRA_IDS = ("assistPersonId", "blockPersonId", "stealPersonId", "foulDrawnPersonId", "jumpBallWonPersonId",
             "jumpBallLostPersonId", "jumpBallRecoverdPersonId")


def _zero(keys):
    return {k: 0 for k in keys}


def lineup_key(pids) -> str:
    return "-".join(str(p) for p in sorted(pids))


def _is_technical_foul(a: dict) -> bool:
    return a.get("actionType") == "foul" and (a.get("subType") or "").lower() == "technical"


def _is_technical_ft(a: dict) -> bool:
    return a.get("actionType") == "freethrow" and "technical" in ((a.get("descriptor") or "") + (a.get("description") or "")).lower()


def _ft_type(a: dict, prev_fg_made_by: dict, clock: str) -> str:
    d = ((a.get("descriptor") or "") + " " + (a.get("description") or "")).lower()
    if "technical" in d:
        return "technical"
    if "flagrant" in d:
        return "flagrant"
    if "clear path" in d or "clear-path" in d:
        return "clear_path"
    sub = a.get("subType") or ""
    if sub == "1 of 1":
        if prev_fg_made_by.get((a.get("personId"), clock)):
            return "and_one"
        return "one_shot"  # away-from-play / loose-ball bonus etc.
    return "shooting"


def _infer_possession(at: str | None, sub: str | None, tri: str | None, opp: dict, poss_cur: dict | None) -> str | None:
    """Sources without a `possession` field (ESPN): the offence is the acting team of an offensive event; a defensive
    rebound, a steal or a turnover hands the next possession to the other team; period starts and dead balls keep it."""
    if tri not in opp:
        return poss_cur["off"] if poss_cur else None
    if at in ("2pt", "3pt", "freethrow", "turnover", "jumpball"):
        return tri
    if at == "rebound":
        return tri if sub == "offensive" else tri   # a defensive rebound is credited to the rebounding team = new offence
    if at == "foul" and sub == "offensive":
        return tri
    return poss_cur["off"] if poss_cur else None


def _box_players(box: dict | None) -> dict[int, dict]:
    out = {}
    if not box:
        return out
    for side in ("homeTeam", "awayTeam"):
        t = box[side]
        for p in t.get("players", []):
            s = p.get("statistics") or {}
            out[p["personId"]] = {
                "name": p.get("name"), "name_i": p.get("nameI"), "first": p.get("firstName"), "last": p.get("familyName"),
                "team": t["teamTricode"], "team_id": t["teamId"], "pos": p.get("position") or None,
                "jersey": p.get("jerseyNum"), "starter": p.get("starter") == "1", "status": p.get("status"),
                "played": p.get("played") == "1", "dnp": p.get("notPlayingReason"), "dnp_desc": p.get("notPlayingDescription"),
                "oncourt": p.get("oncourt") == "1", "order": p.get("order"),
                "min_box": minutes_iso(s.get("minutes")) if s else None,
                "box": ({k: s.get(v) for k, v in BOX_MAP.items()} | {"pm": s.get("plusMinusPoints"), "min": minutes_iso(s.get("minutes"))}) if s else None,
            }
    return out


def build(gid: str, actions: list[dict], box: dict | None, meta: dict | None = None) -> dict:
    meta = dict(meta or {})
    if box:
        meta.update(date=(box.get("gameEt") or "")[:10] or meta.get("date"), tip=box.get("gameTimeUTC"),
                    home=box["homeTeam"]["teamTricode"], away=box["awayTeam"]["teamTricode"],
                    home_id=box["homeTeam"]["teamId"], away_id=box["awayTeam"]["teamId"],
                    status=livedata.game_status(box), status_text=box.get("gameStatusText"),
                    home_score=box["homeTeam"].get("score"), away_score=box["awayTeam"].get("score"),
                    arena=(box.get("arena") or {}).get("arenaName"), attendance=box.get("attendance"))
    home, away = meta.get("home"), meta.get("away")
    if not home or not away:
        raise ValueError(f"{gid}: no boxscore and no meta home/away")
    home_id, away_id = meta.get("home_id"), meta.get("away_id")
    id_tri = {home_id: home, away_id: away}
    opp = {home: away, away: home}
    bp = _box_players(box)
    pteam: dict[int, str] = {pid: v["team"] for pid, v in bp.items()}
    pname: dict[int, str] = {pid: v["name_i"] for pid, v in bp.items()}
    for a in actions:
        pid = a.get("personId")
        if pid and a.get("teamTricode") and pid not in pteam:
            pteam[pid] = a["teamTricode"]
            pname.setdefault(pid, a.get("playerNameI"))
    final = meta.get("status") == 3

    acts = sorted(actions, key=lambda a: (a.get("period") or 0, a.get("orderNumber") or 0, a.get("actionNumber") or 0))
    periods = sorted({a["period"] for a in acts if a.get("period")}) or [1]
    by_period: dict[int, list[dict]] = {p: [a for a in acts if a.get("period") == p] for p in periods}

    # ------------------------------------------------------------------ accumulators
    P: dict[int, dict] = defaultdict(lambda: {"own": _zero(COUNT), "on_t": _zero(ON_COUNT), "on_o": _zero(ON_COUNT),
                                               "on_sec": 0.0, "q_sec": defaultdict(float), "stints": [], "pm": 0})
    T: dict[str, dict] = {t: {"pbp": _zero(COUNT), "q_pts": defaultdict(int), "poss_feed": 0, "starters": []} for t in (home, away)}
    on: dict[str, set[int]] = {home: set(), away: set()}
    open_at: dict[int, float] = {}
    segments: list[dict] = []
    events: list[dict] = []
    possessions: list[dict] = []
    shots: list[dict] = []
    ft_trips: list[dict] = []
    seg: dict | None = None
    sh = sa = 0
    inferred_gaps = 0
    starters_box = {pid for pid, v in bp.items() if v["starter"]}
    poss_cur: dict | None = None
    poss_n = 0
    last_fg_made: dict = {}
    trip_open: dict | None = None

    def new_segment(t: float, period: int):
        nonlocal seg
        if seg is not None:
            seg["end_s"] = t
            if seg["end_s"] - seg["start_s"] <= 0 and seg["n_events"] == 0:
                segments.pop()
        seg = {"seg_idx": len(segments), "period": period, "start_s": t, "end_s": t,
               "home_lineup": lineup_key(on[home]), "away_lineup": lineup_key(on[away]),
               "home_n": len(on[home]), "away_n": len(on[away]), "home_pts": 0, "away_pts": 0,
               "home_poss": 0, "away_poss": 0, "n_events": 0}
        segments.append(seg)

    def stop(pid: int, t: float):
        s = open_at.pop(pid, None)
        if s is not None and t > s:
            P[pid]["stints"].append((round(s, 1), round(t, 1)))

    def tick(t_from: float, t_to: float, period: int):
        d = t_to - t_from
        if d <= 0:
            return
        for tri in (home, away):
            for pid in on[tri]:
                P[pid]["on_sec"] += d
                P[pid]["q_sec"][period] += d

    def bump(tri: str, k: str, n: int = 1):
        if k in T[tri]["pbp"]:
            T[tri]["pbp"][k] += n
        for pid in on[tri]:
            if k in P[pid]["on_t"]:
                P[pid]["on_t"][k] += n
        for pid in on[opp[tri]]:
            if k in P[pid]["on_o"]:
                P[pid]["on_o"][k] += n

    def close_possession(t: float, reason: str | None = None):
        nonlocal poss_cur
        if poss_cur is None:
            return
        pc = poss_cur
        pc["end_s"] = t
        if reason and not pc["outcome"]:
            pc["outcome"] = reason
        if not pc["outcome"]:
            pc["outcome"] = "no_usage_event"
        pc["off_lineup"] = lineup_key(on[pc["off"]])
        pc["def_lineup"] = lineup_key(on[pc["def"]])
        T[pc["off"]]["poss_feed"] += 1
        bump(pc["off"], "poss")
        if seg is not None:
            seg["home_poss" if pc["off"] == home else "away_poss"] += 1
        possessions.append(pc)
        poss_cur = None

    def open_possession(tri: str, t: float, period: int, start_event: int):
        nonlocal poss_cur, poss_n
        poss_n += 1
        poss_cur = {"poss_idx": poss_n, "period": period, "off": tri, "def": opp[tri], "start_s": t, "end_s": t,
                    "pts": 0, "pts_tech_def": 0, "fga": 0, "fgm": 0, "fg3a": 0, "fta": 0, "ftm": 0, "oreb": 0, "tov": 0,
                    "outcome": None, "end_pid": None, "end_kind": None, "start_event": start_event, "end_event": None,
                    "score_diff_start": (sh - sa) if tri == home else (sa - sh), "off_lineup": None, "def_lineup": None}

    prev_end: dict[str, list[int]] = {home: [], away: []}
    last_t = 0.0
    for p in periods:
        pa = by_period[p]
        t0 = float(period_start(p))
        first: dict[int, str] = {}
        for a in pa:
            pid = a.get("personId")
            if a.get("actionType") == "substitution":
                if pid and pid not in first:
                    first[pid] = "in" if a.get("subType") == "in" else "out"
                q = a.get("subsInPersonId")            # one-action form (early 2019-20): the incoming player rides on the 'out' action
                if q and q not in first:
                    first[q] = "in"
                continue
            if a.get("actionType") in NON_PRESENCE or _is_technical_foul(a):
                continue
            for q in [pid] + [a.get(k) for k in EXTRA_IDS]:
                if q and q in pteam and q not in first:
                    first[q] = "act"
        for tri in (home, away):
            if p == 1 and starters_box:
                five = [pid for pid in starters_box if pteam.get(pid) == tri]
            else:
                five = [pid for pid, how in first.items() if how != "in" and pteam.get(pid) == tri]
                if len(five) < 5:
                    for pid in prev_end[tri]:
                        if len(five) >= 5:
                            break
                        if pid not in five and first.get(pid) != "in":
                            five.append(pid)
                            inferred_gaps += 1
                five = five[:5]
            on[tri] = set(five)
            for pid in five:
                open_at[pid] = t0
            if p == 1:
                T[tri]["starters"] = sorted(five)
        new_segment(t0, p)
        last_t = t0
        poss_cur = None
        for a in pa:
            t = elapsed(p, a.get("clock"))
            tick(last_t, t, p)
            last_t = max(last_t, t)
            at = a.get("actionType")
            sub = a.get("subType")
            pid = a.get("personId") or 0
            tri = id_tri.get(a.get("teamId")) or team_tri(a.get("teamTricode"))
            if pid and pid in pteam:
                tri = pteam[pid]
            ptm = id_tri.get(a.get("possession"))
            if ptm is None and a.get("possession") is None:
                ptm = _infer_possession(at, sub, tri, opp, poss_cur)
            # ----- possession bookkeeping (feed `possession` team drives it; inferred from the acting team when absent)
            if ptm and poss_cur is not None and ptm != poss_cur["off"]:
                close_possession(t)
            if ptm and poss_cur is None and at not in ("period",):
                open_possession(ptm, t, p, a.get("actionNumber"))
            ev = {"action_number": a.get("actionNumber"), "order_number": a.get("orderNumber"), "period": p,
                  "clock_s": clock_s(a.get("clock")), "elapsed_s": round(t, 1), "team": tri, "pid": pid or None,
                  "action_type": at, "sub_type": sub, "descriptor": a.get("descriptor"),
                  "qualifiers": ",".join(a.get("qualifiers") or []) or None, "shot_result": a.get("shotResult"),
                  "score_home": sh, "score_away": sa, "possession": ptm, "description": a.get("description"),
                  "assist_pid": a.get("assistPersonId"), "block_pid": a.get("blockPersonId"),
                  "steal_pid": a.get("stealPersonId"), "foul_drawn_pid": a.get("foulDrawnPersonId"),
                  "home_lineup": None, "away_lineup": None, "seg_idx": None, "poss_idx": None,
                  "edited": a.get("edited"), "time_actual": a.get("timeActual")}
            if at == "substitution" and pid:
                stri = pteam.get(pid, tri)
                if stri in on:
                    if sub == "in":
                        on[stri].add(pid)
                        open_at[pid] = t
                    else:
                        on[stri].discard(pid)
                        stop(pid, t)
                        q = a.get("subsInPersonId")    # one-action form (early 2019-20): out + in in a single action
                        if q and q != pid:
                            on[stri].add(q)
                            open_at[q] = t
                    new_segment(t, p)
                ev.update(home_lineup=seg["home_lineup"], away_lineup=seg["away_lineup"], seg_idx=seg["seg_idx"])
                events.append(ev)
                continue
            ev.update(home_lineup=seg["home_lineup"], away_lineup=seg["away_lineup"], seg_idx=seg["seg_idx"],
                      poss_idx=poss_cur["poss_idx"] if poss_cur else None)
            seg["n_events"] += 1
            own = P[pid]["own"] if pid and pid in pteam else None
            made = a.get("shotResult") == "Made"
            if at in ("2pt", "3pt") and tri in T:
                is3 = at == "3pt"
                bump(tri, "fga")
                if is3:
                    bump(tri, "fg3a")
                if made:
                    bump(tri, "fgm")
                    if is3:
                        bump(tri, "fg3m")
                if own is not None:
                    own["fga"] += 1
                    own["fg3a"] += is3
                    if made:
                        own["fgm"] += 1
                        own["fg3m"] += is3
                        own["pts"] += 3 if is3 else 2
                        last_fg_made[(pid, a.get("clock"))] = True
                    ap = a.get("assistPersonId")
                    if made and ap and ap in pteam:
                        P[ap]["own"]["ast"] += 1
                        T[tri]["pbp"]["ast"] += 1
                    bl = a.get("blockPersonId")
                    if not made and bl and bl in pteam:
                        P[bl]["own"]["blk"] += 1
                        T[opp[tri]]["pbp"]["blk"] += 1
                if poss_cur is not None:
                    poss_cur["fga"] += 1
                    poss_cur["fg3a"] += is3
                    poss_cur["fgm"] += made
                    poss_cur["end_pid"], poss_cur["end_kind"], poss_cur["end_event"] = pid or None, ("fgm" if made else "fga"), a.get("actionNumber")
                    poss_cur["outcome"] = "made_fg" if made else "missed_fg"
                x, y, dist = shotmod.coords(a)
                zone = shotmod.primary_zone(a, x, y, dist)
                mech = shotmod.mechanics(a)
                off_lu = seg["home_lineup"] if tri == home else seg["away_lineup"]
                def_lu = seg["away_lineup"] if tri == home else seg["home_lineup"]
                shots.append({"action_number": a.get("actionNumber"), "period": p, "clock_s": clock_s(a.get("clock")),
                              "elapsed_s": round(t, 1), "team": tri, "opp": opp.get(tri), "pid": pid or None,
                              "is3": is3, "made": made, "pts": (3 if is3 else 2) if made else 0,
                              "x": x, "y": y, "dist": dist, "angle": (shotmod.angle_deg(x, y) if x is not None else None),
                              "zone": zone, "zone11": shotmod.zone11(zone, x, y, dist),
                              "area": a.get("area"), "area_detail": a.get("area_detail") or a.get("areaDetail"),
                              "sub_type": sub, "descriptor": a.get("descriptor"), "qualifiers": ",".join(a.get("qualifiers") or []) or None,
                              "mech_class": shotmod.mech_class(mech), **{f"m_{k}": v for k, v in mech.items()},
                              "assist_pid": a.get("assistPersonId"), "block_pid": a.get("blockPersonId"),
                              "off_lineup": off_lu, "def_lineup": def_lu, "seg_idx": seg["seg_idx"],
                              "poss_idx": poss_cur["poss_idx"] if poss_cur else None,
                              "score_diff": (sh - sa) if tri == home else (sa - sh), "and_one": False,
                              "shot_clock": None})
            elif at == "freethrow" and tri in T:
                ftt = _ft_type(a, last_fg_made, a.get("clock"))
                bump(tri, "fta")
                if made:
                    bump(tri, "ftm")
                if own is not None:
                    own["fta"] += 1
                    if made:
                        own["ftm"] += 1
                        own["pts"] += 1
                n_of = sub or ""
                key = (pid, a.get("clock"), ftt)
                if trip_open is None or trip_open["_key"] != key or n_of.startswith("1 of"):
                    trip_open = {"_key": key, "trip_idx": len(ft_trips) + 1, "period": p, "elapsed_s": round(t, 1),
                                 "team": tri, "pid": pid or None, "type": ftt, "n": 0, "made": 0,
                                 "poss_idx": poss_cur["poss_idx"] if poss_cur else None, "seg_idx": seg["seg_idx"],
                                 "possession_ending": ftt not in ("technical", "flagrant", "clear_path")}
                    ft_trips.append(trip_open)
                trip_open["n"] += 1
                trip_open["made"] += made
                if ftt == "and_one":
                    for s_ in reversed(shots):
                        if s_["pid"] == pid and s_["made"] and s_["clock_s"] == clock_s(a.get("clock")):
                            s_["and_one"] = True
                            break
                if poss_cur is not None:
                    poss_cur["fta"] += 1
                    poss_cur["ftm"] += made
                    if ftt == "technical" and tri != poss_cur["off"]:
                        pass  # defence's technical: points land in pts_tech_def below
                    elif ftt == "and_one":
                        pass  # the terminal action stays the made field goal; the and-one point is part of that scoring play
                    elif ftt not in ("technical",):
                        poss_cur["end_pid"], poss_cur["end_kind"], poss_cur["end_event"] = pid or None, "ft", a.get("actionNumber")
                        poss_cur["outcome"] = "ft_trip"
            elif at == "rebound":
                k = "oreb" if sub == "offensive" else "dreb"
                if own is not None and tri in T:        # player rebound only
                    bump(tri, k)
                    own[k] += 1
                if poss_cur is not None and k == "oreb":
                    poss_cur["oreb"] += 1
            elif at == "turnover" and tri in T:
                bump(tri, "tov")
                if own is not None:
                    own["tov"] += 1
                st = a.get("stealPersonId")
                if st and st in pteam:
                    P[st]["own"]["stl"] += 1
                    T[opp[tri]]["pbp"]["stl"] += 1
                if poss_cur is not None:
                    poss_cur["tov"] += 1
                    poss_cur["end_pid"], poss_cur["end_kind"], poss_cur["end_event"] = pid or None, "tov", a.get("actionNumber")
                    poss_cur["outcome"] = "turnover"
            elif at == "foul" and own is not None and tri in T and not _is_technical_foul(a):
                own["pf"] += 1
                T[tri]["pbp"]["pf"] += 1
            # ----- running score
            try:
                nh, na = int(a.get("scoreHome") or sh), int(a.get("scoreAway") or sa)
            except ValueError:
                nh, na = sh, sa
            dh, da = nh - sh, na - sa
            if dh or da:
                for tri_, d_ in ((home, dh), (away, da)):
                    if d_:
                        bump(tri_, "pts", d_)
                        T[tri_]["q_pts"][p] += d_
                        seg["home_pts" if tri_ == home else "away_pts"] += d_
                        for q in on[tri_]:
                            P[q]["pm"] += d_
                        for q in on[opp[tri_]]:
                            P[q]["pm"] -= d_
                        if poss_cur is not None:
                            if tri_ == poss_cur["off"]:
                                poss_cur["pts"] += d_
                            else:
                                poss_cur["pts_tech_def"] += d_
                sh, sa = nh, na
                ev["score_home"], ev["score_away"] = sh, sa
            events.append(ev)
        period_over = final or p != periods[-1]
        t_end = float(period_start(p) + period_len(p))
        if not period_over and pa and pa[-1].get("clock"):
            t_end = elapsed(p, pa[-1]["clock"])
        tick(last_t, t_end, p)
        close_possession(t_end, "end_period")
        if seg is not None:
            seg["end_s"] = t_end
        prev_end = {tri: sorted(on[tri]) for tri in (home, away)}
        if period_over:
            for pid in list(open_at):
                stop(pid, t_end)
        seg = None
    length_s = period_start(periods[-1]) + period_len(periods[-1]) if final else last_t

    # ------------------------------------------------------------------ rows
    team_rows = []
    for tri in (home, away):
        tb = (box or {}).get("homeTeam" if tri == home else "awayTeam") or {}
        s = tb.get("statistics") or {}
        pb = T[tri]["pbp"]
        box_c = {k: s.get(v) for k, v in BOX_MAP.items()} if s else {}
        tov_team = (s.get("turnoversTeam") or 0) if s else 0
        if s:
            box_c["tov"] = (box_c.get("tov") or 0) + tov_team
        src = box_c if s else pb
        formula = (src.get("fga") or 0) + config.FT_POSSESSION_WEIGHT * (src.get("fta") or 0) - (src.get("oreb") or 0) + (src.get("tov") or 0)
        team_rows.append({"gid": gid, "team": tri, "team_id": home_id if tri == home else away_id, "opp": opp[tri],
                          "home": tri == home, "pts": (tb.get("score") if tb else None) if tb.get("score") is not None else pb["pts"],
                          **{f"box_{k}": box_c.get(k) for k in COUNT}, **{f"pbp_{k}": pb[k] for k in COUNT},
                          "poss": T[tri]["poss_feed"], "poss_formula": round(formula, 1),
                          "starters": ",".join(str(x) for x in T[tri]["starters"]),
                          "q_pts": ",".join(str(T[tri]["q_pts"].get(q, 0)) for q in periods),
                          "bench_pts": (s.get("benchPoints") if s else None), "pitp": (s.get("pointsInThePaint") if s else None),
                          "fastbreak_pts": (s.get("pointsFastBreak") if s else None), "second_chance_pts": (s.get("pointsSecondChance") if s else None)})
    player_rows = []
    for pid in set(pteam) | set(bp):
        b = bp.get(pid, {})
        x = P.get(pid)
        tri = pteam.get(pid) or b.get("team")
        stints = x["stints"] if x else []
        sec = sum(e - s for s, e in stints)
        row = {"gid": gid, "pid": pid, "team": tri, "opp": opp.get(tri), "home": tri == home,
               "name": b.get("name") or pname.get(pid), "name_i": b.get("name_i") or pname.get(pid),
               "first_name": b.get("first"), "last_name": b.get("last"), "pos": b.get("pos"), "jersey": b.get("jersey"),
               "starter": pid in T.get(tri, {}).get("starters", []) if tri in T else bool(b.get("starter")),
               "status": b.get("status"), "dnp": b.get("dnp"), "dnp_desc": b.get("dnp_desc"), "played": b.get("played"),
               "order": b.get("order"), "min": round(sec / 60, 2), "min_box": b.get("min_box"),
               "pm": x["pm"] if x else None, "pm_box": (b.get("box") or {}).get("pm"),
               "stints": ";".join(f"{s}-{e}" for s, e in stints) if stints else None,
               "q_min": ",".join(f"{x['q_sec'].get(q, 0) / 60:.2f}" for q in periods) if x else None,
               "on_sec": round(x["on_sec"], 1) if x else 0.0}
        for k in COUNT:
            row[f"box_{k}"] = (b.get("box") or {}).get(k)
            row[k] = (x["own"][k] if x else 0)
        for k in ON_COUNT:
            row[f"on_{k}_t"] = x["on_t"][k] if x else 0
            row[f"on_{k}_o"] = x["on_o"][k] if x else 0
        player_rows.append(row)
    # ------------------------------------------------------------------ checks
    checks = {"inferred_gaps": inferred_gaps, "n_events": len(events), "n_possessions": len(possessions),
              "n_shots": len(shots), "n_segments": len(segments), "box_available": box is not None}
    if bp:
        diffs = [(r["pid"], abs((r["min"] or 0) - (r["min_box"] or 0))) for r in player_rows if r.get("min_box")]
        checks["max_min_diff"] = round(max([d for _, d in diffs], default=0.0), 2)
        checks["n_min_diff_gt_1"] = sum(d > 1.0 for _, d in diffs)
        pts_d = [abs((r["box_pts"] or 0) - r["pts"]) for r in player_rows if r.get("box_pts") is not None]
        fga_d = [abs((r["box_fga"] or 0) - r["fga"]) for r in player_rows if r.get("box_fga") is not None]
        checks["max_pts_diff"] = max(pts_d, default=0)
        checks["max_fga_diff"] = max(fga_d, default=0)
        for tr in team_rows:
            checks[f"team_pts_{tr['team']}"] = {"box": tr["pts"], "pbp": tr["pbp_pts"], "formula_poss": tr["poss_formula"], "feed_poss": tr["poss"]}
    seg_bad = sum(1 for s_ in segments if (s_["home_n"] != 5 or s_["away_n"] != 5) and s_["end_s"] > s_["start_s"])
    checks["segments_not_5v5"] = seg_bad
    fga_from_shots = len(shots)
    checks["shots_eq_fga"] = fga_from_shots == sum(tr["pbp_fga"] for tr in team_rows)
    checks["shot_pts_eq_fg_pts"] = sum(s_["pts"] for s_ in shots) == sum(tr["pbp_pts"] - tr["pbp_ftm"] for tr in team_rows)
    last_wall = max((a.get("timeActual") or "" for a in acts), default="") or None
    game = {"gid": gid, "season": config.season_of(gid), "stype": config.stype_of(gid), "date": meta.get("date"), "final_at": last_wall,
            "tip": meta.get("tip"), "home": home, "away": away, "home_id": home_id, "away_id": away_id,
            "status": meta.get("status"), "status_text": (meta.get("status_text") or "").strip() or None,
            "home_pts": meta.get("home_score") if meta.get("home_score") is not None else sh,
            "away_pts": meta.get("away_score") if meta.get("away_score") is not None else sa,
            "periods": periods[-1], "length_s": round(length_s, 1), "arena": meta.get("arena"),
            "attendance": meta.get("attendance"), "inferred_gaps": inferred_gaps, "n_events": len(events),
            "n_possessions": len(possessions), "max_min_diff": checks.get("max_min_diff"),
            "max_pts_diff": checks.get("max_pts_diff"), "segments_not_5v5": seg_bad, "final": final}
    for s_ in segments:
        s_["gid"] = gid
    for e in events:
        e["gid"] = gid
    for pc in possessions:
        pc["gid"] = gid
    for s_ in shots:
        s_["gid"] = gid
    for ft in ft_trips:
        ft.pop("_key", None)
        ft["gid"] = gid
    return {"game": game, "team_game": team_rows, "player_game": player_rows, "segments": segments, "events": events,
            "possessions": possessions, "shots": shots, "ft_trips": ft_trips, "checks": checks}


def live_state(box: dict) -> dict:
    p = box.get("period") or 0
    out = {"status": livedata.game_status(box), "status_text": (box.get("gameStatusText") or "").strip(), "period": p,
           "clock": box.get("gameClock"), "clock_s": clock_s(box.get("gameClock")),
           "elapsed_s": elapsed(p, box.get("gameClock")) if p else 0.0, "teams": {}}
    for side in ("homeTeam", "awayTeam"):
        t = box[side]
        out["teams"][t["teamTricode"]] = {"side": side[:4], "score": t.get("score"), "timeouts": t.get("timeoutsRemaining"),
                                          "bonus": t.get("inBonus") == "1",
                                          "oncourt": [pl["personId"] for pl in t.get("players", []) if pl.get("oncourt") == "1"]}
    return out
