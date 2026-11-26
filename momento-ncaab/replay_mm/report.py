"""Assemble hist/replay_mm_results.json and print the markdown tables used in REPLAY_MM.md."""
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from replay_mm import analysis as A, policies, data

def f(x, n=2): return "-" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:.{n}f}"

def sens_tables(extra, chosen):
    out = {}
    for split in ("DEV", "EVAL"):
        d = extra[(extra.split == split)]
        cfg = A.per_config(d, split); tab = {}
        # V1 reference for pairing = same (fill, lat, qty, depth) V1 config
        for (pn, fl, lat, q, dep), (g, m) in cfg.items():
            ref = cfg.get((policies.V1_NAME, fl, lat, q, dep))
            m = dict(m); m["paired_vs_v1"] = A.pair(g, ref[0]) if ref is not None and pn != policies.V1_NAME else None
            tab[f"{pn}|fill={fl}|lat={lat}|qty={q}|taker_depth={dep}"] = m
        out[split] = tab
    return out

def build(chosen):
    df = A.load("main"); main = A.main_tables(df.assign(entered=df.entered.astype(bool), eligible=df.eligible.astype(bool), closed=df.closed.astype(bool)))
    ex = A.load("extra")
    if len(ex): ex = ex.assign(entered=ex.entered.astype(bool), eligible=ex.eligible.astype(bool), closed=ex.closed.astype(bool))
    # main rows at lat 1 / qty 25 also belong to the sensitivity grids
    sens = sens_tables(pd.concat([ex, df[(df.policy.isin([chosen, policies.V1_NAME] + [f"{chosen.split('|')[0]}|{chosen.split('|')[1]}|{c}" for c in policies.CANCELS]))]], ignore_index=True), chosen) if len(ex) else {}
    games = pd.concat([pd.read_parquet(A.OUT / "main" / p.name) for p in sorted((A.OUT / "main").glob("*.parquet"))], ignore_index=True)
    cov = {"games_replayed": int(games[games.policy == policies.V1_NAME].event.nunique()),
           "eligible_games": int(games[(games.policy == policies.V1_NAME) & games.eligible].event.nunique())}
    return df, main, sens, cov

def exclusions():
    g = pd.read_parquet(data.ARCH / "panel/games.parquet"); g = g[(g.sched_date >= "2026-11-02") & (g.sched_date <= "2026-11-23")]
    out = {"games_in_panel_2026-11-02..23": int(len(g)), "2026-11-02_no_totals_quotes_in_archive": int((g.sched_date == "2026-11-02").sum()),
           "no_final_total": int(((g.sched_date > "2026-11-02") & g.final_total.isna()).sum()), "settle_mismatch": int(((g.sched_date > "2026-11-02") & (g.settle_mismatch.fillna(0) > 0)).sum())}
    return out

def make_results(chosen):
    df, main, sens, cov = build(chosen)
    pols = policies.all_policies()
    dev = main["DEV"]; cons = {k: v for k, v in dev.items() if k.endswith("@cons") and not k.startswith(policies.V1_NAME)}
    n_ci_pos = sum(1 for v in cons.values() if v["paired_vs_v1"]["d_liq_ci95"][0] > 0)
    fx = json.load(open(Path(__file__).with_name("fixture_result.json")))
    res = {"generated": pd.Timestamp.now(tz="UTC").isoformat(), "kind": "PAPER-ONLY historical replay; no orders, no network, no production access",
           "split": {"DEV": "schedule dates 2026-11-03..2026-11-17", "EVAL": "2026-11-18..2026-11-23 (spent by earlier studies for other rules; used here once for a NEW policy comparison, never for selection)",
                     "holdout": "2026-11-25+ untouched except the single UVAMARQ execution fixture"},
           "coverage": {**cov, **exclusions()}, "constants": policies.CONSTANTS, "constants_hash": policies.CONST_HASH,
           "policies": pols, "alias_note": "E1 improve edge 2 is identical to E0 and is not run twice",
           "selection": {"rule": "highest DEV net $ per eligible game (executable-liquidation basis), conservative fill bound, latency 1.0 s, qty 25, among the 75 challengers (V1 excluded)",
                         "chosen": chosen, "dev_challengers_with_paired_ci_above_zero": n_ci_pos, "dev_challengers_total": len(cons),
                         "caveat": "best of 75 on DEV: its DEV number is optimistically biased; EVAL is the out-of-sample check (EVAL was spent for other rules)"},
           "main": main, "sensitivity": sens, "fixture": fx}
    return res

if __name__ == "__main__":
    chosen = sys.argv[1]; res = make_results(chosen)
    A.RESULTS.write_text(json.dumps(res, indent=1, default=str)); print("wrote", A.RESULTS, A.RESULTS.stat().st_size)
