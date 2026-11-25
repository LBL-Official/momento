"""Secondary result (PROTOCOL.md §9): price-path first passage after an under entry, and print-based capacity.
Kept apart from settlement EV. Reads panel/ladder_scored.parquet (analysis.py), panel/quotes/<date>.parquet, the
scoreboard feed and ext/trades. Writes results/H4_path.csv, results/H5_capacity.csv and appends to RESULTS.md.

  uv run --with pandas --with numpy --with pyarrow --with duckdb python path.py [--dev-only]
"""
import json
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

HERE = Path(__file__).parent
CFG = json.loads((HERE / "config_frozen.json").read_text())
ROOT = Path.home() / "MomentoArchive/ncaab/h2pace"
P, R = ROOT / "panel", HERE / "results"
NS = 1_000_000_000


def fee(p, rate, n=100):
    return np.ceil(rate * n * p * (1 - p) * 100 - 1e-9) / 100 / n


def main():
    dev_only = "--dev-only" in sys.argv
    L = pd.read_parquet(P / "ladder_scored.parquet")
    L = L[(L.panel == "PRIMARY") & L.primary_strike & L.no_ask_taker.notna()]
    if dev_only:
        L = L[L.split == "DEV"]
    con = duckdb.connect()
    con.sql("set memory_limit='1500MB'; set threads=2")
    con.execute("create temp table tk(t varchar)")
    con.executemany("insert into tk values (?)", [(t,) for t in L.ticker.unique()])
    q = con.sql(f"""select ticker, wall_ns, yes_ask_e4 from read_parquet('{P}/quotes/*.parquet')
                   where ticker in (select t from tk) order by ticker, wall_ns""").df()
    qi = {t: (g.wall_ns.to_numpy(), g.yes_ask_e4.to_numpy()) for t, g in q.groupby("ticker")}
    sb = con.sql(f"""select game_id espn_id, first_seen_ns, period, clock_ms from
                   read_parquet('{ROOT}/norm/game_state/**/*.parquet', hive_partitioning=true)
                   where source='espn_scoreboard' order by game_id, first_seen_ns""").df()
    sb = sb[sb.espn_id.isin(L.espn_id)]
    sbg = dict(tuple(sb.groupby("espn_id")))
    rows = []
    for r in L.itertuples():
        w, ya = qi.get(r.ticker, (np.array([]), np.array([])))
        t0 = r.t_dec + CFG["latency_s"] * NS
        entry = r.no_ask_taker
        s = sbg[r.espn_id]
        for h in CFG["path"]["horizons_min"]:
            c_end = r.clock_s - 60 * h
            after = s[(s.first_seen_ns > t0) & ((s.period > 2) | ((s.period == 2) & (s.clock_ms <= c_end * 1000)))]
            t_end = int(after.first_seen_ns.iloc[0]) if len(after) else int(s.first_seen_ns.iloc[-1])
            sel = (w > t0) & (w <= t_end)
            nobid = 1 - ya[sel] / 1e4
            tw = w[sel]
            for tgt in CFG["path"]["targets_c"]:
                stop = CFG["path"]["stop_c"] / 100
                gain = nobid - entry
                hit_i = np.argmax(gain >= tgt / 100) if (gain >= tgt / 100).any() else None
                stop_i = np.argmax(gain <= stop) if (gain <= stop).any() else None
                if hit_i is not None and (stop_i is None or hit_i < stop_i):
                    out, px, tt = "TARGET", nobid[hit_i], (tw[hit_i] - t0) / NS
                elif stop_i is not None:
                    out, px, tt = "STOP", nobid[stop_i], (tw[stop_i] - t0) / NS
                else:
                    out, px, tt = "HORIZON", (nobid[-1] if len(nobid) else np.nan), (t_end - t0) / NS
                net = 100 * (px - entry - fee(entry, CFG["fees"]["taker"]) - fee(px, CFG["fees"]["taker"]))
                rows.append({"espn_id": r.espn_id, "split": r.split, "z": r.z, "raw_accel": r.raw_accel,
                             "U1": (r.z >= CFG["rule_U1"]["z_min"]) and (r.raw_accel >= CFG["rule_U1"]["raw_accel_min"]),
                             "horizon_min": h, "target_c": tgt, "outcome": out, "secs": tt, "net_c_taker_both": net,
                             "settle_net_c": 100 * (r.y - entry - fee(entry, CFG["fees"]["taker"]))})
    d = pd.DataFrame(rows)
    agg = (d.groupby(["split", "U1", "horizon_min", "target_c"])
           .agg(games=("espn_id", "nunique"), p_target=("outcome", lambda x: (x == "TARGET").mean()),
                p_stop=("outcome", lambda x: (x == "STOP").mean()), median_secs_to_target=("secs", "median"),
                path_net_c=("net_c_taker_both", "mean"), settle_net_c=("settle_net_c", "mean"))
           .reset_index())
    R.mkdir(exist_ok=True)
    agg.to_csv(R / ("H4_path_DEVDEBUG.csv" if dev_only else "H4_path.csv"), index=False)
    # print capacity: contracts printed on the strike within 60 s after entry (no depth sizes are in the
    # projected quote table; depth at the 800-contract scale is therefore UNRESOLVED from quotes alone)
    tr = con.sql(f"""select ticker, wall_ns, yes_price_e4, count_h, taker_side
                    from read_parquet('{ROOT}/ext/trades/*/*.parquet') where ticker in (select t from tk)""").df()
    tg = dict(tuple(tr.groupby("ticker")))
    cap = []
    for r in L.itertuples():
        t = tg.get(r.ticker)
        t0 = r.t_dec
        if t is None:
            cap.append({"espn_id": r.espn_id, "split": r.split, "prints_60s": 0, "contracts_60s": 0}); continue
        w = t[(t.wall_ns > t0) & (t.wall_ns <= t0 + 60 * NS)]
        w5 = t[(t.wall_ns > t0) & (t.wall_ns <= t0 + 300 * NS)]
        at5 = w5[(w5.yes_price_e4 / 1e4) >= 1 - r.no_ask_taker - 1e-9]
        # contracts at a NO price <= our taker entry (YES price >= 1 - entry): volume we could have competed for
        at = w[(w.yes_price_e4 / 1e4) >= 1 - r.no_ask_taker - 1e-9]
        cap.append({"espn_id": r.espn_id, "split": r.split, "U1": (r.z >= 1) and (r.raw_accel >= 0.3),
                    "prints_60s": len(w), "contracts_60s": w.count_h.sum() / 100,
                    "contracts_at_or_better_60s": at.count_h.sum() / 100,
                    "contracts_300s": w5.count_h.sum() / 100, "contracts_at_or_better_300s": at5.count_h.sum() / 100})
    c = pd.DataFrame(cap)
    cagg = c.groupby(["split", "U1"]).agg(rows=("espn_id", "size"), median_contracts_60s=("contracts_60s", "median"),
                                          p_ge_800_at_or_better=("contracts_at_or_better_60s", lambda x: (x >= 800).mean()),
                                          median_at_or_better=("contracts_at_or_better_60s", "median"),
                                          median_contracts_300s=("contracts_300s", "median"),
                                          p_ge_800_at_or_better_300s=("contracts_at_or_better_300s", lambda x: (x >= 800).mean())).reset_index()
    cagg.to_csv(R / ("H5_capacity_DEVDEBUG.csv" if dev_only else "H5_capacity.csv"), index=False)
    print(agg.round(3).to_markdown(index=False)); print(cagg.round(3).to_markdown(index=False))
    if not dev_only:
        with open(R / "RESULTS.md", "a") as f:
            f.write("\n\n**H4_path (secondary; first passage on executable NO bid, taker fees both sides)**\n\n")
            f.write(agg.round(3).to_markdown(index=False))
            f.write("\n\n**H5_capacity (prints within 60 s after decision; depth sizes not in projected data)**\n\n")
            f.write(cagg.round(3).to_markdown(index=False))


if __name__ == "__main__":
    main()
