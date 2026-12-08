"""Collector + overlay health (read-only). `python -m ncaab.injuries.health [--db P] [--overlay P]` exit 0 = healthy; also used by /api/injuries/health.
Checks: store exists; Covers fetched OK < 15 min ago and parsed >= 20 items last time; Bluesky OK < 5 min; roster cache < 36 h; unmapped listing share < 25%;
fetch error share (last 50) < 30%; overlay heartbeat fresh (< 15 min) and installed (when an overlay file is given)."""
from __future__ import annotations
import argparse
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

NS = 1e9


def report(db: str | None = None, overlay: str | None = None) -> dict:
    db = db or os.environ.get("NCAAB_INJURY_DB")
    overlay = overlay or (str(Path(os.environ["NCAAB_MACHINE_DATA"]) / "injury_overlay.json") if os.environ.get("NCAAB_MACHINE_DATA") else None)
    checks, now = [], time.time()
    def add(name, ok, info=""):
        checks.append({"check": name, "ok": bool(ok), "info": info})
    if not db or not Path(db).exists():
        add("store exists", False, str(db))
        return {"healthy": False, "checks": checks}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=20)
    con.row_factory = sqlite3.Row
    def last_ok(src, like=None):
        q = "SELECT fetch_ts_ns, n_items, error, http_status FROM fetches WHERE source=? AND error IS NULL AND http_status IN (200,304)" + (" AND url NOT LIKE 'wayback:%' AND url!='backfill'" if True else "") + " ORDER BY id DESC LIMIT 1"
        return con.execute(q, [src]).fetchone()
    c = last_ok("covers")
    add("covers fetched < 15 min", c and now - c["fetch_ts_ns"] / NS < 900, f"age_s={None if not c else round(now - c['fetch_ts_ns'] / NS)}")
    cp = con.execute("SELECT n_items FROM fetches WHERE source='covers' AND http_status=200 AND error IS NULL AND url NOT LIKE 'wayback:%' ORDER BY id DESC LIMIT 1").fetchone()
    add("covers last page parsed >= 20 listings", cp and cp[0] >= 20, f"items={None if not cp else cp[0]}")
    b = last_ok("rotowire_bsky")
    add("bluesky fetched < 5 min", b and now - b["fetch_ts_ns"] / NS < 300, f"age_s={None if not b else round(now - b['fetch_ts_ns'] / NS)}")
    r = con.execute("SELECT MAX(fetched_ns) m, COUNT(*) n FROM athletes").fetchone()
    add("roster cache < 36 h and non-empty", r["m"] and r["n"] > 4000 and now - r["m"] / NS < 36 * 3600, f"athletes={r['n']} age_h={None if not r['m'] else round((now - r['m'] / NS) / 3600, 1)}")
    u = con.execute("SELECT COUNT(*) n, SUM(athlete_id IS NULL) u FROM revisions WHERE backfill=0").fetchone()
    share = (u["u"] or 0) / u["n"] if u["n"] else 0.0
    add("unmapped live listing share < 25%", share < 0.25, f"{u['u'] or 0}/{u['n']}")
    e = con.execute("SELECT COUNT(*) n, SUM(error IS NOT NULL) e FROM (SELECT error FROM fetches WHERE url NOT LIKE 'wayback:%' ORDER BY id DESC LIMIT 50)").fetchone()
    add("fetch errors < 30% (last 50)", (e["e"] or 0) < 0.3 * max(e["n"], 1), f"{e['e'] or 0}/{e['n']}")
    if overlay:
        p = Path(overlay)
        if not p.exists():
            add("overlay heartbeat file", False, f"{p} missing (runtime not started with ncaab.injuries.runtime_main?)")
        else:
            d = json.loads(p.read_text())
            hb = d.get("heartbeat_utc")
            import datetime as dt
            age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(hb)).total_seconds() if hb else 1e9
            add("overlay installed", d.get("installed"), str(d.get("error")))
            add("overlay heartbeat < 15 min", age < 900, f"age_s={round(age)} calls={d.get('calls')} last_listings={d.get('listings_last')}")
    return {"healthy": all(x["ok"] for x in checks), "checks": checks, "n_revisions": con.execute("SELECT COUNT(*) FROM revisions").fetchone()[0]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db")
    ap.add_argument("--overlay")
    a = ap.parse_args(argv)
    rep = report(a.db, a.overlay)
    for c in rep["checks"]:
        print(("OK   " if c["ok"] else "FAIL ") + c["check"], c["info"])
    return 0 if rep["healthy"] else 1


if __name__ == "__main__":
    sys.exit(main())
