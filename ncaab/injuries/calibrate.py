"""Coverage + calibration of listings against 2026-27 participation (ground truth = box-score minutes in STRYKE-NCAAB `player_game`).

Needs duckdb (analysis only; the daemon is stdlib):  uv run --python 3.12 --with duckdb python -m ncaab.injuries.calibrate --pg PG.parquet --out OUT.json
`pg.parquet` = player_game joined to games (season 2026-27, completed): game_id, team_id, athlete_id, minutes, did_not_play, date_utc.
Rules: a player PLAYED if minutes > 0 and not DNP; a team game counts only if >= 6 players played (box complete). Chronological: DEV <= 2026-11-17 (tip date)
fits the table, EVAL 11-18..11-30 scores it; the table shipped is refit on DEV+EVAL. Point in time: only revisions with receive_ts < tip.
Backfilled rows use publish time (Bluesky) / Wayback capture time (Covers) as receipt, so lead times are slight under-estimates of live lag."""
from __future__ import annotations
import argparse
import collections
import datetime as dt
import json
import math
import sqlite3

from . import store

H = 3.6e12
DEV_END = dt.datetime(2026, 11, 18)
WINDOW_H = 72.0
LISTED = ("OUT", "DOUBTFUL", "QUESTIONABLE")


def wilson(k: int, n: int, z: float = 1.96):
    if n == 0:
        return (None, None)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(c - h, 3), round(c + h, 3))


def load_truth(pg_path: str):
    import duckdb
    c = duckdb.connect()
    rows = c.execute(f"select team_id, game_id, athlete_id, coalesce(minutes,0), did_not_play, date_utc from '{pg_path}'").fetchall()
    tg: dict = collections.defaultdict(dict)
    for tid, gid, aid, mn, dnp, utc in rows:
        g = tg[tid].setdefault(gid, {"tip": int(utc.replace(tzinfo=dt.timezone.utc).timestamp() * 1e9), "rows": {}})
        g["rows"][aid] = bool(mn > 0 and not dnp), mn
    good = {t: {g: v for g, v in d.items() if sum(1 for p, _ in v["rows"].values() if p) >= 6} for t, d in tg.items()}
    return good


def revisions(con):
    rs = con.execute("SELECT * FROM revisions WHERE athlete_id IS NOT NULL AND team_id IS NOT NULL ORDER BY receive_ts_ns, id").fetchall()
    return rs


def effective(rs, source_filter=None):
    """Per (athlete): list of (receive_ts, status, source, detail) usable by PIT lookups. Covers: stands until CLEARED; events expire at WINDOW_H.
    For Covers, only snapshots within WINDOW_H before the tip count (we have 4 Wayback snapshots + live polls; older state is not asserted)."""
    ev = collections.defaultdict(list)
    for r in rs:
        if source_filter and r["source"] not in source_filter:
            continue
        ev[r["athlete_id"]].append((r["receive_ts_ns"], r["status"], r["source"], r["detail"], r["team_id"], r["publish_ts_ns"]))
    return ev


def status_before(ev_list, tip_ns, window_h=WINDOW_H):
    """Latest PIT status for the (athlete) across the given sources within window_h before tip: returns (status, source, lead_h, first_listing_lead_h)."""
    cand = [e for e in ev_list if tip_ns - window_h * H < e[0] < tip_ns]
    if not cand:
        return None
    last = cand[-1]
    first_bad = next((e for e in cand if e[1] in LISTED), None)
    return last[1], last[2], (tip_ns - last[0]) / H, (tip_ns - first_bad[0]) / H if first_bad else None


