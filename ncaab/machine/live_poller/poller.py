"""Minimal live poller (stdlib). Spec: docs/live/LIVE_POLLER_SPEC.md.

Per live game: GET the ESPN summary, parse plays exactly as stryke/ingest/load.py does (seq = ordinal, play id, type, text, team, athletes,
scoring), and append every play FIRST SEEN in this poll to <data>/live_obs/<gid>.jsonl with the poll's own timestamps:
  request_sent_ns / receipt_ns (host clock when the response arrived: the only receipt time we can claim), prev_poll_ns (the earlier poll that
  did NOT contain it: the play happened-and-was-published inside (prev_poll_ns, receipt_ns]), wallclock_ns (ESPN's own play time, informational).
Edits (same play id, changed text/score/clock) and removals are appended as `revision` / `removed` rows, never overwriting history.
`observations(path)` replays the file as registry.Observation objects (payload carries athlete_id_1, seq, scoring, score_value).
"""
from __future__ import annotations
import gzip, hashlib, json, os, pathlib, sys, time, urllib.error, urllib.request, datetime as dt

BASE = os.environ.get("NCAAB_ESPN_BASE", "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball")   # override only for the local replay server in tests
UA = "momento-ncaab-live/0.2"
MIN_GAP_S = float(os.environ.get("NCAAB_MIN_GAP_S", 0.45))                         # same politeness ceiling as stryke/http.py (~2.2 req/s process-wide)
LIVE_POLL_S, STOPPAGE_POLL_S, DISCOVERY_S, PRE_POLL_S = (float(os.environ.get(k, v)) for k, v in (("NCAAB_LIVE_POLL_S", 4.0), ("NCAAB_STOPPAGE_POLL_S", 6.0), ("NCAAB_DISCOVERY_S", 60.0), ("NCAAB_PRE_POLL_S", 20.0)))   # ESPN edge cache is max-age 4-10 s: polling faster than ~4 s re-reads the same bytes
PRE_LEAD_S = 600                           # a game is watched from tip-10 min so the first plays are stamped


def clock_seconds(d):
    if not d:
        return None
    try:
        p = str(d).split(":")
        return int(p[0]) * 60 + float(p[1]) if len(p) == 2 else float(p[0])
    except ValueError:
        return None


def ts_ns(s):
    if not s:
        return None
    try:
        return int(dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp() * 1e9)
    except ValueError:
        return None


def parse_plays(doc: dict) -> list[dict]:
    out = []
    for i, p in enumerate(doc.get("plays") or []):
        part = p.get("participants") or []
        aid = lambda k: str(((part[k] if len(part) > k else {}).get("athlete") or {}).get("id") or "") or None   # noqa: E731
        out.append({"seq": i, "play_id": str(p.get("id")), "period": (p.get("period") or {}).get("number"), "clock_seconds": clock_seconds((p.get("clock") or {}).get("displayValue")),
                    "type_text": (p.get("type") or {}).get("text"), "text": p.get("text"), "team_id": str((p.get("team") or {}).get("id") or "") or None,
                    "athlete_id_1": aid(0), "athlete_id_2": aid(1), "scoring": bool(p.get("scoringPlay")), "score_value": int(p.get("scoreValue") or 0),
                    "away_score": p.get("awayScore"), "home_score": p.get("homeScore"), "wallclock_ns": ts_ns(p.get("wallclock")),
                    "sequence_number": p.get("sequenceNumber"), "raw": p})
    return out


KEYS = ("text", "home_score", "away_score", "clock_seconds", "type_text", "scoring", "score_value", "period")


