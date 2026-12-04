"""Independent per-game reconciliation of replayed state against the box score for every finished 2026-27 game (spec §8).

Streams `plays` once (fetchmany, DuckDB memory_limit 2 GB). For each game:
  score      last play's score columns / Builder final / sum of scoring plays vs games.home_score,away_score vs team_game.points
  box stats  plays-derived FGA (shot rows), FTA (MadeFreeThrow rows, made or missed), TOV (Lost Ball Turnover), OREB, PF (PersonalFoul) per team vs team_game
  possessions  Builder.poss_n (home + away) vs the box formula  FGA - OREB + TOV + 0.475 FTA  summed over the two teams
  minutes    sum(player_game.minutes) per team vs 200 + 25 * OT periods (games.periods - 2)
Usage: python -m tests.verify_sm_v1.recon OUT.json   (run with cwd = ncaab/machine/backend)"""
from __future__ import annotations

import json
import sys
from collections import defaultdict

from .common import DB, SEASON, con

SHOTS = {"JumpShot", "LayUpShot", "DunkShot", "TipShot", "Shot"}


def rows(season: str = SEASON, limit: int | None = None):
    from ncaab_machine import checkpoints as CP
    from lcommon import events as EV
    c = con()
    games = {r[0]: r for r in c.execute(
        "SELECT game_id, home_team_id, away_team_id, home_score, away_score, periods, neutral_site, home_conf_id, away_conf_id, date_et FROM games "
        "WHERE season = ? AND completed AND home_score IS NOT NULL AND EXISTS (SELECT 1 FROM plays p WHERE p.game_id = games.game_id) ORDER BY date_utc", [season]).fetchall()}
    box = {(r[0], r[1]): r for r in c.execute("SELECT game_id, team_id, points, fga, fta, oreb, tov, pf, fgm, ftm FROM team_game WHERE season = ?", [season]).fetchall()}
    mins = {(r[0], r[1]): (r[2], r[3]) for r in c.execute("SELECT game_id, team_id, sum(minutes), count(*) FILTER (WHERE minutes IS NULL AND NOT did_not_play) FROM player_game WHERE season = ? GROUP BY 1, 2", [season]).fetchall()}
    cur = c.execute(f"SELECT {CP.PLAY_COLS} FROM plays WHERE season = ? ORDER BY game_id, seq", [season])
    cols = [d[0] for d in cur.description]
    n_out, buf, gid = 0, [], None

    def one(gid, plays):
        g = games.get(gid)
        if g is None or not plays:
            return None
        h, a = str(g[1]), str(g[2])
        P, dd = CP.dedup_order(plays)
        b = EV.Builder(gid, h, a)
        for p in P:
            b.feed(p)
        fin = b.snapshot()
        cnt = {t: defaultdict(int) for t in (h, a)}
        sc = {h: 0, a: 0}
        for p in P:
            t = str(p["team_id"]) if p.get("team_id") is not None else None
            if t not in cnt:
                continue
            ty = p["type_text"]
            if ty in SHOTS:
                cnt[t]["fga"] += 1
            elif ty == "MadeFreeThrow":
                cnt[t]["fta"] += 1
            elif ty == "Lost Ball Turnover":
                cnt[t]["tov"] += 1
            elif ty == "Offensive Rebound":
                cnt[t]["oreb"] += 1
            elif ty == "PersonalFoul":
                cnt[t]["pf"] += 1
            elif ty == "Technical Foul":
                cnt[t]["tf"] += 1
            if p.get("scoring") and p.get("score_value"):
                sc[t] += int(p["score_value"])
        bh, ba = box.get((gid, h)), box.get((gid, a))
        last = P[-1]
        ot = max((g[5] or 2) - 2, 0)
        r = {"gid": gid, "date_et": str(g[9]), "neutral": bool(g[6]), "periods": g[5], "ot": ot, "n_events": len(P), "dups": dd["duplicates_dropped"],
             "clock_viol": dd["clock_order_violations"], "score_viol": dd["score_order_violations"],
             "games_home": g[3], "games_away": g[4], "last_home": last.get("home_score"), "last_away": last.get("away_score"),
             "builder_home": fin.home, "builder_away": fin.away, "scoring_sum_home": sc[h], "scoring_sum_away": sc[a], "last_type": last["type_text"],
             "last_period": last["period"], "builder_period": fin.period,
             "box_pts_home": bh[2] if bh else None, "box_pts_away": ba[2] if ba else None}
        for side, t, bx in (("home", h, bh), ("away", a, ba)):
            for k, j in (("fga", 3), ("fta", 4), ("oreb", 5), ("tov", 6), ("pf", 7)):
                r[f"{k}_{side}_play"] = cnt[t][k]
                r[f"{k}_{side}_box"] = bx[j] if bx else None
            r[f"tf_{side}_play"] = cnt[t]["tf"]
            m = mins.get((gid, t))
            r[f"minutes_{side}"] = m[0] if m else None
            r[f"minutes_null_{side}"] = m[1] if m else None
        r["poss_replay"] = fin.poss_n[0] + fin.poss_n[1]
        r["poss_box"] = (sum((x[3] - x[5] + x[6] + 0.475 * x[4]) for x in (bh, ba))) if bh and ba and all(v is not None for x in (bh, ba) for v in x[3:7]) else None
        r["pf_replay_players"] = sum(fin.player_fouls.values())
        return r

    while True:
        chunk = cur.fetchmany(100000)
        if not chunk:
            break
        for t in chunk:
            d = dict(zip(cols, t))
            if d["game_id"] != gid:
                if gid is not None:
                    r = one(gid, buf)
                    if r:
                        yield r
                        n_out += 1
                        if limit and n_out >= limit:
                            c.close()
                            return
                gid, buf = d["game_id"], []
            buf.append(d)
    if gid is not None and buf:
        r = one(gid, buf)
        if r:
            yield r
    c.close()


if __name__ == "__main__":
    out = list(rows())
    json.dump(out, open(sys.argv[1], "w"))
    print(len(out), "games ->", sys.argv[1])
