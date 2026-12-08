"""Chronological walk-forward evaluation of release ncaab-machine-mcs1/1.0.0 on the EVAL block (games dated >= 2026-11-18).

Each ET date d: fit the release's estimator on rows dated < d (PIT), simulate every game of d at its tip (neutral flag respected),
score total / margin / win vs the realised result. Benchmarks: FLAT (league mean, no team information, training rows to date) and
MARKET (pre-tip DraftKings line via ESPN; normal with sd and bias fitted on DEV games only). Nothing here feeds back into the
release (it is locked). Output: ROOT/eval/eval_games.parquet + eval_summary.json.
Usage: evaluate.py [n_sims] [max_games]   (RAM: one game at a time; ~1-2 s per game)"""
import json, math, sys, pathlib, time, datetime as dt
import numpy as np, pandas as pd
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import *   # noqa
from ncaab_machine import releases as R, rules as RU, estimation as E, context as CX

N_SIMS = int(sys.argv[1]) if len(sys.argv) > 1 else 5000
MAXG = int(sys.argv[2]) if len(sys.argv) > 2 else 10 ** 9
VER = sys.argv[3] if len(sys.argv) > 3 else "1.0.0"
spec = R.load(f"ncaab-machine-mcs1/{VER}")
assert not R.check_constants_consistent(spec)
rules = RU.active_rules()
rows = CX.add_context(team_rows()); g = games()
ctx_of = {(r['game_id'], r['team']): r['ctx'] for r in rows}; lines = pd.read_parquet(PREP / "lines.parquet")
g["tip_utc"] = pd.to_datetime(g["tip_utc"], utc=True)
import os
FROM = os.environ.get("EVAL_FROM")          # rolling-origin variant: every date >= FROM, each forecast from games strictly before its date
ev = (g[g.date >= FROM] if FROM else g[g.date > DEV_LAST]).sort_values(["date", "tip_utc"]).head(MAXG)
print("eval games", len(ev), ev.date.min(), ev.date.max(), "specsha", spec["spec_sha256"][:12], flush=True)
out_rows = []
t0 = time.time()
for d, gd in ev.groupby("date"):
    train = [r for r in rows if r["date"] < d]
    tt = max(r["date"] for r in train)
    cs = R.fit_for_release(spec, train, train_through=tt)
    ntr = {}
    for r in train:
        ntr[r["team"]] = ntr.get(r["team"], 0) + 1
    # flat benchmark from the same training rows
    tg = {}
    for r in train:
        tg.setdefault(r["game_id"], []).append(r)
    tot = np.array([sum(x["pts"] for x in v) for v in tg.values() if len(v) == 2], float)
    hm = np.array([(v[0]["pts"] - v[1]["pts"]) * (1 if v[0]["home"] else -1) for v in tg.values() if len(v) == 2 and not v[0]["neutral"]], float)
    flat = {"tot_mu": float(tot.mean()), "tot_sd": float(tot.std()), "marg_home_mu": float(hm.mean()), "marg_sd": float(hm.std()),
            "p_home": float((hm > 0).mean())}
    for x in gd.itertuples():
        tip = x.tip_utc.to_pydatetime()
        res = R.run_game(spec, cs, rules, x.home, x.away, neutral=bool(x.neutral), cutoff=tip.isoformat(), game_date_et=d,
                         gid=x.game_id, n_sims=N_SIMS, seed=int(x.game_id) % (2 ** 31), return_samples=True,
                         now=tip, context=(ctx_of[(x.game_id, x.home)] if spec['settings'].get('requires_context') else None))
        sm = res["_samples"]; h, a = sm["home"].astype(float), sm["away"].astype(float)
        out_rows.append(dict(game_id=x.game_id, date=d, home=x.home, away=x.away, neutral=bool(x.neutral), conf=bool(x.conf),
                             act_home=int(x.home_score), act_away=int(x.away_score), n_ot_actual=int(x.periods) - 2,
                             n_train_home=ntr.get(x.home, 0), n_train_away=ntr.get(x.away, 0), train_through=tt,
                             coef_fp=cs.fingerprint, sim_total=(h + a).tolist(), sim_margin=(h - a).tolist(),
                             p_home=float((h > a).mean()), m_total=float((h + a).mean()), m_margin=float((h - a).mean()),
                             run_identity=res["provenance"]["run_identity"], dur_scale=res["provenance"]["clock_calibration"]["dur_scale"],
                             pace_sigma=res["provenance"]["clock_calibration"]["pace_sigma"], **{f"flat_{k}": v for k, v in flat.items()}))
    print(d, len(gd), "games", round(time.time() - t0), "s", flush=True)
EV = ROOT / "eval"; EV.mkdir(exist_ok=True)
df = pd.DataFrame(out_rows)
df.to_pickle(EV / (f"rolling_{VER}.pkl" if FROM else ("eval_games.pkl" if VER == "1.0.0" else f"eval_games_{VER}.pkl")))
print("saved", len(df))
