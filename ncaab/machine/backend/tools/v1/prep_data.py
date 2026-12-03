"""V1 data prep: STRYKE-NCAAB store (read-only copy) -> team-game rows, possession durations, game results, market lines.
Writes to ~/MomentoArchive/ncaab/machine/v1/prep/. Memory-bounded (DuckDB limit 2 GB, one game at a time)."""
import gzip, json, sys, glob, os
from pathlib import Path
import duckdb, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ncaab_machine.possessions import parse_game

ROOT = Path.home() / "MomentoArchive/ncaab/machine/v1"
OUT = ROOT / "prep"; OUT.mkdir(exist_ok=True)
con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True)
con.execute("pragma memory_limit='2GB'"); con.execute("pragma threads=2")
games = con.execute("""select game_id, date_et, date_utc, home_team_id, away_team_id, home_score, away_score, neutral_site,
  conference_competition, home_conf_id, away_conf_id, venue_state, periods, pit_known_at_ns, first_play_wallclock_ns from games where season='2026-27' and completed
  and home_score is not null order by date_et, game_id""").fetchdf()
rows, durs, gout = [], [], []
for g in games.itertuples():
    pl = con.execute("""select period, clock_seconds, type_text, team_id, scoring, score_value, shooting, text from plays
       where game_id=? order by seq""", [g.game_id]).fetchdf().to_dict("records")
    if len(pl) < 100:
        continue
    r = parse_game(pl, g.home_team_id, g.away_team_id)
    for t, opp, home, tc, oc in ((g.home_team_id, g.away_team_id, True, g.home_conf_id, g.away_conf_id),
                                 (g.away_team_id, g.home_team_id, False, g.away_conf_id, g.home_conf_id)):
        c = r["teams"][t]
        rows.append(dict(date=str(g.date_et), season="2026-27", game_id=g.game_id, team=t, opp=opp, home=home,
                         neutral=bool(g.neutral_site), conf=bool(g.conference_competition), venue_state=g.venue_state,
                         team_conf=(str(tc) if tc is not None and str(tc) != "None" else "NONE"), opp_conf=(str(oc) if oc is not None and str(oc) != "None" else "NONE"),
                         pts=int(g.home_score if home else g.away_score), **c, periods=int(g.periods or 2)))
    for (t, o, d, per) in r["poss"]:
        durs.append((g.game_id, t, o, d, per))
    gout.append(dict(game_id=g.game_id, date=str(g.date_et), tip_utc=g.date_utc, home=g.home_team_id, away=g.away_team_id,
                     home_score=int(g.home_score), away_score=int(g.away_score), neutral=bool(g.neutral_site),
                     conf=bool(g.conference_competition), periods=int(g.periods or 2)))
pd.DataFrame(rows).to_parquet(OUT / "team_game.parquet")
pd.DataFrame(durs, columns=["game_id", "team", "outcome", "dur", "period"]).to_parquet(OUT / "poss_dur.parquet")
pd.DataFrame(gout).to_parquet(OUT / "games.parquet")
print(len(gout), "games", len(rows), "team rows", len(durs), "possessions")
