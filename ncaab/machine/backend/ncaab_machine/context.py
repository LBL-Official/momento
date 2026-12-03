"""Point-in-time schedule context for the home/away model (release ncaab-machine-mcs1/1.1.0): rest, back-to-back, games in the last
7 days, away travel and time-zone shift, from the schedule only (every input is known before the game).

Coarse by construction and declared so: there are no coordinates in the STRYKE-NCAAB store, so a team's base is the centroid of the
STATE where it has hosted non-neutral games so far (falls back to unknown -> travel 0, `travel_known=False`), the venue is its state's
centroid, and the time zone is the state's majority zone. Distances are state-centroid to state-centroid great-circle km: they separate
a 150 km bus ride (0 here, same state) from a cross-country flight, and nothing finer. Neutral-site games set both teams' travel to 0.
History rows: {team, date (YYYY-MM-DD), venue_state, home (bool), neutral (bool)}, ONE ROW PER TEAM-GAME; only rows dated strictly before
the game's ET date are used (a same-day earlier game of the same team is not seen: ESPN has no doubleheaders in college).
"""
from __future__ import annotations

import datetime as dt
import math

# state -> (lat, lon, tz offset vs ET: 0 ET, -1 CT, -2 MT, -3 PT, -4 AK/HI approx)
STATE = {
 "AL": (32.8, -86.8, -1), "AK": (64.0, -150.0, -4), "AZ": (34.2, -111.7, -2), "AR": (34.9, -92.4, -1), "CA": (36.8, -119.6, -3),
 "CO": (39.0, -105.5, -2), "CT": (41.6, -72.7, 0), "DE": (39.0, -75.5, 0), "DC": (38.9, -77.0, 0), "FL": (28.6, -82.4, 0),
 "GA": (32.6, -83.4, 0), "HI": (20.8, -156.3, -5), "ID": (44.4, -114.6, -2), "IL": (40.0, -89.2, -1), "IN": (39.9, -86.3, 0),
 "IA": (42.1, -93.5, -1), "KS": (38.5, -98.4, -1), "KY": (37.5, -85.3, 0), "LA": (31.1, -92.0, -1), "ME": (45.3, -69.2, 0),
 "MD": (39.0, -76.8, 0), "MA": (42.3, -71.8, 0), "MI": (43.3, -84.5, 0), "MN": (45.7, -93.9, -1), "MS": (32.7, -89.7, -1),
 "MO": (38.5, -92.5, -1), "MT": (46.9, -110.5, -2), "NE": (41.5, -99.8, -1), "NV": (39.3, -116.6, -3), "NH": (43.7, -71.6, 0),
 "NJ": (40.1, -74.7, 0), "NM": (34.4, -106.1, -2), "NY": (42.9, -75.5, 0), "NC": (35.6, -79.4, 0), "ND": (47.5, -100.5, -1),
 "OH": (40.3, -82.8, 0), "OK": (35.6, -97.5, -1), "OR": (43.9, -120.6, -3), "PA": (40.9, -77.8, 0), "RI": (41.7, -71.5, 0),
 "SC": (33.9, -80.9, 0), "SD": (44.4, -100.2, -1), "TN": (35.9, -86.4, -1), "TX": (31.5, -99.3, -1), "UT": (39.3, -111.7, -2),
 "VT": (44.0, -72.7, 0), "VA": (37.5, -78.9, 0), "WA": (47.4, -120.5, -3), "WV": (38.6, -80.6, 0), "WI": (44.6, -89.9, -1),
 "WY": (43.0, -107.5, -2), "PR": (18.2, -66.5, 1)}
CTX_FEATURES = ("own_b2b", "opp_b2b", "own_rest", "opp_rest", "own_games7", "opp_games7", "own_travel", "opp_travel", "own_tz", "opp_tz")
REST_CAP = 7


def km(a: str | None, b: str | None) -> float | None:
    if a not in STATE or b not in STATE:
        return None
    (la1, lo1, _), (la2, lo2, _) = STATE[a], STATE[b]
    p1, p2 = math.radians(la1), math.radians(la2)
    dl = math.radians(lo2 - lo1)
    c = math.sin(p1) * math.sin(p2) + math.cos(p1) * math.cos(p2) * math.cos(dl)
    return 6371.0 * math.acos(max(-1.0, min(1.0, c)))


def _d(x) -> dt.date:
    return dt.date.fromisoformat(str(x)[:10])


