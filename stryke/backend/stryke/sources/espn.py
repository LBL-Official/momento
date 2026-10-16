"""ESPN public site API adapter for seasons the NBA liveData mirror does not serve (2015-16 .. 2018-19).

Verified 2026-10-16: `site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=YYYYMMDD` lists events;
`.../summary?event=<id>` returns boxscore + `plays` with: type text (Jump Shot, Driving Layup Shot, Substitution,
Free Throw - 1 of 2, Defensive Rebound, Lost Ball Turnover, Shooting Foul, ...), period, clock, scores, team id,
participants (athlete ids; substitution = [in, out]), `coordinate` {x, y} in feet with the basket at (25, 0),
`wallclock` (ESPN's own event timestamp — the only publication-time evidence available for these seasons),
`scoringPlay`, `pointsAttempted`.

normalize() maps a summary to the liveData action schema used by reconstruct.game.build (actionType 2pt/3pt/
freethrow/rebound/turnover/foul/substitution/period/jumpball, subType, descriptor, qualifiers, shotResult,
xLegacy/yLegacy (tenths of feet from the basket), shotDistance, area, personId, teamTricode, teamId, clock PT..S,
scoreHome/scoreAway, timeActual) and a liveData-shaped boxscore. The feed's `possession` field is absent: build()
infers possession from the acting team (see reconstruct.game._infer_possession). Player identity: ESPN athlete ids
are mapped to NBA personIds through the cross-reference table (players_xref); unmatched athletes get the canonical
id 9_000_000_000 + espn_id so they stay unique and traceable.
Limitations recorded per game: no NBA area labels (zones from geometry only), no `possession`, no `edited`,
shot side convention unverified against the NBA frame, ESPN wallclocks are ESPN's event times, not NBA publication.
"""
from __future__ import annotations

import datetime as dt
import math
import re

