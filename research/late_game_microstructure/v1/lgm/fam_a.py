"""Hypothesis A (shock continuation) and D (regimes): every shock definition x regime on the development games.

Triggers are computed once per definition over whole games (two-sided book, spread <= 5c), then sliced by the
regime at trigger time. Outcomes: composite-mid change (predictability) and taker round trips after fees
(executability). Multiple testing: Benjamini-Hochberg over every (definition x regime x outcome) cell with >= 10
events; chronological replication: Oct 20-21 games vs Oct 22-23 games.

Usage: python -m lgm.fam_a  -> artifacts/fam_a_grid.csv, $LGM_DATA/triggers/<def>.parquet
"""

from __future__ import annotations

import itertools
import json

import numpy as np
import pandas as pd

from . import DATA, V1
from . import data as D
from . import study as S

DEFS = ([("abs", L, x) for L in (0.5, 1, 2, 5) for x in (2, 3, 5, 8, 12)] +
        [("rel", L, x) for L in (0.5, 1, 2, 5) for x in (0.08, 0.15, 0.25, 0.4)] +
        [("logit", L, x) for L in (0.5, 1, 2, 5) for x in (0.1, 0.2, 0.4)] +
        [("volz", L, x) for L in (0.5, 1, 2, 5) for x in (3, 5, 8)] +
        [("diffz", L, x) for L in (0.5, 1, 2, 5) for x in (1, 2, 3)] +
        [("accel", L, x) for L in (1, 2, 10) for x in (3, 5, 8)])

CLOCK = {"all": lambda f: np.ones(len(f), bool),
         "Q1-Q3": lambda f: f.period <= 3,
         "Q4>5m": lambda f: (f.period >= 4) & (f.late_clock > 300),
         "last5m": lambda f: f.late_clock <= 300,
         "last2m": lambda f: f.late_clock <= 120,
         "last60s": lambda f: f.late_clock <= 60,
         "last30s": lambda f: f.late_clock <= 30}
PRICE = {"any": lambda f: np.ones(len(f), bool), "dog<50": lambda f: f.p0_2 < 50, "fav>=50": lambda f: f.p0_2 >= 50,
         "dog<30": lambda f: f.p0_2 < 30}
CLOSE = {"any": lambda f: np.ones(len(f), bool), "|m|<=6": lambda f: f.margin.abs() <= 6}
OUTS = ["fm1", "fm2", "fm5", "fm10", "fm30", "pnl_L0.25_h1", "pnl_L0.25_h2", "pnl_L0.25_h5", "pnl_L0.25_h10",
        "pnl_L0.25_h30", "pnl_L0.1_h5", "pnl_L0.5_h5", "pnl_L1.0_h5", "hold_L0.25"]
EARLY = ("26OCT20", "26OCT21")


def name(d):
    return f"{d[0]}_L{d[1]}_{d[2]}"


def run(games=None, n_boot=2000):
    games = games or D.dev_games()
    tdir = DATA / "triggers"
    tdir.mkdir(exist_ok=True)
    rows = []
    for d in DEFS:
        spec = {"kind": d[0], "L": d[1], "thr": d[2], "regime": {"spread_max": 5}}
        ev = S.triggers(spec, games, excursions=False)
        if ev.empty:
            continue
        ev.to_parquet(tdir / f"{name(d)}.parquet")
        ev["early"] = ev.game_key.str.contains("|".join(EARLY))
        for (cn, cf), (pn, pf), (kn, kf) in itertools.product(CLOCK.items(), PRICE.items(), CLOSE.items()):
            sub = ev[cf(ev) & pf(ev) & kf(ev)]
            if len(sub) < 10:
                continue
            for o in OUTS:
                est, lo, hi, p, n = S.cluster_boot(sub, o, n_boot)
                e1 = sub[sub.early][o].mean()
                e2 = sub[~sub.early][o].mean()
                rows.append({"def": name(d), "kind": d[0], "L": d[1], "thr": d[2], "clock": cn, "price": pn,
                             "close": kn, "outcome": o, "n": n, "games": sub.game_key.nunique(), "mean": est,
                             "lo95": lo, "hi95": hi, "p": p, "hit": float((sub[o] > 0).mean()),
                             "mean_early": e1, "mean_late": e2})
        print(name(d), len(ev), flush=True)
    g = pd.DataFrame(rows)
    # BH-FDR within each outcome family (predictability fm*, executability pnl*/hold*)
    g["family"] = np.where(g.outcome.str.startswith("fm"), "predict", "execute")
    g["q"] = np.nan
    for fam, idx in g.groupby("family").groups.items():
        p = g.loc[idx, "p"].to_numpy()
        order = np.argsort(p)
        m = len(p)
        q = np.minimum.accumulate((p[order] * m / np.arange(1, m + 1))[::-1])[::-1]
        qq = np.empty(m)
        qq[order] = np.minimum(q, 1)
        g.loc[idx, "q"] = qq
    out = V1 / "artifacts"
    g.to_csv(out / "fam_a_grid.csv", index=False)
    (out / "fam_a_meta.json").write_text(json.dumps({"defs": len(DEFS), "cells": len(g),
                                                     "games": len(games)}, indent=1))
    return g


if __name__ == "__main__":
    run()
