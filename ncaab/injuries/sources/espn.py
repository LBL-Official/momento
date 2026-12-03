"""ESPN men's college basketball: team list + rosters (the id spine) and a CANARY for roster `injuries` / athlete `status`.
Measured 2026-12-03: all 365 rosters, 5,577 athletes, status 'Active', injuries [] (the /injuries feed is also empty). If ESPN ever populates
them they are stored as source 'espn_roster' revisions; until then this source only maintains the name -> id resolver."""
from __future__ import annotations
import json
import time
import urllib.request

from .. import store
from ..names import Resolver

SOURCE = "espn_roster"
BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball"
UA = "Mozilla/5.0 (compatible; momento-research; polite)"


def get(url: str):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=30) as r:
        return r.read()


def refresh(con, gap_s: float = 0.5, log=print) -> dict:
    """Walk all teams' rosters (~3 min at 0.5 s gap; run daily). Replaces the athletes cache; canary revisions for any injury/status."""
    teams = json.loads(get(f"{BASE}/teams?limit=500"))["sports"][0]["leagues"][0]["teams"]
    tmap = {t["team"]["id"]: t["team"]["displayName"] for t in teams}
    con.executemany("INSERT OR REPLACE INTO teams VALUES(?,?)", tmap.items())
    n_ath = n_inj = errs = 0
    fts = store.now_ns()
    rows = []
    for tid in tmap:
        try:
            body = get(f"{BASE}/teams/{tid}/roster")
            d = json.loads(body)
        except Exception as e:
            errs += 1
            log(f"roster {tid}: {e}")
            continue
        for a in d.get("athletes", []):
            rows.append((tid, str(a["id"]), a.get("fullName") or a.get("displayName"), fts))
            n_ath += 1
            st = (a.get("status") or {}).get("type", "active")
            if a.get("injuries") or st != "active":
                n_inj += 1
                txt = json.dumps(a.get("injuries") or a.get("status"), sort_keys=True)
                store.add_revision(con, source=SOURCE, skey=f"{tid}:{a['id']}", athlete_id=str(a["id"]), team_id=tid, name=a.get("fullName"), status="UNKNOWN", detail=st, text=txt,
                                   receive_ts_ns=store.now_ns())
        time.sleep(gap_s)
    if rows and errs < 20:
        con.execute("DELETE FROM athletes")
        con.executemany("INSERT OR REPLACE INTO athletes VALUES(?,?,?,?)", rows)
    store.log_fetch(con, SOURCE, f"{BASE}/teams/*/roster", fts, 200, 0, None, None, n_ath, None if not errs else f"{errs} roster errors")
    con.commit()
    return dict(teams=len(tmap), athletes=n_ath, canary_hits=n_inj, errors=errs)


def resolver(con) -> Resolver:
    teams = {r["team_id"]: r["display_name"] for r in con.execute("SELECT * FROM teams")}
    ath = [(r["team_id"], r["athlete_id"], r["full_name"]) for r in con.execute("SELECT * FROM athletes")]
    return Resolver(teams, ath)
