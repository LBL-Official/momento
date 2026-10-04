"""Historical evidence for the LIVE trigger (first real-time in-game midpoint >= 78c) versus the frozen
research trigger (1-minute BID close up-cross, quality-filtered).

DATA LIMIT (stated on every number): the warehouse holds 1-minute CANDLESTICK_TOP_OF_BOOK bars
(bid/ask open-high-low-close), NOT tick or book snapshots. A real-time midpoint cannot be
reconstructed exactly. Every live-like cohort below is therefore labelled PROXY_NOT_EXACT and is
reported as three bounds:

  LOWER_DEFINITE : first in-game minute where a midpoint >= 78 definitely existed: the open mid,
                   the close mid, or the minute-low mid ((bid_low + ask_low)/2, true at every instant)
  CLOSE          : first in-game minute whose CLOSE mid >= 78 (one observed instant per minute)
  UPPER_POSSIBLE : first in-game minute where a midpoint >= 78 was merely possible
                   ((bid_high + ask_high)/2 >= 78; bid_high and ask_high need not coincide)

Same global-first-touch semantics as the fleet: one touch per game, either contract, in-game bars
only (pregame never counts), classified by the game state at the touch; a touch outside the lane
windows consumes the game; a touch at mid >= 85 is not admitted.

Outcome model (identical for every cohort, so cohorts are comparable; CANDLE PATH, NOT A FILL):
  entry 78c assumed (maker). After entry, the first later minute whose OPPONENT close mid >= 36c is the
  live hedge trigger (mid2 >= 72). Triggered: pair by buying the opponent at its ask close if <= 50c
  (hard ceiling): net = 100 - 78 - pB; if the ask is above the ceiling: sell A at its bid close.
  Not triggered: hold to settlement. Fees: 0.0175*p*(1-p) per maker leg, 0.07*p*(1-p) for a taker sale.
  The real engine also compares pairing with direct exit and has 15 s / 60 s timers; minute bars cannot
  reproduce that, so EV here is a transparent proxy, not a backtest of the live engine.
"""
import collections
import csv
import glob
import importlib.util
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import backtest as B  # noqa: E402
import backtest_ncaab as N  # noqa: E402

OUT = os.path.join(HERE, "midpoint_study")
os.makedirs(OUT, exist_ok=True)
MAKER, TAKER = 0.0175, 0.07
ENTRY, HEDGE_MID, CEILING, TOP = 78.0, 36.0, 50.0, 85.0


def fee(p, c):
    p = p / 100.0
    return c * p * (1 - p) * 100.0


def cents(x):
    return x / 100.0


def load_p5():
    f = os.path.join(HERE, "..", "..", "apps", "ncaab-data", "scripts", "ncaab_pbp_espn_ingest.py")
    sys.path.insert(0, os.path.dirname(f))
    spec = importlib.util.spec_from_file_location("ing", f)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.P5_CODES


def window(sport, period, rem):
    if sport == "NBA":
        if period == 2 and rem > 0:
            return "Q2"
        if period == 3 and rem > 0:
            return "Q3"
    else:
        if period == 1 and 0 < rem <= 600:
            return "H1_2"
        if period == 2 and 600 <= rem <= 1200:
            return "H2_1"
    return None


def bars(path):
    c = pd.read_parquet(path)
    c = c[c.is_valid & ~c.is_duplicate].sort_values("end_period_ts")
    o = pd.DataFrame({
        "ts": c.end_period_ts.astype("int64"),
        "bo": c.yes_bid_open_e4 / 100.0, "bh": c.yes_bid_high_e4 / 100.0, "bl": c.yes_bid_low_e4 / 100.0, "bc": c.yes_bid_close_e4 / 100.0,
        "ao": c.yes_ask_open_e4 / 100.0, "ah": c.yes_ask_high_e4 / 100.0, "al": c.yes_ask_low_e4 / 100.0, "ac": c.yes_ask_close_e4 / 100.0,
    }).dropna()
    return o[(o.bc <= o.ac) & (o.bo <= o.ao) & (o.ac <= 100) & (o.ah <= 100)].reset_index(drop=True)


def conds(b):
    return {
        "LOWER_DEFINITE": ((b.bo + b.ao) / 2 >= 78) | ((b.bc + b.ac) / 2 >= 78) | ((b.bl + b.al) / 2 >= 78),
        "CLOSE": (b.bc + b.ac) / 2 >= 78,
        "UPPER_POSSIBLE": (b.bh + b.ah) / 2 >= 78,
    }


