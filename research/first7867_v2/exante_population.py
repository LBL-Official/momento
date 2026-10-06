"""FIRST78->67 V2: (a) reproduce the saved fixed-contract baseline, (b) classify the FIRST80 conditioning,
(c) re-run the SAME scanner/selection/clock/window code on EVERY matched game (not only the locked 936).
Research only; PROXY_NOT_EXACT (1-minute bars, assumed 78c fill, assumed 67c stop price)."""
import csv
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "research/first78_67_portfolio_v1/src"))
sys.path.insert(0, str(REPO / "research/first78_67_bt"))
from first78 import extract as X  # noqa: E402
from first78.select import select_game  # noqa: E402
import midpoint_vs_bidclose as M  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
OUT.mkdir(exist_ok=True)
MAKER = 0.0175
RNG = np.random.default_rng(78)


def fee(p):
    return MAKER * p / 100 * (1 - p / 100) * 100


def unit_net(exit_reason, result_yes):
    f78 = fee(78)
    if exit_reason == "STOP":
        return 67 - 78 - f78 - fee(67)
    if exit_reason == "WIN_SETTLEMENT":
        return 100 - 78 - f78
    return -78 - f78  # LOSS_SETTLEMENT


def boot(x, n=4000):
    x = np.asarray(x, float)
    if len(x) < 2:
        return [None, None]
    m = np.array([RNG.choice(x, len(x)).mean() for _ in range(n)])
    return [float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))]


def scan_games(rows, nba_markets, ncaab_markets, candles):
    out = []
    for i, row in enumerate(rows, 1):
        sport, event_id = row["sport"], row["event_id"]
        markets = (nba_markets if sport == "NBA" else ncaab_markets).get(event_id, [])
        contracts = []
        for market in markets:
            ticker = market["ticker"]
            path = candles[sport].get(ticker)
            if path is None:
                continue
            sc = X.scan_contract(X._read_bars(path))
            sc.update(market)
            sc["sport"] = sport
            sc["contract_id"] = ticker
            if sc.get("cross_found"):
                try:
                    clock = X.align(sport, event_id, int(sc["signal_ts"]))
                except Exception as exc:  # noqa: BLE001
                    clock = {"bucket": "UNALIGNED", "clock_quality": "ALIGN_ERROR", "reason": str(exc)}
                sc["clock"] = clock
                sc["window_eligible"] = X.window_ok(sport, clock.get("bucket") or "")
                sc["date_eligible"] = X.in_historical_entry_window(int(sc["signal_ts"]))
                sc["exit_reason"] = X._outcome(market, sc)
            contracts.append(sc)
        out.append({**row, "contracts": contracts})
        if i % 200 == 0:
            print("scanned", i, "/", len(rows), flush=True)
    return out


