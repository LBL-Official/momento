"""Player index: who a name means, their team, ESPN + NBA ids, and how much they matter.

Built from free public endpoints and cached to DATA/ref/players.json (refreshed every 12 h):
  ESPN team rosters          current team + ESPN athlete id (30 calls)
  ESPN byathlete stats       minutes and a usage proxy per game, last regular season (one call), and the current
                             season once a player has >= 5 games
  NBA stats_ptsd.js          every NBA personId by name (static file) - plus the daily-lineups JSON adds ids live

importance (0-1) = 0.6 * min(mpg / 34, 1) + 0.4 * min(usage / 22, 1), usage = FGA + 0.44 FTA + TOV per game.
A rostered player with no NBA minutes last season (rookie, two-way) gets imp 0.15.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import asdict, dataclass

from . import core, teams

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
STATS = "https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/statistics/byathlete"
PTSD = "https://stats.nba.com/js/data/ptsd/stats_ptsd.js"
REF = core.DATA / "ref" / "players.json"
MAX_AGE_H = 12


@dataclass
class Player:
    name: str
    team: str | None
    espn_id: str | None = None
    nba_id: int | None = None
    pos: str | None = None
    mpg: float | None = None
    usg: float | None = None
    gp: int | None = None
    imp: float = 0.15

    def ref(self) -> dict:
        return {"name": self.name, "team": self.team, "espn_id": self.espn_id, "nba_id": self.nba_id,
                "mpg": self.mpg, "imp": round(self.imp, 3)}


def importance(mpg: float | None, usg: float | None) -> float:
    if not mpg:
        return 0.15
    return round(0.6 * min(mpg / 34.0, 1.0) + 0.4 * min((usg or 0) / 22.0, 1.0), 3)


def _season_stats(http: core.Http, season: int) -> dict[str, tuple[float, float, int]]:
    """ESPN athlete id -> (mpg, usage proxy, games) for a regular season (season = the year it ends)."""
    try:
        d = http.json(f"{STATS}?season={season}&seasontype=2&limit=1000")
    except Exception:  # noqa: BLE001 - a season that has not started yet is a 400/404 or an empty body
        return {}
    out = {}
    cats = {c["name"]: c.get("names", []) for c in d.get("categories", [])}
    for a in d.get("athletes", []):
        vals = {}
        for c in a.get("categories", []):
            for n, v in zip(cats.get(c["name"], []), c.get("values", [])):
                vals.setdefault(n, v)
        gp = int(vals.get("gamesPlayed") or 0)
        mpg = float(vals.get("avgMinutes") or 0)
        usg = float(vals.get("avgFieldGoalsAttempted") or 0) + 0.44 * float(vals.get("avgFreeThrowsAttempted") or 0) \
            + float(vals.get("avgTurnovers") or 0)
        out[str(a["athlete"]["id"])] = (round(mpg, 1), round(usg, 1), gp)
    return out


def _nba_ids(http: core.Http) -> dict[str, int]:
    try:
        s = http.get(PTSD, timeout=30)[1].decode("utf-8", "replace")
        d = json.loads(s[s.index("{"): s.rstrip().rstrip(";").rindex("}") + 1])
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for p in d["data"]["players"]:
        if len(p) > 4 and int(p[4] or 0) >= dt.date.today().year - 3:   # active in the last few seasons
            out.setdefault(core.norm_name(p[1]), int(p[0]))
    return out


def build(http: core.Http) -> list[Player]:
    today = core.now_utc().astimezone(core.ET).date()
    season_end = today.year + 1 if today.month >= 9 else today.year     # Oct 2026 -> 2026-27 season = 2027
    last = _season_stats(http, season_end - 1)
    cur = _season_stats(http, season_end)
    nba = _nba_ids(http)
    out: list[Player] = []
    tl = http.json(f"{ESPN}/teams")["sports"][0]["leagues"][0]["teams"]
    for t in tl:
        abbr = t["team"]["abbreviation"]
        r = http.json(f"{ESPN}/teams/{t['team']['id']}/roster")
        for a in r.get("athletes", []):
            eid = str(a["id"])
            c = cur.get(eid)
            mpg, usg, gp = c if c and c[2] >= 5 else last.get(eid, (None, None, None))
            out.append(Player(name=a.get("fullName") or a["displayName"], team=abbr, espn_id=eid,
                              nba_id=nba.get(core.norm_name(a.get("fullName") or a["displayName"])),
                              pos=(a.get("position") or {}).get("abbreviation"), mpg=mpg, usg=usg, gp=gp,
                              imp=importance(mpg, usg)))
    return out


class Index:
    """Name -> Player resolution. Full names anywhere in the text; bare last names only when unique on a team
    the text is already about."""

    def __init__(self, players: list[Player]):
        self.players = players
        self.by_full: dict[str, list[Player]] = {}
        self.by_espn = {p.espn_id: p for p in players if p.espn_id}
        self.by_nba = {p.nba_id: p for p in players if p.nba_id}
        self.by_team_last: dict[tuple[str, str], list[Player]] = {}
        for p in players:
            n = core.norm_name(p.name)
            self.by_full.setdefault(n, []).append(p)
            if p.team and n:
                self.by_team_last.setdefault((p.team, n.split()[-1]), []).append(p)
        self.max_len = max((len(k.split()) for k in self.by_full), default=3)

    def learn_nba_id(self, name: str, team: str | None, nba_id: int) -> Player | None:
        p = self.get(name, team)
        if p and not p.nba_id:
            p.nba_id = nba_id
            self.by_nba[nba_id] = p
        return p

    def get(self, name: str, team: str | None = None) -> Player | None:
        c = self.by_full.get(core.norm_name(name), [])
        if len(c) > 1 and team:
            c = [p for p in c if p.team == team] or c
        if c:
            return c[0]
        n = core.norm_name(name).split()
        if team and n:
            c = self.by_team_last.get((team, n[-1]), [])
            if len(c) == 1 and (len(n) == 1 or c[0].name.lower().startswith(n[0][:1])):
                return c[0]
        return None

    def find(self, text: str, team_hint: list[str] | None = None) -> list[Player]:
        """Players named in free text, in order of first mention."""
        toks = core.norm_name(text.replace(",", " ")).split()
        found: list[tuple[int, Player]] = []
        seen = set()
        i = 0
        while i < len(toks):
            hit = None
            for L in range(min(self.max_len, len(toks) - i), 1, -1):
                c = self.by_full.get(" ".join(toks[i:i + L]))
                if c:
                    if len(c) > 1 and team_hint:
                        c = [p for p in c if p.team in team_hint] or c
                    hit = (L, c[0])
                    break
            if hit:
                if id(hit[1]) not in seen:
                    seen.add(id(hit[1]))
                    found.append((i, hit[1]))
                i += hit[0]
                continue
            i += 1
        if not found and team_hint:
            # "Gilbert (knee) won't play" - a capitalised last name unique on a team already in the text
            for m in re.finditer(r"\b([A-Z][a-zA-Z'\-]{3,})\b", text):
                for t in team_hint:
                    c = self.by_team_last.get((t, core.norm_name(m.group(1))), [])
                    if len(c) == 1 and id(c[0]) not in seen:
                        seen.add(id(c[0]))
                        found.append((m.start(), c[0]))
        return [p for _, p in sorted(found, key=lambda x: x[0])]


def load(http: core.Http | None = None, force: bool = False) -> Index:
    """Cached index; rebuilt when older than MAX_AGE_H (or force). A failed rebuild keeps the old cache."""
    fresh = REF.exists() and (core.now_utc().timestamp() - REF.stat().st_mtime) < MAX_AGE_H * 3600
    if http and (force or not fresh):
        try:
            ps = build(http)
            if len(ps) > 300:
                core.write_atomic(REF, json.dumps([asdict(p) for p in ps]))
                return Index(ps)
        except Exception:  # noqa: BLE001
            pass
    if REF.exists():
        return Index([Player(**p) for p in json.loads(REF.read_text())])
    return Index([])


def teams_in(text: str, extra: dict[str, str] | None = None) -> list[str]:
    """Every team mentioned, in order. Nicknames that are ordinary words (Heat, Magic, Jazz, Kings, Thunder, Suns,
    Nets, Bulls, Bucks, Spurs, Pacers, Rockets, Hawks, Warriors, Clippers, Wizards) only count capitalised."""
    out: list[tuple[int, str]] = []
    for abbr, (city, nick, extra_al) in teams.TEAMS.items():
        names = [nick, f"{city} {nick}", *extra_al]
        if not city.startswith("LA ") and city not in ("New York", "Los Angeles", "Golden State"):
            names.append(city)
        if city == "Golden State":
            names.append("Golden State")
        if len(abbr) >= 3 and abbr != "MIN":   # MIN is also "minutes"
            names.append(abbr)
        best = None
        for n in names:
            m = re.search(r"(?<![A-Za-z])" + re.escape(n) + r"(?![A-Za-z])", text)
            if m and (best is None or m.start() < best):
                best = m.start()
        if best is not None:
            out.append((best, abbr))
    return [a for _, a in sorted(out)]
