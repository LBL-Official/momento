"""Frozen OOS evaluation on the five locked games. Run once, after config/frozen_specs_v1.json exists.

Usage: python -m lgm.oos  -> artifacts/oos_trades.csv, artifacts/oos_summary.csv, artifacts/oos_claims.csv
"""

from __future__ import annotations

import hashlib
import json

import numpy as np
import pandas as pd

from . import V1
from . import data as D
from . import fam_b as B
from . import panel as P
from . import strategies as ST
from . import study as S


def spec_triggers(sp: dict, games, purpose):
    sh = sp["shock"]
    reg = dict(sp.get("regime", {}))
    ev = S.triggers({"kind": sh["kind"], "L": sh["L"], "thr": sh["thr"], "regime": reg}, games, purpose,
                    excursions=True)
    if ev.empty:
        return ev
    f = sp.get("filters", {})
    if "flow2_gt" in f:
        ev = ev[ev.flow2 > f["flow2_gt"]]
    if "imb0_gt" in f:
        ev = ev[ev.imb0 > f["imb0_gt"]]
    if "ad3_lt" in f:
        ev = ev[ev.ad3 < f["ad3_lt"]]
    return ev.reset_index(drop=True)


def run(purpose: str = "oos"):
    frozen = V1 / "config" / "frozen_specs_v1.json"
    fs = json.loads(frozen.read_text())
    sha = hashlib.sha256(frozen.read_bytes()).hexdigest()
    games = D.split()["oos"] if purpose == "oos" else D.dev_games()
    trades, summ = [], []
    for name, sp in fs["strategies"].items():
        ev = spec_triggers(sp, games, purpose)
        sizes = [sp.get("size", 1)] + ([sp["also_size"]] if "also_size" in sp else [])
        for size in sizes:
            if ev.empty:
                summ.append({"strategy": name, "size": size, "signals": 0, "trades": 0})
                continue
            tr = ST.simulate(ev, {"latency": sp["latency_s"], "size": size, "entry": sp["entry"],
                                  "exit": sp["exit"]}, purpose)
            tr["strategy"], tr["size"] = name, size
            tr = tr.merge(ev[["game_key", "t", "late_clock", "margin", "p0_2", "mid", "spread", "d1", "fm1", "fm5",
                              "fm10", "fm30", "mfe10", "mae10", "tmfe10"]], on=["game_key", "t"], how="left")
            trades.append(tr)
            st = ST.stats(tr, 4000)
            st.update({"strategy": name, "size": size})
            for c in ("fm5", "fm10"):
                st[f"mean_{c}"] = float(ev[c].mean())
            # latency sensitivity (size as frozen)
            for lat in (0.0, 0.1, 0.5, 1.0):
                t2 = ST.simulate(ev, {"latency": lat, "size": size, "entry": sp["entry"], "exit": sp["exit"]}, purpose)
                st[f"pnl_lat{lat}"] = float(t2.pnl.mean())
            summ.append(st)
    trades = pd.concat(trades, ignore_index=True) if trades else pd.DataFrame()
    summ = pd.DataFrame(summ)
    # statistical claims
    claims = []
    ev = spec_triggers({"shock": {"kind": "abs", "L": 1, "thr": 3}, "regime": {"spread_max": 5}}, games, purpose)
    for lab, fn in (("Q1-Q3", lambda f: f.period <= 3), ("last5m", lambda f: f.late_clock <= 300)):
        x = ev[fn(ev)]
        if len(x):
            ctl = S.matched_controls(x, fn, L=1.0, purpose=purpose)
            est, lo, hi, p, ng = S.diff_boot(x, ctl, "fm5")
            claims.append({"claim": f"T1_mid_continuation {lab}", "n": len(x), "games": ng, "estimate": est,
                           "lo95": lo, "hi95": hi, "trigger_fm5": x.fm5.mean(), "control_fm5": ctl.fm5.mean()})
    pan = P.build(games, purpose, every_s=0.5)
    try:
        r = B.run(pan, horizons=(2,))
        q = r[(r.regime == "Q1-Q3") & (r.model == "book+past") & (r.feature == "imb0")].iloc[0]
        claims.append({"claim": "T2_touch_imbalance Q1-Q3 (2 s)", "n": int(q.n), "games": int(q.games),
                       "estimate": q.coef_c_per_sd, "t": q.t, "p": q.p})
    except Exception as exc:  # noqa: BLE001
        claims.append({"claim": "T2_touch_imbalance", "error": str(exc)})
    ev2 = spec_triggers({"shock": {"kind": "abs", "L": 1, "thr": 2}, "regime": {"p_max": 50, "late_max": 60,
                                                                               "spread_max": 5}}, games, purpose)
    if len(ev2):
        est, lo, hi, p, n = S.cluster_boot(ev2, "fm5", 4000)
        claims.append({"claim": "T3_late_dog_no_continuation", "n": n, "games": ev2.game_key.nunique(),
                       "estimate": est, "lo95": lo, "hi95": hi})
    else:
        claims.append({"claim": "T3_late_dog_no_continuation", "n": 0})
    claims = pd.DataFrame(claims)
    out = V1 / "artifacts"
    tag = "oos" if purpose == "oos" else "devcheck"
    trades.to_csv(out / f"{tag}_trades.csv", index=False)
    summ.to_csv(out / f"{tag}_summary.csv", index=False)
    claims.to_csv(out / f"{tag}_claims.csv", index=False)
    (out / f"{tag}_meta.json").write_text(json.dumps({"frozen_specs_sha256": sha, "games": games}, indent=1))
    return trades, summ, claims


if __name__ == "__main__":
    import sys
    run(sys.argv[1] if len(sys.argv) > 1 else "oos")
