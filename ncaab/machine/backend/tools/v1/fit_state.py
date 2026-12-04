"""Fits the state-class constants on DEV possessions (<= DEV_LAST), then calibrates the global ft/tov logit shifts so a LEAGUE-ONLY neutral simulation
(no team effects, no epistemic noise, calibrated clock) reproduces the observed DEV ft_trip and turnover rates per possession. Writes ROOT/state_fit.json."""
import json, sys, pathlib, dataclasses, datetime as dt
import numpy as np, pandas as pd
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import *   # noqa
from ncaab_machine import statefit as SF, estimation as E, runner, rules as RU, releases as R
d = pd.read_parquet(PREP / "poss_state.parquet"); d = d[d.date <= DEV_LAST]
st = SF.fit_state(d.to_dict("records"))
print("n per class", st["n_per_class"], "rates", st["rate_all"]); print("delta_ft", np.round(st["delta_ft"], 3), "delta_tov", np.round(st["delta_tov"], 3))
rows = [r for r in team_rows() if r["date"] <= DEV_LAST]
spec = R.load("ncaab-machine-mcs1/1.1.0"); rules = RU.active_rules()
tot_poss = sum(r["poss"] for r in rows); tgt = {"ft": sum(r["ft_trips"] for r in rows) / tot_poss, "tov": sum(r["tov"] for r in rows) / tot_poss}
base = R.fit_for_release(spec, [dict(r, ctx=None) for r in rows])
lg = dataclasses.replace(base, teams={}, conf={}, conf_of={}, home={}, home_team={}, cov={}, hyper={})
now = dt.datetime(2026, 11, 20, tzinfo=dt.timezone.utc)
for it in range(4):
    lg2 = dataclasses.replace(lg, league={**lg.league, "state": st, "duration_q": lg.league["duration_q"]})
    r = runner.simulate_game(lg2, rules, "A", "B", n_sims=12000, seed=11, cutoff="2026-11-20T00:00:00+00:00", game_date_et="2026-11-20", epistemic=False, neutral=True, now=now)
    sim = r["teams"]["home"]; got = {"ft": sim["ft_trip_rate"], "tov": sim["turnover_rate"]}
    print(it, "sim", {k: round(v, 4) for k, v in got.items()}, "target", {k: round(v, 4) for k, v in tgt.items()}, "total", round(r["points"]["total"]["mean"], 2), flush=True)
    if max(abs(got["ft"] - tgt["ft"]), abs(got["tov"] - tgt["tov"])) < 0.002: break
    st["shift_ft"] += SF._logit(tgt["ft"]) - SF._logit(got["ft"]); st["shift_tov"] += SF._logit(tgt["tov"]) - SF._logit(got["tov"])
st["calibration"] = {"sim_rates": got, "target_rates": tgt, "iterations": it + 1}
(ROOT / "state_fit.json").write_text(json.dumps(st, indent=1)); print("shifts", st["shift_ft"], st["shift_tov"])