def outcome(sport, a_bars, b_bars, ts, payout):
    """Candle-path outcome of a 78c entry at minute `ts` (see module docstring)."""
    E = ENTRY
    fa = fee(E, MAKER)
    later_b = b_bars[b_bars.ts > ts]
    trig = later_b[(later_b.bc + later_b.ac) / 2 >= HEDGE_MID]
    if trig.empty:
        net = payout - E - fa
        return dict(net=net, gross=payout - E, ht=False, kind="HOLD", stop67=_stop67(a_bars, ts))
    t = trig.iloc[0]
    pb = t.ac
    if pb <= CEILING:
        net = 100 - E - pb - fa - fee(pb, MAKER)
        return dict(net=net, gross=100 - E - pb, ht=True, kind="PAIRED", stop67=_stop67(a_bars, ts))
    ab = a_bars[a_bars.ts >= t.ts]
    sell = float(ab.iloc[0].bc) if len(ab) else 0.0
    net = sell - E - fa - fee(sell, TAKER)
    return dict(net=net, gross=sell - E, ht=True, kind="CEILING_EXIT", stop67=_stop67(a_bars, ts))


def _stop67(a_bars, ts):
    later = a_bars[a_bars.ts > ts]
    return bool((later.bc <= 67).any())


def sport_ctx(sport):
    if sport == "NBA":
        root = B.NORM
        games = pd.read_parquet(f"{root}/games/nba_games.parquet")
        games = games[games.season_phase != "PRESEASON"].sort_values("game_date")
        xw = {x["event_id"]: x for x in json.load(open(f"{root}/pbp/game_crosswalk.json"))}
        pid = "nba_game_id"
        load = B.load_pbp
        research = pd.read_csv(f"{HERE}/trades.csv")
        research["win"] = research.period.map({2: "Q2", 3: "Q3"})
    else:
        root = N.ROOT
        games = pd.read_parquet(f"{root}/games/ncaab_games.parquet").sort_values("game_date")
        p5 = load_p5()
        games = games[games.home_team_code.isin(p5) & games.away_team_code.isin(p5)]
        xw = {x["event_id"]: x for x in json.load(open(f"{root}/pbp/game_crosswalk.json"))}
        pid = "espn_game_id"
        load = N.load_pbp
        research = pd.read_csv(f"{HERE}/trades_ncaab_all.csv")
        research["win"] = research["window"]
    mk = pd.read_parquet(f"{root}/markets/markets.parquet").set_index("ticker")
    cf = {os.path.basename(f)[:-8]: f for f in glob.glob(f"{root}/candles_1m/*/*.parquet")}
    return games, xw, pid, load, research, mk, cf


def run(sport):
    games, xw, pid, load, research, mk, cf = sport_ctx(sport)
    rcohort = {}
    for r in research.itertuples():
        rcohort[r.event_id] = dict(ticker=r.ticker, ts=int(r.signal_ts), win=r.win, date=r.game_date)
    live = {k: {} for k in ("LOWER_DEFINITE", "CLOSE", "UPPER_POSSIBLE")}
    cache = {}
    spreads = collections.defaultdict(list)
    for g in games.itertuples():
        x = xw.get(g.event_id)
        if not x or x.get("match_status") != "MATCHED":
            continue
        pbp = load(x[pid])
        if pbp is None:
            continue
        tick = [t for t in g.market_tickers.split(",") if t in cf]
        if len(tick) != 2:
            continue
        bb = {t: bars(cf[t]) for t in tick}
        cache[g.event_id] = (tick, bb, float(pbp.ts.max()))
        for name in live:
            cands = []
            for t in tick:
                b = bb[t]
                m = conds(b)[name]
                for i in np.flatnonzero(m.values):
                    ts = int(b.ts.iloc[i])
                    st = B.state_at(pbp, ts)
                    if st is None:
                        continue  # no play-by-play yet: pregame, never a FIRST78 touch
                    r, lag = st
                    if lag > 600:
                        continue
                    cands.append((ts, t, int(r.period), float(r.rem), i))
                    break
            if not cands:
                continue
            ts, t, period, rem, i = sorted(cands)[0]
            b = bb[t]
            mid = (b.bc.iloc[i] + b.ac.iloc[i]) / 2
            w = window(sport, period, rem)
            live[name][g.event_id] = dict(ticker=t, ts=ts, win=w, mid_close=mid, spread=float(b.ac.iloc[i] - b.bc.iloc[i]),
                                          topout=bool(max((b.bh.iloc[i] + b.ah.iloc[i]) / 2, mid) >= TOP and mid >= TOP),
                                          date=g.game_date, period=period, rem=rem)
    return games, mk, cache, rcohort, live


