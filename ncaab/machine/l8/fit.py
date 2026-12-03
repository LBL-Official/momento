"""Fit L8 on DEV games only (2026-27, date_et <= 2026-11-17).

Direct model: logistic on lcommon-state features, fit on DEV games dated <= FIT_LAST (2026-11-10); the Platt calibration overlay is fit
SEPARATELY on the later DEV games (2026-11-11 .. 2026-11-17) that the model has not seen, registered under its own version. States are the
PBP state at every 120 s of regulation, labelled with the game's final result (overtime games included: the label is the final winner).
    python -m l8.fit        (writes l8/artifacts/l8_models.json)
"""
from __future__ import annotations
import json, pathlib, hashlib
import numpy as np
from lcommon import logit
from lcommon.events import Builder
from lcommon.fit_constants import ROOT, DEV_LAST
from . import features as F

FIT_LAST = "2026-11-10"
ART = pathlib.Path(__file__).with_name("artifacts") / "l8_models.json"
GRID = list(range(120, 2400, 120))


def dev_states(db, prep):
    import duckdb, pandas as pd
    g = pd.read_parquet(prep / "games.parquet")
    g["date"] = g["date"].astype(str).str[:10]
    g = g[g.date <= DEV_LAST]
    con = duckdb.connect(str(db), read_only=True)
    con.execute("PRAGMA memory_limit='1GB'")
    rows = []
    ids = g.game_id.astype(str).tolist()
    meta = {str(r.game_id): r for r in g.itertuples()}
    for k in range(0, len(ids), 100):
        pl = con.execute("SELECT game_id, seq, period, clock_seconds, type_text, text, team_id, athlete_id_1, scoring, score_value, away_score, home_score, wallclock_ns "
                         "FROM plays WHERE game_id IN (SELECT UNNEST(?::VARCHAR[])) ORDER BY game_id, seq", [ids[k:k + 100]]).fetchdf()
        for gid, d in pl.groupby("game_id"):
            r = meta[gid]
            if len(d) < 150:
                continue
            y = float(r.home_score > r.away_score)
            b, gi = Builder(gid, r.home, r.away), 0
            for e in d.to_dict("records"):
                b.feed(e)
                el = b.s.elapsed_s
                while gi < len(GRID) and el >= GRID[gi] and b.s.period <= 2:
                    s = b.snapshot()
                    rows.append((r.date, gid, s.margin, s.rem_reg_s, s.possession, s.team_fouls[0], s.team_fouls[1], y))
                    gi += 1
                if b.s.period > 2:
                    break
    return rows


def main():
    import pandas as pd
    rows = dev_states(ROOT / "db/ncaab_stryke.duckdb", ROOT / "prep")
    a = np.array([r[2:] for r in rows], float)
    dates = np.array([r[0] for r in rows])
    gid = np.array([r[1] for r in rows])
    fit_m, ov_m = dates <= FIT_LAST, dates > FIT_LAST
    X = F.build(a[:, 0], a[:, 1], a[:, 2], a[:, 3], a[:, 4])
    y = a[:, 5]
    w = np.ones(len(y))
    # equal game weight
    for g_ in np.unique(gid):
        m = gid == g_
        w[m] = 1.0 / m.sum()
    w = w * len(w) / w.sum()
    b0, beta = logit.fit(X[fit_m], y[fit_m], w[fit_m], l2=1.0)
    p_ov = logit.sigmoid(b0 + X[ov_m] @ beta)
    z = np.log(np.clip(p_ov, 1e-6, 1 - 1e-6) / (1 - np.clip(p_ov, 1e-6, 1 - 1e-6)))
    c0, c1 = logit.fit(z[:, None], y[ov_m], w[ov_m], l2=0.0)
    p_cal = logit.sigmoid(c0 + c1[0] * z)
    out = {"schema": "ncaab-l8-models/1", "season": "2026-27", "fit_games_through": FIT_LAST, "overlay_games": [FIT_LAST, DEV_LAST],
           "variants": {"L8_LEARNED_STATE_ONLY": {"features": F.NAMES, "intercept": float(b0), "coef": beta.tolist(), "l2": 1.0, "n_states": int(fit_m.sum()),
                                                  "n_games": int(len(np.unique(gid[fit_m])))}},
           "overlay": {"version": "l8-overlay-platt-1.0.0", "source": "L8_LEARNED_STATE_ONLY", "a": float(c1[0]), "b": float(c0), "n_states": int(ov_m.sum()),
                       "n_games": int(len(np.unique(gid[ov_m]))), "dev_logloss_raw": logit.logloss(p_ov, y[ov_m]), "dev_logloss_cal": logit.logloss(p_cal, y[ov_m]),
                       "note": "fit on DEV games after the model's fit window; in-sample for the overlay itself -- the EVAL replay is the out-of-sample check"},
           "blocked": {"L8_LEARNED_FUND_PRIOR": "needs a DEV pregame prior history (no point-in-time M margin for DEV games)",
                       "L8_LEARNED_MARKET_PRIOR": "no NCAAB pregame market-prior history"}}
    ART.parent.mkdir(exist_ok=True)
    ART.write_text(json.dumps(out, indent=1, sort_keys=True))
    pathlib.Path(str(ART) + ".sha256").write_text(hashlib.sha256(ART.read_bytes()).hexdigest() + "  " + ART.name + "\n")
    print(json.dumps({k: v for k, v in out.items() if k != "blocked"}, indent=1))


if __name__ == "__main__":
    main()