def main():
    # ---------------- (a) baseline reproduction from the saved trade file
    tr = pd.read_csv(REPO / "research/first78_67_audit_repair_v2/runs/audit_repair_20260926T090447Z/LEGACY_936/01_trade_logs/trades.csv")
    pc = tr.net_pnl_cents / tr.contracts
    res = {"label": "PROXY_NOT_EXACT", "baseline": dict(
        admitted_trades=int(len(tr)), wins=int((tr.exit_reason == "WIN_SETTLEMENT").sum()), stops=int((tr.exit_reason == "STOP").sum()),
        net_cents_total=int(tr.net_pnl_cents.sum()), mean_net_cents_per_contract_per_trade=float(pc.mean()), ci95=boot(pc),
        fixed_1538_contract_dollars=float(pc.sum() * 1538 / 100), saved_reference_dollars=53150.28,
        fixed_contract_difference_dollars=float(pc.sum() * 1538 / 100 - 53150.28),
        entry_price_distribution=tr.entry_price_cents.value_counts().to_dict(), stop_exit_prices=tr[tr.exit_reason == "STOP"].exit_price_cents.value_counts().to_dict())}
    # ---------------- (b)/(c) rescan the locked 936 and the full ex-ante universe
    nba_markets = X._markets_by_event(X.NBA_ROOT / "markets" / "markets.parquet")
    ncaab_markets = X._markets_by_event(X.NCAAB_ROOT / "markets" / "markets.parquet")
    candles = {"NBA": X._index_candles(X.NBA_ROOT), "NCAAB": X._index_candles(X.NCAAB_ROOT)}
    locked = X.load_universe()
    locked_ids = {r["event_id"].strip() for r in locked}
    locked_rows = [{"sport": r["sport"].strip(), "event_id": r["event_id"].strip()} for r in locked]
    allrows = []
    for sport in ("NBA", "NCAAB"):
        games, xw, pid, load, research, mk, cf = M.sport_ctx(sport)
        for g in games.itertuples():
            x = xw.get(g.event_id)
            if x and x.get("match_status") == "MATCHED":
                allrows.append({"sport": sport, "event_id": g.event_id})
    print("locked", len(locked_rows), "all matched games", len(allrows), flush=True)
    sl = scan_games(locked_rows, nba_markets, ncaab_markets, candles)
    sa = scan_games(allrows, nba_markets, ncaab_markets, candles)

    def chosen(scanned):
        recs = []
        for g in scanned:
            s = select_game(g["contracts"], "CONTRACT_WISE_FIRST")
            c = s["chosen"]
            if c is None or c.get("exit_reason") in (None, "UNRESOLVED"):
                continue
            lane = (c["clock"] or {}).get("bucket")
            recs.append(dict(sport=g["sport"], event_id=g["event_id"], lane=lane, contract=c["contract_id"], signal_ts=int(c["signal_ts"]),
                             exit_reason=c["exit_reason"], in_locked_936=g["event_id"] in locked_ids,
                             stop_gap=c.get("stop_gap_cents"), ambiguous_entry_bar=bool(c.get("ambiguous_entry_bar")),
                             observed_close=c.get("observed_close_cents"), net=unit_net(c["exit_reason"], None)))
        return pd.DataFrame(recs)

    cl = chosen(sl)
    ca = chosen(sa)
    cl.to_csv(OUT / "candidates_locked936.csv", index=False)
    ca.to_csv(OUT / "candidates_all_matched_games.csv", index=False)

    def block(d):
        if len(d) == 0:
            return {"N": 0}
        return dict(N=int(len(d)), win_settle=float((d.exit_reason == "WIN_SETTLEMENT").mean()), stop=float((d.exit_reason == "STOP").mean()),
                    loss_settle=float((d.exit_reason == "LOSS_SETTLEMENT").mean()), net_per_contract=float(d.net.mean()), ci95=boot(d.net),
                    se=float(d.net.std(ddof=1) / np.sqrt(len(d))) if len(d) > 1 else None)

    res["locked936_candidates_unit_economics"] = block(cl)
    res["all_matched_games_candidates_unit_economics"] = block(ca)
    ins = ca[ca.in_locked_936]
    outs = ca[~ca.in_locked_936]
    res["ex_ante_in_locked936"] = block(ins)
    res["ex_ante_NOT_in_locked936"] = block(outs)
    res["ex_ante_by_sport_lane"] = {f"{s}/{l}": block(g) for (s, l), g in ca.groupby(["sport", "lane"])}
    res["ex_ante_in_vs_out_by_sport_lane"] = {f"{s}/{l}/{'in936' if i else 'not936'}": block(g) for (s, l, i), g in ca.groupby(["sport", "lane", "in_locked_936"])}
    res["conditioning"] = dict(
        locked_games=len(locked_rows), all_matched_games=len(allrows),
        ex_ante_candidates=int(len(ca)), ex_ante_candidates_inside_locked936=int(len(ins)), ex_ante_candidates_outside_locked936=int(len(outs)),
        share_of_ex_ante_candidates_that_are_in_the_conditioned_book=float(len(ins) / max(1, len(ca))),
        win_rate_inside=float((ins.exit_reason == "WIN_SETTLEMENT").mean()) if len(ins) else None,
        win_rate_outside=float((outs.exit_reason == "WIN_SETTLEMENT").mean()) if len(outs) else None,
        stop_rate_inside=float((ins.exit_reason == "STOP").mean()) if len(ins) else None,
        stop_rate_outside=float((outs.exit_reason == "STOP").mean()) if len(outs) else None)
    json.dump(res, open(OUT / "exante_population.json", "w"), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
