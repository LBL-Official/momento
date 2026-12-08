#!/usr/bin/env python3
"""Export the PRECOMPUTED default Advanced Stats payload of every rotation player (and the player index) as static JSON for the
public STRYKE site (read-only page, filters disabled). Reads the local STRYKE-NCAAB API only (GET /api/features/player/<pid>,
cache hits); writes under --out; syncing to the public bucket is a separate, approved step (see README.md).
Kalshi-derived data is not in these payloads. usage:  publish_advanced.py --out /var/lib/momento/ncaab/publish [--api http://127.0.0.1:3011]
"""
import argparse, gzip, json, os, sys, urllib.request

def get(api, path):
    with urllib.request.urlopen(api + path, timeout=120) as r:
        return json.loads(r.read())

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--out", required=True); ap.add_argument("--api", default="http://127.0.0.1:3011")
    ap.add_argument("--season", default="2026-27"); ap.add_argument("--min-games", type=int, default=5)
    a = ap.parse_args()
    players = get(a.api, f"/api/players?season={a.season}&min_games={a.min_games}&limit=2000")
    os.makedirs(os.path.join(a.out, "players"), exist_ok=True)
    keep = []
    for p in players:
        d = get(a.api, f"/api/features/player/{p['pid']}?season={a.season}&stype=regular")
        if d.get("unsupported"):
            continue
        d.pop("cache", None)
        tmp = os.path.join(a.out, "players", f"{p['pid']}.json.tmp")
        with gzip.open(tmp, "wt", compresslevel=6) as f:
            json.dump(d, f, separators=(",", ":"))
        os.replace(tmp, os.path.join(a.out, "players", f"{p['pid']}.json.gz"))
        keep.append(p)
    with open(os.path.join(a.out, "index.json"), "w") as f:
        json.dump({"season": a.season, "players": keep, "teams": get(a.api, f"/api/teams/list?season={a.season}"),
                   "coverage": get(a.api, f"/api/features/coverage?season={a.season}")}, f, separators=(",", ":"))
    print(f"published {len(keep)} players to {a.out}")

if __name__ == "__main__":
    sys.exit(main())
