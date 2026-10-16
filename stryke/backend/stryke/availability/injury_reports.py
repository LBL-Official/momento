"""Official NBA injury-report ingestion (PDFs at ak-static.cms.nba.com/referee/injury/). Each fetched file is archived
with its hash, its publication slot (the filename's ET time; hourly slots `_HHPM` through late 2025, 15-minute slots
`_HH_MMPM` from the 2025-26 season onward), the first-observed time and the ingestion time. Rows are parsed with the
vendored stdlib extractor and matched to STRYKE players/teams/games by name + team + game date; the status history
is event-sourced from successive slots (knowledge time = slot publication time for backfilled reports — Tier B —
or the actual receipt time for live polls — Tier A).

Coverage (probed 2026-10-16): reports exist from 2019-11 onward; preseason days return 403 (no report). A row
NOT YET SUBMITTED means the team had not filed: it is never a confirmation of availability. Absence from a report
is never inferred as healthy.

Layouts (verified on one file per season 2019-20 → 2025-26): the same seven columns throughout, read from the header
row's x positions. Files up to 2022-23 keep PDF-native coordinates (y grows upward: the header row sits at the largest
y), later files flip the page CTM (y grows downward); `_oriented` normalises every page to top-to-bottom so the
date / matchup / team carry-down reads the table in print order. 2019-20 files carry an eighth column,
Previous Status, which is parsed but dropped (the status history is event-sourced from successive slots instead)."""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import re
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

from .. import config
from ..store import db
from . import pdf_text
from . import store as AS

ET = ZoneInfo("America/New_York")
BASE = "https://ak-static.cms.nba.com/referee/injury/"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/128.0 Safari/537.36"
HOURLY_SLOTS = (13, 17, 18, 20)                 # 01PM, 05PM, 06PM, 08PM ET (the slots that existed 2019-2025)
QUARTER_SLOTS = ((13, 30), (17, 30), (18, 30), (19, 30))             # 15-min files exist from 2025-11; backfill samples four half-hour slots (01:30, 05:30, 06:30, 07:30 PM ET)
RAW_DIR = config.DATA / "raw" / "injury_reports"

COLS = ("date", "time", "matchup", "team", "player", "status", "reason")
HEADERS = {"Game Date": "date", "Game Time": "time", "Matchup": "matchup", "Team": "team", "Player Name": "player", "Current Status": "status", "Reason": "reason", "Previous Status": "prev_status"}
IGNORED_COLS = ("prev_status",)   # 2019-20 only: the previous slot's status, redundant with the event-sourced history
DEFAULT_X = {"date": 19, "time": 115, "matchup": 196, "team": 260, "player": 421, "status": 582, "reason": 662}
STATUS_NORM = {"OUT": "out", "DOUBTFUL": "doubtful", "QUESTIONABLE": "questionable", "PROBABLE": "probable", "AVAILABLE": "available", "NOT YET SUBMITTED": "not_yet_submitted"}
TEAM_LABEL = {"Atlanta Hawks": "ATL", "Boston Celtics": "BOS", "Brooklyn Nets": "BKN", "Charlotte Hornets": "CHA", "Chicago Bulls": "CHI", "Cleveland Cavaliers": "CLE", "Dallas Mavericks": "DAL", "Denver Nuggets": "DEN",
              "Detroit Pistons": "DET", "Golden State Warriors": "GSW", "Houston Rockets": "HOU", "Indiana Pacers": "IND", "LA Clippers": "LAC", "Los Angeles Clippers": "LAC", "Los Angeles Lakers": "LAL", "Memphis Grizzlies": "MEM",
              "Miami Heat": "MIA", "Milwaukee Bucks": "MIL", "Minnesota Timberwolves": "MIN", "New Orleans Pelicans": "NOP", "New York Knicks": "NYK", "Oklahoma City Thunder": "OKC", "Orlando Magic": "ORL", "Philadelphia 76ers": "PHI",
              "Phoenix Suns": "PHX", "Portland Trail Blazers": "POR", "Sacramento Kings": "SAC", "San Antonio Spurs": "SAS", "Toronto Raptors": "TOR", "Utah Jazz": "UTA", "Washington Wizards": "WAS"}
