import sys, glob, math
from pathlib import Path
sys.path.insert(0, "/Users/user/Desktop/Momento/momento-ncaab/replay_mm"); sys.path.insert(0, "/Users/user/Desktop/Momento/momento-ncaab")
import numpy as np, pandas as pd, pyarrow.parquet as pq
import data as D
OUT = Path(__file__).resolve().parents[1] / "out"; LAT = 1.0; QTY = 100.0
def fee(p, r): p = p / 100.0; return math.ceil(r * QTY * p * (1 - p) * 100 - 1e-9) / 100.0 / QTY * 100 / 100 * 100 / 100 if False else math.ceil(r * QTY * p * (1 - p) * 100 - 1e-9) / 100.0 / QTY * 100   # cents per contract for a 100-lot
def trades(d):
    nxt = (pd.Timestamp(d) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"); parts = []
    for dd in (d, nxt):
        for f in sorted(glob.glob(str(D.ARCH / f"ext/trades/date={dd}/*.parquet"))):
            parts.append(pq.read_table(f, columns=["ticker", "wall_ns", "no_price_e4", "count_h", "taker_side", "is_block_trade"], filters=[("ticker", ">=", D.PREFIX), ("ticker", "<", "KXNCAAMBTOTAL.")]).to_pandas())
    t = pd.concat(parts, ignore_index=True); t = t[~t.is_block_trade].sort_values(["ticker", "wall_ns"], kind="stable")
    return {k: (x.wall_ns.values / 1e9, x.no_price_e4.values / 1e4 * 100, x.count_h.values / 100.0, (x.taker_side.values == "yes")) for k, x in t.groupby("ticker", sort=False)}
def fill_time(tr, t0, t1, price, kind, strict):
    """first time and cumulative qty (cap QTY) of fills for a resting order. buy: YES-taker prints with no_price < price (strict) / <= ; sell: NO-taker prints with no_price > price / >="""
    if tr is None: return None
    ts, pr, q, yes = tr; lo, hi = np.searchsorted(ts, t0 + LAT), np.searchsorted(ts, t1)
    ts, pr, q, yes = ts[lo:hi], pr[lo:hi], q[lo:hi], yes[lo:hi]
    m = (yes & ((pr < price - 1e-9) if strict else (pr <= price + 1e-9))) if kind == "buy" else (~yes & ((pr > price + 1e-9) if strict else (pr >= price - 1e-9)))
    if not m.any(): return None
    cum = np.cumsum(q[m]); return ts[m], cum
def run(d, S_list):
    day = D.Day(d); tr = trades(d); nxt = (pd.Timestamp(d) + pd.Timedelta(days=1)).strftime("%Y-%m-%d"); ids = set(day.games.espn_id.astype(str)); parts = []
    for dd in (d, nxt):
        if dd >= D.HOLDOUT_FROM: continue
        for f in sorted(glob.glob(str(D.ARCH / f"norm/game_state/date={dd}/**/*.parquet"), recursive=True)):
            t = pq.read_table(f, columns=["source", "game_id", "first_seen_ns", "period", "clock_ms"]).to_pandas(); t = t[t.game_id.isin(ids) & (t.source == "espn_scoreboard") & t.period.notna()]
            if len(t): parts.append(t)
    sb = pd.concat(parts, ignore_index=True).sort_values("first_seen_ns", kind="stable"); sbg = {k: v for k, v in sb.groupby("game_id")}; rows = []
    for r in day.games.itertuples():
        gid = str(r.espn_id)
        if r.excl or gid not in sbg: continue
        s = sbg[gid]; ts = s.first_seen_ns.values / 1e9; per = s.period.values.astype(int); clk = s.clock_ms.values / 1000.0
        ih = np.nonzero((per == 1) & (clk <= 0.5))[0]; i2 = np.nonzero(per == 2)[0]
        if not len(ih) or not len(i2): continue
        t0 = float(ts[ih[0]]); t_end = float(ts[i2[0]]) - 60.0
        if t_end - t0 < 240: continue
        g = D.GameData(day, r); k0 = int(math.ceil(t0 - g.T0)); ke = int(min(g.n - 1, t_end - g.T0))
        for si in range(len(g.tickers)):
            b, a = g.nb[si, k0] * 100, g.na[si, k0] * 100
            if np.isnan(b) or np.isnan(a) or a <= b or g.age[si, k0] > 60: continue
            for strict in (True, False):
                buy_p, sell_p = b + 1, a - 1
                for S in S_list:
                    if a - b < S or sell_p - buy_p < 1: continue
                    fb = fill_time(tr.get(g.tickers[si]), t0, t_end, buy_p, "buy", strict)
                    row = dict(date=d, espn_id=gid, ticker=g.tickers[si], S=S, strict=strict, spread=a - b, bid=b, ask=a, buy_fill=0.0, sold=0.0, net=0.0, acq=0.0)
                    if fb is not None:
                        tb, cb = fb; acq = min(QTY, cb[-1]); row["buy_fill"] = acq / QTY; row["acq"] = acq
                        t_fill = float(tb[np.searchsorted(cb, min(QTY, cb[-1]) - 1e-9)]) if cb[-1] >= 1e-9 else float(tb[0])
                        fs = fill_time(tr.get(g.tickers[si]), t_fill, t_end, sell_p, "sell", strict); sold = min(acq, fs[1][-1]) if fs is not None else 0.0
                        left = acq - sold; kb = ke; bid_end = g.nb[si, kb] * 100; bid_end = 0.0 if np.isnan(bid_end) else bid_end
                        cash = -acq * buy_p - acq * fee(buy_p, .0175) / 100 * 100 / 100 + sold * sell_p - sold * fee(sell_p, .0175) + left * bid_end - left * fee(bid_end, .07)
                        cash = (-acq * buy_p - acq * fee(buy_p, .0175) + sold * sell_p - sold * fee(sell_p, .0175) + left * bid_end - left * fee(bid_end, .07))
                        row.update(sold=sold / acq if acq else 0.0, net=cash, left_share=left / acq if acq else 0.0)
                    rows.append(row)
        del g
    df = pd.DataFrame(rows); df.to_parquet(OUT / f"{d}.parquet"); print(d, len(df), flush=True); del day
if __name__ == "__main__":
    for d in sys.argv[1:]: run(d, (4, 6, 8, 10))
