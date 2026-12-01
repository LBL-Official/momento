"""NBA halftime states from the NBA liveData play-by-play mirror (~/MomentoArchive/rotations/data/raw, read-only).

One row per regular-season game (game id 002...): first-half box (FGA, 3PA, FTA/FTM, turnovers, offensive rebounds, team fouls), score by
quarter, scores at 18/12/6/2 minutes left, final, OT, and the wall-clock instant the 2nd quarter ended (for the private market layer only).
Public-safe: box/PBP only. Run: python nba_states.py  -> ~/MomentoArchive/gap/nba_states.parquet
"""
import glob, gzip, json, os, re
from datetime import datetime, timezone
import numpy as np, pandas as pd

RAW = os.path.expanduser("~/MomentoArchive/rotations/data/raw")
OUT = os.path.expanduser("~/MomentoArchive/gap/nba_states.parquet")
SCORES = os.path.expanduser("~/MomentoArchive/gap/nba_scores.json")      # {game id: total score after the last action at or before game minute 0..48} (public-safe)
MARKS = [18, 12, 6, 2]


def clk(c):
    m = re.match(r"PT(\d+)M([\d.]+)S", c or "")
    return int(m.group(1)) * 60 + float(m.group(2)) if m else None


def game_row(season, gid):
    box = json.load(gzip.open(f"{RAW}/{season}/{gid}_box.json.gz"))
    acts = json.load(gzip.open(f"{RAW}/{season}/{gid}_pbp.json.gz"))
    if box.get("gameStatus") != 3 or not acts:
        return None
    home, away = box["homeTeam"]["teamTricode"], box["awayTeam"]["teamTricode"]
    hs, as_ = int(box["homeTeam"]["score"]), int(box["awayTeam"]["score"])
    per = lambda a: a["period"]
    q = {1: [0, 0], 2: [0, 0], 3: [0, 0], 4: [0, 0]}
    last = {}
    st = dict(fga=0, tpa=0, tpm=0, fta=0, ftm=0, tov=0, oreb=0, foul_h=0, foul_a=0)
    t_half = None
    marks = {}
    mt = {}
    byminute = [0] * 49
    tgrid = [None] * 49
    ot = max(a["period"] for a in acts) > 4
    prev = (0, 0)
    for a in acts:
        p = a["period"]
        try:
            sh, sa = int(a["scoreHome"]), int(a["scoreAway"])
        except (TypeError, ValueError):
            sh, sa = prev
        prev = (sh, sa)
        last[p] = (sh, sa)
        at, c = a["actionType"], clk(a["clock"])
        if p <= 2:
            if at in ("2pt", "3pt"):
                st["fga"] += 1; st["tpa"] += at == "3pt"; st["tpm"] += (at == "3pt" and a.get("shotResult") == "Made")
            elif at == "freethrow":
                st["fta"] += 1; st["ftm"] += a.get("shotResult") == "Made"
            elif at == "turnover":
                st["tov"] += 1
            elif at == "rebound" and a.get("subType") == "offensive":
                st["oreb"] += 1
            elif at == "foul" and a.get("subType") in ("personal", "shooting", "loose ball", "flagrant", "technical", "offensive", "double personal"):
                if a.get("teamTricode") == home: st["foul_h"] += 1
                elif a.get("teamTricode") == away: st["foul_a"] += 1
        if at == "period" and a.get("subType") == "end" and p == 2 and t_half is None:
            t_half = datetime.fromisoformat(a["timeActual"].replace("Z", "+00:00")).timestamp()
        # marks: minutes left in regulation -> (period, clock) boundary; the score of the last action at or before it
        if p <= 4 and c is not None:
            el = 720 * (p - 1) + (720 - c)
            ta = datetime.fromisoformat(a['timeActual'].replace('Z', '+00:00')).timestamp() if a.get('timeActual') else None
            for e_ in range(int(np.ceil(el / 60.0)), 49):
                byminute[e_] = sh + sa
                tgrid[e_] = ta
            for m in MARKS:
                if el <= 2880 - 60 * m:
                    marks[m] = (sh, sa)
                    mt[m] = datetime.fromisoformat(a['timeActual'].replace('Z', '+00:00')).timestamp() if a.get('timeActual') else None
    for p in (1, 2, 3, 4):
        a0 = last.get(p - 1, (0, 0)) if p > 1 else (0, 0)
        a1 = last.get(p, a0)
        q[p] = [a1[0] - a0[0], a1[1] - a0[1]]
    H = last[2]
    if t_half is None:
        return None
    r = dict(id=gid, season=season, date=box["gameEt"][:10], home=home, away=away, H1=H[0] + H[1], h1_home=H[0], h1_away=H[1], margin=H[0] - H[1],
             q1h=q[1][0], q1a=q[1][1], q2h=q[2][0], q2a=q[2][1], final_total=hs + as_, ot=bool(ot), t_half=t_half, **st)
    r['_sc'] = byminute
    r['_tg'] = tgrid
    for m in MARKS:
        s = marks.get(m)
        r[f"S_L{m}"] = None if s is None else s[0] + s[1]
        r[f"t_L{m}"] = mt.get(m)
    return r


def main():
    rows = []
    for season in ("2025-26", "2026-27"):
        for f in sorted(glob.glob(f"{RAW}/{season}/002*_pbp.json.gz")):
            gid = os.path.basename(f).split("_")[0]
            try:
                r = game_row(season, gid)
            except Exception as e:
                print("skip", gid, e); continue
            if r: rows.append(r)
    sc = {r_['id']: r_.pop('_sc') for r_ in rows}
    tg = {r_['id']: r_.pop('_tg') for r_ in rows}
    json.dump(tg, open(os.path.expanduser('~/MomentoArchive/gap/nba_tgrid.json'), 'w'), separators=(',', ':'))
    json.dump(sc, open(SCORES, 'w'), separators=(',', ':'))
    D = pd.DataFrame(rows).sort_values(["date", "id"]).reset_index(drop=True)
    D["poss"] = D.fga - D.oreb + D.tov + 0.44 * D.fta
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    D.to_parquet(OUT)
    print(len(D), D.date.min(), D.date.max(), D.groupby("season").size().to_dict())
    print(D[["H1", "poss", "fga", "tpa", "fta", "tov", "oreb", "foul_h", "foul_a", "final_total"]].describe().T.round(1))


if __name__ == "__main__":
    main()
