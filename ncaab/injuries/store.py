"""SQLite store (stdlib, WAL). Append-only: every fetch is logged; every CHANGED listing revision is kept forever; nothing is updated in place.

Tables
  fetches(id, source, url, fetch_ts_ns, http_status, bytes, etag, sha256, n_items, error)
  revisions(id, source, skey, athlete_id, team_id, name, team_text, status, detail, text, link, publish_ts_ns, receive_ts_ns,
            fetch_id, backfill, rev_hash)     -- UNIQUE(source, skey, rev_hash)
  teams(team_id, display_name) / athletes(team_id, athlete_id, full_name, fetched_ns)
Point in time: receive_ts_ns = when WE first fetched the revision (live). Backfilled rows (backfill=1) carry the source's publish time (Bluesky
createdAt) or the Wayback capture time (Covers) in receive_ts_ns: a PIT-honest proxy for the live receipt (live lag is measured by the daemon).
"""
from __future__ import annotations
import hashlib
import json
import sqlite3
import time
from pathlib import Path

DEFAULT_DB = Path.home() / "MomentoArchive" / "ncaab" / "injuries" / "injuries.sqlite"
SCHEMA = """
CREATE TABLE IF NOT EXISTS fetches(id INTEGER PRIMARY KEY, source TEXT, url TEXT, fetch_ts_ns INTEGER, http_status INTEGER, bytes INTEGER, etag TEXT, sha256 TEXT, n_items INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS revisions(id INTEGER PRIMARY KEY, source TEXT NOT NULL, skey TEXT NOT NULL, athlete_id TEXT, team_id TEXT, name TEXT, team_text TEXT,
  status TEXT NOT NULL, detail TEXT, text TEXT, link TEXT, publish_ts_ns INTEGER, receive_ts_ns INTEGER NOT NULL, fetch_id INTEGER, backfill INTEGER DEFAULT 0,
  rev_hash TEXT NOT NULL, UNIQUE(source, skey, rev_hash));
CREATE INDEX IF NOT EXISTS rev_ath ON revisions(athlete_id, receive_ts_ns);
CREATE INDEX IF NOT EXISTS rev_src ON revisions(source, skey, receive_ts_ns);
CREATE TABLE IF NOT EXISTS teams(team_id TEXT PRIMARY KEY, display_name TEXT);
CREATE TABLE IF NOT EXISTS athletes(team_id TEXT, athlete_id TEXT, full_name TEXT, fetched_ns INTEGER, PRIMARY KEY(team_id, athlete_id));
"""


def now_ns() -> int:
    return time.time_ns()


def connect(path: str | Path | None = None, read_only: bool = False) -> sqlite3.Connection:
    p = Path(path or DEFAULT_DB)
    if read_only:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    else:
        p.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(p)
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
    con.row_factory = sqlite3.Row
    return con


def log_fetch(con, source, url, fetch_ts_ns, http_status, nbytes, etag, body: bytes | None, n_items, error=None) -> int:
    cur = con.execute("INSERT INTO fetches(source,url,fetch_ts_ns,http_status,bytes,etag,sha256,n_items,error) VALUES(?,?,?,?,?,?,?,?,?)",
                      (source, url, fetch_ts_ns, http_status, nbytes, etag, hashlib.sha256(body).hexdigest() if body else None, n_items, error))
    con.commit()
    return cur.lastrowid


def rev_hash(status: str, detail: str, text: str) -> str:
    return hashlib.sha1(json.dumps([status, detail or "", text or ""]).encode()).hexdigest()[:16]


def add_revision(con, *, source, skey, status, receive_ts_ns, athlete_id=None, team_id=None, name=None, team_text=None, detail=None, text=None, link=None,
                 publish_ts_ns=None, fetch_id=None, backfill=0) -> bool:
    """Insert unless an identical (source, skey, status, detail, text) revision exists. Returns True if new."""
    h = rev_hash(status, detail, text)
    cur = con.execute("INSERT OR IGNORE INTO revisions(source,skey,athlete_id,team_id,name,team_text,status,detail,text,link,publish_ts_ns,receive_ts_ns,fetch_id,backfill,rev_hash)"
                      " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (source, skey, athlete_id, team_id, name, team_text, status, detail, text, link, publish_ts_ns, receive_ts_ns, fetch_id, backfill, h))
    return cur.rowcount == 1


def latest_by_key(con, source: str) -> dict[str, sqlite3.Row]:
    """Newest revision per skey for a STATE source (Covers): used to diff and to emit CLEARED."""
    rows = con.execute("SELECT r.* FROM revisions r JOIN (SELECT skey, MAX(id) mid FROM revisions WHERE source=? GROUP BY skey) m ON r.id=m.mid", (source,)).fetchall()
    return {r["skey"]: r for r in rows}


def status_asof(con, athlete_id: str, asof_ns: int, max_age_h: float = 72.0):
    """READER used by ncaab.machine.availability.signals: the newest revision for the athlete received STRICTLY BEFORE asof_ns (PIT; pass tip time).
    Event sources (rotowire_bsky) expire after max_age_h; state sources (covers) stand until a CLEARED revision. CLEARED -> None."""
    rows = con.execute("SELECT * FROM revisions WHERE athlete_id=? AND receive_ts_ns<? ORDER BY receive_ts_ns DESC, id DESC", (athlete_id, asof_ns)).fetchall()
    for r in rows:
        if r["source"] == "covers" and r["status"] == "CLEARED":
            # a state source cleared it: older covers rows are void; newer/older event rows below may still apply
            continue
        if r["source"] != "covers" and (asof_ns - r["receive_ts_ns"]) > max_age_h * 3.6e12:
            continue
        if r["source"] == "covers":
            # covers stands only if no later covers CLEARED for the same skey
            later = con.execute("SELECT 1 FROM revisions WHERE source='covers' AND skey=? AND id>? AND status='CLEARED' AND receive_ts_ns<?", (r["skey"], r["id"], asof_ns)).fetchone()
            if later:
                continue
        return r
    return None
