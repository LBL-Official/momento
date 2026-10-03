"""Hedge variant of FIRST78_67 on the same trades (NBA + NCAAB).
After the first later quality A close <=67 (trigger at T0, close c0): buy 1 opponent YES (limit order)
  limit L = min(100 - c0, 45); each later A quality close c: L = min(max(L, 100 - c), 45) (ascending only)
  A close < 55 => MARKET DUMP: sell A at that close, cancel hedge.
  hedge fills in first opponent bar (end_ts > T0) with yes_ask_low <= L (the limit in force at that bar's start).
  fill price: CONSERVATIVE = L ; OPTIMISTIC = min(L, opponent ask close of that bar)
  hedged P&L (held to settlement, exactly one side pays 100) = 100 - entry - pB - fee(entry) - fee(pB)
  never filled and no dump => unhedged hold to settlement (A pays 100 or 0).
Fees 0.0175*p*(1-p) per contract per matched order; no settlement fee. Candle path is not a fill.
"""
import glob, os
import numpy as np, pandas as pd
import backtest as B

OUT = os.path.dirname(os.path.abspath(__file__))
CAP, DUMP = 45, 55
SPORTS = {
    "NBA": dict(root=B.NORM, games=f"{B.NORM}/games/nba_games.parquet", trades="trades.csv"),
    "NCAAB": dict(root="/Users/user/Desktop/Momento/Backtesting Suite/Data/NCAAB/2025-2026/warehouse/normalized/ncaab",
                  games="/Users/user/Desktop/Momento/Backtesting Suite/Data/NCAAB/2025-2026/warehouse/normalized/ncaab/games/ncaab_games.parquet",
                  trades="trades_ncaab_all.csv"),
}


def run(sport, cfg):
    t = pd.read_csv(f"{OUT}/{cfg['trades']}")
    g = pd.read_parquet(cfg["games"]).set_index("event_id")
    mk = pd.read_parquet(f"{cfg['root']}/markets/markets.parquet").set_index("ticker")
    cf = {os.path.basename(f)[:-8]: f for f in glob.glob(f"{cfg['root']}/candles_1m/*/*.parquet")}
    rows = []
    for r in t.itertuples():
        a = r.ticker
        opp = [x for x in g.loc[r.event_id, "market_tickers"].split(",") if x != a]
        base = dict(sport=sport, event_id=r.event_id, ticker=a, sample=r.sample, diff_at_entry=r.diff_at_entry,
                    entry_bid=r.entry_bid, net_stop_assumed=r.net_assumed_c, net_stop_observed=r.net_observed_c,
                    stop_outcome=r.outcome)
        if r.outcome != "STOP":
            rows.append(dict(base, hedge_outcome="NO_TRIGGER", hedge_net_assumed_cons=r.net_assumed_c,
                             hedge_net_observed_cons=r.net_observed_c, hedge_net_assumed_opt=r.net_assumed_c,
                             hedge_net_observed_opt=r.net_observed_c, pB_cons=np.nan, pB_opt=np.nan))
            continue
        if not opp or opp[0] not in cf:
            rows.append(dict(base, hedge_outcome="NO_OPP_CANDLES")); continue
        _, _, q = B.scan_contract(B.prep_bars(cf[a]))
        qa = [b for b in q if b[0] > r.signal_ts]
        trig = next(b for b in qa if b[1] <= B.STOP)
        T0, c0 = trig[0], trig[1]
        later = [b for b in qa if b[0] > T0]
        ob = B.prep_bars(cf[opp[0]]); ob = ob[ob.end_period_ts > T0]
        payout = float(mk.loc[a, "settlement_value_e4"]) / 100.0
        res = {}
        for mode in ("cons", "opt"):
            if c0 < DUMP:
                res[mode] = ("DUMP_AT_TRIGGER", None, c0); continue
            L = min(100 - c0, CAP); li = 0; out = None
            for b in ob.itertuples():
                # update limit with A closes strictly before this bar's end minus one minute (known at bar start)
                while li < len(later) and later[li][0] <= b.end_period_ts - 60:
                    c = later[li][1]; li += 1
                    if c < DUMP:
                        out = ("DUMP", None, c); break
                    L = min(max(L, 100 - c), CAP)
                if out: break
                ask_low = b.yes_ask_low_e4 // 100
                if ask_low < 100 and ask_low <= L:
                    p = L if mode == "cons" else min(L, b.yes_ask_close_e4 // 100 if b.yes_ask_close_e4 < 10000 else L)
                    out = ("HEDGED", p, None); break
            res[mode] = out or ("UNHEDGED_HOLD", None, None)
        k, _, _ = res["cons"]
        rec = dict(base, hedge_outcome=k, trigger_close=c0)
        for mode in ("cons", "opt"):
            k, p, dc = res[mode]
            for lay, e in (("assumed", B.ENTRY), ("observed", r.entry_bid)):
                fe = B.fee_cents(e)
                if k == "HEDGED":
                    n = 100 - e - p - fe - B.fee_cents(p)
                elif k.startswith("DUMP"):
                    n = dc - e - fe - B.fee_cents(dc)
                else:
                    n = payout - e - fe
                rec[f"hedge_net_{lay}_{mode}"] = n
            rec[f"pB_{mode}"] = p if p is not None else np.nan
            rec[f"outcome_{mode}"] = k
        rows.append(rec)
    return pd.DataFrame(rows)


if __name__ == "__main__":
    df = pd.concat([run(s, c) for s, c in SPORTS.items()])
    df.to_csv(f"{OUT}/hedge_trades_combined.csv", index=False)
    print(df.groupby(["sport", "hedge_outcome"]).size().to_string())
