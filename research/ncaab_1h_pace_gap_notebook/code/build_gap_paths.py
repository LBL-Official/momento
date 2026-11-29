"""Gap trajectories after the half, and what the NO bid did meanwhile. READ-ONLY on the study outputs.
gw arrays (ncaab_pace_gap_ladder_v2/out/gw): per window, 5-second blocks from the anchor: [market-implied total I, score S, regulation minutes left].
entry paths (ncaab_2h_acceleration_v1/out/entries/*_paths.npz): per entry, 5-second blocks from the entry second: [NO bid max, min, last] in cents (-1 = no quote).
gap(t) = [(I - S) / left] / [S / (40 - left)] - 1 (desk definition). Outputs data/gap_paths_1h.parquet (game level) and data/entry_moves_1h.parquet (entry level)."""
import glob, math
from pathlib import Path
import numpy as np, pandas as pd
R = Path("/Users/user/Desktop/Momento/research"); GW = R / "ncaab_pace_gap_ladder_v2/out/gw"; EN = R / "ncaab_2h_acceleration_v1/out/entries"; D = Path(__file__).resolve().parents[1] / "data"
BLK = 5; WALL = [0.5, 1, 2, 5, 10, 15, 20, 30, 45, 60]; LEFT = [15, 10, 5, 2]
G1 = pd.read_parquet(D / "games_1h.parquet"); GAMES = set(G1.espn_id)

def gap_fn(I, S, left):
    e = 40.0 - left
    with np.errstate(all="ignore"): return np.where((left > 0.5) & (e > 0.5) & (S > 0) & np.isfinite(I), ((I - S) / left) / (S / e) - 1, np.nan)
def at(a, b, back=12):
    """value of series a at block b, searching back up to `back` blocks for a finite value"""
    for k in range(back + 1):
        if 0 <= b - k < len(a) and np.isfinite(a[b - k]): return float(a[b - k])
    return np.nan
def bid_at(p, b, back=24):
    for k in range(back + 1):
        j = b - k
        if 0 <= j < len(p) and p[j] >= 0: return float(p[j])
    return np.nan
def first_left(left, tgt):
    ok = np.nonzero(np.isfinite(left) & (left <= tgt))[0]; return int(ok[0]) if len(ok) else None

games, moves = [], []
for gwp in sorted(glob.glob(str(GW / "*.parquet"))):
    stem = Path(gwp).stem; enp = EN / f"{stem}.parquet"; pap = EN / f"{stem}_paths.npz"
    if not enp.exists() or not pap.exists(): continue
    m = pd.read_parquet(gwp).reset_index(drop=True); A = np.load(GW / f"{stem}.npz")["a"]; e = pd.read_parquet(enp).reset_index(drop=True); P = np.load(pap)["p"]
    assert len(m) == len(A) and len(e) == len(P), stem
    for i, r in m[m.window == "HALF"].iterrows():
        gid = r.espn_id
        if gid not in GAMES: continue
        I, S, L = A[i, 0].astype(float), A[i, 1].astype(float), A[i, 2].astype(float); g = gap_fn(I, S, L)
        row = dict(espn_id=gid, t_anchor=float(r.t_anchor), gap0=float(g[0]) if np.isfinite(g[0]) else np.nan, I0=float(I[0]), S0=float(S[0]))
        for w in WALL:
            b = int(w * 60 / BLK); row[f"gap_w{w}"] = at(g, b); row[f"I_w{w}"] = at(I, b); row[f"S_w{w}"] = at(S, b); row[f"left_w{w}"] = at(L, b)
        for t in LEFT:
            b = first_left(L, t)
            if b is None: continue
            row[f"gap_L{t}"] = at(g, b); row[f"I_L{t}"] = at(I, b); row[f"S_L{t}"] = at(S, b); row[f"t_L{t}"] = b * BLK
        games.append(row)
        ee = e[(e.espn_id == gid) & (e.window == "HALF")]
        for k in ee.index:
            q = P[k, 2].astype(float); off = int(max(0, (ee.at[k, "t_entry"] - r.t_anchor) // BLK)); rec = dict(espn_id=gid, ticker=ee.at[k, "ticker"], strike=ee.at[k, "strike"], atm_offset=int(ee.at[k, "atm_offset"]), entry_c=float(ee.at[k, "no_bid"]), no_wins=int(bool(ee.at[k, "no_wins"])))
            for w in WALL: rec[f"bid_w{w}"] = bid_at(q, int(w * 60 / BLK) - off) if int(w * 60 / BLK) >= off else np.nan
            for t in LEFT:
                b = first_left(L, t); rec[f"bid_L{t}"] = bid_at(q, b - off) if b is not None and b >= off else np.nan
            nto = ee.at[k, "nxt_to_s"]; rec["bid_nto"] = bid_at(q, int(nto // BLK)) if np.isfinite(nto) else np.nan
            moves.append(rec)
GP = pd.DataFrame(games); EM = pd.DataFrame(moves)
GP.to_parquet(D / "gap_paths_1h.parquet"); EM.to_parquet(D / "entry_moves_1h.parquet")
chk = GP.merge(G1[["espn_id", "gap"]], on="espn_id"); print(len(GP), "games;", len(EM), "entries; gap0 vs table max abs diff:", float((chk.gap0 - chk.gap).abs().max()))
print(GP[["gap0", "gap_w5", "gap_L10", "gap_L5"]].describe().round(3))