MATCHUP_TRI = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}


def slot_url(t: dt.datetime, quarter: bool) -> str:
    h12 = t.hour % 12 or 12
    ap = "AM" if t.hour < 12 else "PM"
    return f"{BASE}Injury-Report_{t:%Y-%m-%d}_{h12:02d}{'_' + f'{t.minute:02d}' if quarter else ''}{ap}.pdf"


def candidate_slots(day: dt.date) -> list[tuple[dt.datetime, str]]:
    """Slot times (ET) and URLs to try for a date: the hourly format and, for 2025-11 onward, the half-hour format."""
    out = []
    for h in HOURLY_SLOTS:
        t = dt.datetime(day.year, day.month, day.day, h, 0, tzinfo=ET); out.append((t, slot_url(t, False)))
    if day >= dt.date(2025, 11, 1):
        for h, m in QUARTER_SLOTS:
            t = dt.datetime(day.year, day.month, day.day, h, m, tzinfo=ET); out.append((t, slot_url(t, True)))
    return out


def fetch(url: str, timeout: float = 30) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code in (403, 404):
            return None
        raise


def _oriented(runs: list[pdf_text.Run]) -> list[pdf_text.Run]:
    """Normalise each page to y-growing-downward. Pre-2023 files keep PDF-native coordinates, so the header row has a
    larger y than the data rows; mirror those pages (y → −y) so sorting by y reads the table top to bottom."""
    out = []
    for page in sorted({r.page for r in runs}):
        pr = [r for r in runs if r.page == page]
        hy = [r.y for r in pr if r.text == "Game Date"]
        body_y = [r.y for r in pr if r.text not in HEADERS and not r.text.startswith(("Injury Report:", "Page "))]
        if hy and body_y and hy[0] > statistics.median(body_y):
            pr = [pdf_text.Run(r.page, r.x, -r.y, r.text) for r in pr]
        out.extend(pr)
    return out


def parse_report(body: bytes) -> list[dict]:
    """Rows {date, time, matchup, team, player, status, reason}; date/time/matchup/team carry down from the row above."""
    runs = _oriented(pdf_text.runs(body))
    xs = dict(DEFAULT_X)
    for r in runs:
        if r.text in HEADERS:
            xs[HEADERS[r.text]] = r.x - 4
    bounds = sorted(xs.items(), key=lambda kv: kv[1])

    def col(x):
        c = bounds[0][0]
        for name, x0 in bounds:
            if x >= x0 - 2:
                c = name
        return c
    out = []
    carry = {"date": "", "time": "", "matchup": "", "team": ""}
    for page in sorted({r.page for r in runs}):
        cells = [(r.y, col(r.x), r.text) for r in runs if r.page == page and r.text not in HEADERS and not r.text.startswith(("Injury Report:", "Page "))]
        cells = [c for c in cells if c[1] not in IGNORED_COLS]
        anchors = sorted({y for y, c, t in cells if c == "status"} | {y for y, c, t in cells if c == "reason" and "NOT YET SUBMITTED" in t.upper()})
        rows = {y: {} for y in anchors}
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
                if r.get("reason") and "NOT YET SUBMITTED" in r["reason"].upper():
                    out.append({**carry, "player": "", "status": "", "reason": "NOT YET SUBMITTED"})
                continue
            name = re.sub(r"(?<=\w)-\s+(?=\w)", "-", r["player"])
            last, _, first = name.partition(",")
            out.append({**carry, "player": f"{first.strip()} {last.strip()}".strip(), "status": r.get("status", ""), "reason": re.sub(r"(?<=\w)-\s+(?=\w)", "-", r.get("reason", ""))})
    return out


