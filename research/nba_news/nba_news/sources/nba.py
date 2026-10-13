"""NBA official sources: the league injury report (PDF every 15 min on game days) and NBA.com daily lineups JSON.

Injury report URL: https://ak-static.cms.nba.com/referee/injury/Injury-Report_YYYY-MM-DD_HH_MM{AM,PM}.pdf, the slot
time in ET. A slot that does not exist yet is a 403. We try the newest due slots, newest first, and parse the
first that exists. Rows are diffed against the previous report: a new (player, game) row or a changed status is an
item. The first report a game appears in only yields OUT / DOUBTFUL / QUESTIONABLE rows for rotation players
(imp >= initial_min_imp) so the long-term injury list does not flood the feed.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import urllib.error

from .. import classify, core, pdf
from .base import Source

IR_URL = "https://ak-static.cms.nba.com/referee/injury/Injury-Report_{d:%Y-%m-%d}_{h:02d}_{m:02d}{ap}.pdf"
LINEUPS = "https://stats.nba.com/js/data/leaders/00_daily_lineups_{d:%Y%m%d}.json"
COLS = ("date", "time", "matchup", "team", "player", "status", "reason")
HEADERS = {"Game Date": "date", "Game Time": "time", "Matchup": "matchup", "Team": "team", "Player Name": "player",
           "Current Status": "status", "Reason": "reason"}
DEFAULT_X = {"date": 19, "time": 115, "matchup": 196, "team": 260, "player": 421, "status": 582, "reason": 662}
NBA_TRI = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}


def slot_url(t: dt.datetime) -> str:
    h12 = t.hour % 12 or 12
    return IR_URL.format(d=t, h=h12, m=t.minute, ap="AM" if t.hour < 12 else "PM")


def parse_report(body: bytes) -> list[dict]:
    """Rows of the injury report: {date, time, matchup, team, player ('First Last'), status, reason}.
    Date / time / matchup / team carry down from the row above (the PDF only prints them on a group's first row)."""
    runs = pdf.runs(body)
    xs = dict(DEFAULT_X)
    for r in runs:
        if r.text in HEADERS:
            xs[HEADERS[r.text]] = r.x - 4
    bounds = sorted(xs.items(), key=lambda kv: kv[1])

    def col(x: float) -> str:
        c = bounds[0][0]
        for name, x0 in bounds:
            if x >= x0 - 2:
                c = name
        return c

    out: list[dict] = []
    carry = {"date": "", "time": "", "matchup": "", "team": ""}
    for page in sorted({r.page for r in runs}):
        cells = [(r.y, col(r.x), r.text) for r in runs if r.page == page and r.text not in HEADERS
                 and not r.text.startswith(("Injury Report:", "Page "))]
        # a row is anchored by a status cell (player rows) or a NOT YET SUBMITTED reason (team rows)
        anchors = sorted({y for y, c, t in cells if c == "status"} |
                         {y for y, c, t in cells if c == "reason" and "NOT YET SUBMITTED" in t.upper()})
        rows: dict[float, dict] = {y: {} for y in anchors}
        for y, c, t in sorted(cells):
            if not anchors:
                break
            ay = min(anchors, key=lambda a: abs(a - y))
            if abs(ay - y) > 16:
                continue
            rows[ay][c] = (rows[ay].get(c, "") + " " + t).strip()
        for y in anchors:
            r = rows[y]
            if r.get("matchup"):
                carry["team"] = ""
            for k in carry:
                if r.get(k):
                    carry[k] = r[k]
            if not r.get("player"):
                continue
            name = re.sub(r"(?<=\w)-\s+(?=\w)", "-", r["player"])
            last, _, first = name.partition(",")
            out.append({**carry, "player": f"{first.strip()} {last.strip()}".strip(), "status": r.get("status", ""),
                        "reason": re.sub(r"(?<=\w)-\s+(?=\w)", "-", r.get("reason", ""))})
    return out


class NbaInjuryReport(Source):
    TYPE = "nba_injury_report"
    DEFAULT_CADENCE = 60.0

    def _slots(self, now: dt.datetime) -> tuple[list[dt.datetime], bool]:
        """(slots to try, catch_up). Normally the newest lookback_slots due slots, newest first; the first that
        exists is the current report. When more than lookback_slots slots passed since the last poll (sleep,
        power-off, no network), every missed slot oldest first (at most max_catchup_slots), so each report in
        between is diffed in order and keeps its own publish time."""
        t = now.astimezone(core.ET).replace(second=0, microsecond=0)
        t = t.replace(minute=t.minute - t.minute % 15)
        last = core.parse_time(self.state.get("last_slot"))
        checked = core.parse_time(self.state.get("checked_until"))
        look = int(self.cfg.get("lookback_slots", 3))
        if checked and last:
            start = max(checked - dt.timedelta(minutes=15), last + dt.timedelta(minutes=15))
            n = int((t.astimezone(dt.timezone.utc) - start).total_seconds() // 900) + 1
            if n > look:
                n = min(n, int(self.cfg.get("max_catchup_slots", 96)))
                return [t - dt.timedelta(minutes=15 * i) for i in range(n - 1, -1, -1)], True
        out = []
        for i in range(look):
            s = t - dt.timedelta(minutes=15 * i)
            if last and s.astimezone(dt.timezone.utc) <= last:
                break
            out.append(s)
        return out, False

    def poll(self) -> list[dict]:
        now = self.ctx.now()
        slots, catch_up = self._slots(now)
        items = []
        for slot in slots:
            url = slot_url(slot)
            try:
                _, body, _ = self.ctx.http.get(url, timeout=30, conditional=False)
            except urllib.error.HTTPError as e:
                if e.code in (403, 404):
                    continue
                raise
            self.ctx.raw(self.id, url.rsplit("/", 1)[1], body)
            rows = parse_report(body)
            items += self._diff(rows, slot, url)
            self.state["last_slot"] = core.iso(slot)
            self.state["last_url"] = url
            self.state["last_rows"] = len(rows)
            if not catch_up:
                break
        if slots:
            self.state["checked_until"] = core.iso(max(slots))
        return items

    def _diff(self, rows: list[dict], slot: dt.datetime, url: str) -> list[dict]:
        prev: dict | None = self.state.get("rows")
        prev_games = set(self.state.get("games", []))
        cur, games = {}, set()
        for r in rows:
            gk = f"{r['date']} {r['matchup']}"
            games.add(gk)
            cur[f"{gk}|{r['team']}|{core.norm_name(r['player'])}"] = r
        out = []
        min_imp = float(self.cfg.get("initial_min_imp", 0.35))
        if prev is not None:
            for k, r in cur.items():
                p = prev.get(k)
                st = classify.norm_status(r["status"])
                if p and classify.norm_status(p["status"]) == st:
                    continue
                gk = k.split("|", 1)[0]
                initial = p is None and gk not in prev_games
                if initial:
                    pl = self.ctx.players.get(r["player"], _team(r["team"]))
                    if st not in ("OUT", "DOUBTFUL", "QUESTIONABLE") or not pl or pl.imp < min_imp:
                        continue
                ps = classify.norm_status(p["status"]) if p else None
                head = f"{r['player']} ({_team(r['team']) or r['team']}) {r['status']}" + (f", was {p['status']}" if p else "")
                out.append(self.item(f"{slot:%Y%m%d%H%M}:{core.sha(k)[:10]}", head,
                                     excerpt=f"{r['matchup']} {r['date']} {r['time']}: {r['reason']}", url=url,
                                     published=slot.astimezone(dt.timezone.utc), status=st,
                                     player_hint={"name": r["player"], "team": _team(r["team"])},
                                     team_hint=[_team(r["team"])] if _team(r["team"]) else [],
                                     extra={"prev_status": ps, "reason": r["reason"], "matchup": r["matchup"],
                                            "initial": initial}))
        self.state["rows"] = cur
        self.state["games"] = sorted(games)
        return out


def _team(full: str) -> str | None:
    from .. import teams
    return teams.resolve(full)


class NbaLineups(Source):
    """NBA.com daily lineups (Expected -> Confirmed starters, with NBA personIds), diffed per team."""
    TYPE = "nba_lineups"
    DEFAULT_CADENCE = 60.0

    def poll(self) -> list[dict]:
        now_et = self.ctx.now().astimezone(core.ET)
        dates = [now_et.date()] + ([now_et.date() - dt.timedelta(days=1)] if now_et.hour < 4 else [])
        out = []
        for d in dates:
            try:
                st, body, _ = self.ctx.http.get(LINEUPS.format(d=d), timeout=20)
            except urllib.error.HTTPError as e:
                if e.code in (403, 404):
                    continue
                raise
            js = json.loads(body)
            snap = {}
            for g in js.get("games", []):
                for side in ("awayTeam", "homeTeam"):
                    t = g[side]
                    abbr = NBA_TRI.get(t.get("teamAbbreviation"), t.get("teamAbbreviation"))
                    starters, inactive, status = [], [], set()
                    for p in t.get("players", []):
                        self.ctx.players.learn_nba_id(p["playerName"], abbr, p["personId"])
                        if p.get("position"):
                            starters.append(p["playerName"])
                            status.add(p.get("lineupStatus") or "")
                        if (p.get("rosterStatus") or "").lower() == "inactive":
                            inactive.append(p["playerName"])
                    if starters:
                        snap[abbr] = {"game": g["gameId"], "starters": starters, "inactive": inactive,
                                      "status": "Confirmed" if status == {"Confirmed"} else "Expected"}
            key = f"snap_{d:%Y%m%d}"
            if st != 304 and core.sha(json.dumps(snap, sort_keys=True)) != self.state.get(key + "_sha"):
                self.ctx.raw(self.id, f"lineups_{d:%Y%m%d}.json", body)
            self.state[key + "_sha"] = core.sha(json.dumps(snap, sort_keys=True))
            out += lineup_diff(self, self.state.get(key), snap, d, "NBA.com")
            self.state[key] = snap
        for k in [k for k in self.state if k.startswith("snap_") and k[5:13] < f"{now_et.date() - dt.timedelta(days=2):%Y%m%d}"]:
            del self.state[k]
        return out


def lineup_diff(src: Source, prev: dict | None, cur: dict, day: dt.date, label: str) -> list[dict]:
    """Shared by every lineup source. prev None = the first time this source sees this day: silent baseline.
    A team new to the day's snapshot is silent too ("posted"); Expected -> Confirmed and any starter swap are items."""
    if prev is None:
        return []
    out = []
    for team, c in cur.items():
        p = prev.get(team)
        if not p:
            continue
        added = [n for n in c["starters"] if n not in p["starters"]]
        removed = [n for n in p["starters"] if n not in c["starters"]]
        confirmed = c["status"] == "Confirmed" and p["status"] != "Confirmed"
        if not added and not removed and not confirmed:
            continue
        if added or removed:
            head = f"{team} {c['status'].lower()} lineup change: " + ", ".join(
                [f"{n} in" for n in added] + [f"{n} out" for n in removed])
            cat = "lineup_change"
        else:
            head = f"{team} lineup confirmed"
            cat = "lineup_change"
        out.append(src.item(f"{day:%Y%m%d}:{team}:{core.sha(json.dumps(c, sort_keys=True))[:10]}", head,
                            excerpt=f"{label} starters: " + ", ".join(c["starters"]) +
                            (f" · out: {', '.join(c.get('inactive') or c.get('out_names') or [])}" if (c.get('inactive') or c.get('out_names')) else ""),
                            published=None, category=cat, team_hint=[team],
                            players_named=removed + added,
                            extra={"in": added, "out": removed, "starters": c["starters"], "lineup_status": c["status"],
                                   "confirmed_only": not added and not removed}))
    return out
