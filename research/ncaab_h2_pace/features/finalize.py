"""Calibrate league constants on the sample, add derived columns, write the frontend payload.

League constants (1H points per possession, 3P%) are taken from this sample's own halftime rows. They are one
number each, but they do use every game, so the derived pace ratio and 3P-luck columns are labelled with that.

  nice -n 10 uv run --with pandas --with numpy --with pyarrow python features/finalize.py
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path.home() / "MomentoArchive/ncaab/h2pace/features"
WEB = Path(__file__).parent / "web"

FAMILIES = {
    "Anchor (pregame vs market)": {
        "pre_total": "Pregame closing total (ladder median at tip − 60 s)",
        "pre_sd": "Pregame ladder-implied SD of the final total",
        "mkt_median": "Live market median final total at the signal",
        "mkt_sd": "Live market SD of the final total",
        "mkt_rem": "Market-implied remaining points (median − score)",
        "straight_rem": "Remaining points at the observed scoring rate",
        "pre_rem_hist": "Remaining points from the pregame anchor: 2H ≈ 13.6 + 0.43·pregame (history), pro-rated",
        "anchor_weight": "Where the market sits between straight-line (0) and pregame anchor (1)",
        "mkt_minus_pre_rem": "Market remaining − pregame-anchor remaining (pts)",
        "mkt_minus_straight_rem": "Market remaining − straight-line remaining (pts)",
        "strike_minus_mkt_median": "Strike − market median (pts); >0 = an over strike above the centre",
        "H": "Points still needed for the over",
        "r_required": "Required points/min for the over",
        "raw_accel_obs": "Required rate ÷ observed rate − 1 (your 54% statistic)",
        "accel_vs_pre": "Required rate ÷ pregame-implied rate − 1",
    },
    "Pace": {
        "pace40_1h": "Observed 1H possessions per team, scaled to 40 min",
        "pre_poss40": "Pregame-implied possessions per team (pregame total ÷ 2·league PPP)",
        "pace_ratio_1h": "Observed 1H pace ÷ pregame-implied pace",
        "ppm_obs": "Observed combined points per minute",
        "pre_ppm": "Pregame-implied points per minute",
        "ppm_ratio": "Observed ÷ pregame points per minute",
        "F_1h": "First-half combined points",
        "F_vs_pre_half": "1H points − 47.6% of pregame total",
        "poss_2h_per_team": "2H possessions per team so far",
        "pace_2h_per_min": "2H possessions per team per minute so far",
        "pts_2h_so_far": "2H points so far",
    },
    "Efficiency / luck": {
        "ppp_1h": "1H points per possession",
        "ppp_vs_pre": "Observed PPP − league PPP",
        "efg": "Effective FG%",
        "2p_pct": "2-point FG%",
        "3p_pct": "3-point FG%",
        "3p_luck_pts": "3·(3PM − 3PA·league 3P%): points above/below average 3P shooting",
        "ft_pct": "Free-throw %",
    },
    "Shot profile": {
        "3pa": "3-point attempts (both teams)",
        "3pa_rate": "3PA per possession",
        "3pa_share": "3PA ÷ FGA",
        "fta_rate": "FTA ÷ FGA",
        "oreb_rate": "Offensive rebounds ÷ missed FG",
        "to_rate": "Turnovers per possession",
    },
    "Fouls / bonus / FT": {
        "fouls_1h": "1H team fouls (both teams)",
        "fta_1h": "1H free-throw attempts",
        "fouls_2h_total": "2H team fouls so far",
        "bonus_teams": "Teams whose offense is in the bonus (0-2)",
        "double_bonus_teams": "Teams in the double bonus (0-2)",
        "fouls_to_bonus_min": "Fewest fouls either defense needs to reach the bonus",
        "fta_2h": "2H free-throw attempts so far",
    },
    "Game state": {
        "abs_margin": "|Score margin|",
        "abs_pre_margin": "|Pregame spread| (expected margin)",
        "margin_surprise": "Margin − pregame spread pro-rated to elapsed time (home view)",
        "abs_margin_minus_abs_pre": "|margin| − |pregame spread|: >0 more lopsided than expected",
        "fav_margin": "Margin from the pregame favourite's side",
        "exp_blowout": "Pregame spread ≥ 12",
        "now_blowout": "Current |margin| ≥ 15",
        "now_close": "Current |margin| ≤ 5",
    },
    "Trade / timing": {
        "no_bid": "Entry price: NO best bid (assumed maker fill)",
        "spread": "Yes bid/ask spread",
        "p_under_mkt": "Market P(under) = 1 − mid",
        "vol_strike": "Strike's cumulative volume at the signal",
        "secs_into_window": "Seconds from window start to the signal",
        "clock_s": "2H game clock (s); 1200 at halftime",
        "tvto_seen": "First 2H TV timeout already received",
        "neutral": "Neutral site",
        "d1_both": "Both teams D-I",
        "conf_game": "Conference game",
    },
}
OUTCOMES = {
    "pnl_c": "Net ¢/contract at the NO bid after maker fee",
    "excess": "1{under} − market P(under)",
    "under": "Under won (1/0)",
    "rem_minus_mkt": "Actual remaining points − market remaining (pts)",
    "rem_rate_vs_pre": "Actual remaining pts/min ÷ pregame pts/min",
}


def main():
    d = pd.read_parquet(ROOT / "signals.parquet")
    h = d[d.window == "HALF"].drop_duplicates("espn_id")
    lg_ppp = float(h.ppp_1h.median())
    lg3 = float(h["3pm_1h"].sum() / h["3pa_1h"].sum())
    d["pre_poss40"] = d.pre_total / (2 * lg_ppp)
    d["pace_ratio_1h"] = d.pace40_1h / d.pre_poss40
    d["ppp_vs_pre"] = d.ppp_all - lg_ppp
    d["3p_luck_pts"] = 3 * (d["3pm"] - d["3pa"] * lg3)
    # exactly one first signal per (game, window): earliest, then the strike nearest 42.5c, then the lower strike
    d["_k"] = (d.no_bid - 0.425).abs()
    first = d.sort_values(["t_signal", "_k", "strike"]).groupby(["espn_id", "window"]).head(1).index
    d["first_in_game"] = d.index.isin(first)
    d = d.drop(columns="_k")
    d["rem_minus_mkt"] = (d.final_total - d.S) - d.mkt_rem
    d["rem_rate_vs_pre"] = ((d.final_total - d.S) / d.m) / d.pre_ppm
    for c in ("neutral", "d1_both", "conf_game", "motivating", "first_in_game", "plays_complete"):
        if c in d:
            d[c] = d[c].astype(float)
    d = d[d.plays_complete == 1]
    meta = pd.read_parquet(Path.home() / "MomentoArchive/ncaab/h2pace/panel/meta.parquet")[["espn_id", "home_conf", "away_conf"]]
    d = d.merge(meta, on="espn_id", how="left")
    high = {"2", "4", "7", "8", "23"}   # ESPN conference ids: ACC, Big East, Big Ten, Big 12, SEC
    d["mid_major"] = (~(d.home_conf.astype(str).isin(high) | d.away_conf.astype(str).isin(high))).astype(float)
    feats = [f for fam in FAMILIES.values() for f in fam if f in d]
    keep = ["espn_id", "title", "sched_date", "split", "window", "strike", "state_quadrant", "first_in_game",
            "motivating", "mid_major", "final_total", "S", "m"] + feats + list(OUTCOMES)
    keep = list(dict.fromkeys(c for c in keep if c in d))
    out = d[keep].copy()
    num = out.select_dtypes("number").columns
    out[num] = out[num].astype(float).replace([np.inf, -np.inf], np.nan).round(4)  # JSON has no Infinity
    WEB.mkdir(exist_ok=True)
    payload = {"generated": pd.Timestamp.now('UTC').isoformat(), "league": {"ppp_1h": lg_ppp, "three_pct": lg3},
               "families": FAMILIES, "outcomes": OUTCOMES, "columns": list(out.columns),
               "rows": out.replace({np.nan: None}).values.tolist()}
    (ROOT / "data.json").write_text(json.dumps(payload, separators=(",", ":")))
    print(f"rows {len(out)} games {out.espn_id.nunique()} feats {len(feats)} lg_ppp {lg_ppp:.3f} lg3 {lg3:.3f}")


if __name__ == "__main__":
    main()
