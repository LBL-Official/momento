#!/usr/bin/env python3
"""Fetch final 2026-27 regular-season results from the public ESPN scoreboard for dates the STRYKE duckdb copy lacks, into a SIDECAR json
(~/MomentoArchive/stryke-local-2026-11-30/results_sidecar.json). Never modifies the duckdb. gid/team codes mapped through schedule_v2.json (tip UTC +- 90 min, home+away tricodes).
Usage: python3 bin/stack_winner_sidecar.py YYYYMMDD [YYYYMMDD ...]   (ESPN scoreboard dates, US-Eastern day; pass day before..today UTC)"""
import json, os, sys, time, urllib.request, datetime as dt
D = os.path.expanduser("~/MomentoArchive/stryke-local-2026-11-30")
ABBR = {"SA": "SAS", "UTAH": "UTA", "NY": "NYK", "NO": "NOP", "GS": "GSW", "WSH": "WAS"}
URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates="


def main(dates):
    sched = {}
    for gd in json.load(open(os.path.join(D, "schedule_v2.json"))).get("gameDates", []):
        for x in gd["games"]:
            if x["gameId"].startswith("00226"):
                sched[(x["homeTeam"]["teamTricode"], x["awayTeam"]["teamTricode"])] = sched.get((x["homeTeam"]["teamTricode"], x["awayTeam"]["teamTricode"]), []) + [(x["gameId"], x["gameDateTimeUTC"])]
    games, unmapped = {}, []
    for d in dates:
        j = json.load(urllib.request.urlopen(URL + d, timeout=30))
        for e in j.get("events", []):
            c = e["competitions"][0]; st = c["status"]["type"]
            if not st.get("completed") or st.get("name") != "STATUS_FINAL" or e.get("season", {}).get("slug") != "regular-season":
                continue
            t = {x["homeAway"]: x for x in c["competitors"]}
            h, a = (ABBR.get(t[k]["team"]["abbreviation"], t[k]["team"]["abbreviation"]) for k in ("home", "away"))
            tip = dt.datetime.fromisoformat(e["date"].replace("Z", "+00:00"))
            m = [g for g in sched.get((h, a), []) if abs((dt.datetime.fromisoformat(g[1].replace("Z", "+00:00")) - tip).total_seconds()) < 5400]
            if len(m) != 1:
                unmapped.append([d, h, a, e["date"]]); continue
            games[m[0][0]] = {"gid": m[0][0], "espn_id": e["id"], "espn_date": d, "tip_utc": m[0][1], "home": h, "away": a, "home_pts": int(t["home"]["score"]), "away_pts": int(t["away"]["score"]), "status": st["name"]}
    out = {"source": "ESPN site.api scoreboard (public), final regular-season games only", "url_template": URL + "YYYYMMDD", "fetched_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "espn_dates": list(dates), "unmapped": unmapped, "n_games": len(games), "games": dict(sorted(games.items()))}
    p = os.path.join(D, "results_sidecar.json"); json.dump(out, open(p + ".tmp", "w"), indent=1); os.replace(p + ".tmp", p)
    print(len(games), "games; unmapped", unmapped)


if __name__ == "__main__":
    main(sys.argv[1:])
