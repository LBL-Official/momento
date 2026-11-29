"""Build the two tables the notebook reads, from the frozen panel of the acceleration study (halftime windows, every ladder strike) and the pace-gap window table.
READ-ONLY on the archive. Writes data/games_1h.parquet (one row per game at the end of the 1st half) and data/entries_1h.parquet (one row per strike at that moment)."""
import glob, math
from pathlib import Path
import numpy as np, pandas as pd
ROOT = Path("/Users/user/Desktop/Momento/research"); OUT = Path(__file__).resolve().parents[1] / "data"
P = pd.read_pickle(ROOT / "ncaab_2h_acceleration_v1/out/panel_all.pkl")
GW = pd.concat([pd.read_parquet(f) for f in sorted(glob.glob(str(ROOT / "ncaab_pace_gap_ladder_v2/out/gw/*.parquet")))])
H = P[P.window == "HALF"].copy(); GW = GW[GW.window == "HALF"][["espn_id", "I0", "vol_med", "mkt_sd"]].drop_duplicates("espn_id")

def fee_c(p, maker=True, n=100):                                              # cents per contract: Kalshi quadratic, ceil to the cent per fill of n contracts
    k = 0.0175 if maker else 0.07
    return math.ceil(round(k * n * p * (1 - p) * 100, 6)) / n if 0 < p < 1 else 0.0
H["entry_c"] = H.no_bid.astype(float)                                          # the panel stores prices in cents
H["fee_in_c"] = [fee_c(b / 100) for b in H.no_bid]
H["pnl_settle_c"] = 100 * H.no_wins.astype(float) - H.entry_c - H.fee_in_c   # hold to settlement (OT included), maker fee at the bid
for k in ("30", "60", "180", "300", "nto"):                                    # forward NO bid at horizons (taker fee on exit is NOT included here)
    H[f"d{k}_c"] = H[f"bid_{k}"] - H.no_bid

G = H.sort_values("T").groupby("espn_id").agg(
    date=("date", "first"), event=("event", "first"), src=("src", "first"), split=("split", "first"), S=("S", "first"), H1=("H1", "first"), T=("T", "first"), I=("median0", "first"),
    final_total=("final_total", "first"), ot=("ot", "first"), pre_total=("pre_total", "first"), exp_H1=("exp_H1", "first"), surprise=("surprise", "first"), spread_med=("spread", "median"),
    n_strikes=("n_strikes", "first"), margin=("h1_margin", "first"), poss=("h1_poss", "first"), fga=("h1_fga", "first"), fta=("h1_fta", "first"), ftm=("h1_ftm", "first"),
    tpa=("h1_3pa", "first"), tpm=("h1_3pm", "first"), foul_h=("h1_fouls_h", "first"), foul_a=("h1_fouls_a", "first"), usual_rate=("usual_rate", "first")).reset_index()
G = G.merge(GW, on="espn_id", how="left")
G = G[(G.H1 > 0) & G.I.notna() & G.final_total.notna()].copy()                # a game needs a real first half, a market median and a final score
G["gap"] = G.I / G.H1 - 2                                                       # [(I-S)/left] / [S/e] - 1 with e = left = 20 at the half
G["implied_rate"] = (G.I - G.H1) / 20; G["h1_rate"] = G.H1 / 20; G["rem_actual"] = G.final_total - G.H1; G["rem_implied"] = G.I - G.H1
G["miss"] = G.final_total - G.I                                                 # + = more scoring than the market's 50% line
G["h2_rate"] = G.rem_actual / 20; G["under_I"] = (G.final_total < G.I).astype(int)
G["ppp"] = G.H1 / G.poss.replace(0, np.nan); G["tp_pct"] = G.tpm / G.tpa.replace(0, np.nan); G["fta_rate"] = G.fta / G.fga.replace(0, np.nan)
G["fouls"] = G.foul_h + G.foul_a; G["abs_margin"] = G.margin.abs(); G["pace40"] = 2 * G.poss
# --- shot-quality features. PPA = points per shot attempt (FGA + 0.44 FTA). xPA = what league-average efficiency on THIS shot mix would have produced per attempt
# (2P%, 3P%, FT% from every OTHER game this season, leave-one-game-out; descriptive of the half, so season-wide is acceptable but it is not an ex-ante forecast).
G["fga2"] = G.fga - G.tpa; G["pm2"] = (G.H1 - 3 * G.tpm - G.ftm) / 2                     # H1 = both teams' points; 2PM from points, 3PM, FTM
ok = G.fga.notna() & G.tpa.notna() & G.fta.notna() & (G.pm2 >= 0) & (G.fga2 > 0)
tot = {k: G.loc[ok, c].sum() for k, c in (("fga2", "fga2"), ("pm2", "pm2"), ("tpa", "tpa"), ("tpm", "tpm"), ("fta", "fta"), ("ftm", "ftm"))}
def loo(row, num, den): return (tot[num] - row[num]) / (tot[den] - row[den])
G["att"] = G.fga + 0.44 * G.fta
G["ppa"] = np.where(ok, G.H1 / G.att, np.nan)
G["xpa"] = np.nan; G["p2_lg"] = np.nan; G["p3_lg"] = np.nan
for i in G.index[ok]:
    r = G.loc[i]; p2, p3, pf = loo(r, "pm2", "fga2"), loo(r, "tpm", "tpa"), loo(r, "ftm", "fta")
    G.loc[i, "xpa"] = (r.fga2 * p2 * 2 + r.tpa * p3 * 3 + r.fta * pf) / r.att; G.loc[i, "p2_lg"] = p2; G.loc[i, "p3_lg"] = p3
G["luck_ppa"] = G.ppa - G.xpa                                                    # shooting luck per attempt
G["luck_pts"] = G.luck_ppa * G.att                                               # first-half points above (+) or below (-) league-average finishing
G["p2_pct"] = G.pm2 / G.fga2.replace(0, np.nan)
G["band"] = pd.cut(G.gap, [-1, 0, .1, .2, .3, .4, .5, 5], labels=["<0", "0-10", "10-20", "20-30", "30-40", "40-50", "50+"], right=False).astype(str)
E = H[H.espn_id.isin(G.espn_id)].merge(G[["espn_id", "gap", "I", "band"]], on="espn_id")
E = E[["espn_id", "date", "split", "ticker", "strike", "no_bid", "no_ask", "entry_c", "fee_in_c", "atm_offset", "no_wins", "pnl_settle_c", "d30_c", "d60_c", "d180_c", "d300_c", "dnto_c", "gap", "I", "band", "age", "T"]].copy()
G.to_parquet(OUT / "games_1h.parquet"); E.to_parquet(OUT / "entries_1h.parquet")
print(len(G), "games;", len(E), "entries; dates", G.date.min(), G.date.max(), "; gap>=50%:", int((G.gap >= .5).sum()))
