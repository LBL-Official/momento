"""Second-stamped game-state events for H6 (does SwissTony need sports data?).

World Cup  ESPN soccer `fifa.world` summary keyEvents. `wallclock` equals
           kickoff wallclock + match clock (checked on Ecuador-Germany
           2026-06-25: goal at clock 109 s -> 20:01:59 = 20:00:10 + 109 s), so
           it approximates the on-pitch time, not ESPN's publication time.
NFL        ESPN `nfl` summary drives -> plays with `wallclock`.
NBA        NBA liveData play-by-play already archived by research/nba_rotations
           in ~/MomentoArchive/rotations/data/raw/2025-26 (read-only here);
           `timeActual` is the action's logged wall time.

Writes raw responses to data/raw/espn/ and tidy events to
data/normalized/game_events.parquet (league, game_key, ts, kind, ...).

Usage: python src/game_state.py espn-wc | espn-nfl | nba | build
"""
from __future__ import annotations

import datetime as dt
import gzip
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM, RAW, RawWriter, get, iter_raw  # noqa: E402

ESPN = "https://site.api.espn.com/apis/site/v2/sports"
NBA_RAW = Path.home() / "MomentoArchive" / "rotations" / "data" / "raw" / "2025-26"
LEAGUES = {"espn-wc": ("soccer/fifa.world", dt.date(2026, 6, 10), dt.date(2026, 7, 20)),
           "espn-nfl": ("football/nfl", dt.date(2025, 9, 1), dt.date(2026, 2, 12))}


def fetch_espn(which: str) -> None:
    path, d0, d1 = LEAGUES[which]
    out = RAW / "espn" / f"{which}.jsonl.gz"
    if out.exists():
        print("exists", out)
        return
    w = RawWriter(out)
    events = {}
    d = d0
    while d <= d1:
        status, final, body = get(f"{ESPN}/{path}/scoreboard", {"dates": d.strftime("%Y%m%d"), "limit": 200})
        w.write(final, status, body, kind="scoreboard", date=d.isoformat())
        if status == 200:
            for e in json.loads(body).get("events", []):
                events[e["id"]] = e["date"]
        d += dt.timedelta(days=1)
    print(f"{which}: {len(events)} events", flush=True)

    def one(eid):
        return eid, get(f"{ESPN}/{path}/summary", {"event": eid})

    with ThreadPoolExecutor(6) as ex:
        for eid, (status, final, body) in ex.map(one, sorted(events)):
            w.write(final, status, body, kind="summary", event_id=eid)
    w.close()


def _iso(s: str) -> int:
    return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def espn_events(which: str):
    league = {"espn-wc": "WORLD_CUP", "espn-nfl": "NFL"}[which]
    for rec in iter_raw(RAW / "espn" / f"{which}.jsonl.gz"):
        if rec.get("kind") != "summary" or rec["status"] != 200:
            continue
        d = json.loads(rec["body"])
        comp = d["header"]["competitions"][0]
        teams = {c["homeAway"]: c["team"] for c in comp["competitors"]}
        base = {"league": league, "espn_id": rec["event_id"], "start": comp["date"],
                "home": teams["home"]["displayName"], "away": teams["away"]["displayName"],
                "home_abbr": teams["home"].get("abbreviation"), "away_abbr": teams["away"].get("abbreviation")}
        if which == "espn-wc":
            for k in d.get("keyEvents", []):
                if not k.get("wallclock"):
                    continue
                yield {**base, "ts": _iso(k["wallclock"]), "kind": k["type"].get("type"),
                       "clock": k.get("clock", {}).get("value"), "period": k.get("period", {}).get("number"),
                       "scoring": bool(k.get("scoringPlay")), "team": (k.get("team") or {}).get("displayName"),
                       "home_score": None, "away_score": None, "text": (k.get("text") or "")[:200]}
        else:
            for drv in (d.get("drives") or {}).get("previous", []):
                for p in drv.get("plays", []):
                    if not p.get("wallclock"):
                        continue
                    yield {**base, "ts": _iso(p["wallclock"]), "kind": (p.get("type") or {}).get("text"),
                           "clock": (p.get("clock") or {}).get("displayValue"),
                           "period": (p.get("period") or {}).get("number"), "scoring": bool(p.get("scoringPlay")),
                           "team": ((drv.get("team") or {}).get("displayName")),
                           "home_score": p.get("homeScore"), "away_score": p.get("awayScore"),
                           "text": (p.get("text") or "")[:200]}


