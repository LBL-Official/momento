"""H6 + Phase V model selection: do game-state features explain SwissTony's trade direction
beyond what the Polymarket tape already shows?

Unit: one SwissTony fill in a World Cup or NBA team market (moneyline,
spread) or totals market, during the LIVE phase. Label y = 1 when he bought
outcome 0 (the team / Over side), else 0. All features are in outcome-0 space
and strictly pre-fill, so the label cannot leak into a feature's sign.

  M0  intercept only
  M1  market: outcome-0 mid changes over 60/300/900 s, mid minus VWAP60/300/900
      and EWMA30/120/600, signed order flow 60/300 s, trade-implied spread, mid level
  M2  M1 + game state: signed scoring for the outcome-0 side in the last
      60/300/900 s (team scored +, opponent -; for Over any score +), signed
      score margin, elapsed game time

Chronological split by game start: first 70% of games train, last 30% test.
Logistic regression (L2, standardized). Metrics: test log-loss, AUC, accuracy.
If M2 does not beat M1 out of sample, game state adds nothing measurable
beyond the market's own (lagging) price path.

Output data/normalized/model_validation.json
"""
from __future__ import annotations

import gzip
import json
import re
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM  # noqa: E402
from game_state import NBA_RAW  # noqa: E402

MARKET_F = ["d60", "d300", "d900", "x_vwap60", "x_vwap300", "x_vwap900", "x_ewma30", "x_ewma120", "x_ewma600",
            "ofi60", "ofi300", "spread", "mid"]
GAME_F = ["sc60", "sc300", "sc900", "margin", "elapsed"]


def load_fills(con) -> pd.DataFrame:
    return con.execute(f"""
      select f.fill_uid, f.league, f.game_key, f.condition_id, f.ts, f.tok_side, f.notional, f.role, f.market_type,
             m.outcome0, m.group_item, m.question, f.game_start_ts,
             f.mid_pre - f.mid_m60 d60, f.mid_pre - f.mid_m300 d300, f.mid_pre - f.mid_m900 d900,
             f.mid_pre - f.vwap60_pre x_vwap60, f.mid_pre - f.vwap300_pre x_vwap300, f.mid_pre - f.vwap900_pre x_vwap900,
             f.mid_pre - f.ewma30_pre x_ewma30, f.mid_pre - f.ewma120_pre x_ewma120, f.mid_pre - f.ewma600_pre x_ewma600,
             f.ofi60_pre ofi60, f.ofi300_pre ofi300, f.ask_pre - f.bid_pre spread, f.mid_pre mid
      from read_parquet('{NORM / 'fill_markouts.parquet'}') f join read_parquet('{NORM / 'markets.parquet'}') m using (condition_id)
      where f.phase='LIVE' and f.mid_pre is not null and f.staleness_s <= 300 and f.mid_m900 is not null
        and f.league in ('WORLD_CUP','NBA') and f.market_type in ('moneyline','spreads','totals')""").df()


def outcome0_team(row, nick: dict) -> str | None:
    """Which side outcome 0 represents: a team key, 'OVER', or None (draw / unknown)."""
    if row.market_type == "totals":
        return "OVER" if (row.outcome0 or "").lower().startswith("over") else None
    if row.league == "WORLD_CUP":
        if row.market_type == "moneyline":
            gi = row.group_item or ""
            return None if gi.lower().startswith("draw") else gi
        return re.sub(r"\s*\([+-]?[\d.]+\)\s*$", "", row.group_item or "") or None
    return nick.get((row.outcome0 or "").lower())


def scoring_table(con) -> pd.DataFrame:
    ev = con.execute(f"""
      select g.game_key, e.league, e.ts, e.team, e.kind, e.home, e.away, e.home_score, e.away_score, e.text
      from read_parquet('{NORM / 'game_events.parquet'}') e
      join read_parquet('{NORM / 'game_map.parquet'}') g on g.espn_id = e.espn_id and g.league = e.league
      where e.scoring and e.league in ('WORLD_CUP','NBA')""").df()
    gm = con.execute(f"select game_key, pm_home, pm_away, src_home, src_away from read_parquet('{NORM / 'game_map.parquet'}')").df()
    ev = ev.merge(gm, on="game_key", how="left")
    pts = []
    for r in ev.itertuples():
        if r.league == "NBA":
            pts.append((r.team, 3 if "3PT" in (r.text or "") else (1 if "Free Throw" in (r.text or "") else 2)))
        else:
            # ESPN credits the scoring team; map ESPN name -> Polymarket name via the game map
            team = r.pm_home if r.team == r.src_home else (r.pm_away if r.team == r.src_away else r.team)
            pts.append((team, 1))
    ev["team_key"] = [p[0] for p in pts]
    ev["pts"] = [p[1] for p in pts]
    return ev


