"""CLI / daemon.  python -m ncaab.injuries.run <cmd>   (run from the repo root: `ncaab/injuries/bin/injuries`)
  roster            refresh ESPN rosters (id spine + canary)          [daily]
  poll              one poll of covers + rotowire_bsky
  daemon            loop: covers every 300 s (ETag), bsky every 60 s, roster daily
  backfill-bsky     page the RotoWire CBB Bluesky feed back to 2026-11-01 (publish-time PIT proxy)
  backfill-wayback  ingest Wayback Machine snapshots of the Covers page (capture-time PIT proxy) from a directory of <YYYYmmddHHMMSS>.html
  status            counts, freshness, lag
GET-only; ~0.01 req/s on Covers (one 120 KB gzip page / 5 min), 1/min on Bluesky; roster walk 0.5 s gap once a day."""
from __future__ import annotations
import argparse
import gzip
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import store
from .sources import covers, espn, rotowire_bsky


def _res(con):
    r = espn.resolver(con)
    if not r.by_team:
        print("no roster cache: running roster refresh first", file=sys.stderr)
        espn.refresh(con)
        r = espn.resolver(con)
    return r


def poll_covers(con, res, state: dict) -> dict:
    t = store.now_ns()
    try:
        code, body, etag = covers.fetch(state.get("covers_etag"))
    except Exception as e:
        store.log_fetch(con, "covers", covers.URL, t, 0, 0, None, None, 0, repr(e))
        return {"error": repr(e)}
    if code == 304:
        store.log_fetch(con, "covers", covers.URL, t, 304, 0, etag, None, 0)
        return {"not_modified": True}
    # guard: a page that parses to 0 items (layout change / bot wall) must NOT clear every listing
    items = covers.parse(body.decode("utf-8", "replace"))
    fid = store.log_fetch(con, "covers", covers.URL, t, code, len(body), etag, body, len(items))
    if len(items) < 20:
        return {"error": f"suspicious parse: {len(items)} items; not diffing", "fetch_id": fid}
    state["covers_etag"] = etag
    return covers.ingest(con, res, body, t, fid)


def poll_bsky(con, res) -> dict:
    out = {}
    for a in rotowire_bsky.ACCOUNTS:
        t = store.now_ns()
        try:
            body, d = rotowire_bsky.feed(a, 50)
        except Exception as e:
            store.log_fetch(con, "rotowire_bsky", a, t, 0, 0, None, None, 0, repr(e))
            out[a] = {"error": repr(e)}
            continue
        fid = store.log_fetch(con, "rotowire_bsky", a, t, 200, len(body), None, body, len(d.get("feed", [])))
        out[a] = rotowire_bsky.ingest(con, res, d, t, fid)
    return out


def backfill_bsky(con, res, stop="2026-11-01", maxp=40) -> dict:
    cur, tot, pages = None, 0, 0
    while pages < maxp:
        t = store.now_ns()
        body, d = rotowire_bsky.feed(rotowire_bsky.ACCOUNTS[0], 100, cur)
        fid = store.log_fetch(con, "rotowire_bsky", "backfill", t, 200, len(body), None, body, len(d.get("feed", [])))
        r = rotowire_bsky.ingest(con, res, d, t, fid, backfill=1)
        tot += r["new_revisions"]
        pages += 1
        feeds = d.get("feed", [])
        cur = d.get("cursor")
        if not cur or not feeds or feeds[-1]["post"]["record"]["createdAt"] < stop:
            break
        time.sleep(0.6)
    return dict(pages=pages, new=tot)


def backfill_wayback(con, res, d: Path) -> list:
    out = []
    for f in sorted(d.glob("*.html")):
        ts = f.stem[-14:]
        raw = f.read_bytes()
        body = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
        cap = int(datetime.strptime(ts, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).timestamp() * 1e9)
        fid = store.log_fetch(con, "covers", f"wayback:{ts}", cap, 200, len(body), None, body, len(covers.parse(body.decode('utf-8', 'replace'))))
        out.append((ts, covers.ingest(con, res, body, cap, fid, backfill=1, receive_ts_ns=cap)))
    return out


def status(con) -> dict:
    d = {}
    for r in con.execute("SELECT source, COUNT(*) n, MAX(receive_ts_ns) last, SUM(athlete_id IS NULL) unmapped FROM revisions GROUP BY source"):
        d[r["source"]] = dict(revisions=r["n"], unmapped=r["unmapped"], last_receive=datetime.fromtimestamp(r["last"] / 1e9, timezone.utc).isoformat() if r["last"] else None)
    for r in con.execute("SELECT source, COUNT(*) n, SUM(error IS NOT NULL) errs, MAX(fetch_ts_ns) last FROM fetches GROUP BY source"):
        d.setdefault(r["source"], {}).update(fetches=r["n"], fetch_errors=r["errs"], last_fetch=datetime.fromtimestamp(r["last"] / 1e9, timezone.utc).isoformat())
    d["athletes_cached"] = con.execute("SELECT COUNT(*) FROM athletes").fetchone()[0]
    return d


def daemon(con, cov_s=300, bsky_s=60, roster_s=86400):
    res, state, t_cov, t_bsky, t_ros = _res(con), {}, 0.0, 0.0, time.time()
    while True:
        now = time.time()
        try:
            if now - t_ros >= roster_s:
                espn.refresh(con)
                res, t_ros = espn.resolver(con), now
            if now - t_cov >= cov_s:
                print("covers", poll_covers(con, res, state), flush=True)
                t_cov = now
            if now - t_bsky >= bsky_s:
                print("bsky", poll_bsky(con, res), flush=True)
                t_bsky = now
        except Exception as e:                       # never die; the poll functions already log fetch errors
            print("loop error", repr(e), flush=True)
        time.sleep(5)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="injuries")
    ap.add_argument("cmd", choices=["roster", "poll", "daemon", "backfill-bsky", "backfill-wayback", "status"])
    ap.add_argument("--db")
    ap.add_argument("--dir")
    a = ap.parse_args(argv)
    con = store.connect(a.db)
    if a.cmd == "roster":
        print(espn.refresh(con))
    elif a.cmd == "poll":
        res = _res(con)
        print("covers", poll_covers(con, res, {}))
        print("bsky", poll_bsky(con, res))
    elif a.cmd == "daemon":
        daemon(con)
    elif a.cmd == "backfill-bsky":
        print(backfill_bsky(con, _res(con)))
    elif a.cmd == "backfill-wayback":
        for r in backfill_wayback(con, _res(con), Path(a.dir)):
            print(r)
    else:
        print(json.dumps(status(con), indent=1))


if __name__ == "__main__":
    main()
