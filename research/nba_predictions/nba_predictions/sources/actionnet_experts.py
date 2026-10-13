"""Action Network expert picks: named experts' NBA picks from the free /nba/picks page (kind=expert).

GET https://www.actionnetwork.com/nba/picks (allowed by robots.txt, no login) carries the experts and their picks in
the page's own __NEXT_DATA__ (pageProps.initialExpertsResponse.response.profiles[].picks[]). Each pick states the
play ("BKN +6.5", "Under 231.5", "BOS +132"), its type, period, line, odds, whether it is live, and created_at.

Kept: full-game (period "game") moneyline / spread / total, not live, not a player prop, on a game of the slate.
captured_at = the pick's own created_at, so a pick posted before tip is a genuine pre-tip prediction even when this
page is read later (and a pick posted after tip is post_tip, never in the record). The api.actionnetwork.com
endpoints the page uses for more experts are disallowed by robots.txt and are not called: only what this page
serves is read (one request per run). In the regular season it lists 100+ experts; in preseason only a few.
"""
from __future__ import annotations

import datetime as dt
import json
import re

from ..core import match_game, pick
from .actionnet import TEAM

SOURCE = "actionnet.experts"
NAME = "Action Network expert picks"
URL = "https://www.actionnetwork.com/nba/picks"
_ML = {"ml", "moneyline", "money_line"}


def _profiles(page: str) -> list[dict]:
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if not m:
        return []
    d = json.loads(m.group(1))
    return (((d.get("props") or {}).get("pageProps") or {}).get("initialExpertsResponse") or {}) \
        .get("response", {}).get("profiles") or []


def _ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def parse(page: str, games) -> list[dict]:
    out, seen = [], set()
    for prof in _profiles(page):
        author = (prof.get("name") or prof.get("username") or "").strip()
        if not author:
            continue
        rec = prof.get("record") or {}
        for p in prof.get("picks") or []:
            if (p.get("league_name") or "nba") != "nba" or p.get("period") != "game" or p.get("is_live") \
                    or p.get("player_id") or p.get("custom_pick_type"):
                continue
            ag = p.get("game") or {}
            ab = {t["id"]: TEAM.get(t["abbr"], t["abbr"]) for t in ag.get("teams") or []}
            g = match_game(games, ab.get(ag.get("away_team_id")), ab.get(ag.get("home_team_id")))
            if not g:
                continue
            typ = (p.get("type") or "").lower()
            play = p.get("play") or ""
            line = p.get("value")
            if typ in ("over", "under"):
                market, side = "total", typ
            elif re.fullmatch(r"(spread|ml)_(home|away)", typ):      # regular-season types: spread_home, ml_away, ...
                market = "spread" if typ.startswith("spread") else "moneyline"
                side = typ.split("_")[1]
                line = None if market == "moneyline" else line
            else:
                team = ab.get(p.get("side_id")) or ab.get(p.get("competitor_id"))
                if not team:      # the play text names the team: "BKN +6.5", "BOS +132"
                    m = re.match(r"\s*([A-Z]{2,4})\b", play)
                    team = TEAM.get(m.group(1), m.group(1)) if m else None
                side = g.side_of(team)
                if side is None:
                    continue
                if typ in _ML or ("spread" not in typ and re.search(r"[+-]\d{3,}\b|\bML\b", play)):
                    market, line = "moneyline", None
                elif "spread" in typ or re.search(r"[+-]\d{1,2}(\.5)?\b", play):
                    market = "spread"
                    if line is None:
                        m = re.search(r"([+-]\d{1,2}(?:\.5)?)\b", play)
                        line = float(m.group(1)) if m else None
                else:
                    continue
            key = (g.event_id, author, market)
            if key in seen:           # one pick per expert per market: the first listed (the page is newest first)
                continue
            seen.add(key)
            note = f"{play} ({p.get('odds')}) {p.get('units') or ''}u".strip()
            if rec.get("count"):
                note += f"; AN record {rec.get('win')}-{rec.get('loss')} {rec.get('window', '')}".rstrip()
            out.append(pick(g, SOURCE, author, "expert", market, side, line=line, note=note, url=URL,
                            captured=_ts(p.get("created_at"))))
    return out


def fetch(f, date, games):
    return parse(f.get(URL), games)
