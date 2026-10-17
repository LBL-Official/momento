"""NBA-native optional enrichment research (pre-MACHINE mandate section 18). Probes whether the public NBA Stats
endpoints for aggregated player-tracking and hustle statistics are reachable from this machine. One plain GET per
endpoint with a short timeout and an honest client identification; no header spoofing, no retries beyond one, no
proxying, no scraping of other sites. Results are recorded as evidence; nothing here becomes a dependency.

If an endpoint answers, the report lists its fields and season parameter; it is still only an OPTIONAL enrichment:
tracking aggregates are season / game totals (not optical event data) and a game's own totals are never a Q1-ending
feature for that game (cutoff semantics: only completed earlier games)."""
from __future__ import annotations

import datetime as dt
import json
import time
import urllib.error
import urllib.request

from .. import config

OUT = config.STATE / "readiness"
ENDPOINTS = {
    "tracking_touches": "https://stats.nba.com/stats/leaguedashptstats?PtMeasureType=Possessions&PlayerOrTeam=Player&Season=2025-26&SeasonType=Regular%20Season&PerMode=PerGame&LeagueID=00",
    "tracking_drives": "https://stats.nba.com/stats/leaguedashptstats?PtMeasureType=Drives&PlayerOrTeam=Player&Season=2025-26&SeasonType=Regular%20Season&PerMode=PerGame&LeagueID=00",
    "tracking_catch_shoot": "https://stats.nba.com/stats/leaguedashptstats?PtMeasureType=CatchShoot&PlayerOrTeam=Player&Season=2025-26&SeasonType=Regular%20Season&PerMode=PerGame&LeagueID=00",
    "tracking_rebounding": "https://stats.nba.com/stats/leaguedashptstats?PtMeasureType=Rebounding&PlayerOrTeam=Player&Season=2025-26&SeasonType=Regular%20Season&PerMode=PerGame&LeagueID=00",
    "hustle": "https://stats.nba.com/stats/leaguehustlestatsplayer?Season=2025-26&SeasonType=Regular%20Season&PerMode=PerGame&LeagueID=00",
    "box_tracking_game": "https://stats.nba.com/stats/boxscoreplayertrackv3?GameID=0022500500",
}


def probe(timeout: float = 8.0) -> dict:
    res = {"version": "enrichment-probe-1.0.0", "probed_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "endpoints": {},
           "client": "plain urllib GET, User-Agent 'STRYKE-research-probe', Accept application/json; no browser impersonation"}
    for name, url in ENDPOINTS.items():
        t0 = time.time()
        req = urllib.request.Request(url, headers={"User-Agent": "STRYKE-research-probe", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read(200000)
                rec = {"status": r.status, "bytes": len(body), "seconds": round(time.time() - t0, 2)}
                try:
                    d = json.loads(body)
                    rs = (d.get("resultSets") or [d.get("resultSet") or {}])
                    rec["fields"] = (rs[0] or {}).get("headers", [])[:40] if rs else None
                except ValueError:
                    rec["fields"] = None
        except urllib.error.HTTPError as e:
            rec = {"status": e.code, "error": "HTTP error", "seconds": round(time.time() - t0, 2)}
        except Exception as e:  # noqa: BLE001
            rec = {"status": None, "error": f"{type(e).__name__}: {str(e)[:120]}", "seconds": round(time.time() - t0, 2)}
        res["endpoints"][name] = {"url": url, **rec}
    ok = [k for k, v in res["endpoints"].items() if v.get("status") == 200]
    res["verdict"] = ("accessible: " + ", ".join(ok)) if ok else "NOT ACCESSIBLE from this machine (timeouts / refusals) — optional enrichment unavailable; the core play-by-play system does not depend on it"
    res["historical_cutoff_semantics"] = "season / game aggregates: usable only as priors from completed earlier games; a game's own tracking totals are post-game information"
    res["incremental_value"] = "not evaluable without access" if not ok else "pending: requires a backfill and a chronological ablation before any model may use it"
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "enrichment_probe.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def latest() -> dict | None:
    p = OUT / "enrichment_probe.json"
    return json.loads(p.read_text()) if p.exists() else None