def nba_events():
    for f in sorted(NBA_RAW.glob("*_box.json.gz")):
        gid = f.name.split("_")[0]
        box = json.load(gzip.open(f))
        pbp_f = NBA_RAW / f"{gid}_pbp.json.gz"
        if not pbp_f.exists():
            continue
        base = {"league": "NBA", "espn_id": gid, "start": box["gameTimeUTC"],
                "home": box["homeTeam"]["teamTricode"], "away": box["awayTeam"]["teamTricode"],
                "home_abbr": box["homeTeam"]["teamTricode"], "away_abbr": box["awayTeam"]["teamTricode"]}
        last = (0, 0)
        for a in json.load(gzip.open(pbp_f)):
            if not a.get("timeActual"):
                continue
            sc = (int(a.get("scoreHome") or 0), int(a.get("scoreAway") or 0))
            scoring = sc != last and a.get("actionType") in ("2pt", "3pt", "freethrow")
            last = sc
            yield {**base, "ts": _iso(a["timeActual"]), "kind": a.get("actionType"), "clock": a.get("clock"),
                   "period": a.get("period"), "scoring": scoring, "team": a.get("teamTricode"),
                   "home_score": sc[0], "away_score": sc[1], "text": (a.get("description") or "")[:200]}


def build_game_map() -> None:
    """Polymarket game_key -> ESPN event id / NBA gameId, matched on exact UTC start + team names."""
    import difflib

    import duckdb
    import pyarrow as pa
    import pyarrow.parquet as pq
    con = duckdb.connect()
    pm = con.execute(f"""select game_key, any_value(league), any_value(event_start), any_value(home), any_value(away)
                         from read_parquet('{NORM / 'markets.parquet'}') where market_type='moneyline'
                         group by 1""").fetchall()
    ge = con.execute(f"""select distinct league, espn_id, start, home, away from read_parquet('{NORM / 'game_events.parquet'}')""").fetchall()
    nick = {}
    for f in NBA_RAW.glob("*_box.json.gz"):
        b = json.load(gzip.open(f))
        for side in ("homeTeam", "awayTeam"):
            nick[b[side]["teamName"].lower()] = b[side]["teamTricode"]
    by_start = {}
    for lg, eid, start, home, away in ge:
        by_start.setdefault((lg, _iso(start.replace("Z", ":00Z") if len(start) == 17 else start)), []).append(
            (eid, home, away))
    rows = []
    for gk, lg, start, home, away in pm:
        if not start:
            continue
        cands = by_start.get((lg, _iso(start)), [])
        if not cands:  # start moved (knockout reschedule, preseason listing): accept +-3 h, best name match
            t0 = _iso(start)
            cands = [c for (l2, t2), cs in by_start.items() if l2 == lg and abs(t2 - t0) <= 3 * 3600 for c in cs]
        if lg == "NBA":
            h, a = nick.get((home or "").lower()), nick.get((away or "").lower())
            hit = [c for c in cands if {c[1], c[2]} == {h, a}]
        else:
            def sim(c):
                return max(difflib.SequenceMatcher(None, (home or "").lower(), c[1].lower()).ratio(),
                           difflib.SequenceMatcher(None, (away or "").lower(), c[2].lower()).ratio())
            hit = sorted(cands, key=sim, reverse=True)[:1] if cands else []
            hit = [c for c in hit if sim(c) >= 0.6]
        rows.append({"game_key": gk, "league": lg, "start": start, "pm_home": home, "pm_away": away,
                     "espn_id": hit[0][0] if hit else None, "src_home": hit[0][1] if hit else None,
                     "src_away": hit[0][2] if hit else None})
    pq.write_table(pa.Table.from_pylist(rows), NORM / "game_map.parquet")
    print(con.sql(f"""select league, count(*), count(espn_id) from read_parquet('{NORM / 'game_map.parquet'}') group by 1"""))


def build() -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq
    rows = []
    for which in LEAGUES:
        if (RAW / "espn" / f"{which}.jsonl.gz").exists():
            rows += list(espn_events(which))
    rows += list(nba_events())
    for r in rows:
        for k in ("clock", "home_score", "away_score", "period"):
            r[k] = None if r[k] is None else str(r[k])
    t = pa.Table.from_pylist(rows)
    pq.write_table(t, NORM / "game_events.parquet", compression="zstd")
    print(f"game_events: {t.num_rows:,} rows")


if __name__ == "__main__":
    arg = sys.argv[1]
    if arg in LEAGUES:
        fetch_espn(arg)
    elif arg == "build":
        build()
        build_game_map()
    elif arg == "map":
        build_game_map()