from .. import config
from ..teams import ALIASES, BY_TRI
from .http import SourceError, get_json

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
SOURCE_NAME = "espn_site_api"
NORMALIZER_VERSION = "espn-1.3"   # 1.3: an all-zero ESPN box is BOX_UNAVAILABLE (player/team box stats null, starters kept); 1.2: period-start markers carry the running score; 1.1: "Offensive Charge" is the foul (the paired "Offensive Foul Turnover" play is the turnover); empty play feeds rejected
MIN_PLAYS = 50                    # fewer plays than this = play-by-play unavailable for the game (box only); never stored as reconstructed
ESPN_TRI = {"GS": "GSW", "NY": "NYK", "SA": "SAS", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX"}
SYNTH_BASE = 9_000_000_000


def scoreboard(date: dt.date) -> list[dict]:
    d = get_json(f"{BASE}/scoreboard?dates={date:%Y%m%d}&limit=50", timeout=25)
    out = []
    for e in d.get("events", []):
        comp = e["competitions"][0]
        home = next(c for c in comp["competitors"] if c["homeAway"] == "home")
        away = next(c for c in comp["competitors"] if c["homeAway"] == "away")
        st = e.get("status", {}).get("type", {})
        season_type = e.get("season", {}).get("type")   # 1 pre, 2 regular, 3 post
        out.append({"espn_id": e["id"], "date_utc": e["date"], "home": _tri(home["team"]["abbreviation"]), "away": _tri(away["team"]["abbreviation"]),
                    "home_espn": home["team"]["id"], "away_espn": away["team"]["id"], "home_score": int(home.get("score") or 0), "away_score": int(away.get("score") or 0),
                    "completed": bool(st.get("completed")), "season_type": season_type, "name": e.get("name")})
    return out


def summary(espn_id: str) -> dict:
    return get_json(f"{BASE}/summary?event={espn_id}", timeout=40)


def _tri(ab: str) -> str:
    ab = (ab or "").upper()
    return ESPN_TRI.get(ab, ALIASES.get(ab, ab))


def _clock_iso(s: str) -> str:
    m = re.match(r"(\d+):(\d+)(?:\.(\d))?", s or "")
    if not m:
        return "PT00M00.00S"
    return f"PT{int(m.group(1)):02d}M{int(m.group(2)):02d}.{(m.group(3) or '0')}0S"


SHOT_SUB = [("dunk", "DUNK"), ("layup", "Layup"), ("hook", "Hook"), ("tip", "Layup"), ("finger roll", "Layup"), ("jump", "Jump Shot"), ("bank", "Jump Shot"), ("fade", "Jump Shot"), ("floating", "Jump Shot"), ("running", "Jump Shot"), ("step back", "Jump Shot"), ("pullup", "Jump Shot"), ("turnaround", "Jump Shot"), ("three", "Jump Shot")]


def _shot_fields(txt: str) -> tuple[str, str | None]:
    t = txt.lower()
    sub = next((v for k, v in SHOT_SUB if k in t), "Jump Shot")
    desc = []
    for k, v in (("driving", "driving"), ("running", "running"), ("pullup", "pullup"), ("pull-up", "pullup"), ("step back", "step back"), ("turnaround", "turnaround"), ("fade away", "fadeaway"),
                 ("fadeaway", "fadeaway"), ("floating", "floating"), ("alley oop", "alley-oop"), ("alley-oop", "alley-oop"), ("putback", "putback"), ("tip", "tip"), ("cutting", "cutting"), ("reverse", "reverse"), ("bank", "bank"), ("finger roll", "finger roll")):
        if k in t and v not in desc:
            desc.append(v)
    return sub, (" ".join(desc) or None)


def normalize(summary_json: dict, meta: dict, xref: dict[str, int] | None = None) -> tuple[dict, list[dict], dict]:
    """-> (box in liveData shape, actions in liveData shape, provenance notes)."""
    xref = xref or {}
    home_tri, away_tri = meta["home"], meta["away"]
    home_id, away_id = BY_TRI[home_tri]["id"], BY_TRI[away_tri]["id"]
    espn_team = {meta["home_espn"]: (home_tri, home_id), meta["away_espn"]: (away_tri, away_id)}
    # boxscore: players per team with starter flags, minutes, counting stats
    box_teams = {}
    names: dict[int, dict] = {}
    box_unavailable = False
    for bt in summary_json.get("boxscore", {}).get("players", []):
        tri, tid = espn_team.get(bt["team"]["id"], (_tri(bt["team"].get("abbreviation")), None))
        keys = bt["statistics"][0]["keys"] if bt.get("statistics") else []
        players = []
        athletes = bt["statistics"][0].get("athletes", []) if bt.get("statistics") else []
        # some ESPN summaries (2015-16) ship a box with every stat at zero / '--' although the plays exist: that box is
        # unavailable, not a 0-point game — player/team box stats become null, starter flags and names are kept
        team_box_empty = bool(athletes) and all(all(str(v) in ("--", "0", "0-0", "", "+0") for v in (a.get("stats") or [])) for a in athletes)
        box_unavailable = box_unavailable or team_box_empty
        for a in athletes:
            ath = a["athlete"]
            pid = canonical_id(ath["id"], xref)
            stats = dict(zip(keys, a.get("stats", []))) if a.get("stats") else {}
            names[pid] = {"name": ath.get("displayName"), "nameI": ath.get("shortName"), "pos": (ath.get("position") or {}).get("abbreviation"), "jersey": ath.get("jersey")}
            mins = stats.get("minutes") or "0"
            try:
                m = float(mins)
            except ValueError:
                m = 0.0
            def _split(v):
                try:
                    a_, b_ = v.split("-")
                    return int(a_), int(b_)
                except (ValueError, AttributeError):
                    return 0, 0
            fgm, fga = _split(stats.get("fieldGoalsMade-fieldGoalsAttempted", "0-0"))
            f3m, f3a = _split(stats.get("threePointFieldGoalsMade-threePointFieldGoalsAttempted", "0-0"))
            ftm, fta = _split(stats.get("freeThrowsMade-freeThrowsAttempted", "0-0"))
            dnp = a.get("reason") if a.get("didNotPlay") else None
            players.append({"personId": pid, "name": ath.get("displayName"), "nameI": ath.get("shortName"), "firstName": (ath.get("displayName") or "").split(" ")[0],
                            "familyName": " ".join((ath.get("displayName") or "").split(" ")[1:]), "position": (ath.get("position") or {}).get("abbreviation") if a.get("starter") else "",
                            "jerseyNum": ath.get("jersey"), "starter": "1" if a.get("starter") else "0", "status": "INACTIVE" if a.get("didNotPlay") else "ACTIVE", "played": "0" if a.get("didNotPlay") else "1",
                            "notPlayingReason": dnp, "oncourt": "0", "order": len(players) + 1,
                            "statistics": None if team_box_empty else {"minutes": f"PT{int(m):02d}M{int(round((m % 1) * 60)):02d}.00S", "points": int(stats.get("points") or 0), "fieldGoalsMade": fgm, "fieldGoalsAttempted": fga,
                                           "threePointersMade": f3m, "threePointersAttempted": f3a, "freeThrowsMade": ftm, "freeThrowsAttempted": fta,
                                           "reboundsOffensive": int(stats.get("offensiveRebounds") or 0), "reboundsDefensive": int(stats.get("defensiveRebounds") or 0), "assists": int(stats.get("assists") or 0),
                                           "steals": int(stats.get("steals") or 0), "blocks": int(stats.get("blocks") or 0), "turnovers": int(stats.get("turnovers") or 0), "foulsPersonal": int(stats.get("fouls") or 0),
                                           "plusMinusPoints": float(stats.get("plusMinus") or 0)}})
        box_teams[tri] = {"teamId": tid, "teamTricode": tri, "teamName": bt["team"].get("name"), "teamCity": bt["team"].get("location"), "players": players, "statistics": {}}
    header = summary_json.get("header", {})
    comp = (header.get("competitions") or [{}])[0]
    status = 3 if (comp.get("status", {}).get("type", {}).get("completed")) else 2
    scores = {c["homeAway"]: int(c.get("score") or 0) for c in comp.get("competitors", [])}
    box = {"gameId": meta["gid"], "gameEt": meta.get("date_et", "") + "T19:00:00-04:00", "gameTimeUTC": meta.get("date_utc"), "gameStatus": status, "gameStatusText": "Final" if status == 3 else "",
           "period": max((p.get("period", {}).get("number", 1) for p in summary_json.get("plays", [])), default=4), "arena": {"arenaName": (summary_json.get("gameInfo", {}).get("venue") or {}).get("fullName")},
           "homeTeam": {**box_teams.get(home_tri, {"teamId": home_id, "teamTricode": home_tri, "players": [], "statistics": {}}), "score": scores.get("home", meta.get("home_score"))},
           "awayTeam": {**box_teams.get(away_tri, {"teamId": away_id, "teamTricode": away_tri, "players": [], "statistics": {}}), "score": scores.get("away", meta.get("away_score"))}}
    # team totals for the box (needed by team_game): sum players
    for side in ("homeTeam", "awayTeam"):
        tot = {k: 0 for k in ("points", "fieldGoalsMade", "fieldGoalsAttempted", "threePointersMade", "threePointersAttempted", "freeThrowsMade", "freeThrowsAttempted", "reboundsOffensive", "reboundsDefensive", "assists", "steals", "blocks", "turnovers", "foulsPersonal")}
        if any(p["statistics"] is None for p in box[side]["players"]):
            box[side]["statistics"] = {}          # BOX_UNAVAILABLE: team box columns stay null
            continue
        for p in box[side]["players"]:
            for k in tot:
                tot[k] += p["statistics"].get(k, 0)
        tot["turnoversTeam"] = 0
        box[side]["statistics"] = tot
    actions = []
    n = 0
    for p in summary_json.get("plays", []):
        n += 1
        ttxt = (p.get("type") or {}).get("text") or ""
        tl = ttxt.lower()
        txt = p.get("text") or ""
        per = (p.get("period") or {}).get("number") or 1
        tri, tid = espn_team.get((p.get("team") or {}).get("id"), (None, None))
        parts = [canonical_id(x["athlete"]["id"], xref) for x in (p.get("participants") or []) if x.get("athlete")]
        pid = parts[0] if parts else 0
        base = {"actionNumber": n, "orderNumber": n * 10, "period": per, "clock": _clock_iso((p.get("clock") or {}).get("displayValue")), "timeActual": p.get("wallclock"),
                "teamId": tid, "teamTricode": tri, "personId": pid, "playerNameI": names.get(pid, {}).get("nameI"), "scoreHome": str(p.get("homeScore", 0)), "scoreAway": str(p.get("awayScore", 0)),
                "qualifiers": [], "subType": "", "descriptor": None, "description": txt, "xLegacy": None, "yLegacy": None, "possession": None, "edited": None}
        coord = p.get("coordinate") or {}
        if p.get("shootingPlay") and "free throw" not in tl:
            is3 = (p.get("pointsAttempted") == 3) or ("three point" in tl) or ("3-pt" in txt.lower()) or (" three " in txt.lower())
            made = bool(p.get("scoringPlay"))
            sub, desc = _shot_fields(ttxt)
            x, y = coord.get("x"), coord.get("y")
            xl = yl = dist = None
            if x is not None and y is not None:
                xl, yl = int(round((x - 25) * 10)), int(round(y * 10))
                dist = round(math.hypot(x - 25, y), 2)
            area = None
            if dist is not None:
                if is3:
                    area = ("Left Corner 3" if xl < 0 else "Right Corner 3") if (yl is not None and yl <= 80 and abs(xl) >= 215) else "Above the Break 3"
                elif dist <= 4:
                    area = "Restricted Area"
                elif abs(xl) <= 80 and yl <= 190:
                    area = "In The Paint (Non-RA)"
                else:
                    area = "Mid-Range"
            blocked = "blocks" in txt.lower()
            a = {**base, "actionType": "3pt" if is3 else "2pt", "subType": sub, "descriptor": desc, "shotResult": "Made" if made else "Missed", "isFieldGoal": 1, "xLegacy": xl, "yLegacy": yl,
                 "shotDistance": dist, "area": area, "areaDetail": None, "side": None if xl is None else ("left" if xl < 0 else "right")}
            if blocked and len(parts) >= 2:
                a["blockPersonId"] = parts[1]   # ESPN participants: [shooter, blocker]
            if made and "assists" in txt.lower() and len(parts) >= 2:
                a["assistPersonId"] = parts[1]
            actions.append(a)
        elif "free throw" in tl:
            m = re.search(r"(\d) of (\d)", ttxt)
            made = bool(p.get("scoringPlay"))
            a = {**base, "actionType": "freethrow", "subType": f"{m.group(1)} of {m.group(2)}" if m else "1 of 1", "descriptor": "technical" if "technical" in tl else ("flagrant" if "flagrant" in tl else None),
                 "shotResult": "Made" if made else "Missed", "isFieldGoal": 0, "description": (("" if made else "MISS ") + txt + (" technical Free Throw" if "technical" in tl else ""))}
            actions.append(a)
        elif "rebound" in tl:
            team_reb = pid == 0 or "team" in txt.lower()
            a = {**base, "actionType": "rebound", "subType": "offensive" if "offensive" in tl else "defensive", "qualifiers": ["team"] if team_reb else [], "personId": 0 if team_reb else pid}
            actions.append(a)
        elif "turnover" in tl or ttxt in ("Traveling", "Out of Bounds", "Shot Clock Turnover", "Backcourt", "Double Dribble", "Palming"):
            sub = tl.replace("turnover", "").replace("\n", " ").strip() or "turnover"
            a = {**base, "actionType": "turnover", "subType": sub}
            if len(parts) >= 2 and "steal" in txt.lower():
                a["stealPersonId"] = parts[1]
            actions.append(a)
        elif "foul" in tl or "charge" in tl:
            sub = "technical" if "technical" in tl else ("offensive" if ("offensive" in tl or "charge" in tl) else "personal")
            desc = "shooting" if "shooting" in tl else ("loose ball" if "loose ball" in tl else None)
            a = {**base, "actionType": "foul", "subType": sub, "descriptor": desc}
            if len(parts) >= 2:
                a["foulDrawnPersonId"] = parts[1]
            actions.append(a)
        elif "substitution" in tl:
            # ESPN: participants [entering, leaving]
            if len(parts) >= 2:
                actions.append({**base, "actionType": "substitution", "subType": "out", "personId": parts[1], "playerNameI": names.get(parts[1], {}).get("nameI"), "description": f"SUB out: {names.get(parts[1], {}).get('nameI')}"})
                n += 1
                actions.append({**base, "actionNumber": n, "orderNumber": n * 10, "actionType": "substitution", "subType": "in", "personId": parts[0], "playerNameI": names.get(parts[0], {}).get("nameI"), "description": f"SUB in: {names.get(parts[0], {}).get('nameI')}"})
        elif "end period" in tl or "end of" in tl:
            actions.append({**base, "actionType": "period", "subType": "end", "personId": 0})
        elif "jump ball" in tl:
            actions.append({**base, "actionType": "jumpball", "subType": "recovered", "personId": pid})
        elif "timeout" in tl or "time out" in tl:
            actions.append({**base, "actionType": "timeout", "subType": "full", "personId": 0})
        else:
            actions.append({**base, "actionType": "other", "subType": ttxt.lower(), "personId": pid})
    # period start markers for every period seen
    periods = sorted({a["period"] for a in actions})
    starts = [{"actionNumber": 0, "orderNumber": -1 + per * 0, "period": per, "clock": "PT12M00.00S" if per <= 4 else "PT05M00.00S", "timeActual": None, "teamId": None, "teamTricode": None, "personId": 0,
               "scoreHome": "0", "scoreAway": "0", "qualifiers": [], "subType": "start", "descriptor": None, "description": "Period Start", "actionType": "period", "possession": None, "edited": None, "xLegacy": None, "yLegacy": None}
              for per in periods]
    last_score: dict[int, tuple[str, str]] = {}
    for a in actions:
        last_score[a["period"]] = (a["scoreHome"], a["scoreAway"])
    for s_ in starts:
        s_["orderNumber"] = -1
        prev = max((p_ for p_ in last_score if p_ < s_["period"]), default=None)
        if prev is not None:   # a period starts at the previous period's final score, not 0-0
            s_["scoreHome"], s_["scoreAway"] = last_score[prev]
    actions = starts + actions
    prov = {"source": SOURCE_NAME, "espn_id": meta.get("espn_id"), "n_plays": n, "wallclock_available": bool(summary_json.get("wallclockAvailable")),
            "limitations": ["no NBA area labels (zones from geometry)", "no possession field (inferred from the acting team)", "no correction timestamps", "shot side convention unverified",
                            "ESPN wallclock = ESPN event time, not NBA publication time", "ESPN feeds (2015-16 especially) omit some made field goals: box FGM > play-by-play made FG, flagged per game (team_game box_fgm vs pbp_fgm, player pts mismatch)"],
            "normalizer_version": NORMALIZER_VERSION, "box_unavailable": box_unavailable, "unmatched_athletes": sorted({a["personId"] for a in actions if a["personId"] and a["personId"] >= SYNTH_BASE})}
    return box, actions, prov


def canonical_id(espn_id, xref: dict[str, int]) -> int:
    try:
        e = str(int(espn_id))
    except (TypeError, ValueError):
        return 0
    return int(xref.get(e) or (SYNTH_BASE + int(e)))