def normalize_status(s: str) -> str:
    u = (s or "").strip().upper()
    for k, v in STATUS_NORM.items():
        if u.startswith(k):
            return v
    return "unknown" if not u else "other"


def reason_category(reason: str) -> tuple[str, str | None]:
    r = (reason or "").strip()
    u = r.upper()
    if "NOT YET SUBMITTED" in u:
        return "not_yet_submitted", None
    if u.startswith("INJURY/ILLNESS"):
        body = r.split("-", 1)[1].strip() if "-" in r else None
        part = body.split(";")[0].strip() if body else None
        return ("illness" if body and "illness" in body.lower() else "injury"), part
    if "G LEAGUE" in u:
        return "g_league", None
    if "REST" in u or "LOAD MANAGEMENT" in u:
        return "rest", None
    if "SUSPENSION" in u:
        return "suspension", None
    if "PERSONAL" in u:
        return "personal", None
    if "NOT WITH TEAM" in u:
        return "not_with_team", None
    if "RETURN TO COMPETITION" in u or "RECONDITIONING" in u:
        return "return_to_competition", None
    if "TRADE" in u:
        return "trade_pending", None
    return "other", None


# ------------------------------------------------------------------ matching to STRYKE ids
_name_cache: dict[str, dict[tuple[str, str], int]] = {}


def _norm_name(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^a-z ]", "", s.lower().replace(".", "").replace("'", "").replace("-", " "))
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", s)
    return " ".join(s.split())


def name_index(season: str) -> dict[tuple[str, str], int]:
    if season in _name_cache:
        return _name_cache[season]
    rows = db.q("SELECT DISTINCT pg.team, pg.name, pg.pid FROM player_game pg JOIN games g USING (gid) WHERE g.season = ?", [season])
    idx = {}
    for r in rows:
        idx[(r["team"], _norm_name(r["name"]))] = int(r["pid"])
    _name_cache[season] = idx
    return idx


def match_player(season: str, team: str, name: str) -> tuple[int | None, float]:
    idx = name_index(season)
    n = _norm_name(name)
    if (team, n) in idx:
        return idx[(team, n)], 1.0
    # last-name + first initial on the same team
    parts = n.split()
    if len(parts) >= 2:
        cands = [(k, v) for k, v in idx.items() if k[0] == team and k[1].split()[-1:] == parts[-1:] and k[1][:1] == parts[0][:1]]
        if len(cands) == 1:
            return cands[0][1], 0.8
    # any team (traded players)
    cands = [(k, v) for k, v in idx.items() if k[1] == n]
    if len({v for _, v in cands}) == 1:
        return cands[0][1], 0.6
    return None, 0.0


def match_game(game_date: dt.date, team: str) -> str | None:
    rows = db.q("SELECT gid FROM games WHERE date = ? AND (home = ? OR away = ?)", [game_date, team, team])
    return rows[0]["gid"] if len(rows) == 1 else None


def parse_game_date(s: str) -> dt.date | None:
    for fmt in ("%m/%d/%Y", "%m/%d/%y"):
        try:
            return dt.datetime.strptime(s.strip(), fmt).date()
        except ValueError:
            continue
    return None


def season_of_date(d: dt.date) -> str:
    y = d.year if d.month >= 9 else d.year - 1
    return f"{y}-{(y + 1) % 100:02d}"