class GameLog:
    """Append-only per-game store with first-seen receipt stamps. Files: <gid>.jsonl (play / revision / removed / restored rows, each with the
    VERBATIM provider play object in `raw`) and <gid>.polls.jsonl (one row per request: sent / receipt / status / bytes / plays hash / game status, so a gap
    or a stale cache is visible and `prev_poll_ns` is auditable). Nothing is ever rewritten."""
    def __init__(self, path: pathlib.Path):
        self.path = pathlib.Path(path)
        self.polls_path = self.path.with_suffix(".polls.jsonl")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.seen: dict[str, dict] = {}          # first-seen row per play id (+ "removed" flag)
        self.latest: dict[str, dict] = {}        # latest values per play id
        self.nrev: dict[str, int] = {}
        self.prev_poll_ns = 0
        self.plays_sha = None
        self.lineup_teams: set[str] = set()      # teams whose starters are already stored (one immutable row each)
        self.validators: dict[str, str] = {}     # ETag / Last-Modified of the last 200 (ESPN sends neither today; used if it ever does)
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                if not line.strip():
                    continue
                r = json.loads(line)
                k = r.get("row")
                if k == "play":
                    self.seen[r["play_id"]] = dict(r)
                    self.latest[r["play_id"]] = dict(r)
                elif k == "revision":
                    self.latest[r["play_id"]] = dict(r)
                    self.nrev[r["play_id"]] = r.get("rev", self.nrev.get(r["play_id"], 0) + 1)
                elif k == "lineup":
                    self.lineup_teams.add(str(r["team_id"]))
                elif k == "removed" and r["play_id"] in self.seen:
                    self.seen[r["play_id"]]["removed"] = True
                elif k == "restored" and r["play_id"] in self.seen:
                    self.seen[r["play_id"]].pop("removed", None)
                self.prev_poll_ns = max(self.prev_poll_ns, r.get("receipt_ns", 0))
        if self.polls_path.exists():
            for line in self.polls_path.read_text().splitlines():
                if line.strip():
                    r = json.loads(line)
                    if r.get("http_status") == 200:
                        self.plays_sha = r.get("plays_sha")
                        self.prev_poll_ns = max(self.prev_poll_ns, r.get("receipt_ns", 0))

    def _append(self, path, rows):
        if rows:
            with path.open("a") as f:
                for r in rows:
                    f.write(json.dumps(r, sort_keys=True) + "\n")

    def record_poll(self, row: dict):
        self._append(self.polls_path, [row])

    def ingest(self, plays: list[dict], request_sent_ns: int, receipt_ns: int) -> int:
        new, rows, ids = 0, [], set()
        for p in plays:
            pid = p["play_id"]
            ids.add(pid)
            old = self.latest.get(pid)
            if old is None:
                r = {**p, "row": "play", "request_sent_ns": request_sent_ns, "receipt_ns": receipt_ns, "first_receipt_ns": receipt_ns,
                     "provider_event_ns": p.get("wallclock_ns"), "prev_poll_ns": self.prev_poll_ns}
                self.seen[pid] = dict(r)
                self.latest[pid] = dict(r)
                rows.append(r)
                new += 1
            else:
                changed = any(old.get(k) != p.get(k) for k in KEYS if k in old) or (old.get("raw") is not None and old["raw"] != p.get("raw"))
                if changed:
                    n = self.nrev.get(pid, 0) + 1
                    r = {**p, "row": "revision", "rev": n, "request_sent_ns": request_sent_ns, "receipt_ns": receipt_ns, "prev_poll_ns": self.prev_poll_ns,
                         "changed": [k for k in KEYS if old.get(k) != p.get(k)]}
                    self.nrev[pid] = n
                    self.latest[pid] = dict(r)
                    rows.append(r)
                if self.seen[pid].get("removed"):
                    self.seen[pid].pop("removed")
                    rows.append({"row": "restored", "play_id": pid, "receipt_ns": receipt_ns, "request_sent_ns": request_sent_ns})
        for pid in set(self.seen) - ids:
            if not self.seen[pid].get("removed"):
                rows.append({"row": "removed", "play_id": pid, "receipt_ns": receipt_ns, "request_sent_ns": request_sent_ns, "prev_poll_ns": self.prev_poll_ns})
                self.seen[pid]["removed"] = True
        self._append(self.path, rows)
        self.prev_poll_ns = receipt_ns
        return new


class Fetched:
    __slots__ = ("status", "headers", "body", "sent_ns", "recv_ns")

    def __init__(self, status, headers, body, sent_ns, recv_ns):
        self.status, self.headers, self.body, self.sent_ns, self.recv_ns = status, headers, body, sent_ns, recv_ns

    def json(self):
        return json.loads(self.body)


