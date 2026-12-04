"""Extract possession segments for every completed 2026-27 game with plays -> ~/MomentoArchive/ncaab/sim/segments.parquet (one DuckDB read per date chunk)."""
from __future__ import annotations
import os, sys, pathlib, datetime as dt
import duckdb, pandas as pd
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sim.extract import parse_game, COLS

DB = os.environ.get("NCAAB_STRYKE_DB", os.path.expanduser("~/MomentoArchive/ncaab/machine/v1/db/ncaab_stryke.duckdb"))
OUT = pathlib.Path(os.path.expanduser("~/MomentoArchive/ncaab/sim"))
PCOLS = "game_id, seq, play_id, period, clock_seconds, type_text, text, team_id, scoring, score_value, home_score, away_score, shooting"


def main(season="2026-27"):
    OUT.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(DB, read_only=True)
    con.execute("pragma memory_limit='1500MB'")
    games = con.execute("select game_id, date_et, home_team_id, away_team_id, home_score, away_score, periods, neutral_site from games where season=? and completed "
                        "and exists (select 1 from plays p where p.game_id=games.game_id) order by date_et, game_id", [season]).fetchall()
    meta = pd.DataFrame(games, columns=["game_id", "date_et", "home", "away", "home_final", "away_final", "periods", "neutral"])
    meta[["home", "away"]] = meta[["home", "away"]].astype(str)
    rows = []
    byd = {}
    for g in games:
        byd.setdefault(str(g[1]), []).append(g)
    for d, gs in byd.items():
        ids = [g[0] for g in gs]
        cur = con.execute(f"select {PCOLS} from plays where game_id in ({','.join('?' * len(ids))}) order by game_id, seq", ids)
        cols = [c[0] for c in cur.description]
        buf = {}
        for r in cur.fetchall():
            buf.setdefault(r[0], []).append(dict(zip(cols, r)))
        for g in gs:
            for x in parse_game(g[0], buf.get(g[0], []), str(g[2]), str(g[3])):
                x["date_et"] = d
                rows.append(x)
    df = pd.DataFrame(rows)
    # clock consumed by the segment INCLUDING the dead time before the next one starts (rebound transit, inbound): next segment's start, else the buzzer.
    nxt = df.groupby(["game_id", "period"]).start_clock.shift(-1)
    df["dur_total"] = (df.start_clock - nxt.fillna(0.0)).clip(lower=0.0)
    df.to_parquet(OUT / "segments.parquet")
    meta.to_parquet(OUT / "games.parquet")
    print(len(meta), "games", len(df), "segments")


if __name__ == "__main__":
    main()