def add_game_features(df: pd.DataFrame, ev: pd.DataFrame, nick: dict) -> pd.DataFrame:
    df["side0"] = [outcome0_team(r, nick) for r in df.itertuples()]
    df = df[df.side0.notna()].copy()
    feats = {k: np.zeros(len(df)) for k in GAME_F}
    ev_by_game = {k: g.sort_values("ts") for k, g in ev.groupby("game_key")}
    idx_of = {u: i for i, u in enumerate(df.fill_uid)}
    for gk, sub in df.groupby("game_key"):
        g = ev_by_game.get(gk)
        if g is None:
            continue
        ts_e = g.ts.to_numpy()
        team = g.team_key.to_numpy()
        pts = g.pts.to_numpy()
        for r in sub.itertuples():
            i = idx_of[r.fill_uid]
            if r.side0 == "OVER":
                sign = np.ones(len(team))
            else:
                sign = np.where(team == r.side0, 1.0, -1.0)
            past = ts_e < r.ts
            for w in (60, 300, 900):
                m = past & (ts_e >= r.ts - w)
                feats[f"sc{w}"][i] = float((sign[m] * pts[m]).sum())
            feats["margin"][i] = float((sign[past] * pts[past]).sum()) if r.side0 != "OVER" else float(pts[past].sum())
            feats["elapsed"][i] = (r.ts - r.game_start_ts) / 60.0
    for k, v in feats.items():
        df[k] = v
    return df


def fit_eval(train: pd.DataFrame, test: pd.DataFrame, cols: list[str]) -> dict:
    from scipy.optimize import minimize
    from scipy.special import expit
    y_tr, y_te = train.y.to_numpy(), test.y.to_numpy()
    if not cols:
        p = np.clip(y_tr.mean(), 1e-6, 1 - 1e-6)
        pt = np.full(len(y_te), p)
    else:
        X = train[cols].to_numpy(float)
        mu, sd = X.mean(0), X.std(0) + 1e-12
        Xs = np.c_[np.ones(len(X)), (X - mu) / sd]
        Xt = np.c_[np.ones(len(test)), (test[cols].to_numpy(float) - mu) / sd]
        lam = 1.0

        def nll(b):
            z = Xs @ b
            return np.sum(np.logaddexp(0, z) - y_tr * z) / len(y_tr) + lam * np.sum(b[1:] ** 2) / (2 * len(y_tr))

        def grad(b):
            g = Xs.T @ (expit(Xs @ b) - y_tr) / len(y_tr)
            g[1:] += lam * b[1:] / len(y_tr)
            return g

        b = minimize(nll, np.zeros(Xs.shape[1]), jac=grad, method="L-BFGS-B").x
        pt = np.clip(expit(Xt @ b), 1e-6, 1 - 1e-6)
    ll = float(-np.mean(y_te * np.log(pt) + (1 - y_te) * np.log(1 - pt)))
    from price_anchor_inference import auc
    a = auc(pt[y_te == 1], pt[y_te == 0]) if 0 < y_te.sum() < len(y_te) else float("nan")
    return {"test_logloss": ll, "test_auc": a, "test_accuracy": float(((pt > 0.5) == y_te).mean()),
            "n_train": int(len(train)), "n_test": int(len(test))}


def main() -> None:
    con = duckdb.connect()
    nick = {}
    for f in NBA_RAW.glob("*_box.json.gz"):
        b = json.load(gzip.open(f))
        for side in ("homeTeam", "awayTeam"):
            nick[b[side]["teamName"].lower()] = b[side]["teamTricode"]
    df = load_fills(con)
    ev = scoring_table(con)
    df = add_game_features(df, ev, nick)
    df["y"] = (df.tok_side == 0).astype(int)
    df = df.dropna(subset=MARKET_F)
    out = {}
    for lg in ("WORLD_CUP", "NBA"):
        for role in ("ALL", "TAKER", "MAKER"):
            d = df[df.league == lg] if role == "ALL" else df[(df.league == lg) & (df.role == role)]
            if len(d) < 1000:
                continue
            order = d.groupby("game_key").game_start_ts.min().sort_values().index.tolist()
            cut = set(order[: int(len(order) * 0.7)])
            tr, te = d[d.game_key.isin(cut)], d[~d.game_key.isin(cut)]
            res = {"M0_intercept": fit_eval(tr, te, []), "M1_market": fit_eval(tr, te, MARKET_F),
                   "M2_market_plus_game": fit_eval(tr, te, MARKET_F + GAME_F), "G_game_only": fit_eval(tr, te, GAME_F)}
            res["delta_logloss_M2_minus_M1"] = res["M2_market_plus_game"]["test_logloss"] - res["M1_market"]["test_logloss"]
            res["delta_auc_M2_minus_M1"] = res["M2_market_plus_game"]["test_auc"] - res["M1_market"]["test_auc"]
            # sign of association: buys of outcome 0 vs recent own-side scoring (raw, test set)
            res["mean_sc60_when_buy0"] = float(te[te.y == 1].sc60.mean())
            res["mean_sc60_when_buy1"] = float(te[te.y == 0].sc60.mean())
            res["mean_d60_when_buy0"] = float(te[te.y == 1].d60.mean())
            res["mean_d60_when_buy1"] = float(te[te.y == 0].d60.mean())
            out[f"{lg}:{role}"] = res
    (NORM / "model_validation.json").write_text(json.dumps(out, indent=1))
    for k, r in out.items():
        print(k, {m: (round(r[m]["test_logloss"], 4), round(r[m]["test_auc"], 4)) for m in
                  ("M0_intercept", "M1_market", "M2_market_plus_game", "G_game_only")},
              "dLL", round(r["delta_logloss_M2_minus_M1"], 5), "dAUC", round(r["delta_auc_M2_minus_M1"], 4),
              "sc60 buy0/buy1", round(r["mean_sc60_when_buy0"], 3), round(r["mean_sc60_when_buy1"], 3),
              "d60 buy0/buy1", round(r["mean_d60_when_buy0"], 4), round(r["mean_d60_when_buy1"], 4))


if __name__ == "__main__":
    main()
