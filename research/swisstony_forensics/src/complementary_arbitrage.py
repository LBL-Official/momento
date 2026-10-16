"""Strategy A: complementary-token (YES+NO) pair construction, measured from the wallet's own fills.

For every binary market, buys of outcome 0 and outcome 1 are replayed in
chronological order and matched FIFO against the opposite side's unmatched
lots. Each match is one completed pair with
    pair_cost = p_first_leg + p_second_leg,   E_pair = 1 - pair_cost - fees/share,
    wait_s    = time the first leg sat unpaired.
Unmatched lots at the end are the directional residual. Fill order inside one
block timestamp is the API's served order (block-level; intra-block order is
not observable from the Data API).

Outputs
  data/normalized/pair_matches.parquet   one row per FIFO match (all leagues)
  data/normalized/inventory_path.parquet per target-league market: net exposure after every fill
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM  # noqa: E402


def load(con) -> pd.DataFrame:
    return con.execute(f"""
        select fill_uid, condition_id, coalesce(tok_side, outcome_index) side, ts, price, size, fee, role,
               league, game_key, market_type, phase, payout, tx_hash
        from read_parquet('{NORM / 'fills_enriched.parquet'}')
        where coalesce(tok_side, outcome_index) in (0, 1)
        order by condition_id, ts, day, page desc, idx desc""").df()


def fifo_pairs(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    out = {k: [] for k in ("condition_id", "uid1", "uid2", "t1", "t2", "qty", "p1", "p2", "f1", "f2", "role1",
                           "role2", "side1", "same_tx", "phase2")}
    inv = {k: [] for k in ("fill_uid", "condition_id", "ts", "net0", "unpaired_cost", "paired_qty")}
    target = df["game_key"].notna().to_numpy()
    cond = df["condition_id"].to_numpy()
    side = df["side"].to_numpy().astype(int)
    ts = df["ts"].to_numpy()
    px = df["price"].to_numpy()
    sz = df["size"].to_numpy()
    fee = df["fee"].to_numpy()
    role = df["role"].to_numpy()
    tx = df["tx_hash"].to_numpy()
    phase = df["phase"].to_numpy()
    uid = df["fill_uid"].to_numpy()
    starts = np.flatnonzero(np.r_[True, cond[1:] != cond[:-1]])
    ends = np.r_[starts[1:], len(df)]
    for s, e in zip(starts, ends):
        q = ([], [])  # open lots per side: [ts, price, remaining, fee_per_share, role, tx, fill_uid]
        head = [0, 0]
        paired = 0.0
        net0 = 0.0
        for i in range(s, e):
            k = side[i]
            o = 1 - k
            rem = sz[i]
            fps = fee[i] / sz[i] if sz[i] else 0.0
            lots = q[o]
            while rem > 1e-9 and head[o] < len(lots):
                lot = lots[head[o]]
                m = min(rem, lot[2])
                out["condition_id"].append(cond[i]); out["uid1"].append(lot[6]); out["uid2"].append(uid[i])
                out["t1"].append(lot[0]); out["t2"].append(ts[i])
                out["qty"].append(m); out["p1"].append(lot[1]); out["p2"].append(px[i])
                out["f1"].append(lot[3]); out["f2"].append(fps); out["role1"].append(lot[4])
                out["role2"].append(role[i]); out["side1"].append(o); out["same_tx"].append(lot[5] == tx[i])
                out["phase2"].append(phase[i])
                lot[2] -= m
                rem -= m
                paired += m
                if lot[2] <= 1e-9:
                    head[o] += 1
            if rem > 1e-9:
                q[k].append([ts[i], px[i], rem, fps, role[i], tx[i], uid[i]])
            net0 += sz[i] if k == 0 else -sz[i]
            if target[i]:
                uc = sum(l[2] * l[1] for side_lots, h in zip(q, head) for l in side_lots[h:])
                inv["fill_uid"].append(uid[i]); inv["condition_id"].append(cond[i]); inv["ts"].append(ts[i])
                inv["net0"].append(net0); inv["unpaired_cost"].append(uc); inv["paired_qty"].append(paired)
    return pd.DataFrame(out), pd.DataFrame(inv)


def main() -> None:
    con = duckdb.connect()
    df = load(con)
    print(f"{len(df):,} binary-market buys", flush=True)
    pairs, inv = fifo_pairs(df)
    pairs["pair_cost"] = pairs["p1"] + pairs["p2"]
    pairs["wait_s"] = pairs["t2"] - pairs["t1"]
    pairs["edge_gross"] = 1 - pairs["pair_cost"]
    pairs["edge_net"] = pairs["edge_gross"] - pairs["f1"] - pairs["f2"]
    meta = con.execute(f"""select condition_id, league, game_key, market_type
                           from read_parquet('{NORM / 'markets.parquet'}')""").df()
    pairs = pairs.merge(meta, on="condition_id", how="left")
    pairs.to_parquet(NORM / "pair_matches.parquet", index=False)
    inv.to_parquet(NORM / "inventory_path.parquet", index=False)
    print(f"{len(pairs):,} pair matches; {len(inv):,} inventory points")


if __name__ == "__main__":
    main()
