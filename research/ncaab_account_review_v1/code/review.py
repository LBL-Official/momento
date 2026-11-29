"""Account review: NCAAB totals, manual trades. Ledger from fills + settlement results. READ-ONLY on out/account_raw.json."""
import json, math
from pathlib import Path
import numpy as np, pandas as pd
OUT = Path(__file__).resolve().parents[1] / "out"
R = json.load(open(OUT / "account_raw.json")); F = pd.DataFrame(R["fills"]); S = pd.DataFrame(R["settlements"]); O = pd.DataFrame(R["orders"])
for c in ("count_fp", "fee_cost", "yes_price_dollars", "no_price_dollars"): F[c] = F[c].astype(float)
F["t"] = pd.to_datetime(F.created_time); F = F.sort_values("t")
O["client"] = O.client_order_id.fillna(""); F = F.merge(O[["order_id", "client"]].drop_duplicates("order_id"), on="order_id", how="left"); F["client"] = F.client.fillna("")
F["series"] = F.ticker.str.split("-").str[0]; F["event"] = F.ticker.str.rsplit("-", n=1).str[0]; res = dict(zip(S.ticker, S.market_result))
def ledger(sub):
    rows = []
    for tk, g in sub.groupby("ticker"):
        pos = {"yes": 0.0, "no": 0.0}; cash = 0.0; fee = 0.0; buys = []
        for r in g.itertuples():
            q = r.count_fp; fee += r.fee_cost
            if r.action == "buy":
                sd = r.outcome_side; px = r.yes_price_dollars if sd == "yes" else r.no_price_dollars; pos[sd] += q; cash -= q * px; buys.append((sd, q, px))
            else:   # fills label a closing sale of a NO long as a YES-side bid fill; infer the leg from inventory
                sd = "no" if pos["no"] >= pos["yes"] and pos["no"] > 0 else "yes"; px = r.no_price_dollars if sd == "no" else r.yes_price_dollars; pos[sd] -= q; cash += q * px
        result = res.get(tk)
        pay = (pos["yes"] if result == "yes" else pos["no"] if result == "no" else 0.0) if result else np.nan
        qty_buy = sum(q for _, q, _ in buys); avg = sum(q * p for _, q, p in buys) / qty_buy if qty_buy else np.nan; side = max(set(s for s, _, _ in buys), key=[s for s, _, _ in buys].count) if buys else ""
        rows.append(dict(ticker=tk, event=g.event.iloc[0], first=g.t.min(), side=side, bought=qty_buy, avg_entry=avg, sold=g[g.action == "sell"].count_fp.sum(), left_at_settle=pos["no"] + pos["yes"], result=result, cash=cash, payout=pay, fees=fee,
                         pnl=(cash + pay - fee) if result else np.nan, maker_share=float((g.is_taker == False).mean()), clients=",".join(sorted(set(g.client))) or "(manual)"))
    return pd.DataFrame(rows)
T = F[F.series == "KXNCAAMBTOTAL"]; L = ledger(T).sort_values("first"); L.to_csv(OUT / "ncaab_totals_ledger.csv", index=False)
pd.set_option("display.width", 250, "display.max_columns", 30); print(L[["ticker", "first", "side", "bought", "avg_entry", "sold", "left_at_settle", "result", "pnl", "fees", "maker_share", "clients"]].round(2).to_string())
# per game (event): strikes of one game share one outcome
G = L.groupby("event").agg(first=("first", "min"), pnl=("pnl", "sum"), stake=("bought", lambda s: float((s * L.loc[s.index, "avg_entry"]).sum())), qty=("bought", "sum"), fees=("fees", "sum"), n_strikes=("ticker", "size"), settled=("result", lambda s: s.notna().all())).sort_values("first")
G["ret_on_stake"] = G.pnl / G.stake; G.to_csv(OUT / "ncaab_totals_by_game.csv"); print(G.round(2).to_string())
Gs = G[G.settled]; print("\nsettled games", len(Gs), "total pnl $%.2f" % Gs.pnl.sum(), "| winning games", int((Gs.pnl > 0).sum()), "losing", int((Gs.pnl <= 0).sum()), "| mean per game $%.2f median $%.2f | best game share of gross profit %.0f%%" % (Gs.pnl.mean(), Gs.pnl.median(), 100 * Gs.pnl.max() / Gs.pnl[Gs.pnl > 0].sum()))
r = np.random.default_rng(0); b = Gs.pnl.values[r.integers(0, len(Gs), (5000, len(Gs)))].mean(axis=1); print("bootstrap 95%% CI of mean pnl per game: $%.0f to $%.0f; P(mean<=0) %.1f%%" % (*np.percentile(b, [2.5, 97.5]), 100 * (b <= 0).mean()))
# luck test: under zero edge (each contract wins with probability = its entry price), expected pnl = -fees and variance = sum q^2 p(1-p) per ticker (strikes of one game are correlated: use per-game sum of signed positions)
Z = L[L.result.notna() & (L.side == "no")].copy(); Z["p_win"] = Z.avg_entry; var = (Z.bought * Z.avg_entry * (1 - Z.avg_entry)) * Z.bought; exp = -Z.fees  # exact for buy-and-hold; early sales shrink the variance, so this overstates it
gross = (Z.cash + Z.payout)
print("\nNO buys: gross P&L before fees $%.2f; zero-edge SD (hold-to-settle approx, tickers independent) $%.0f -> z = %.2f" % (gross.sum(), math.sqrt(var.sum()), (gross.sum()) / math.sqrt(var.sum())))
print("contract-weighted entry price %.1fc vs realized win rate (held to settlement, by contracts) %.1f%%" % (100 * (Z.bought * Z.avg_entry).sum() / Z.bought.sum(), 100 * (Z.bought * (Z.result == "no")).sum() / Z.bought.sum()))
