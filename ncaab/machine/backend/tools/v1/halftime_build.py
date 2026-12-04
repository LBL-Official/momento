"""Halftime totals study, step 1: team-half counts from the STRYKE-NCAAB plays + PIT pregame M1 expectations. Research only; 2026-27 only.
Output (ROOT/halftime/): halves.parquet (one row per game x team x half in {1,2}, regulation only), pregame.parquet (one row per game x team: M1 1.0.0
expected rates, fit on rows dated < the game's date), fouls.parquet (per game x team x athlete 1H personal fouls).
RAM: DuckDB capped at 2 GB, plays read one date at a time."""
import sys, pathlib, json, time
import numpy as np, pandas as pd, duckdb
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import *   # noqa
from ncaab_machine import releases as R, estimation as E, possessions as P

OUT = ROOT / "halftime"; OUT.mkdir(exist_ok=True)
DB = ROOT / "db/ncaab_stryke.duckdb"
FIRST_FORECAST = "2026-11-08"

def build_halves():
    g = games()
    con = duckdb.connect(str(DB), read_only=True); con.execute("SET memory_limit='2GB'")
    rows, foul_rows = [], []
    for d, gd in g.groupby("date"):
        ids = tuple(gd.game_id)
        q = con.execute(f"""select game_id, period, clock_seconds, type_text, team_id, athlete_id_1, scoring, score_value, shooting, text, home_score, away_score, seq
                            from plays where game_id in ({','.join('?'*len(ids))}) and period in (1,2) order by game_id, seq""", list(ids)).fetchdf()
        for gid, pl in q.groupby("game_id", sort=False):
            r = gd[gd.game_id == gid].iloc[0]
            for half in (1, 2):
                ph = pl[pl.period == half].to_dict("records")
                if not ph: continue
                res = P.parse_game(ph, r.home, r.away)
                dur = {t: [] for t in (r.home, r.away)}
                for (t, o, dsec, per) in res["poss"]: dur[t].append(dsec)
                for t, opp in ((r.home, r.away), (r.away, r.home)):
                    c = res["teams"][t]
                    rows.append(dict(game_id=gid, date=d, team=t, opp=opp, home=(t == r.home), half=half, dur_sum=float(sum(dur[t])),
                                     opp_poss=res["teams"][opp]["poss"], opp_pts_ft=res["teams"][opp]["ftm"], **c))
            # first-half personal fouls by athlete
            f1 = pl[(pl.period == 1) & (pl.type_text == "PersonalFoul")]
            for (t, a), n in f1.groupby(["team_id", "athlete_id_1"]).size().items():
                foul_rows.append(dict(game_id=gid, team=t, athlete=a, pf1=int(n)))
        print(d, len(rows), flush=True)
    h = pd.DataFrame(rows); h["pts"] = 2 * h.fg2m + 3 * h.fg3m + h.ftm
    h.to_parquet(OUT / "halves.parquet"); pd.DataFrame(foul_rows).to_parquet(OUT / "fouls.parquet")
    return h

def build_pregame():
    spec = R.load("ncaab-machine-mcs1/1.0.0")
    rows = team_rows(); g = games()
    out = []
    t0 = time.time()
    for d, gd in g[g.date >= FIRST_FORECAST].groupby("date"):
        train = [r for r in rows if r["date"] < d]
        cs = R.fit_for_release(spec, train, train_through=max(r["date"] for r in train))
        for x in gd.itertuples():
            hx = 0.0 if x.neutral else 1.0
            for off, de, sgn in ((x.home, x.away, hx), (x.away, x.home, -hx)):
                sp = E._side_params(cs, off, de, None, sgn, x.home, None)
                pace = E.expected_pace(cs, x.home, x.away)["expected_team_possessions"]
                out.append(dict(game_id=x.game_id, date=d, team=off, opp=de, neutral=bool(x.neutral), conf=bool(x.conf), pace_reg=float(pace),
                                s_fga=float(sp.t[:, 0].mean()), f_trip=float(sp.t[:, 1].mean()), tov=float(sp.t[:, 2].mean()), make2=float(sp.pm[0, 0]), make3=float(sp.pm[0, 1]),
                                oreb=float(sp.por), ftp=float(sp.ftp), q3=float(sp.q3[0]), p3=float(sp.p_three_shot), and1=float(sp.and1),
                                n_train_team=sum(1 for r in train if r["team"] == off), n_train_opp=sum(1 for r in train if r["team"] == de)))
        print(d, len(out), round(time.time() - t0), "s", flush=True)
    pd.DataFrame(out).to_parquet(OUT / "pregame.parquet")

if __name__ == "__main__":
    what = sys.argv[1:] or ["halves", "pregame"]
    if "halves" in what: build_halves()
    if "pregame" in what: build_pregame()
