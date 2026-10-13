"""Pickswise NBA expert picks (Next.js app router: pick cards are embedded in the self.__next_f flight payload).

GET https://www.pickswise.com/nba/picks/ lists the published pick cards (author, 1-5 star rating, event
with startsAt, and the bet in eventOdds.title: "Moneyline - <Team>", "Over|Under <total>", and a spread title
carrying team + signed line). For every slate game whose per-game page (/nba/games/<slug>/picks/) is linked
from the list page one extra GET is made to catch additional authors' cards.

Matching: the card's event teams must resolve to the slate game AND startsAt (ET calendar date) must equal the
requested date; anything else is dropped. Props, player markets, halves/quarters and unparseable titles are
skipped. Pickswise publishes no probabilities, so prob stays None; note = stars + tags + book price.
There is no separate model page (the "predictions" page is the same cards regrouped by game).
Before the season (preseason / "Coming Soon") the list is empty -> [].
"""
from __future__ import annotations

import datetime as dt
import json
import re
import urllib.error

from .. import teams
from ..core import ET, exhibition_aliases, match_game, pick

SOURCE = "pickswise"
NAME = "Pickswise expert picks"
BASE = "https://www.pickswise.com"
LIST = BASE + "/nba/picks/"
_DEC = json.JSONDecoder()


def _flight(html: str) -> str:
    out = []
    for c in re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', html, flags=re.S):
        try:
            out.append(json.loads('"' + c + '"'))
        except ValueError:
            pass
    return "".join(out)


def _cards(html: str) -> list[dict]:
    s = _flight(html)
    cards = []
    for m in re.finditer(r'"data":(?=\{"id":\d+,"rating":)', s):
        try:
            d, _ = _DEC.raw_decode(s, m.end())
        except ValueError:
            continue
        if isinstance(d, dict) and "eventOdds" in d and "event" in d and "author" in d:
            cards.append(d)
    return cards


def _bet(title: str, alias: dict):
    """-> (market, team_abbr|None, over/under|None, line|None) or None."""
    t = " ".join((title or "").split())
    m = re.fullmatch(r"(Over|Under)\s+(\d+(?:\.\d+)?)", t, re.I)
    if m:
        return "total", None, m.group(1).lower(), float(m.group(2))
    m = re.fullmatch(r"Money ?line\s*[-:]\s*(.+)", t, re.I)
    if m:
        a = teams.resolve(m.group(1), alias)
        return ("moneyline", a, None, None) if a else None
    m = re.fullmatch(r"(?:(?:Point )?Spread\s*[-:]\s*)?(.+?)\s+([+-]\d+(?:\.\d+)?)", t, re.I)
    if m:
        a = teams.resolve(m.group(1), alias)
        if a:
            return "spread", a, None, float(m.group(2))
    return None


def fetch(f, date, games):
    if not games:
        return []
    alias = exhibition_aliases(games)
    html = f.get(LIST)
    cards = _cards(html)
    # per-game pages for slate games linked from the list (extra authors), one GET each
    seen_paths = []
    for m in re.finditer(r'href="(/nba/games/([a-z0-9-]+)-nba-\d{4}-\d{2}-\d{2}-\d{4})/(?:picks/)?"', html):
        if m.group(1) not in seen_paths:
            seen_paths.append(m.group(1))
    for p in seen_paths:
        # only slate games: both team names from the slug must resolve into one slate game on this date
        slug = p.rsplit("/", 1)[1]
        if not _slug_in_slate(slug, games, alias):
            continue
        try:
            cards += _cards(f.get(BASE + p + "/picks/"))
        except (urllib.error.URLError, OSError):
            continue

    out, seen = [], set()
    for c in cards:
        ev, eo = c["event"], c["eventOdds"]
        if eo.get("isPlayerMarket"):
            continue
        h = teams.resolve(ev.get("homeTeam", {}).get("longName"), alias)
        a = teams.resolve(ev.get("awayTeam", {}).get("longName"), alias)
        g = match_game(games, h, a)
        if not g or {g.home, g.away} != {h, a}:
            continue
        try:
            start = dt.datetime.fromisoformat(ev["startsAt"].replace("Z", "+00:00")).astimezone(ET)
        except (KeyError, ValueError):
            continue
        if start.date().isoformat() != g.game_date:
            continue
        bet = _bet(eo.get("title"), alias)
        if not bet:
            continue
        market, team, ou, line = bet
        if market == "total":
            side = ou
        else:
            side = g.side_of(team)
            if side is None:
                continue
        author = (c["author"].get("name") or "").strip()
        key = (g.event_id, author, market)
        if not author or key in seen:
            continue
        seen.add(key)
        tags = [t["name"] for t in c.get("tags", []) if t.get("name") and t["name"] not in ("NBA",)]
        note = f"{c.get('rating')}/5 stars" + (f"; {', '.join(tags)}" if tags else "")
        if eo.get("bookOdds"):
            note += f"; price {eo['bookOdds']}"
        slug = ev.get("slug")
        out.append(pick(g, SOURCE, author, "expert", market, side, line=line, note=note,
                        url=f"{BASE}/nba/games/{slug}/picks/" if slug else LIST))
    return out


def _slug_in_slate(slug: str, games, alias) -> bool:
    # slug = "<away-or-home team>-<team>-nba-YYYY-MM-DD-HHMM"; try every split of the team part
    # the date + HHMM is the UTC tip, so a late (after 8 PM ET) game carries the next UTC day: compare in ET
    m = re.fullmatch(r"(.+)-nba-(\d{4}-\d{2}-\d{2})-(\d{4})", slug)
    if not m:
        return False
    try:
        et_date = dt.datetime.strptime(m.group(2) + m.group(3), "%Y-%m-%d%H%M").replace(
            tzinfo=dt.timezone.utc).astimezone(ET).date().isoformat()
    except ValueError:
        return False
    parts = m.group(1).split("-")
    for i in range(1, len(parts)):
        t1 = teams.resolve(" ".join(parts[:i]), alias)
        t2 = teams.resolve(" ".join(parts[i:]), alias)
        g = match_game(games, t1, t2) if t1 and t2 else None
        if g and g.game_date == et_date:
            return True
    return False
