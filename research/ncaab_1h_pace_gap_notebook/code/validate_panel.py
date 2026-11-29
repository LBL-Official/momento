"""Measurement check: are the archive's 1 Hz panel quotes (the source of every bid / ask / spread in the late entries) the same as the exchange book at the same instant?
Compare, at each S3 book-checkpoint instant in the 20 minutes before the 5-minute mark, the checkpoint's best NO bid / best NO ask (exact, full book) with the panel quote as-of that instant.
Output data/panel_validation.parquet."""
import glob, sys
from pathlib import Path
import numpy as np, pandas as pd, pyarrow.parquet as pq
NB = Path(__file__).resolve().parents[1]; ARCH = Path.home() / "MomentoArchive/ncaab/h2pace"
E = pd.concat([pd.read_parquet(f, columns=["date", "espn_id", "ticker", "mark", "t0"]) for f in sorted(glob.glob(str(NB / "data/late_entries/*.parquet")))]); E = E[E["mark"] == 5].drop_duplicates(["ticker"])
rows = []
for d, ed in E.groupby("date"):
    q = pq.read_table(ARCH / f"panel/quotes/{d}.parquet", columns=["ticker", "wall_ns", "yes_bid_e4", "yes_ask_e4"], filters=[("ticker", ">=", "KXNCAAMBTOTAL-"), ("ticker", "<", "KXNCAAMBTOTAL.")]).to_pandas().sort_values(["ticker", "wall_ns"], kind="stable")
    qd = {t: (x.wall_ns.values / 1e9, x.yes_bid_e4.values / 100.0, x.yes_ask_e4.values / 100.0) for t, x in q.groupby("ticker", sort=False)}; del q
    t0 = dict(zip(ed.ticker, ed.t0)); hrs = set()
    for t in ed.t0: 
        for tt in (t, t - 1200): ts = pd.Timestamp(tt, unit="s", tz="UTC"); hrs.add((ts.strftime("%Y-%m-%d"), ts.hour))
    ck = pd.concat([pd.read_parquet(p) for p in (NB / f"data/depth/ckpt_{a}_{h:02d}.parquet" for a, h in sorted(hrs)) if p.exists()], ignore_index=True)
    ck = ck[ck.ticker.isin(t0)]
    for (w, tk), g in ck.groupby(["wall_ns", "ticker"]):
        ts_ = w / 1e9
        if not (t0[tk] - 1200 <= ts_ <= t0[tk]) or tk not in qd: continue
        no = g[g.side == "no"]; ye = g[g.side == "yes"]
        if not len(no) or not len(ye): continue
        ck_bid = no.price_e4.max() / 100.0; ck_ask = 100 - ye.price_e4.max() / 100.0
        T, YB, YA = qd[tk]; j = np.searchsorted(T, ts_, side="right") - 1
        if j < 0: continue
        pb, pa = 100 - YA[j], 100 - YB[j]; rows.append(dict(date=d, ticker=tk, ck_bid=ck_bid, ck_ask=ck_ask, p_bid=pb, p_ask=pa, p_age=ts_ - T[j]))
V = pd.DataFrame(rows); V["ck_spread"] = V.ck_ask - V.ck_bid; V["p_spread"] = V.p_ask - V.p_bid; V.to_parquet(NB / "data/panel_validation.parquet")
print(len(V), "comparisons;", "spread checkpoint mean %.2f median %.1f | panel mean %.2f median %.1f" % (V.ck_spread.mean(), V.ck_spread.median(), V.p_spread.mean(), V.p_spread.median()))
print("bid equal %.0f%%, ask equal %.0f%%" % (100 * (V.ck_bid == V.p_bid).mean(), 100 * (V.ck_ask == V.p_ask).mean()))
