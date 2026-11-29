"""Attach L2 depth from the S3 5-minute book checkpoints to the late entries. A checkpoint is a snapshot at most 5 minutes (+ a few seconds) before the mark: depth SHAPE is approximate, L1 prices stay exact (1 Hz quotes).
Output data/late_depth.parquet keyed by (espn_id, ticker, mark): ck_age_s, ck_bid_px, ck_bid_sz (NO best bid size, contracts), ck_sz_at_bid (size at our L1 bid price), ck_bid_cum3 (within 3c of our bid), ck_ask_px, ck_ask_sz, ck_ask_cum3, ck_book_levels."""
import glob, sys
from pathlib import Path
import numpy as np, pandas as pd
NB = Path(__file__).resolve().parents[1]; DEP = NB / "data/depth"
E = pd.concat([pd.read_parquet(f, columns=["date", "espn_id", "ticker", "mark", "t0", "bid", "ask"]) for f in sorted(glob.glob(str(NB / "data/late_entries/*.parquet")))])
E = E[E["mark"].isin([5, 10, 15])].reset_index(drop=True)
def load(d, h):
    p = DEP / f"ckpt_{d}_{h:02d}.parquet"
    return pd.read_parquet(p) if p.exists() else pd.DataFrame(columns=["wall_ns", "ticker", "side", "price_e4", "qty_h"])
rows = []; cache = {}
for hour, grp in E.groupby(E.t0.map(lambda t: pd.Timestamp(t, unit="s", tz="UTC").floor("h"))):
    ck = pd.concat([load(h.strftime("%Y-%m-%d"), h.hour) for h in (hour - pd.Timedelta(hours=1), hour)], ignore_index=True)
    if not len(ck): continue
    walls = np.sort(ck.wall_ns.unique()); ck = ck.sort_values(["wall_ns", "ticker", "side", "price_e4"]); idx = {k: g for k, g in ck.groupby(["wall_ns", "ticker"], sort=False)}
    for r in grp.itertuples():
        w = walls[walls <= r.t0 * 1e9]
        if not len(w): continue
        w = w[-1]; age = r.t0 - w / 1e9
        if age > 330: continue
        g = idx.get((w, r.ticker))
        if g is None: continue
        no = g[g.side == "no"]; ye = g[g.side == "yes"]; o = dict(espn_id=r.espn_id, ticker=r.ticker, mark=r.mark, ck_age_s=age, ck_book_levels=len(g))
        if len(no):
            px = no.price_e4.values / 100.0; q = no.qty_h.values / 100.0; j = np.argmax(px); o.update(ck_bid_px=float(px[j]), ck_bid_sz=float(q[j]), ck_sz_at_bid=float(q[np.isclose(px, r.bid)].sum()), ck_bid_cum3=float(q[(px >= r.bid - 3) & (px <= r.bid)].sum()), ck_bid_tot=float(q.sum()))
        if len(ye):
            px = ye.price_e4.values / 100.0; q = ye.qty_h.values / 100.0; j = np.argmax(px); o.update(ck_ask_px=float(100 - px[j]), ck_ask_sz=float(q[j]), ck_ask_cum3=float(q[px >= px[j] - 3].sum()), ck_ask_tot=float(q.sum()))
        rows.append(o)
D = pd.DataFrame(rows); D.to_parquet(NB / "data/late_depth.parquet"); print(len(D), "of", len(E), "entries with a checkpoint <= 330 s old;", D[["ck_age_s", "ck_bid_sz", "ck_sz_at_bid", "ck_ask_sz"]].describe().round(1).to_string())
