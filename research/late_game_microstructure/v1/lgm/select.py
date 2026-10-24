"""Chronological selection inside development: choose on Oct 20-21 games, validate on Oct 22-23 games."""

from __future__ import annotations

import itertools

import numpy as np
import pandas as pd

from . import DATA
from . import strategies as ST

EARLY = "26OCT20|26OCT21"


def load_trig(d):
    return pd.read_parquet(DATA / "triggers" / f"{d}.parquet")


def evaluate(cands, regime_fn, modes=("follow",), exits=None, latency=0.25):
    exits = exits or [{"type": "time", "h": h} for h in (2, 5, 10)] + [{"type": "settle"}]
    rows = []
    for d, mode, ex in itertools.product(cands, modes, exits):
        ev = load_trig(d)
        ev = ev[regime_fn(ev)]
        if ev.empty:
            continue
        tr = ST.simulate(ev, {"latency": latency, "size": 1, "mode": mode, "exit": ex})
        tr["early"] = tr.game_key.str.contains(EARLY)
        e, l = tr[tr.early], tr[~tr.early]
        rows.append({"def": d, "mode": mode, "exit": ex["type"] + (str(ex.get("h", "")) if ex["type"] == "time" else ""),
                     "n_early": int(e.pnl.notna().sum()), "pnl_early": e.pnl.mean(),
                     "n_late": int(l.pnl.notna().sum()), "pnl_late": l.pnl.mean(),
                     "games_early": e.game_key.nunique(), "games_late": l.game_key.nunique(),
                     "pnl_all": tr.pnl.mean()})
    return pd.DataFrame(rows)