def run(pg, dbp):
    truth = load_truth(pg)
    con = store.connect(dbp, read_only=True)
    rs = revisions(con)
    out = {"window_h": WINDOW_H, "sources": {}}
    snaps = [r[0] for r in con.execute("SELECT fetch_ts_ns FROM fetches WHERE source='covers' AND url LIKE 'wayback:%'")]
    srcsets = {"rotowire_bsky": ("rotowire_bsky",), "covers": ("covers",), "union": ("rotowire_bsky", "covers")}
    # ---- A. P(plays | last status before tip), per (athlete, team game)
    for name, srcs in srcsets.items():
        ev = effective(rs, srcs)
        cells = collections.defaultdict(lambda: {"dev": [0, 0], "eval": [0, 0]})
        leads = collections.defaultdict(list)
        for aid, el in ev.items():
            tids = {e[4] for e in el}
            for tid in tids:
                for gid, g in truth.get(tid, {}).items():
                    if aid not in g["rows"]:
                        # not in box at all: counts as did-not-play only if he has a roster presence; keep (absent from box = did not play)
                        pl = False
                    else:
                        pl = g["rows"][aid][0]
                    sb = status_before([e for e in el if e[4] == tid], g["tip"])
                    if not sb:
                        continue
                    st = sb[0]
                    if st == "CLEARED":
                        continue
                    part = "dev" if dt.datetime.utcfromtimestamp(g["tip"] / 1e9) < DEV_END else "eval"
                    cells[st][part][0] += 1
                    cells[st][part][1] += pl
                    leads[st].append(sb[2])
        tab = {}
        for st, v in cells.items():
            n = v["dev"][0] + v["eval"][0]
            k = v["dev"][1] + v["eval"][1]
            ld = sorted(leads[st])
            tab[st] = dict(n=n, plays=k, p_plays=round(k / n, 3) if n else None, wilson95=wilson(k, n), dev=v["dev"], eval=v["eval"],
                           median_lead_h=round(ld[len(ld) // 2], 1) if ld else None)
        out["sources"].setdefault(name, {})["p_plays_by_status"] = tab
    # ---- B. absence coverage: players who appeared in an earlier team game and did not play now
    for name, srcs in srcsets.items():
        ev = effective(rs, srcs)
        cnt = collections.Counter()
        leads = []
        for tid, games in truth.items():
            order = sorted(games.items(), key=lambda kv: kv[1]["tip"])
            seen: dict = {}
            for i, (gid, g) in enumerate(order):
                ngames = i                      # prior team games (zeros count toward a player's average)
                prev_gid = order[i - 1][0] if i else None
                for aid, (pl, mn) in list(g["rows"].items()) + [(a, (False, 0)) for a in seen if a not in g["rows"]]:
                    if pl or aid not in seen:
                        continue
                    mpg = sum(seen[aid]) / max(ngames, 1)
                    kind = "rotation" if mpg >= 10 else "bench"
                    prev_played = bool(prev_gid) and games[prev_gid]["rows"].get(aid, (False, 0))[0]
                    streak = "new" if prev_played else "ongoing"
                    covered = status_before([e for e in ev.get(aid, []) if e[4] == tid], g["tip"])
                    part = "dev" if dt.datetime.utcfromtimestamp(g["tip"] / 1e9) < DEV_END else "eval"
                    keys = [("all",), (kind,), (kind, streak)]
                    if any(sn < g["tip"] < sn + WINDOW_H * H for sn in snaps):
                        keys += [("snapwin", "all"), ("snapwin", kind)]      # games inside a Wayback-Covers observation window (the only fair Covers denominator)
                    for key in keys:
                        cnt[key + ("absent",)] += 1
                        if covered and covered[3] is not None:
                            cnt[key + ("listed_out_dbt_q",)] += 1
                        if covered and covered[0] == "OUT":
                            cnt[key + ("listed_OUT",)] += 1
                    if covered and covered[3] is not None and kind == "rotation":
                        leads.append(covered[3])
                for aid, (pl, mn) in g["rows"].items():
                    if pl:
                        seen.setdefault(aid, []).append(mn)
        res = {}
        for key in sorted({k[:-1] for k in cnt}):
            n = cnt[key + ("absent",)]
            l = cnt[key + ("listed_out_dbt_q",)]
            res["/".join(key)] = dict(absences=n, listed_before_tip=l, share=round(l / n, 4) if n else None, wilson95=wilson(l, n), listed_as_OUT=cnt[key + ("listed_OUT",)])
        leads.sort()
        res["rotation_first_listing_lead_h_median"] = round(leads[len(leads) // 2], 1) if leads else None
        out["sources"].setdefault(name, {})["absence_coverage"] = res
    return out


def status_table(out) -> dict:
    """STATUS -> P(plays) from the UNION source, DEV+EVAL pooled (n shown beside); statuses with n < 20 get no entry (None downstream)."""
    t = out["sources"]["union"]["p_plays_by_status"]
    return {k.lower(): v["p_plays"] for k, v in t.items() if v["n"] >= 20 and k in ("OUT", "DOUBTFUL", "QUESTIONABLE", "PROBABLE")}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--pg", required=True)
    ap.add_argument("--db", default=None)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    res = run(a.pg, a.db)
    res["status_table"] = status_table(res)
    json.dump(res, open(a.out, "w"), indent=1)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
