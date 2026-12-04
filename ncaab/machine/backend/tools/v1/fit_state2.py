"""V1.3 state fit on DEV only: 15 classes (foul bucket x phase/endgame-by-lead), per-class ft_trip / turnover / FT% offsets and durations, then calibrate three global
shifts (ft_trip logit, turnover logit, make2/make3 logit) so a LEAGUE-ONLY neutral simulation (no team effects, no epistemic noise, calibrated clock)
reproduces the DEV ft_trip rate, DEV turnover rate AND the DEV mean game total (points per possession). Writes ROOT/state_fit_v2.json."""
import json, sys, pathlib, dataclasses, datetime as dt
import numpy as np, pandas as pd
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import *   # noqa
from ncaab_machine import statefit as SF, runner, rules as RU, releases as R
d = pd.read_parquet(PREP / "poss_state.parquet"); d = d[d.date <= DEV_LAST]
assert "fta" in d.columns, "re-run state_effects.py (poss_state needs fta/ftm)"
d[["fta", "ftm"]] = d[["fta", "ftm"]].fillna(0)
st = SF.fit_state(d.to_dict("records"), scheme="v2")
print("n per class", st["n_per_class"]); print("delta_ft", np.round(st["delta_ft"], 2)); print("delta_tov", np.round(st["delta_tov"], 2)); print("ftp_adj", np.round(st["ftp_adj"], 2))
rows = [r for r in team_rows() if r["date"] <= DEV_LAST]
tp = sum(r["poss"] for r in rows); tgt = {"ft": sum(r["ft_trips"] for r in rows) / tp, "tov": sum(r["tov"] for r in rows) / tp}
gt = {}
for r in rows: gt[r["game_id"]] = gt.get(r["game_id"], 0) + r["pts"]
tgt_total = float(np.mean(list(gt.values()))); print("targets", tgt, "total", tgt_total)
spec = R.load("ncaab-machine-mcs1/1.1.0"); rules = RU.active_rules(); print(type(rules).__name__)
base = R.fit_for_release(spec, [dict(r, ctx=None) for r in rows])
lg = dataclasses.replace(base, teams={}, conf={}, conf_of={}, home={}, home_team={}, cov={}, hyper={})
now = dt.datetime(2026, 11, 20, tzinfo=dt.timezone.utc)
def sim(shift_make):
    st["shift_make"] = shift_make
    lg2 = dataclasses.replace(lg, league={**lg.league, "state": st})
    r = runner.simulate_game(lg2, rules, "A", "B", n_sims=16000, seed=11, cutoff="2026-11-20T00:00:00+00:00", game_date_et="2026-11-20", epistemic=False, neutral=True, now=now)
    s = r["teams"]["home"]; return {"ft": s["ft_trip_rate"], "tov": s["turnover_rate"], "total": r["points"]["total"]["mean"]}
sm, slope = 0.0, 40.0                      # initial slope guess: total points per unit logit shift
for it in range(8):
    got = sim(sm); print(it, {k: round(v, 4) for k, v in got.items()}, "shift_make", round(sm, 4), "shifts", round(st["shift_ft"], 4), round(st["shift_tov"], 4), flush=True)
    ok = abs(got["ft"] - tgt["ft"]) < 0.002 and abs(got["tov"] - tgt["tov"]) < 0.002 and abs(got["total"] - tgt_total) < 0.35
    if ok: break
    st["shift_ft"] += SF._logit(tgt["ft"]) - SF._logit(got["ft"]); st["shift_tov"] += SF._logit(tgt["tov"]) - SF._logit(got["tov"])
    sm += 0.8 * (tgt_total - got["total"]) / slope
st["shift_make"] = sm
st["calibration"] = {"sim": got, "target_rates": tgt, "target_total": tgt_total, "iterations": it + 1}
(ROOT / "state_fit_v2.json").write_text(json.dumps(st, indent=1)); print("final", st["shift_ft"], st["shift_tov"], st["shift_make"], st["calibration"])
