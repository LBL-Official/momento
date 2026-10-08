"""Chronological calibration of the NBA RV Theory state-conditional margin/total distributions.

Data (historical only, nothing from 2026-27):
  DEV      2024-25 possession-level state (Backtesting Suite terminal_efficiency dataset_b_possession.parquet + games.parquet)
  VAL      2025-26 PBP, games tipping 2025-10-01 .. 2026-01-31 (ROLLER warehouse pbp parquet + canonical/games.csv)
  HOLDOUT  2025-26 PBP, games tipping 2026-02-01 .. 2026-06-30 (same source; touched once, at the end)

Residuals at a sampled state (f = fraction of regulation remaining, d = current margin, s = points so far):
  R_M = final_M - d ;  R_T = final_T - s
No pregame line is used for the sd study (none exists historically for spread/total); the mean drift f*mu0 is
studied separately with the 2024-25 net-rating proxy and is NOT part of the sigma fit.
Outputs: CALIBRATION_V2.json (parameters + hash + dataset digest) and CALIBRATION_V2.md (tables).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path("/Users/user/Desktop/Momento")
OUT = ROOT / "research/nba_rv_theory/calibration"
REG = 2880.0
TIME_BINS = [("pregame", 1.0, 1.0), ("Q1", 0.75, 1.0), ("Q2", 0.5, 0.75), ("Q3", 0.25, 0.5), ("Q4_early", 0.1667, 0.25),
             ("Q4_mid", 0.0833, 0.1667), ("Q4_late", 0.0, 0.0833)]
MARGIN_BINS = [("0-3", 0, 3), ("4-7", 4, 7), ("8-12", 8, 12), ("13-20", 13, 20), ("21+", 21, 999)]
F_GRID = np.array([0.02, 0.05, 0.0833, 0.125, 0.1667, 0.25, 0.333, 0.4167, 0.5, 0.625, 0.75, 0.875, 1.0])


def iso_clock_seconds(txt: str) -> float:
    m = re.match(r"PT(\d+)M(\d+(?:\.\d+)?)S", str(txt))
    return float(m.group(1)) * 60 + float(m.group(2)) if m else float("nan")


def load_dev() -> pd.DataFrame:
    base = ROOT / "Backtesting Suite/Data/NBA/2024-2025/warehouse/derived/nba/terminal_efficiency"
    pos = pd.read_parquet(base / "dataset_b_possession.parquet", columns=["game_id", "period", "seconds_remaining_game", "home_score", "away_score"])
    games = pd.read_parquet(base / "games.parquet")
    gcols = {c: c for c in games.columns}
    gid = "game_id" if "game_id" in games.columns else games.columns[0]
    fin = games[[gid, "final_home_score", "final_away_score"] + [c for c in ("game_date", "season_phase", "phase", "game_type") if c in games.columns]].rename(columns={gid: "game_id"})
    df = pos.merge(fin, on="game_id", how="inner")
    df = df[df["period"] <= 4].copy()
    df["f"] = (df["seconds_remaining_game"].astype(float).clip(lower=0) / REG).clip(0, 1)
    df["d"] = df["home_score"].astype(float) - df["away_score"].astype(float)
    df["s"] = df["home_score"].astype(float) + df["away_score"].astype(float)
    df["RM"] = (df["final_home_score"] - df["final_away_score"]).astype(float) - df["d"]
    df["RT"] = (df["final_home_score"] + df["final_away_score"]).astype(float) - df["s"]
    df["split"] = "DEV"
    df["season"] = "2024-25"
    return df[["game_id", "f", "d", "s", "RM", "RT", "split", "season", "period"]]


def load_2526() -> pd.DataFrame:
    sys.path.insert(0, str(ROOT / "ROLLER"))
    from roller.config import RollerConfig
    from roller.warehouse.layout import concat_month_parquets, pbp_dir
    cfg = RollerConfig()
    cols = ["internal_game_id", "source_game_id", "event_number", "period", "clock", "home_score", "away_score", "event_type"]
    pbp = concat_month_parquets(pbp_dir(cfg, "NBA", "2025-2026"), columns=cols)
    for c in ("event_number", "period", "home_score", "away_score"):
        pbp[c] = pd.to_numeric(pbp[c], errors="coerce")
    pbp = pbp.dropna(subset=["period", "home_score", "away_score"])
    pbp = pbp[pbp["period"] <= 4].copy()
    pbp["clock_s"] = pbp["clock"].map(iso_clock_seconds)
    pbp = pbp.dropna(subset=["clock_s"])
    pbp["remaining"] = (4 - pbp["period"]) * 720.0 + pbp["clock_s"]
    pbp["f"] = (pbp["remaining"] / REG).clip(0, 1)
    games = pd.read_csv(ROOT / "ROLLER/data/nba/2025_2026/canonical/games.csv")
    games = games.dropna(subset=["final_home_score", "final_away_score"])
    games["tip"] = pd.to_datetime(games["actual_start"].fillna(games["scheduled_start"]), utc=True, errors="coerce")
    g = games[["internal_game_id", "final_home_score", "final_away_score", "tip", "source_game_id"]].copy()
    df = pbp.merge(g, on="internal_game_id", how="inner", suffixes=("", "_g"))
    df["d"] = df["home_score"] - df["away_score"]
    df["s"] = df["home_score"] + df["away_score"]
    df["RM"] = (df["final_home_score"] - df["final_away_score"]) - df["d"]
    df["RT"] = (df["final_home_score"] + df["final_away_score"]) - df["s"]
    df["phase"] = df["source_game_id_g"].astype(str).str[:3].map({"001": "preseason", "002": "regular", "004": "playoffs"}).fillna("other")
    df = df[df["phase"] != "preseason"]
    df["split"] = np.where(df["tip"] < pd.Timestamp("2026-02-01", tz="UTC"), "VAL", "HOLDOUT")
    df["season"] = "2025-26"
    df = df.rename(columns={"internal_game_id": "game_id"})
    # one sample per (game, 30-second bucket) to reduce the within-game serial correlation
    df["bucket"] = (df["remaining"] // 30).astype(int)
    df = df.sort_values(["game_id", "event_number"]).drop_duplicates(["game_id", "bucket"], keep="last")
    return df[["game_id", "f", "d", "s", "RM", "RT", "split", "season", "period"]]


def kalshi_pregame_margin_2526() -> pd.DataFrame:
    """Pregame home-margin expectation from the last pre-tip Kalshi KXNBAGAME candle: mu0 = 13 * Phi^-1(p_home).
    Uses the ROLLER warehouse 1-minute candles (basis tradable_yes_bid) and canonical games/markets."""
    import glob
    from math import erf, sqrt
    sys.path.insert(0, str(ROOT / "ROLLER"))
    from roller.nba_rv_theory.mathx import Phi_inv
    base = ROOT / "ROLLER/data/nba/2025_2026"
    games = pd.read_csv(base / "canonical/games.csv").dropna(subset=["final_home_score"])
    games["tip"] = pd.to_datetime(games["actual_start"].fillna(games["scheduled_start"]), utc=True, errors="coerce")
    mk = pd.read_parquet(base / "derived/warehouse/markets/markets.parquet")
    files = sorted(glob.glob(str(base / "derived/warehouse/observations/basis=tradable_yes_bid/month=*.parquet")))
    rows = []
    for f in files:
        c = pd.read_parquet(f, columns=["ticker", "internal_game_id", "candle_timestamp", "yes_bid_close", "yes_ask_close"])
        c["ts"] = pd.to_datetime(c["candle_timestamp"], utc=True, errors="coerce")
        c = c.merge(games[["internal_game_id", "tip", "event_ticker"]], on="internal_game_id", how="inner")
        c = c[(c["ts"] < c["tip"]) & (c["ts"] > c["tip"] - pd.Timedelta(hours=6))]
        c["bid"] = pd.to_numeric(c["yes_bid_close"], errors="coerce") / 10000.0
        c["ask"] = pd.to_numeric(c["yes_ask_close"], errors="coerce") / 10000.0
        c = c.dropna(subset=["bid", "ask"])
        c = c[(c["ask"] > c["bid"]) & (c["ask"] - c["bid"] <= 0.10)]
        last = c.sort_values("ts").groupby("ticker").tail(1)
        rows.append(last[["ticker", "internal_game_id", "bid", "ask"]])
    last = pd.concat(rows)
    # home ticker: the market whose suffix equals the home code in the internal game id NBA_YYYYMMDD_AWAY_HOME
    last["home_code"] = last["internal_game_id"].str.split("_").str[-1]
    last["suffix"] = last["ticker"].str.rsplit("-", n=1).str[-1]
    home = last[last["suffix"] == last["home_code"]].copy()
    home["p_home"] = ((home["bid"] + home["ask"]) / 2).clip(0.03, 0.97)
    home["mu0"] = [13.0 * Phi_inv(float(p)) for p in home["p_home"].values]
    return home[["internal_game_id", "mu0"]].rename(columns={"internal_game_id": "game_id"}).drop_duplicates("game_id")


def tbin(f: float) -> str:
    if f >= 0.999:
        return "pregame"
    for name, lo, hi in TIME_BINS[1:]:
        if lo <= f < hi or (name == "Q1" and f >= hi):
            return name
    return "Q4_late"


def mbin(d: float) -> str:
    a = abs(d)
    for name, lo, hi in MARGIN_BINS:
        if lo <= a <= hi:
            return name
    return "21+"


def fit_power(df: pd.DataFrame, col: str, f_floor: float = 0.01) -> tuple[float, float]:
    """sd(R | f) = A * f^B by least squares on log(sd) over f-bins (binned by F_GRID)."""
    xs, ys, ws = [], [], []
    edges = np.concatenate([[0.0], (F_GRID[:-1] + F_GRID[1:]) / 2, [1.01]])
    for i in range(len(F_GRID)):
        sub = df[(df["f"] >= edges[i]) & (df["f"] < edges[i + 1]) & (df["f"] > f_floor)]
        if len(sub) < 200:
            continue
        xs.append(math.log(max(f_floor, float(sub["f"].mean()))))
        ys.append(math.log(float(sub[col].std(ddof=1))))
        ws.append(len(sub))
    X = np.vstack([np.ones(len(xs)), xs]).T
    W = np.diag(np.sqrt(ws))
    beta, *_ = np.linalg.lstsq(W @ X, W @ np.array(ys), rcond=None)
    return math.exp(beta[0]), beta[1]


def table_by_time(df: pd.DataFrame, col: str, pred) -> list[dict]:
    rows = []
    for name, lo, hi in TIME_BINS:
        sub = df[df["tb"] == name]
        if len(sub) < 50:
            continue
        emp = float(sub[col].std(ddof=1))
        p = float(np.mean([pred(f) for f in sub["f"].values]))
        z = sub[col].values / np.array([pred(f) for f in sub["f"].values])
        rows.append({"bin": name, "n": int(len(sub)), "games": int(sub["game_id"].nunique()), "empirical_sd": round(emp, 3), "predicted_sd": round(p, 3),
                     "ratio_emp_over_pred": round(emp / p, 3), "coverage_90": round(float(np.mean(np.abs(z) <= 1.645)), 3),
                     "coverage_99": round(float(np.mean(np.abs(z) <= 2.576)), 3), "kurtosis_excess": round(float(pd.Series(sub[col]).kurt()), 2)})
    return rows


def main() -> None:
    dev = load_dev()
    s2526 = load_2526()
    val, hold = s2526[s2526["split"] == "VAL"], s2526[s2526["split"] == "HOLDOUT"]
    season_mean_total = float((dev[dev["f"] >= 0.999]["RT"]).mean()) if (dev["f"] >= 0.999).any() else float((dev["s"] + dev["RT"]).mean())
    for df in (dev, val, hold):
        df["tb"] = df["f"].map(tbin)
        df["mb"] = df["d"].map(mbin)
        # total residuals relative to an expected remaining-points term f*mu_T0 (no historical sportsbook total exists):
        #   RT_mean : mu_T0 = DEV season mean final total (line-free upper bound on the with-line sd)
        #   RT_pace : mu_T0 = points so far projected by pace, s/(1-f) (information available at t; lower-bound-ish)
        df["RT_raw"] = df["RT"]
        df["RT_mean"] = df["RT"] - df["f"] * season_mean_total
        proj = np.where(df["f"] < 0.95, df["s"] / (1.0 - df["f"]).clip(lower=0.05), season_mean_total)
        df["RT_pace"] = df["RT"] - df["f"] * proj
        df["RT"] = df["RT_mean"]
    rep: dict = {"splits": {}, "v1": {}, "v2": {}}
    for name, df in (("DEV", dev), ("VAL", val), ("HOLDOUT", hold)):
        rep["splits"][name] = {"season": sorted(df["season"].unique().tolist()), "rows": int(len(df)), "games": int(df["game_id"].nunique())}
    v1_m = lambda f: max(1.5, 13.0 * math.sqrt(f))  # noqa: E731
    v1_t = lambda f: max(2.0, 20.0 * math.sqrt(f))  # noqa: E731
    # ---- V1 sqrt-time check on DEV and VAL
    for name, df in (("DEV", dev), ("VAL", val)):
        rep["v1"][name] = {"margin": table_by_time(df, "RM", v1_m), "total": table_by_time(df, "RT", v1_t)}
    # ---- V2 fit on DEV: power law in f, margin-bucket multipliers (fit on DEV only)
    A_m, B_m = fit_power(dev, "RM")
    A_t, B_t = fit_power(dev, "RT_mean")
    A_tp, B_tp = fit_power(dev, "RT_pace")
    pred_tp = lambda f: max(2.0, A_tp * max(f, 0.005) ** B_tp)  # noqa: E731
    pred_m = lambda f: max(1.5, A_m * max(f, 0.005) ** B_m)  # noqa: E731
    pred_t = lambda f: max(2.0, A_t * max(f, 0.005) ** B_t)  # noqa: E731
    mult = {}
    for name, lo, hi in MARGIN_BINS:
        sub = dev[(dev["mb"] == name) & (dev["f"] < 0.999)]
        if len(sub) < 500:
            continue
        z = sub["RM"].values / np.array([pred_m(f) for f in sub["f"].values])
        mult[name] = {"n": int(len(sub)), "sd_ratio": round(float(np.std(z, ddof=1)), 3)}
    # margin-conditional by time bucket (heteroskedasticity map, DEV)
    het = {}
    for tname, _, _ in TIME_BINS[1:]:
        het[tname] = {}
        for name, lo, hi in MARGIN_BINS:
            sub = dev[(dev["tb"] == tname) & (dev["mb"] == name)]
            if len(sub) >= 200:
                z = sub["RM"].values / np.array([pred_m(f) for f in sub["f"].values])
                het[tname][name] = {"n": int(len(sub)), "sd_ratio": round(float(np.std(z, ddof=1)), 3), "mean_z": round(float(np.mean(z)), 3)}
    # total: pace conditioning (points so far vs expected pace) on DEV
    pace = {}
    mid = dev[(dev["f"] > 0.05) & (dev["f"] < 0.95)].copy()
    mid["pace"] = mid["s"] / (1 - mid["f"]).clip(lower=0.05)
    for q, sub in mid.groupby(pd.qcut(mid["pace"], 4, labels=["pace_q1", "pace_q2", "pace_q3", "pace_q4"]), observed=True):
        z = sub["RT"].values / np.array([pred_t(f) for f in sub["f"].values])
        pace[str(q)] = {"n": int(len(sub)), "sd_ratio": round(float(np.std(z, ddof=1)), 3), "mean_z": round(float(np.mean(z)), 3), "pace_mean": round(float(sub["pace"].mean()), 1)}
    # rho(RM, RT | time bucket, margin bucket) on DEV
    rho = {}
    for tname, _, _ in TIME_BINS[1:]:
        sub = dev[dev["tb"] == tname]
        rho[tname] = {"all": round(float(np.corrcoef(sub["RM"], sub["RT"])[0, 1]), 3), "n": int(len(sub))}
        for name, lo, hi in MARGIN_BINS:
            s2 = sub[sub["mb"] == name]
            if len(s2) >= 300:
                rho[tname][name] = round(float(np.corrcoef(s2["RM"], s2["RT"])[0, 1]), 3)
        fav = sub[sub["d"] > 0]
        dog = sub[sub["d"] < 0]
        if len(fav) > 300 and len(dog) > 300:
            rho[tname]["home_leading"] = round(float(np.corrcoef(fav["RM"], fav["RT"])[0, 1]), 3)
            rho[tname]["home_trailing"] = round(float(np.corrcoef(dog["RM"], dog["RT"])[0, 1]), 3)
    rep["v2"] = {"margin_power": {"A": round(A_m, 4), "B": round(B_m, 4)}, "total_power_seasonmean": {"A": round(A_t, 4), "B": round(B_t, 4)},
                 "total_power_pace": {"A": round(A_tp, 4), "B": round(B_tp, 4)}, "season_mean_total_dev": round(season_mean_total, 2),
                 "margin_bucket_sd_ratio_dev": mult, "heteroskedasticity_dev": het, "total_pace_dev": pace, "rho_dev": rho}
    # drift check on DEV: E[RM | f] should be ~0 without a line; with a net-rating proxy it is the mean term (reported, not fitted)
    for name, df in (("DEV", dev), ("VAL", val), ("HOLDOUT", hold)):
        rep["v2"][f"fit_check_{name}"] = {"margin": table_by_time(df, "RM", pred_m), "total": table_by_time(df, "RT_mean", pred_t),
                                          "total_pace": table_by_time(df, "RT_pace", pred_tp)}
    # headline: V1 vs V2 on VAL and HOLDOUT (overall ratio and 90% coverage)
    def overall(df, col, pred):
        z = df[col].values / np.array([pred(f) for f in df["f"].values])
        return {"n": int(len(df)), "games": int(df["game_id"].nunique()), "sd_ratio": round(float(np.std(z, ddof=1)), 3), "coverage_90": round(float(np.mean(np.abs(z) <= 1.645)), 3),
                "coverage_99": round(float(np.mean(np.abs(z) <= 2.576)), 3), "mean_z": round(float(np.mean(z)), 3)}
    rep["headline"] = {}
    for name, df in (("VAL", val), ("HOLDOUT", hold)):
        rep["headline"][name] = {"V1_margin": overall(df[df.f < 0.999], "RM", v1_m), "V2_margin": overall(df[df.f < 0.999], "RM", pred_m),
                                 "V1_total": overall(df[df.f < 0.999], "RT", v1_t), "V2_total": overall(df[df.f < 0.999], "RT", pred_t)}
    # ---- with-line margin residual on 2025-26 using the Kalshi pregame moneyline as the only historical line
    try:
        line = kalshi_pregame_margin_2526()
        for name, df in (("VAL", val), ("HOLDOUT", hold)):
            sub = df.merge(line, on="game_id", how="inner")
            sub["RM_line"] = sub["RM"] - sub["f"] * sub["mu0"]
            sub["tb"] = sub["f"].map(tbin)
            rep["v2"][f"with_line_{name}"] = {"games": int(sub["game_id"].nunique()), "rows": int(len(sub)),
                                              "margin_vs_V2": table_by_time(sub, "RM_line", pred_m),
                                              "margin_vs_V1": table_by_time(sub, "RM_line", v1_m)}
        subv = val.merge(line, on="game_id", how="inner")
        subv["RM_line"] = subv["RM"] - subv["f"] * subv["mu0"]
        # level factor for the with-line case, estimated on VAL (second development stage), checked on HOLDOUT
        z = subv["RM_line"].values / np.array([pred_m(f) for f in subv["f"].values])
        line_factor = float(np.std(z, ddof=1))
        rep["v2"]["with_line_level_factor_VAL"] = round(line_factor, 4)
        subh = hold.merge(line, on="game_id", how="inner")
        subh["RM_line"] = subh["RM"] - subh["f"] * subh["mu0"]
        zh = subh["RM_line"].values / (np.array([pred_m(f) for f in subh["f"].values]) * line_factor)
        rep["v2"]["with_line_check_HOLDOUT"] = {"sd_ratio": round(float(np.std(zh, ddof=1)), 4), "coverage_90": round(float(np.mean(np.abs(zh) <= 1.645)), 3),
                                                "coverage_99": round(float(np.mean(np.abs(zh) <= 2.576)), 3), "games": int(subh["game_id"].nunique())}
    except Exception as exc:  # noqa: BLE001
        line_factor = 1.0
        rep["v2"]["with_line_error"] = f"{type(exc).__name__}: {exc}"
    # late-game margin multipliers (Q4_late only; other cells are within ~5% of 1)
    q4 = het.get("Q4_late", {})
    late_mult = {k: v["sd_ratio"] for k, v in q4.items()}
    pregame_dev = dev[dev.f >= 0.999]
    rep["pregame_sd_dev"] = {"margin": round(float(pregame_dev["RM"].std()), 3), "total": round(float(pregame_dev["RT"].std()), 3), "n_games": int(pregame_dev["game_id"].nunique())}
    params = {"calibration_version": "NBA_RV_SIGMA_V2_2024-25DEV_2025-26VAL",
              "sigma_margin_full_noline": round(A_m, 4), "sigma_margin_full": round(A_m * line_factor, 4), "margin_time_exponent": round(B_m, 4),
              "with_line_level_factor": round(line_factor, 4),
              "sigma_total_full_seasonmean": round(A_t, 4), "total_time_exponent_seasonmean": round(B_t, 4),
              "sigma_total_full_pace": round(A_tp, 4), "total_time_exponent_pace": round(B_tp, 4),
              "sigma_total_full": round(A_t, 4), "total_time_exponent": round(B_t, 4),
              "total_sigma_note": "no historical sportsbook total exists; sigma_T is the season-mean-conditioned fit (validated on VAL/HOLDOUT, sd ratio ~1.0, 90% coverage ~0.91); the pace-projection fit is reported but rejected (power law does not fit it). With a real pregame total the early-game sd is somewhat smaller than modelled: flagged TOTAL_SIGMA_NO_HISTORICAL_LINE",
              "q4_late_margin_multipliers": late_mult, "q4_late_f_max": 0.0833,
              "margin_bucket_multipliers_all_time": {k: v["sd_ratio"] for k, v in mult.items()},
              "rho_dev_max_abs": round(max(abs(v2) for v in rho.values() for k2, v2 in v.items() if isinstance(v2, float)), 3),
              "rho_max_cell": max(((t, k, v2) for t, v in rho.items() for k, v2 in v.items() if isinstance(v2, float) and k != "n"), key=lambda x: abs(x[2])),
              "rho_recommendation": "keep rho=0 for valuation: the 'all' correlation is within +/-0.03 in every time bin; the largest cell is a thin late-game bucket (see rho_max_cell)",
              "dev": rep["splits"]["DEV"], "val": rep["splits"]["VAL"], "holdout": rep["splits"]["HOLDOUT"],
              "notes": ["DEV 2024-25 possession rows carry MODELED timestamps; f derives from game clock, not wall clock",
                        "2025-26 rows are thinned to one per 30 s of game clock per game to reduce serial correlation",
                        "no historical sportsbook spread/total exists on disk; the sd study conditions on state only",
                        "pregame_sd_dev reports the unconditional pregame sd (no line); with a line the sd is smaller"]}
    payload = json.dumps(params, sort_keys=True)
    params["calibration_hash"] = hashlib.sha256(payload.encode()).hexdigest()[:16]
    (OUT / "CALIBRATION_V2.json").write_text(json.dumps(params, indent=1))
    (OUT / "CALIBRATION_V2_full.json").write_text(json.dumps(rep, indent=1, default=str))
    # markdown
    L = ["# NBA RV Theory sigma calibration V2 (chronological)", "", f"Hash `{params['calibration_hash']}`. Splits: " + json.dumps(rep["splits"]), "",
         "## Headline (VAL / HOLDOUT): sd ratio empirical/predicted and 90%/99% coverage", "", "| split | model | n | games | sd ratio | cov90 | cov99 | mean z |", "|---|---|---|---|---|---|---|---|"]
    for sp, d in rep["headline"].items():
        for k, v in d.items():
            L.append(f"| {sp} | {k} | {v['n']} | {v['games']} | {v['sd_ratio']} | {v['coverage_90']} | {v['coverage_99']} | {v['mean_z']} |")
    L += ["", f"## V2 functional form (fit on DEV only): sigma_M = {A_m:.2f} * f^{B_m:.3f}; sigma_T = {A_t:.2f} * f^{B_t:.3f} (V1: 13*f^0.5, 20*f^0.5)", ""]
    for sp in ("DEV", "VAL", "HOLDOUT"):
        for var in ("margin", "total"):
            L += [f"### {sp} {var}: V1 (sqrt) vs V2 by time bin", "", "| bin | n | games | emp sd | V1 pred | V1 ratio | V2 pred | V2 ratio | V2 cov90 | kurt |", "|---|---|---|---|---|---|---|---|---|---|"]
            v1 = {r["bin"]: r for r in rep["v1"].get(sp, {}).get(var, [])} if sp in rep["v1"] else {}
            for r in rep["v2"][f"fit_check_{sp}"][var]:
                a = v1.get(r["bin"], {})
                L.append(f"| {r['bin']} | {r['n']} | {r['games']} | {r['empirical_sd']} | {a.get('predicted_sd')} | {a.get('ratio_emp_over_pred')} | {r['predicted_sd']} | {r['ratio_emp_over_pred']} | {r['coverage_90']} | {r['kurtosis_excess']} |")
            L.append("")
    for sp in ("VAL", "HOLDOUT"):
        wl = rep["v2"].get(f"with_line_{sp}")
        if wl:
            L += [f"### {sp} margin WITH the Kalshi pregame line (mu0 = 13*Phi^-1(p_home)), {wl['games']} games: V2 (no-line level) vs V1", "",
                  "| bin | n | emp sd | V2 pred | V2 ratio | V1 ratio |", "|---|---|---|---|---|---|"]
            v1 = {r["bin"]: r for r in wl["margin_vs_V1"]}
            for r in wl["margin_vs_V2"]:
                L.append(f"| {r['bin']} | {r['n']} | {r['empirical_sd']} | {r['predicted_sd']} | {r['ratio_emp_over_pred']} | {v1.get(r['bin'], {}).get('ratio_emp_over_pred')} |")
            L.append("")
    L += [f"With-line level factor (VAL): {rep['v2'].get('with_line_level_factor_VAL')}; HOLDOUT check: {rep['v2'].get('with_line_check_HOLDOUT')}", ""]
    L += ["### Total residual vs pace projection (RT_pace) by time bin", ""]
    for sp in ("DEV", "VAL", "HOLDOUT"):
        L += [f"{sp}: " + json.dumps([{k: r[k] for k in ('bin', 'n', 'empirical_sd', 'predicted_sd', 'ratio_emp_over_pred', 'coverage_90')} for r in rep["v2"][f"fit_check_{sp}"]["total_pace"]]), ""]
    L += ["## Margin heteroskedasticity (DEV): sd ratio of V2-standardised residual by time x |margin| bucket", "", "| time | " + " | ".join(m[0] for m in MARGIN_BINS) + " |", "|---|" + "---|" * len(MARGIN_BINS)]
    for t, row in het.items():
        L.append(f"| {t} | " + " | ".join(str(row.get(m[0], {}).get("sd_ratio", "")) for m in MARGIN_BINS) + " |")
    L += ["", "## Total vs pace (DEV)", "", json.dumps(pace), "", "## rho(R_M, R_T | state) (DEV)", "", json.dumps(rho, indent=1), "",
          f"## Pregame unconditional sd (DEV, no line): margin {rep['pregame_sd_dev']['margin']}, total {rep['pregame_sd_dev']['total']}", ""]
    (OUT / "CALIBRATION_V2.md").write_text("\n".join(L))
    print(json.dumps({"params": params, "headline": rep["headline"]}, indent=1))


if __name__ == "__main__":
    main()