class History:
    """Per-team schedule index from history rows (`add` more as results arrive). All queries are strictly before a date."""

    def __init__(self, rows=()):
        self.by_team: dict[str, list[tuple[dt.date, str | None]]] = {}
        self.base_votes: dict[str, dict[str, int]] = {}
        for r in sorted(rows, key=lambda r: str(r["date"])):
            self.add(r)

    def add(self, r: dict) -> None:
        t, d = r["team"], _d(r["date"])
        self.by_team.setdefault(t, []).append((d, r.get("venue_state")))
        if r.get("home") and not r.get("neutral") and r.get("venue_state"):
            self.base_votes.setdefault(t, {}).setdefault(r["venue_state"], [0, d])[0] += 1   # (count, first date)

    def base_state(self, team: str, before: dt.date) -> str | None:
        """State of the team's most frequent non-neutral home venue among games dated before `before` (the History must only
        hold rows before the game; `add_context` and the supervisor feed it that way)."""
        best, cnt = None, 0
        for st, (n, first) in (self.base_votes.get(team) or {}).items():
            if first < before and n > cnt:
                best, cnt = st, n
        return best

    def team_ctx(self, team: str, date: dt.date) -> dict:
        g = [d for d, _ in self.by_team.get(team, []) if d < date]
        rest = min((date - max(g)).days, REST_CAP) if g else REST_CAP
        return {"rest_days": rest, "back_to_back": bool(g) and (date - max(g)).days <= 1,
                "games_last_7d": sum(1 for d in g if (date - d).days <= 7), "n_prior_games": len(g)}


def game_context(hist: History, home: str, away: str, date_et: str, venue_state: str | None, neutral: bool) -> dict:
    """The context dict for one game (the shape the run's `game.context` carries and the model reads)."""
    date = _d(date_et)
    h, a = hist.team_ctx(home, date), hist.team_ctx(away, date)
    travel, tz, known = 0.0, 0.0, False
    if not neutral and venue_state in STATE:
        base = hist.base_state(away, date)
        if base in STATE:
            known = True
            travel = km(base, venue_state) or 0.0
            tz = float(abs(STATE[venue_state][2] - STATE[base][2]))
    return {"neutral": bool(neutral), "venue_state": venue_state,
            "home_rest_days": h["rest_days"], "away_rest_days": a["rest_days"],
            "home_back_to_back": h["back_to_back"], "away_back_to_back": a["back_to_back"],
            "home_games_last_7d": h["games_last_7d"], "away_games_last_7d": a["games_last_7d"],
            "home_prior_games": h["n_prior_games"], "away_prior_games": a["n_prior_games"],
            "away_travel_km": round(travel, 1), "away_tz_shift": tz, "travel_known": known}


def side_features(ctx: dict | None, offence_is_home: bool) -> list[float]:
    """Model covariate vector for ONE offence (own = the offence's team, opp = its opponent), scaled to O(1).
    Order = CTX_FEATURES. Missing ctx -> zeros (the neutral/unknown baseline)."""
    if not ctx:
        return [0.0] * len(CTX_FEATURES)
    own, opp = ("home", "away") if offence_is_home else ("away", "home")
    f = lambda side, k: ctx[f"{side}_{k}"]   # noqa: E731
    rest = lambda side: (min(float(f(side, "rest_days")), 6.0) - 3.0) / 3.0   # noqa: E731
    tr_own = ctx["away_travel_km"] / 1000.0 if own == "away" else 0.0
    tr_opp = ctx["away_travel_km"] / 1000.0 if opp == "away" else 0.0
    tz_own = ctx["away_tz_shift"] if own == "away" else 0.0
    tz_opp = ctx["away_tz_shift"] if opp == "away" else 0.0
    return [float(f(own, "back_to_back")), float(f(opp, "back_to_back")), rest(own), rest(opp),
            (float(f(own, "games_last_7d")) - 2.0) / 2.0, (float(f(opp, "games_last_7d")) - 2.0) / 2.0, tr_own, tr_opp, tz_own, tz_opp]


def add_context(rows: list[dict]) -> list[dict]:
    """Attach `ctx` (a game_context dict) to every team-game row, point-in-time: each game sees only rows dated before it.
    Rows need team, opp, date, home, neutral, venue_state. Mutates and returns rows."""
    hist = History()
    by_date: dict[str, list[dict]] = {}
    for r in rows:
        by_date.setdefault(str(r["date"])[:10], []).append(r)
    for d in sorted(by_date):
        day = by_date[d]
        for r in day:
            host = r["team"] if r["home"] else r["opp"]
            vis = r["opp"] if r["home"] else r["team"]
            r["ctx"] = game_context(hist, host, vis, d, r.get("venue_state"), bool(r.get("neutral")))
        for r in day:
            hist.add(r)
    return rows
