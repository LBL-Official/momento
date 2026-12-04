"""Spec 3D context/endgame evidence from 2026-27 PBP: clock consumption, intentional-fouling proxy, FT scoring by time/margin/bonus, tail behaviour of
simulated totals/margins in close games vs blowouts (1.1.0 vs 1.2.0 state classes). Descriptive tables use all 2026-27 games dated <= DEV_LAST for
the 'fit' tables and the EVAL games for the tail check; stratifying the tail check by FINAL margin is hindsight and labelled so.
Writes ROOT/endgame/endgame_tables.json and prints markdown."""
import json, sys, pathlib
import numpy as np, pandas as pd, duckdb
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import *   # noqa
OUT = ROOT / "endgame"; OUT.mkdir(exist_ok=True)
d = pd.read_parquet(PREP / "poss_state.parquet"); d = d[d.period <= 2].copy()
d["rem"] = pd.cut(d.start_clock, [-1, 30, 60, 120, 240, 600, 1201], labels=["<30s", "30-60s", "1-2m", "2-4m", "4-10m", ">10m"])
d["lead"] = pd.cut(d.margin_off, [-200, -15, -8, -3, 3, 8, 15, 200], labels=["trail15+", "trail8-15", "trail3-8", "within3", "lead3-8", "lead8-15", "lead15+"])
dd = d[d.date <= DEV_LAST]
def t(df, by):
    g = df.groupby(by, observed=True)
    return g.agg(n=("outcome", "size"), dur=("dur", lambda s: np.clip(s, 0, 30).mean()), ft_trip=("outcome", lambda s: (s == "ft_trip").mean()),
                 tov=("outcome", lambda s: (s == "turnover").mean())).round(3)
late = dd[dd.start_clock < 240]
T = {"clock_consumption_and_trips_by_time_x_lead(dev)": t(dd[dd.start_clock < 600], ["rem", "lead"]).reset_index().to_dict("records"),
     "intentional_fouling_proxy_ft_trip_rate_defence_trailing_vs_leading": t(late.assign(role=np.where(late.margin_off > 0, "defence_trailing", np.where(late.margin_off < 0, "defence_leading", "tied"))), ["rem", "role"]).reset_index().to_dict("records")}
# FT scoring by time remaining x trailing/leading (shooter's team) from the plays
con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True); con.execute("pragma memory_limit='2GB'")
gm = games(); gm = gm[gm.date <= DEV_LAST]
fts = []
for g in gm.itertuples():
    pl = con.execute("select period, clock_seconds, type_text, team_id, scoring, home_score, away_score from plays where game_id=? order by seq", [g.game_id]).fetchall()
    hs = as_ = 0
    for per, clk, tt, tm, sc, h, a in pl:
        if tt == "MadeFreeThrow" and per <= 2:
            mar = (hs - as_) if tm == g.home else (as_ - hs)
            fts.append((clk, mar, bool(sc)))
        if h is not None and a is not None: hs, as_ = h, a
f = pd.DataFrame(fts, columns=["clock", "margin_shooter", "made"])
f["rem"] = pd.cut(f.clock, [-1, 30, 60, 120, 240, 600, 1201], labels=["<30s", "30-60s", "1-2m", "2-4m", "4-10m", ">10m"])
f["role"] = np.where(f.margin_shooter > 0, "shooter_leading", np.where(f.margin_shooter < 0, "shooter_trailing", "tied"))
ftt = f.groupby(["rem", "role"], observed=True).made.agg(n="size", ft_pct="mean").round(3).reset_index()
T["ft_pct_by_time_x_shooter_margin(dev)"] = ftt.to_dict("records"); T["ft_pct_overall"] = float(f.made.mean())
# tail behaviour of simulated totals / margins by closeness (hindsight strata, EVAL games)
ev = {v: pd.read_pickle(ROOT / "eval" / n) for v, n in (("1.1.0", "eval_games_1.1.0.pkl"), ("1.2.0", "eval_games_1.2.0.pkl"))}
tail = {}
for v, e in ev.items():
    tot = e.act_home + e.act_away; mar = (e.act_home - e.act_away)
    pit_t = np.array([(np.array(s) <= y).mean() for s, y in zip(e.sim_total, tot)]); pit_m = np.array([(np.array(s) <= y).mean() for s, y in zip(e.sim_margin, mar)])
    cls = np.where(mar.abs() <= 5, "close(<=5)", np.where(mar.abs() >= 20, "blowout(>=20)", "mid"))
    q95m = np.array([np.quantile(np.abs(s), .90) for s in e.sim_margin])
    o = {}
    for c in ("close(<=5)", "mid", "blowout(>=20)"):
        m = cls == c
        o[c] = {"n": int(m.sum()), "total_above_q90": float((pit_t[m] > .9).mean()), "total_below_q10": float((pit_t[m] < .1).mean()), "total_above_q97.5": float((pit_t[m] > .975).mean()),
                "abs_margin_above_sim_q90": float((mar[m].abs() > q95m[m]).mean()), "mean_total_error(pred-act)": float((e.m_total[m] - tot[m]).mean())}
    tail[v] = o
T["tail_check_by_final_margin_class_EVAL(hindsight strata; nominal tail share 0.10 / 0.025)"] = tail
(OUT / "endgame_tables.json").write_text(json.dumps(T, indent=1, default=float))
def md(rows, cols):
    print("| " + " | ".join(cols) + " |"); print("|" + "---|" * len(cols))
    for r in rows: print("| " + " | ".join(str(r[c]) for c in cols) + " |")
print("### clock consumption / FT-trip / turnover by time x lead (dev, last 10 min of a half)"); md(T["clock_consumption_and_trips_by_time_x_lead(dev)"], ["rem", "lead", "n", "dur", "ft_trip", "tov"])
print("### intentional-fouling proxy"); md(T["intentional_fouling_proxy_ft_trip_rate_defence_trailing_vs_leading"], ["rem", "role", "n", "dur", "ft_trip", "tov"])
print("### FT%"); md(T["ft_pct_by_time_x_shooter_margin(dev)"], ["rem", "role", "n", "ft_pct"])
print(json.dumps(tail, indent=1))