def fetch_raw(url: str, validators: dict | None = None, timeout: float = 10.0) -> Fetched:
    """One GET. gzip on the wire (190 KB -> 21 KB). `validators` -> If-None-Match / If-Modified-Since when the server ever supplied them. 304 is returned, not raised.
    request_sent_ns is taken immediately before the socket write; recv_ns when the full body has arrived (host CLOCK_REALTIME ns)."""
    h = {"User-Agent": UA, "Accept-Encoding": "gzip"}
    if validators and validators.get("etag"):
        h["If-None-Match"] = validators["etag"]
    if validators and validators.get("last_modified"):
        h["If-Modified-Since"] = validators["last_modified"]
    req = urllib.request.Request(url, headers=h)
    sent = time.time_ns()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            recv = time.time_ns()
            hd = {k.lower(): v for k, v in r.headers.items()}
            if hd.get("content-encoding") == "gzip":
                body = gzip.decompress(body)
            return Fetched(r.status, hd, body, sent, recv)
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return Fetched(304, {k.lower(): v for k, v in e.headers.items()}, b"", sent, time.time_ns())
        raise


def fetch(url: str):
    """Compat: (doc, request_sent_ns, receipt_ns)."""
    f = fetch_raw(url)
    return f.json(), f.sent_ns, f.recv_ns


def parse_starters(doc: dict) -> dict[str, list[str]]:
    """team_id -> starter athlete ids from the summary box score (`starter` flag); teams with no flagged starters are omitted."""
    out = {}
    for t in ((doc.get("boxscore") or {}).get("players") or []):
        tid = str((t.get("team") or {}).get("id") or "")
        ids = []
        for st in t.get("statistics") or []:
            for a in st.get("athletes") or []:
                if a.get("starter"):
                    aid = str((a.get("athlete") or {}).get("id") or "")
                    if aid and aid not in ids:
                        ids.append(aid)
        if tid and ids:
            out[tid] = ids
    return out


def _http_date_ns(v):
    try:
        import email.utils
        return int(email.utils.parsedate_to_datetime(v).timestamp() * 1e9) if v else None
    except (TypeError, ValueError):
        return None


