"""Supervisor schedule fed by the Kalshi/ESPN archive registry (hz-1: <archive>/registry/games/<date>.json), so a game is known - and its T-12 h run can fire - as soon as the
archive agent has discovered it (next-day games are listed a day or more ahead), instead of when the daily STRYKE-NCAAB build ingests that day's scoreboard.

`RegistryScheduleProvider` = `StrykeDbProvider` whose `slate()` is the union of
  1. the store's own not-yet-completed games (as before), and
  2. registry NCAAB games with an `espn_game_id` and `scheduled_start_utc` in the window that are not in the store yet.
Team ids (ESPN) for a registry game, in this order, never guessed: the store's `games` row for that espn id; the store's `teams.abbreviation` == registry home/away code (exact);
the ESPN public scoreboard for that ET date (matched by event id; `neutralSite`, venue state read from it). A game whose two ids cannot be resolved is skipped and counted
(`self.unresolved`), not forecast. Neutral flag / venue state default to the scoreboard, else False / None (`neutral_known=False` is recorded on the Game's date_et row? no: kept in
`self.notes[gid]`). Read-only; no write to the archive. Env: NCAAB_ARCHIVE_ROOT (default auto-detect in kalshi_archive.archive_root()).
"""
from __future__ import annotations

import datetime as dt
import json
import urllib.request
from pathlib import Path

from . import kalshi_archive as KA
from .supervisor import Game, StrykeDbProvider, et_date

ESPN_SB = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard?dates={d}&groups=50&limit=500"


def espn_scoreboard(date_et: str) -> dict[str, dict]:
    """event id -> {home_id, away_id, neutral, venue_state, start} for one ET date (ESPN public, GET, plain UA)."""
    url = ESPN_SB.format(d=date_et.replace("-", ""))
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "momento-ncaab-schedule/0.1"}), timeout=30) as r:
        j = json.loads(r.read())
    out = {}
    for ev in j.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        cs = {c.get("homeAway"): c for c in comp.get("competitors", [])}
        if "home" not in cs or "away" not in cs:
            continue
        out[str(ev["id"])] = {"home_id": str(cs["home"]["team"]["id"]), "away_id": str(cs["away"]["team"]["id"]), "neutral": bool(comp.get("neutralSite")),
                              "venue_state": ((comp.get("venue") or {}).get("address") or {}).get("state"), "start": ev.get("date")}
    return out


class RegistryScheduleProvider(StrykeDbProvider):
    def __init__(self, db=None, season: str = "2026-27", archive_root: Path | None = None, scoreboard_fn=espn_scoreboard):
        super().__init__(db, season)
        self.root = Path(archive_root) if archive_root else KA.archive_root()
        self.scoreboard_fn = scoreboard_fn
        self.unresolved: dict[str, str] = {}
        self.notes: dict[str, dict] = {}
        self._sb: dict[str, dict] = {}

    def _scoreboard(self, date_et: str) -> dict:
        if date_et not in self._sb:
            try:
                self._sb[date_et] = self.scoreboard_fn(date_et)
            except Exception:  # noqa: BLE001 - network failure: unresolved games are skipped, never guessed
                self._sb[date_et] = {}
        return self._sb[date_et]

    def slate(self, now, horizon_days):
        games = {g.gid: g for g in super().slate(now, horizon_days)}
        if self.root is None:
            return list(games.values())
        lo, hi = now, now + dt.timedelta(days=horizon_days, hours=6)
        dates = sorted({(now + dt.timedelta(days=k)).strftime("%Y-%m-%d") for k in (-1, 0, 1, 2)})
        reg = KA.load_mapping(self.root, dates)
        if not reg:
            return sorted(games.values(), key=lambda g: g.tip)
        known = self._q("SELECT game_id, home_team_id, away_team_id, neutral_site, venue_state, completed FROM games WHERE season = ? AND game_id IN (%s)" %
                        ",".join("?" * len(reg)), [self.season, *reg]) if reg else []
        kn = {str(r[0]): r for r in known}
        abbr = {str(r[0]): str(r[1]) for r in self._q("SELECT abbreviation, team_id FROM teams WHERE season = ?", [self.season])}
        for gid, m in reg.items():
            if gid in games or not m.get("start"):
                continue
            tip = dt.datetime.fromisoformat(m["start"].replace("Z", "+00:00"))
            if not (lo <= tip <= hi):
                continue
            if gid in kn:
                if kn[gid][5]:
                    continue                                     # completed in the store
                h, a, neu, vs, src = str(kn[gid][1]), str(kn[gid][2]), bool(kn[gid][3]), kn[gid][4], "store"
            else:
                h, a, neu, vs, src = abbr.get(m["home_code"]), abbr.get(m["away_code"]), None, None, "abbreviation"
                sb = None
                if not (h and a) or neu is None:
                    sb = self._scoreboard(et_date(tip)).get(gid)
                if sb:
                    if not (h and a):
                        h, a, src = sb["home_id"], sb["away_id"], "espn_scoreboard"
                    neu, vs = sb["neutral"], sb["venue_state"]
            if not (h and a):
                self.unresolved[gid] = f"team ids not resolvable (codes {m['home_code']}/{m['away_code']})"
                continue
            self.notes[gid] = {"source": "registry", "team_id_source": src, "neutral_known": neu is not None, "mapping_confidence": m.get("mapping_confidence")}
            games[gid] = Game(gid, str(h), str(a), tip, bool(neu), et_date(tip), vs)
        return sorted(games.values(), key=lambda g: g.tip)
