"""FIRST78_67 on NCAAB, 2H first-10 window (period==2 and 600<=clock_remaining<=1200). Same engine as backtest.py."""
import glob, json, os
from datetime import datetime, timezone
import pandas as pd
import backtest_e76 as B

ROOT = "/Users/user/Desktop/Momento/Backtesting Suite/Data/NCAAB/2025-2026/warehouse/normalized/ncaab"
OUT = os.path.dirname(os.path.abspath(__file__))


def load_pbp(espn_id):
    f = f"{ROOT}/pbp/plays/{espn_id}.json"
    if not os.path.exists(f):
        return None
    d = json.load(open(f))
    if not d.get("wallclock_available"):
        return None
    rows = []
    for p in d["plays"]:
        wc, ck = p.get("wallclock"), p.get("clock")
        if not wc or not ck or p.get("period") is None:
            continue
        try:
            m, s = ck.split(":"); rem = int(m) * 60 + float(s)
            ts = datetime.fromisoformat(wc.replace("Z", "+00:00")).timestamp()
            rows.append((ts, int(p["period"]), rem, int(p["homeScore"]), int(p["awayScore"]), p.get("type_text")))
        except (ValueError, TypeError):
            continue
    if not rows:
        return None
    return pd.DataFrame(sorted(rows, key=lambda r: r[0]), columns=["ts", "period", "rem", "sh", "sa", "atype"])


def main():
    games = pd.read_parquet(f"{ROOT}/games/ncaab_games.parquet").sort_values("game_date")
    mk = pd.read_parquet(f"{ROOT}/markets/markets.parquet").set_index("ticker")
    xw = {x["event_id"]: x for x in json.load(open(f"{ROOT}/pbp/game_crosswalk.json"))}
    cf = {os.path.basename(f)[:-8]: f for f in glob.glob(f"{ROOT}/candles_1m/*/*.parquet")}
    trades, skips = [], []
    for g in games.itertuples():
        x = xw.get(g.event_id)
        if not x or x.get("match_status") != "MATCHED":
            skips.append((g.event_id, "NO_PBP_MATCH")); continue
        pbp = load_pbp(x["espn_game_id"])
        if pbp is None:
            skips.append((g.event_id, "NO_PBP_CLOCK")); continue
        cands = []
        for t in g.market_tickers.split(","):
            if t not in cf:
                continue
            status, ci, q = B.scan_contract(B.prep_bars(cf[t]))
            if status != "CROSSED":
                skips.append((t, status)); continue
            ts, bid, ask, low = q[ci]
            st = B.state_at(pbp, ts)
            if st is None:
                skips.append((t, "NO_STATE_AT_SIGNAL")); continue
            r, lag = st
            if lag > 600:
                skips.append((t, "PBP_STALE")); continue
            period, rem = int(r.period), float(r.rem)
            if period == 1 and 0 < rem <= 600:
                win = "H1_2"
            elif period == 2 and 600 <= rem <= 1200:
                win = "H2_1"
            else:
                skips.append((t, f"OUT_OF_WINDOW_P{period}")); continue
            if bid >= B.TOP_OUT or ask >= B.TOP_OUT:
                skips.append((t, "TOP_OUT")); continue
            team = t.rsplit("-", 1)[1]
            is_home = team == g.home_team_code
            diff = (r.sh - r.sa) if is_home else (r.sa - r.sh)
            cands.append(dict(ticker=t, ts=ts, bid=bid, ask=ask, low=low, q=q, ci=ci, period=period, rem=rem,
                              win=win, diff=int(diff), is_home=is_home, lag=lag, sh=int(r.sh), sa=int(r.sa)))
        if not cands:
            continue
        c = sorted(cands, key=lambda d: (d["ts"], d["ticker"]))[0]
        stop = next(((ts, bid) for ts, bid, ask, low in c["q"][c["ci"] + 1:] if bid <= B.STOP), None)
        payout = float(mk.loc[c["ticker"], "settlement_value_e4"]) / 100.0
        e_obs = c["bid"]; fa, fo = B.fee_cents(B.ENTRY), B.fee_cents(e_obs)
        if stop:
            net_a = B.STOP - B.ENTRY - fa - B.fee_cents(B.STOP)
            net_o = stop[1] - e_obs - fo - B.fee_cents(stop[1]); outcome = "STOP"
        else:
            net_a = payout - B.ENTRY - fa; net_o = payout - e_obs - fo
            outcome = "HOLD_WIN" if payout > 0 else "HOLD_LOSS"
        trades.append(dict(
            event_id=g.event_id, game_date=g.game_date, phase=g.season_phase, ticker=c["ticker"],
            nba_game_id=x["espn_game_id"], signal_ts=c["ts"], window=c["win"], period=c["period"], clock_rem_s=c["rem"],
            pbp_lag_s=c["lag"], is_home=c["is_home"], score_home=c["sh"], score_away=c["sa"], diff_at_entry=c["diff"],
            entry_bid=e_obs, entry_ask=c["ask"], intrabar_ambiguity=c["low"] <= B.STOP, outcome=outcome,
            stop_close=stop[1] if stop else None, stop_minutes_after=(stop[0] - c["ts"]) / 60 if stop else None,
            team_won_game=payout > 0, settle_cents=payout, net_assumed_c=net_a, net_observed_c=net_o,
            cost_assumed_c=B.ENTRY + fa, cost_observed_c=e_obs + fo,
            sample="OOS" if g.game_date >= B.OOS_START else "RESEARCH"))
    df = pd.DataFrame(trades); df.to_csv(f"{OUT}/trades_ncaab_e76.csv", index=False)
    sk = pd.DataFrame(skips, columns=["key", "reason"]); sk.to_csv(f"{OUT}/skips_ncaab_e76.csv", index=False)
    print(len(df), df["sample"].value_counts().to_dict(), df.outcome.value_counts().to_dict())
    print(sk.reason.value_counts().to_dict())
    print(df.diff_at_entry.describe().round(1).to_dict())

if __name__ == '__main__':
    main()