# ------------------------------------------------------------------ ingestion of one file
def ingest_file(slot_et: dt.datetime, url: str, body: bytes | None = None, first_observed: dt.datetime | None = None, tier: str = "B") -> dict:
    """Archive, parse and store one report; idempotent on url (re-ingest replaces rows). first_observed = actual
    receipt time (live, Tier A) or now for backfills (Tier B: publication time is the slot, receipt is retrospective)."""
    AS.ensure()
    now = AS.now()
    body = body if body is not None else fetch(url)
    if body is None:
        return {"url": url, "exists": False}
    h = hashlib.sha256(body).hexdigest()
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    raw_path = RAW_DIR / (url.rsplit("/", 1)[1] + ".gz")
    if not raw_path.exists():
        raw_path.write_bytes(gzip.compress(body))
    try:
        rows = parse_report(body); ok, note = True, None
    except Exception as e:  # noqa: BLE001
        rows, ok, note = [], False, f"{type(e).__name__}: {e}"
    obs = []
    games = set()
    for i, r in enumerate(rows):
        gd = parse_game_date(r["date"])
        team = TEAM_LABEL.get(r["team"].strip(), None)
        matchup = r["matchup"]
        if team is None and matchup and "@" in matchup:
            pass
        pid, conf = (match_player(season_of_date(gd), team, r["player"]) if (gd and team and r["player"]) else (None, 0.0))
        gid = match_game(gd, team) if (gd and team) else None
        if gid:
            games.add(gid)
        cat, part = reason_category(r["reason"])
        obs.append({"obs_id": f"{h[:12]}:{i}", "url": url, "slot_et": slot_et, "report_date": slot_et.date(), "game_date": gd, "game_time_et": r["time"], "matchup": matchup, "team_label": r["team"], "team": team, "gid": gid,
                    "player_name": r["player"] or None, "pid": pid, "status_raw": r["status"] or None, "status": normalize_status(r["status"]) if r["player"] else "not_yet_submitted", "reason_raw": r["reason"] or None,
                    "reason_category": cat, "body_part": part, "official": True, "first_observed": first_observed or now, "ingested_at": now, "publication_time_source": "filename slot (ET)" if tier == "B" else "filename slot (ET); received live", "match_confidence": conf})
    AS.delete_where("injury_source_observations", "url = ?", [url])
    AS.delete_where("injury_report_files", "url = ?", [url])
    AS.insert_rows("injury_source_observations", obs)
    AS.insert_rows("injury_report_files", [{"url": url, "file_hash": h, "slot_et": slot_et, "report_date": slot_et.date(), "first_observed": first_observed or now, "ingested_at": now, "n_rows": len(obs), "n_games": len(games), "parse_ok": ok, "parse_note": note, "raw_path": str(raw_path), "bytes": len(body)}])
    return {"url": url, "exists": True, "rows": len(obs), "games": len(games), "matched_players": sum(1 for o in obs if o["pid"]), "parse_ok": ok, "note": note}


def ingest_day(day: dt.date, max_slots: int | None = None, tier: str = "B", sleep_s: float = 0.4) -> dict:
    """Fetch every existing slot of a date (skipping files already archived unless missing rows)."""
    done = {r["url"] for r in AS.q("SELECT url FROM injury_report_files WHERE report_date = ?", [day])}
    out = {"date": str(day), "fetched": 0, "existing": 0, "missing": 0, "rows": 0}
    for slot, url in candidate_slots(day)[: max_slots or 999]:
        if url in done:
            out["existing"] += 1; continue
        res = ingest_file(slot, url, tier=tier)
        time.sleep(sleep_s)
        if not res.get("exists"):
            out["missing"] += 1; continue
        out["fetched"] += 1; out["rows"] += res["rows"]
    return out


def rebuild_history(gid: str | None = None, season: str | None = None) -> int:
    """Event-source player_availability_history from observations: one row per (gid, pid) status change in knowledge
    (slot) order. Later corrections never move an earlier row."""
    AS.ensure()
    w, p = ["o.gid IS NOT NULL AND o.pid IS NOT NULL"], []
    if gid:
        w.append("o.gid = ?"); p.append(gid)
    if season:
        w.append("g.season = ?"); p.append(season)
    rows = AS.q(f"SELECT o.gid, o.pid, o.team, o.slot_et, o.status, o.status_raw, o.reason_raw, o.obs_id, o.first_observed FROM injury_source_observations o JOIN games g ON g.gid = o.gid WHERE {' AND '.join(w)} ORDER BY o.gid, o.pid, o.slot_et", p)
    AS.delete_where("player_availability_history", "TRUE" if not (gid or season) else ("gid = ?" if gid else "gid IN (SELECT gid FROM games WHERE season = ?)"), [gid] if gid else ([season] if season else []))
    hist, prev = [], {}
    for r in rows:
        k = (r["gid"], r["pid"])
        if prev.get(k) == r["status"]:
            continue
        hist.append({"gid": r["gid"], "pid": r["pid"], "team": r["team"], "known_at": r["slot_et"], "status": r["status"], "status_raw": r["status_raw"], "reason_raw": r["reason_raw"], "prev_status": prev.get(k), "source": "nba_injury_report_pdf", "obs_id": r["obs_id"], "tier": "B"})
        prev[k] = r["status"]
    return AS.insert_rows("player_availability_history", hist)