def poll_once(gid: str, log: GameLog, fetch_fn=None, root: pathlib.Path | None = None) -> dict:
    """One poll of one game. `fetch_fn(url)` returns a Fetched or a (doc, sent_ns, recv_ns) tuple (tests inject fakes).
    Change detection is client-side (ESPN sends no ETag / Last-Modified, only cache-control max-age 4-10 s): sha256 of the plays array; an unchanged hash costs one
    poll row and no parsing. The poll row is written for EVERY response, including unchanged ones and failures."""
    url = f"{BASE}/summary?event={gid}"
    if fetch_fn is None:
        f = fetch_raw(url, log.validators)
    else:
        f = fetch_fn(url)
        if isinstance(f, tuple):
            doc, sent, recv = f
            f = Fetched(200, {}, json.dumps(doc).encode(), sent, recv)
    row = {"row": "poll", "request_sent_ns": f.sent_ns, "receipt_ns": f.recv_ns, "http_status": f.status, "bytes": len(f.body),
           "http_date_ns": _http_date_ns(f.headers.get("date")), "age_s": f.headers.get("age"), "cache_control": f.headers.get("cache-control")}
    if f.status == 304:
        log.record_poll(row)
        log.prev_poll_ns = f.recv_ns
        return {"new": 0, "next_poll_s": LIVE_POLL_S, "final": False, "receipt_ns": f.recv_ns, "state": None}
    doc = f.json()
    plays_raw = doc.get("plays") or []
    sha = hashlib.sha256(json.dumps(plays_raw, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    comp = ((doc.get("header") or {}).get("competitions") or [{}])[0]
    st = comp.get("status") or {}
    ty = st.get("type") or {}
    row.update({"plays_sha": sha, "n_plays": len(plays_raw), "changed": sha != log.plays_sha, "game_state": ty.get("state"), "period": st.get("period"),
                "display_clock": st.get("displayClock"), "completed": bool(ty.get("completed"))})
    if f.headers.get("etag"):
        log.validators["etag"] = f.headers["etag"]
    if f.headers.get("last-modified"):
        log.validators["last_modified"] = f.headers["last-modified"]
    n = 0
    if sha != log.plays_sha:
        n = log.ingest(parse_plays(doc), f.sent_ns, f.recv_ns)
        log.plays_sha = sha
    else:
        log.prev_poll_ns = f.recv_ns
    row["new_plays"] = n
    new_lu = [{"row": "lineup", "team_id": tid, "starters": ids, "request_sent_ns": f.sent_ns, "receipt_ns": f.recv_ns}
              for tid, ids in parse_starters(doc).items() if tid not in log.lineup_teams]
    if new_lu:                                   # first sight only: later summaries never rewrite a stored lineup
        log._append(log.path, new_lu)
        log.lineup_teams |= {r["team_id"] for r in new_lu}
    row["lineups"] = len(new_lu)
    log.record_poll(row)
    if root is not None and (ty.get("completed") or not (root / f"{gid}.first.json.gz").exists()):
        # one full raw response when we first see the game and one at the final (box score, rosters, starters); never overwritten
        tag = "final" if ty.get("completed") else "first"
        path = root / f"{gid}.{tag}.json.gz"
        if not path.exists():
            path.write_bytes(gzip.compress(f.body))
    last = plays_raw[-1] if plays_raw else {}
    tt = ((last.get("type") or {}).get("text") or "")
    stopped = "TimeOut" in tt or tt == "End Period" or ty.get("name") == "STATUS_HALFTIME"
    return {"new": n, "next_poll_s": STOPPAGE_POLL_S if stopped else LIVE_POLL_S, "final": bool(ty.get("completed")), "receipt_ns": f.recv_ns,
            "state": ty.get("state"), "changed": row["changed"]}


def obs_root() -> pathlib.Path:
    import os
    return pathlib.Path(os.environ.get("NCAAB_LIVE_OBS", pathlib.Path.home() / "MomentoArchive/ncaab/machine/live_obs"))


def observations(path):
    """Replay a game log as registry Observations in receipt order. `received_ns` = the poll's receipt time of the response in which the play FIRST appeared;
    that is the only clock a live adapter may use. Revisions are NOT re-emitted (a forecast made on a play later revised stays reproducible; the revision is auditable
    in the file). `source_event_ns` = provider wallclock of the play (informational, never a decision clock)."""
    bk = str(pathlib.Path(__file__).resolve().parents[1] / "backend")
    if bk not in sys.path:
        sys.path.insert(0, bk)
    from ncaab_machine.registry import Observation
    path = pathlib.Path(path)
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    plays = sorted((r for r in rows if r["row"] == "play"), key=lambda r: (r["receipt_ns"], r["seq"]))
    out = []
    for r in plays:
        tl = str(r["type_text"]).lower()
        kind = "timeout" if "timeout" in tl else ("final" if tl in ("end game", "end of game") else "score_state")
        out.append(Observation(path.name.split(".")[0], r["receipt_ns"], r["period"], r["clock_seconds"], int(r["home_score"] or 0), int(r["away_score"] or 0),
                               r.get("wallclock_ns"), kind, {"type": r["type_text"], "text": r["text"], "team_id": r["team_id"], "athlete_id_1": r["athlete_id_1"], "seq": r["seq"],
                                                             "scoring": r["scoring"], "score_value": r["score_value"], "source": "live_poller", "prev_poll_ns": r["prev_poll_ns"],
                                                             "request_sent_ns": r.get("request_sent_ns"), "play_id": r["play_id"]}))
    return out


def lineups(path) -> list[dict]:
    """Stored starter rows {team_id, starters, request_sent_ns, receipt_ns} in file order (registry kinds have no 'lineup', so they are not emitted as Observations)."""
    return [r for r in (json.loads(x) for x in pathlib.Path(path).read_text().splitlines() if x.strip()) if r.get("row") == "lineup"]


def finished_root(root) -> pathlib.Path:
    """Where finished games are archived (NCAAB_LIVE_OBS_FINISHED, default <root>/../live_obs_finished): readable on demand (API), never scanned by the live loop."""
    env = os.environ.get("NCAAB_LIVE_OBS_FINISHED")
    return pathlib.Path(env) if env else pathlib.Path(root).parent / "live_obs_finished"


def is_final(root, gid: str) -> bool:
    """True when the poller stored the game's final response (`<gid>.final.json.gz`, written after the last plays are appended) or its `<gid>.done` marker."""
    r = pathlib.Path(root)
    return (r / f"{gid}.final.json.gz").exists() or (r / f"{gid}.done").exists() or (finished_root(r) / f"{gid}.jsonl").exists()


def parse_rows(rows: list[dict], gid: str) -> list:
    """Observations from already-parsed `play` rows (same mapping as `observations`)."""
    bk = str(pathlib.Path(__file__).resolve().parents[1] / "backend")
    if bk not in sys.path:
        sys.path.insert(0, bk)
    from ncaab_machine.registry import Observation
    out = []
    for r in rows:
        tl = str(r["type_text"]).lower()
        kind = "timeout" if "timeout" in tl else ("final" if tl in ("end game", "end of game") else "score_state")
        out.append(Observation(gid, r["receipt_ns"], r["period"], r["clock_seconds"], int(r["home_score"] or 0), int(r["away_score"] or 0),
                               r.get("wallclock_ns"), kind, {"type": r["type_text"], "text": r["text"], "team_id": r["team_id"], "athlete_id_1": r["athlete_id_1"], "seq": r["seq"],
                                                             "scoring": r["scoring"], "score_value": r["score_value"], "source": "live_poller", "prev_poll_ns": r["prev_poll_ns"],
                                                             "request_sent_ns": r.get("request_sent_ns"), "play_id": r["play_id"]}))
    return out


def archive_finished(root, older_than_h: float, now: float | None = None) -> list[str]:
    """Move the files of games that are final AND untouched for `older_than_h` hours into finished_root(root) (poller side; one writer). Returns the moved gids.
    A game whose files are still being appended (mtime) is never moved. Off unless the caller asks (NCAAB_ARCHIVE_FINISHED_H > 0)."""
    import shutil
    root = pathlib.Path(root)
    dst = finished_root(root)
    now = now if now is not None else time.time()
    moved = []
    for f in sorted(root.glob("*.final.json.gz")):
        gid = f.name.split(".")[0]
        parts = [p for p in root.glob(f"{gid}.*") if p.is_file()]
        if not parts or any(now - p.stat().st_mtime < older_than_h * 3600 for p in parts):
            continue
        dst.mkdir(parents=True, exist_ok=True)
        for p in parts:
            shutil.move(str(p), str(dst / p.name))
        moved.append(gid)
    return moved


class LiveObsProvider:
    """Drop-in for supervisor.Provider.observations: the live store when the game has a file, else `fallback` (e.g. StrykeDbProvider, reconstructed).
    A game archived by the poller (finished_root) is still readable by `observations` (on demand, e.g. the API) but is never listed for the live loop (`is_final`)."""
    def __init__(self, root: pathlib.Path | None = None, fallback=None):
        self.root, self.fallback = pathlib.Path(root) if root else obs_root(), fallback

    def __getattr__(self, name):                      # everything else (slate, availability, db, final, ...) is the wrapped provider's
        if name in ("root", "fallback") or self.__dict__.get("fallback") is None:
            raise AttributeError(name)
        return getattr(self.fallback, name)

    def _path(self, gid: str):
        f = self.root / f"{gid}.jsonl"
        if f.exists():
            return f
        g = finished_root(self.root) / f"{gid}.jsonl"
        return g if g.exists() else None

    def is_final(self, gid: str) -> bool:
        return is_final(self.root, gid)

    def signature(self, gid: str):
        """(size, mtime_ns) of the game's live file, None when there is none: lets the live loop skip a game whose feed has not changed since the last pass."""
        f = self._path(gid)
        if f is None:
            return None
        st = f.stat()
        return (st.st_size, st.st_mtime_ns)

    def observations(self, gid: str, since_ns: int):
        f = self._path(gid)
        if f is not None:
            return [o for o in observations(f) if o.received_ns > since_ns]
        return self.fallback.observations(gid, since_ns) if self.fallback else []

    def tail(self, gid: str, offset: int):
        """(new observations, new offset): only the COMPLETE lines appended after byte `offset` of the game's file (a half-written last line is left for the next call).
        Incremental reading for the live loop: cost is proportional to what is new, not to the file. None when the game has no file."""
        f = self._path(gid)
        if f is None:
            return None
        with f.open("rb") as fh:
            fh.seek(offset)
            data = fh.read()
        end = data.rfind(b"\n")
        if end < 0:
            return [], offset
        rows = [json.loads(x) for x in data[: end + 1].splitlines() if x.strip()]
        plays = sorted((r for r in rows if r.get("row") == "play"), key=lambda r: (r["receipt_ns"], r["seq"]))
        return parse_rows(plays, gid), offset + end + 1


def _event_dates(now: dt.datetime) -> list[str]:
    """ESPN's scoreboard `dates` is a US-evening day, not UTC: at 03:55Z a game that tipped at 8 pm PT is under the PREVIOUS date. Query yesterday + today (UTC) + tomorrow."""
    return sorted({(now + dt.timedelta(days=k)).strftime("%Y%m%d") for k in (-1, 0, 1)})


def discover(now: dt.datetime | None = None, fetch_fn=fetch_raw) -> dict[str, dict]:
    """gid -> {state, start_ns, completed, name} for D-I games that are live now or tip within PRE_LEAD_S."""
    now = now or dt.datetime.now(dt.timezone.utc)
    out = {}
    for d in _event_dates(now):
        doc = fetch_fn(f"{BASE}/scoreboard?dates={d}&limit=400&groups=50").json()
        for ev in doc.get("events", []):
            ty = ev["status"]["type"]
            start = ts_ns(ev.get("date"))
            soon = ty.get("state") == "pre" and start is not None and 0 <= start - now.timestamp() * 1e9 <= PRE_LEAD_S * 1e9
            if ty.get("state") == "in" or soon or ty.get("completed"):
                out[ev["id"]] = {"state": ty.get("state"), "start_ns": start, "completed": bool(ty.get("completed")), "name": ev.get("shortName")}
    return out


def run_forever(max_games: int | None = None, only: set[str] | None = None, stop_after_s: float | None = None):   # pragma: no cover - network loop
    root = obs_root()
    root.mkdir(parents=True, exist_ok=True)
    logs, due, finishing, last_req, last_disc, t_start = {}, {}, set(), 0.0, 0.0, time.time()
    while stop_after_s is None or time.time() - t_start < stop_after_s:
        now = time.time()
        if now - last_disc >= DISCOVERY_S:
            try:
                for gid, g in discover().items():
                    if only and gid not in only:
                        continue
                    if g["completed"]:
                        if gid in due:
                            due[gid] = now
                            finishing.add(gid)               # one last poll, then dropped
                    elif gid not in due and (max_games is None or len(due) < max_games):
                        due[gid] = 0.0
            except Exception as e:      # noqa: BLE001
                print("discovery failed", repr(e), file=sys.stderr)
            last_disc = now
            try:                                                           # additive, off by default (NCAAB_ARCHIVE_FINISHED_H > 0): finished games leave the scanned directory
                h = float(os.environ.get("NCAAB_ARCHIVE_FINISHED_H", "0"))
                if h > 0:
                    archive_finished(root, h)
            except Exception as e:      # noqa: BLE001
                print("archive_finished failed", repr(e), file=sys.stderr)
        n = max(len(due), 1)
        for gid, t in sorted(due.items(), key=lambda kv: kv[1]):
            if t > now:
                continue
            wait = MIN_GAP_S - (time.time() - last_req)
            if wait > 0:
                time.sleep(wait)
            last_req = time.time()
            log = logs.setdefault(gid, GameLog(root / f"{gid}.jsonl"))
            try:
                r = poll_once(gid, log, root=root)
                gap = PRE_POLL_S if r["state"] == "pre" else r["next_poll_s"]
                due[gid] = time.time() + max(gap, n * MIN_GAP_S)      # a big slate stretches the cadence to stay under the rate ceiling
                if r["final"] or gid in finishing:
                    due.pop(gid, None)
                    finishing.discard(gid)
                    try:                                                  # additive: a tiny done marker, so no reader has to guess that a game is over
                        (root / f"{gid}.done").write_text(str(time.time_ns()))
                    except OSError:
                        pass
            except Exception as e:      # noqa: BLE001
                print("poll failed", gid, repr(e), file=sys.stderr)
                log.record_poll({"row": "poll", "request_sent_ns": time.time_ns(), "receipt_ns": None, "http_status": None, "error": repr(e)[:200]})
                due[gid] = time.time() + 15
        time.sleep(0.2)
