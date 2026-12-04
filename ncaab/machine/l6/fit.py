"""Fit the L6 lineup coefficient on 2026-27 DEV games (date_et <= 2026-11-17), point in time.

Segments run from each decision trigger (TV timeout / halftime, the on-court five inferred from the feed prefix) to the next trigger or the end of
regulation. y = margin change over the segment; x = (home lineup effect - away lineup effect) x segment_length / 2400 with beta = 1, where the effect
is (sum of the five on-court players' (game score/40 - replacement)) minus the expected rotation, strengths from games BEFORE the game's date.
beta = sum(xy) / sum(x^2) (through the origin), game-clustered bootstrap CI. The horizon is the mean segment length. Reported as it is: a CI that
includes 0 means the data cannot yet distinguish a lineup effect from none.
    python -m l6.fit
"""
from __future__ import annotations
import hashlib, json, pathlib
import numpy as np
from lcommon import avail as AV, playertable as PT
from lcommon.events import triggers
from lcommon.fit_constants import ROOT, DEV_LAST
from l6.method import team_effect

ART = pathlib.Path(__file__).with_name("artifacts") / "l6_beta.json"


def main():
    import duckdb, pandas as pd
    g = pd.read_parquet(ROOT / "prep/games.parquet")
    g["date"] = g["date"].astype(str).str[:10]
    g = g[(g.date <= DEV_LAST) & (g.periods == 2)]
    con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True)
    con.execute("PRAGMA memory_limit='1GB'")
    tables = {}
    X, Y, G, L = [], [], [], []
    for r in g.itertuples():
        gid, d = str(r.game_id), r.date
        if d not in tables:
            tables[d] = PT.build(ROOT / "db/ncaab_stryke.duckdb", d, list(set(g[g.date == d].home.astype(str)) | set(g[g.date == d].away.astype(str))))
        tab = tables[d]
        pl = con.execute("SELECT game_id, seq, period, clock_seconds, type_text, text, team_id, athlete_id_1, scoring, score_value, away_score, home_score, wallclock_ns FROM plays WHERE game_id = ? ORDER BY seq", [gid]).fetchdf().to_dict("records")
        if len(pl) < 150:
            continue
        trg = [t for t in triggers(pl, gid, str(r.home), str(r.away)) if t["kind"] != "TIP"]
        ends = [(t["state"].elapsed_s, t["state"].margin) for t in trg[1:]] + [(2400.0, int(r.home_score - r.away_score))]
        for t, (e1, m1) in zip(trg, ends):
            st = t["state"]
            dt_ = min(e1, 2400.0) - st.elapsed_s
            if dt_ < 60:
                continue
            try:
                eh, _ = team_effect(st, str(r.home), tab, beta=1.0)
                ea, _ = team_effect(st, str(r.away), tab, beta=1.0)
            except Exception:       # noqa: BLE001
                continue
            X.append((eh - ea) * dt_ / 2400.0); Y.append(m1 - st.margin); G.append(gid); L.append(dt_)
    X, Y, G = np.array(X), np.array(Y, float), np.array(G)
    beta = float((X * Y).sum() / (X * X).sum())
    rng = np.random.default_rng(3)
    ug = np.unique(G)
    idx = {u: np.nonzero(G == u)[0] for u in ug}
    bs = []
    for _ in range(500):
        pick = np.concatenate([idx[u] for u in rng.choice(ug, len(ug))])
        bs.append((X[pick] * Y[pick]).sum() / (X[pick] ** 2).sum())
    out = {"schema": "ncaab-l6-beta/1", "beta": beta, "ci95": [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))], "n_segments": int(len(X)), "n_games": int(len(ug)),
           "horizon_s": float(np.mean(L)), "fit_games_through": DEV_LAST, "replacement_g40": AV.REPLACEMENT_GMSC40,
           "note": "beta maps (sum of on-court game-score/40 above replacement minus expected rotation) to margin points per 40 minutes; if ci95 includes 0 the lineup effect is not distinguishable from none on this sample"}
    ART.parent.mkdir(exist_ok=True)
    ART.write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