def stats(rows, label):
    n = len(rows)
    if n == 0:
        return dict(label=label, N=0)
    net = np.array([r["net"] for r in rows])
    gross = np.array([r["gross"] for r in rows])
    won = np.array([r["won"] for r in rows])
    ht = np.array([r["ht"] for r in rows])
    stop = np.array([r["stop67"] for r in rows])
    rng = np.random.default_rng(78)
    boots = [net[rng.integers(0, n, n)].mean() for _ in range(4000)]
    unhedged = np.array([r["payout"] - ENTRY for r in rows])
    return dict(
        label=label, N=n, win_rate=won.mean(), hedge_trigger_rate=ht.mean(), survive_rate=1 - ht.mean(),
        stop67_rate=stop.mean(), W_and_HT=int((won & ht).sum()), L_and_HT=int((~won & ht).sum()),
        gross_ev_c=gross.mean(), fee_adj_ev_c=net.mean(), ci95_lo=float(np.percentile(boots, 2.5)), ci95_hi=float(np.percentile(boots, 97.5)),
        avg_outcome_unhedged_hold_c=unhedged.mean(),
        date_min=min(r["date"] for r in rows), date_max=max(r["date"] for r in rows),
    )


def evaluate(sport, mk, cache, picks):
    """picks: {event_id: dict(ticker, ts)} -> list of outcome rows."""
    rows = []
    for ev, p in picks.items():
        if ev not in cache:
            continue
        tick, bb, end_ts = cache[ev]
        a = p["ticker"]
        o = [t for t in tick if t != a][0]
        payout = float(mk.loc[a, "settlement_value_e4"]) / 100.0
        # hedge / stop evaluation uses only in-game, quality bars (spread <= 10c, as in the research
        # quality rule) so post-game and empty-book bars cannot fake a trigger
        def q(b):
            return b[(b.ts <= end_ts + 60) & (b.ac - b.bc <= 10) & (b.bc > 0)].reset_index(drop=True)

        res = outcome(sport, q(bb[a]), q(bb[o]), p["ts"], payout)
        res.update(won=payout > 0, payout=payout, date=str(p["date"])[:10], event_id=ev)
        rows.append(res)
    return rows


def main():
    report = []
    allrows = []
    for sport, wins in (("NBA", ("Q2", "Q3")), ("NCAAB", ("H1_2", "H2_1"))):
        games, mk, cache, rcohort, live = run(sport)
        sets = {"RESEARCH(bid-close, frozen)": {e: v for e, v in rcohort.items()}}
        for name, d in live.items():
            sets[f"LIVE_LIKE_{name}(PROXY_NOT_EXACT)"] = {e: v for e, v in d.items() if v["win"] and not v["topout"]}
        for scope in list(wins) + ["COMBINED"]:
            ws = wins if scope == "COMBINED" else (scope,)
            res = {}
            for sname, d in sets.items():
                picks = {e: v for e, v in d.items() if v["win"] in ws}
                rows = evaluate(sport, mk, cache, picks)
                res[sname] = (picks, rows)
                st = stats(rows, f"{sport} {scope} {sname}")
                st.update(sport=sport, scope=scope, cohort=sname)
                allrows.append(st)
            base = res["RESEARCH(bid-close, frozen)"][0]
            for sname, (picks, rows) in res.items():
                if sname.startswith("RESEARCH"):
                    continue
                same_game = set(base) & set(picks)
                same_window = {e for e in same_game if base[e]["win"] == picks[e]["win"]}
                row = next(r for r in allrows if r.get("sport") == sport and r.get("scope") == scope and r.get("cohort") == sname)
                row.update(overlap_games=len(same_game), overlap_same_window=len(same_window),
                           overlap_pct_of_research=(len(same_game) / len(base) * 100 if base else None),
                           research_only_games=len(set(base) - set(picks)), midpoint_only_games=len(set(picks) - set(base)))
        # diagnostics: touch spread of the CLOSE cohort (wide books can satisfy mid>=78 with a low bid)
        d = live["CLOSE"]
        sp = [v["spread"] for v in d.values() if v["win"]]
        if sp:
            report.append((sport, "touch_spread_close_cohort", dict(n=len(sp), p50=float(np.median(sp)), p90=float(np.percentile(sp, 90)),
                                                                  share_gt10=float(np.mean(np.array(sp) > 10)))))
    df = pd.DataFrame(allrows)
    df.to_csv(f"{OUT}/midpoint_vs_bidclose.csv", index=False)
    with open(f"{OUT}/spread_diagnostics.json", "w") as f:
        json.dump(report, f, indent=1)
    pd.set_option("display.width", 250, "display.max_columns", 40)
    cols = ["sport", "scope", "cohort", "N", "overlap_games", "overlap_same_window", "overlap_pct_of_research", "research_only_games", "midpoint_only_games",
            "win_rate", "hedge_trigger_rate", "survive_rate", "stop67_rate", "W_and_HT", "L_and_HT", "gross_ev_c", "fee_adj_ev_c", "ci95_lo", "ci95_hi",
            "avg_outcome_unhedged_hold_c", "date_min", "date_max"]
    print(df[[c for c in cols if c in df.columns]].round(3).to_string())
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