def status_as_of(gid: str, cutoff: dt.datetime) -> dict[int, dict]:
    """Latest known status per player for a game from reports published (slot) at or before the cutoff."""
    AS.ensure()
    rows = AS.q("SELECT pid, team, known_at, status, status_raw, reason_raw, tier FROM player_availability_history WHERE gid = ? AND known_at <= ? ORDER BY pid, known_at", [gid, cutoff])
    out = {}
    for r in rows:
        out[int(r["pid"])] = {"status": r["status"], "status_raw": r["status_raw"], "reason": r["reason_raw"], "known_at": str(r["known_at"]), "tier": r["tier"], "team": r["team"]}
    return out


def history(gid: str, pid: int | None = None) -> list[dict]:
    AS.ensure()
    w, p = ["gid = ?"], [gid]
    if pid:
        w.append("pid = ?"); p.append(pid)
    return AS.q(f"SELECT * FROM player_availability_history WHERE {' AND '.join(w)} ORDER BY known_at", p)


def coverage() -> list[dict]:
    """Per season: report files, dates with at least one file, games with any observation, matched share."""
    AS.ensure()
    return AS.q("""SELECT g.season, count(DISTINCT f.report_date) dates_with_reports, count(DISTINCT f.url) files, count(DISTINCT o.gid) games_with_rows,
                          avg(CASE WHEN o.player_name IS NOT NULL AND o.pid IS NOT NULL THEN 1.0 WHEN o.player_name IS NOT NULL THEN 0.0 END) player_match_rate,
                          sum(CASE WHEN o.status = 'not_yet_submitted' THEN 1 ELSE 0 END) not_yet_submitted_rows
                   FROM injury_report_files f LEFT JOIN injury_source_observations o ON o.url = f.url LEFT JOIN games g ON g.gid = o.gid
                   GROUP BY 1 ORDER BY 1""")


class BackfillJob:
    """Background backfill over the store's game dates (seasons from 2019-20) — resumable, rate-limited."""

    def __init__(self, seasons: list[str], slots_per_day: int | None = None):
        self.seasons, self.slots_per_day = seasons, slots_per_day
        self.status = {"running": False, "season": None, "day": None, "days_done": 0, "files": 0, "rows": 0, "error": None, "started_at": None, "finished_at": None}
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        import threading
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def _run(self):
        self.status.update(running=True, started_at=AS.now().isoformat(), error=None)
        try:
            for season in self.seasons:
                self.status["season"] = season
                days = [r["d"] for r in db.q("SELECT DISTINCT date d FROM games WHERE season = ? AND stype IN ('regular', 'playoffs', 'playin') ORDER BY date", [season])]
                for d in days:
                    if self._stop:
                        return
                    self.status["day"] = str(d)
                    res = ingest_day(d, self.slots_per_day)
                    self.status["days_done"] += 1; self.status["files"] += res["fetched"]; self.status["rows"] += res["rows"]
                rebuild_history(season=season)
        except Exception as e:  # noqa: BLE001
            self.status["error"] = f"{type(e).__name__}: {e}"
        finally:
            self.status.update(running=False, finished_at=AS.now().isoformat())
