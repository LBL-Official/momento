"""Canonical player identity: the NBA personId (cdn.nba.com playerIndex), keyed "nba:<personId>".

Every site's spelling / id is resolved once and remembered in DATA/players.json:

    persons    personId -> {name, team, slug}
    site_map   "<site>:<site player id or name>" -> pkey
    unmatched  "<site>:<name>" -> {name, team, first_seen, n}   (shown on the page so a bad mapping is visible)

Resolution order: the site map; exact normalized full name (team breaks ties); a nickname table; then last
name + team + first initial when that is unique. No match -> "name:<normalized name>" (still tracked, still
graded through the box score's own names).
"""
from __future__ import annotations

import json
import threading
import time
from collections import defaultdict

from . import core

INDEX_URL = "https://cdn.nba.com/static/json/staticData/playerIndex.json"
INDEX_TTL = 12 * 3600
NICK = {  # first-name variants the sites disagree on (both directions)
    "nic": "nicolas", "nicolas": "nic", "herb": "herbert", "herbert": "herb", "cam": "cameron", "cameron": "cam",
    "mo": "mohamed", "moe": "mohamed", "alex": "alexandre", "kenny": "kenneth", "kenneth": "kenny",
    "matt": "matthew", "matthew": "matt", "mike": "michael", "michael": "mike", "nick": "nicholas",
    "nicholas": "nick", "chris": "christopher", "christopher": "chris", "dan": "daniel", "daniel": "dan",
    "will": "william", "william": "will", "greg": "gregory", "gg": "gregory", "ron": "ronald", "og": "ogugua",
}


class Registry:
    def __init__(self, f: core.Fetcher | None = None):
        self.path = core.DATA / "players.json"
        self.lock = threading.Lock()
        d = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.persons: dict[str, dict] = d.get("persons", {})
        self.site_map: dict[str, str] = d.get("site_map", {})
        self.unmatched: dict[str, dict] = d.get("unmatched", {})
        if f is not None:
            self.refresh(f)
        self._build()

    def refresh(self, f: core.Fetcher):
        p = core.DATA / "ref" / "playerIndex.json"
        if p.exists() and time.time() - p.stat().st_mtime < INDEX_TTL and self.persons:
            return
        d = f.json(INDEX_URL, core.NBA_HEADERS)
        rs = d["resultSets"][0]
        h = rs["headers"]
        for row in rs["rowSet"]:
            r = dict(zip(h, row))
            self.persons[str(r["PERSON_ID"])] = {
                "name": f'{r["PLAYER_FIRST_NAME"]} {r["PLAYER_LAST_NAME"]}'.strip(),
                "first": r["PLAYER_FIRST_NAME"], "last": r["PLAYER_LAST_NAME"],
                "team": r.get("TEAM_ABBREVIATION") or None, "slug": r.get("PLAYER_SLUG")}
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d))

    def add_person(self, pid: str, name: str, team: str | None):
        """Box scores carry personIds for players the index lacks (two-ways, exhibition opponents)."""
        if pid not in self.persons:
            parts = name.split(" ", 1)
            self.persons[pid] = {"name": name, "first": parts[0], "last": parts[-1], "team": team, "slug": None}
            self._build()

    def _build(self):
        self.by_full: dict[str, list[str]] = defaultdict(list)
        self.by_last: dict[str, list[str]] = defaultdict(list)
        for pid, p in self.persons.items():
            self.by_full[core.norm_name(p["name"])].append(pid)
            self.by_last[core.norm_name(p["last"])].append(pid)

    def _pick(self, pids: list[str], team: str | None) -> str | None:
        if len(pids) == 1:
            return pids[0]
        if team:
            t = [p for p in pids if self.persons[p].get("team") == team]
            if len(t) == 1:
                return t[0]
        return None

    def match(self, name: str, team: str | None = None) -> str | None:
        """personId for a display name, or None."""
        n = core.norm_name(name)
        if not n:
            return None
        pid = self._pick(self.by_full.get(n, []), team)
        if pid:
            return pid
        parts = [core.norm_name(x) for x in name.replace(".", ". ").split() if core.norm_name(x)]
        if len(parts) >= 2:
            first, last = parts[0], "".join(parts[1:])
            alt = NICK.get(first)
            if alt:
                pid = self._pick(self.by_full.get(alt + last, []), team)
                if pid:
                    return pid
            cands = [p for p in self.by_last.get(last, [])
                     if core.norm_name(self.persons[p]["first"])[:1] == first[:1]]
            pid = self._pick(cands, team)
            if pid and (team is None or self.persons[pid].get("team") == team or len(cands) == 1):
                return pid
        return None

    def resolve(self, site: str, name: str, team: str | None = None, site_pid=None) -> str:
        """Canonical pkey for a site's player; remembered per site id (or name)."""
        key = f"{site}:{site_pid}" if site_pid not in (None, "") else f"{site}:{core.norm_name(name)}"
        with self.lock:
            hit = self.site_map.get(key)
            if hit and hit.startswith("nba:"):
                return hit
            pid = self.match(name, team)
            if pid:
                self.site_map[key] = f"nba:{pid}"
                self.unmatched.pop(f"{site}:{core.norm_name(name)}", None)
                return f"nba:{pid}"
            u = self.unmatched.setdefault(f"{site}:{core.norm_name(name)}",
                                          {"site": site, "name": name, "team": team, "first_seen": core.iso(core.now_utc()), "n": 0})
            u["n"] += 1
            return f"name:{core.norm_name(name)}"

    def display(self, pkey: str) -> dict:
        if pkey.startswith("nba:"):
            p = self.persons.get(pkey[4:])
            if p:
                return {"name": p["name"], "team": p.get("team"), "person_id": int(pkey[4:])}
        return {"name": None, "team": None, "person_id": None}

    def save(self):
        with self.lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"persons": self.persons, "site_map": self.site_map,
                                       "unmatched": self.unmatched}, separators=(",", ":")))
            tmp.replace(self.path)
