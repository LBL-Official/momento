"""NCAAB state effects from 2026-27 PBP: per-possession state at start (clock, margin, defence team fouls) -> outcome shares and durations.
Writes ROOT/prep/poss_state.parquet and prints tables. DEV = games <= DEV_LAST; all analysis chronological-safe (descriptive on DEV)."""
import sys, pathlib
import duckdb, numpy as np, pandas as pd
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import *   # noqa
from ncaab_machine.possessions import parse_game
con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True); con.execute("pragma memory_limit='2GB'")
gm = games()
ext = []
for g in gm.itertuples():
    pl = con.execute("select period, clock_seconds, type_text, team_id, scoring, score_value, shooting, text, home_score, away_score from plays where game_id=? order by seq", [g.game_id]).fetchdf().to_dict("records")
    for e in parse_game(pl, g.home, g.away)["poss_ext"]:
        e["game_id"] = g.game_id; e["date"] = g.date; ext.append(e)
d = pd.DataFrame(ext); d.to_parquet(PREP / "poss_state.parquet"); print(len(d), "possessions")
d["dev"] = d.date <= DEV_LAST
reg = d[d.period <= 2].copy()
reg["bonus"] = pd.cut(reg.def_fouls, [-1, 6, 9, 99], labels=["pre(0-6)", "1&1(7-9)", "dbl(10+)"])
reg["rem"] = pd.cut(reg.start_clock, [-1, 60, 240, 600, 1201], labels=["<1m", "1-4m", "4-10m", ">10m"])
reg["lead"] = pd.cut(reg.margin_off.abs(), [-1, 5, 12, 99], labels=["<=5", "6-12", ">12"])
def tab(by, df):
    g = df.groupby(by, observed=True)
    t = g.agg(n=("outcome", "size"), ft_trip=("outcome", lambda s: (s == "ft_trip").mean()), tov=("outcome", lambda s: (s == "turnover").mean()),
              dur_mean=("dur", lambda s: np.clip(s, 0, 30).mean()))
    return t.round(4)
dd = reg[reg.dev]
print("== by defence team-fouls (period 1-2)"); print(tab(["bonus"], dd)); print("== by half x bonus"); print(tab(["period", "bonus"], dd))
print("== by time remaining in half"); print(tab(["rem"], dd)); print("== by time remaining x bonus"); print(tab(["rem", "bonus"], dd))
print("== by lead (offence margin abs) late (<4m)"); print(tab(["lead"], dd[dd.start_clock < 240]))
print("== by lead all"); print(tab(["lead"], dd))
print("== OT"); print(tab(["period"], d[(d.period > 2) & d.dev]))
