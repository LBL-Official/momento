"""Revised PRIMARY test (PROTOCOL_PRIMARY16.md): at the first observable 2H state <= 16:00, does knowing WHY scoring is
slow (possessions vs efficiency, against an independent 2025-26 team prior) improve P(under) beyond the live price?

  --fit                 fit the comparator and challenger on Nov 2-23 (games_c16_dev / strikes_c16_dev), write
                        frozen_primary16.json (run once, before any holdout outcome is read)
  --coverage F T        count holdout games with a usable state; reads NO outcome column
  --score F T           score the holdout ONCE (writes PRIMARY16_SCORED.lock; refuses to run twice)

  nice -n 10 uv run --with duckdb --with pandas --with numpy --with pyarrow --with scikit-learn --with tabulate \
      python mto/primary16.py --fit
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

HERE = Path(__file__).resolve().parent
ROOT = Path.home() / "MomentoArchive/ncaab/h2pace/mto"
TG = Path.home() / "MomentoArchive/ncaab-public-dev/dev-export/team_game.parquet"
FROZEN = HERE / "frozen_primary16.json"
LOCK = HERE / "PRIMARY16_SCORED.lock"
RNG = np.random.default_rng(1600)
FEATS = ["pace_dev_recv", "ppp_dev_recv"]
EDGE_MIN = 0.03


def fee(p, rate, n=100):
    return math.ceil(rate * n * p * (1 - p) * 100 - 1e-9) / 100 / n


def priors():
    c = duckdb.connect(); c.sql("set memory_limit='1GB'")
    tg = c.sql(f"select * from '{TG}' where season = '2025-26'").df()
    tg["poss"] = tg.fga - tg.oreb + tg.tov + 0.44 * tg.fta
    o = tg[["game_id", "team_id", "points", "poss"]].rename(columns={"team_id": "opp", "points": "op", "poss": "oposs"})
    m = tg.merge(o, on="game_id"); m = m[m.team_id != m.opp]; m["gp"] = (m.poss + m.oposs) / 2
    p = m.groupby("team_id").agg(n=("game_id", "size"), tempo=("gp", "mean"), pts=("points", "sum"), ps=("poss", "sum"),
                                 opts=("op", "sum"), ops=("oposs", "sum"))
    p["oe"], p["de"] = p.pts / p.ps, p.opts / p.ops
    return p[p.n >= 8], float(m.gp.mean()), float(m.points.sum() / m.poss.sum())


def panel(tag: str, with_labels: bool) -> pd.DataFrame:
    g = pd.read_parquet(ROOT / f"games_{tag}.parquet")
    k = pd.read_parquet(ROOT / f"strikes_{tag}.parquet")
    g = g[(g.status == "OK") & g.plays_complete.fillna(False)]
    pr, lg_t, lg_e = priors()
    t = lambda tid, col: pr[col].get(str(tid)) if tid is not None else None  # noqa: E731
    g = g.assign(
        exp_tempo=[(t(h, "tempo") * t(a, "tempo") / lg_t) if t(h, "tempo") and t(a, "tempo") else np.nan
                   for h, a in zip(g.home_team_id, g.away_team_id)],
        exp_ppp=[((t(h, "oe") * t(a, "de") + t(a, "oe") * t(h, "de")) / (2 * lg_e)) if t(h, "oe") and t(a, "oe") else np.nan
                 for h, a in zip(g.home_team_id, g.away_team_id)])
    g["poss_recv"] = g.poss_1h_per_team + g.poss_2h_per_team
    g["pace_dev_recv"] = np.log(g.poss_recv.where(g.poss_recv > 0) / (g.exp_tempo * (40 - g.m) / 40))
    g["ppp_dev_recv"] = g.S / (2 * g.poss_recv.where(g.poss_recv > 0)) - g.exp_ppp
    k = k[k.espn_id.isin(g.espn_id)].copy()
    k["_d"] = (k.p_under_mkt - 0.5).abs()
    k = k.sort_values(["espn_id", "_d", "strike"]).groupby("espn_id").head(1)       # strike nearest 50%, tie: lower
    cols = ["espn_id", "sched_date", "S", "m", "mid_major", "pre_total", "feed_age_s"] + FEATS
    x = k.merge(g[cols], on=["espn_id", "sched_date"]).dropna(subset=FEATS + ["p_under_mkt"])
    if not with_labels:
        x = x.drop(columns=[c for c in ("under", "net_c_at_bid") if c in x])
    return x


def lgt(p):
    p = np.clip(p, 0.01, 0.99); return np.log(p / (1 - p))


def ll(y, p):
    p = np.clip(p, 1e-4, 1 - 1e-4); return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def fit():
    x = panel("c16_dev", True)
    X0 = lgt(x.p_under_mkt.to_numpy())[:, None]
    X1 = np.column_stack([X0, x[FEATS].to_numpy()])
    cal = LogisticRegression(C=1e6).fit(X0, x.under)
    ch = LogisticRegression(C=1e6).fit(X1, x.under)
    # chronological check inside dev (fit <= Nov 15, score Nov 16-23) for information only
    tr, te = x.sched_date <= "2026-11-15", x.sched_date > "2026-11-15"
    c0 = LogisticRegression(C=1e6).fit(X0[tr], x.under[tr]); c1 = LogisticRegression(C=1e6).fit(X1[tr], x.under[tr])
    p0, p1 = c0.predict_proba(X0[te])[:, 1], c1.predict_proba(X1[te])[:, 1]
    info = {"dev_games": int(len(x)), "dev_dates": [x.sched_date.min(), x.sched_date.max()],
            "fold_check_nov16_23": {"games": int(te.sum()), "ll_raw_mkt": ll(x.under[te], x.p_under_mkt[te]),
                                     "ll_cal_mkt": ll(x.under[te], p0), "ll_challenger": ll(x.under[te], p1)}}
    fz = {"feats": FEATS, "edge_min": EDGE_MIN,
          "calibrated_market": {"coef": cal.coef_[0].tolist(), "icpt": float(cal.intercept_[0])},
          "challenger": {"coef": ch.coef_[0].tolist(), "icpt": float(ch.intercept_[0])}, "info": info}
    FROZEN.write_text(json.dumps(fz, indent=1))
    print(json.dumps(fz, indent=1))


def predict(x, fz):
    z0 = fz["calibrated_market"]["icpt"] + fz["calibrated_market"]["coef"][0] * lgt(x.p_under_mkt.to_numpy())
    c = fz["challenger"]
    z1 = c["icpt"] + c["coef"][0] * lgt(x.p_under_mkt.to_numpy()) + x[FEATS].to_numpy() @ np.array(c["coef"][1:])
    return 1 / (1 + np.exp(-z0)), 1 / (1 + np.exp(-z1))


def boot(v: np.ndarray, n=2000):
    b = [v[RNG.integers(0, len(v), len(v))].mean() for _ in range(n)]
    return float(v.mean()), float(np.percentile(b, 2.5)), float(np.percentile(b, 97.5))


def mid_priced_lines(x: pd.DataFrame, n: int) -> list[str]:
    """Amendment 2026-11-25 (PROTOCOL_PRIMARY16.md §Amendment A1), pre-registered before any holdout outcome.
    The frozen edge (P - NO bid - fee) is mostly half the spread; these lines measure the model's disagreement
    with the price itself. x has one row per eligible game (strike nearest 50%) and column p_ch."""
    from readout import readout
    out = ["\n**A1 mid-priced economics (secondary, pre-registered 2026-11-25)**\n"]
    m1 = x[(x.p_ch - x.p_under_mkt - x.no_bid.map(lambda p: fee(p, 0.0175))) >= EDGE_MIN]
    out.append(f"M1 maker (P_challenger − market mid − maker fee ≥ {EDGE_MIN:.2f}; rest at the NO bid): {len(m1)} of {n} games.\n")
    out += readout(m1, n, "p_ch")
    tk = x.dropna(subset=["no_ask_taker_2s"])
    m2 = tk[(tk.p_ch - tk.no_ask_taker_2s - tk.no_ask_taker_2s.map(lambda p: fee(p, 0.07))) >= EDGE_MIN]
    out.append(f"\nM2 taker (P_challenger − NO ask at +2 s − taker fee ≥ {EDGE_MIN:.2f}): {len(m2)} of {len(tk)} games with a taker quote.")
    if len(m2):
        net = 100 * (m2.under - m2.no_ask_taker_2s - m2.no_ask_taker_2s.map(lambda p: fee(p, 0.07)))
        e, lo, hi = boot(net.to_numpy())
        out.append(f"Net ¢ per contract (fills assumed at the quoted ask, size not checked): {e:+.2f} [{lo:+.2f}, {hi:+.2f}]; "
                   f"per eligible game {net.sum() / max(len(tk), 1):+.3f}¢.")
    return out


def score(tag: str, d0: str, d1: str):
    if LOCK.exists():
        sys.exit(f"already scored: {LOCK.read_text()}")
    fz = json.loads(FROZEN.read_text())
    x = panel(tag, True)
    pc, pch = predict(x, fz)
    y = x.under.to_numpy()
    out = [f"# PRIMARY16 holdout score (single use), games {d0} … {d1}\n", f"Games with a usable 16:00 state and priors: {len(x)}.\n"]
    for lab, p in (("raw market mid", x.p_under_mkt.to_numpy()), ("calibrated market", pc)):
        d = -(y * np.log(np.clip(pch, 1e-4, 1)) + (1 - y) * np.log(np.clip(1 - pch, 1e-4, 1))) \
            + (y * np.log(np.clip(p, 1e-4, 1)) + (1 - y) * np.log(np.clip(1 - p, 1e-4, 1)))
        e, lo, hi = boot(d)
        out.append(f"**Log loss, challenger − {lab}**: {e:+.4f} [{lo:+.4f}, {hi:+.4f}] (primary pass vs calibrated: upper < 0)")
        out.append(f"Brier challenger {np.mean((pch - y) ** 2):.4f} vs {lab} {np.mean((p - y) ** 2):.4f}\n")
    x = x.assign(p_ch=pch)
    x["edge"] = x.p_ch - x.no_bid - x.no_bid.map(lambda p: fee(p, 0.0175))
    sel = x[x.edge >= EDGE_MIN]
    n = len(x)
    out.append(f"**Economics (secondary)**: rule edge ≥ {EDGE_MIN:.2f} at the strike nearest 50% → {len(sel)} of {n} games.\n")
    if len(sel):
        bench = 100 * (sel.under - sel.no_bid - sel.no_bid.map(lambda p: fee(p, 0.0175)))
        tk = sel.dropna(subset=["no_ask_taker_2s"])
        taker = 100 * (tk.under - tk.no_ask_taker_2s - tk.no_ask_taker_2s.map(lambda p: fee(p, 0.07)))
        q = np.minimum(sel.fill_strict_300.fillna(0), 100)
        pg = np.zeros(n); pg[: len(sel)] = (bench * q / 100).to_numpy()
        out.append(f"* Hypothetical bid-fill benchmark (assumes every bid fills): {boot(bench.to_numpy())}")
        out.append(f"* Executable taker at NO ask t+2 s ({len(tk)} with a quote): {boot(taker.to_numpy()) if len(tk) else 'n/a'}")
        out.append(f"* Executable maker, strict print fills ≤ 300 s, 100 contracts: filled {(q > 0).sum()} / {len(sel)}, "
                   f"net ¢ per filled contract {(bench * q).sum() / q.sum() if q.sum() else float('nan'):+.2f}, "
                   f"net ¢ per eligible game {boot(pg)}")
        out.append("(tuples: mean, 95% CI low, high; ¢ per contract)")
    from readout import readout  # report-only table added 2026-11-25 (RECONCILE.md); selection above unchanged
    out.append("\n**Forward readout (separate figures)**\n")
    out += readout(sel, n, "p_ch")
    out += mid_priced_lines(x, n)
    md = "\n".join(out)
    (HERE / f"PRIMARY16_HOLDOUT_{d0}_{d1}.md").write_text(md)
    LOCK.write_text(f"scored {d0}..{d1} games={len(x)}\n")
    print(md)


if __name__ == "__main__":
    if sys.argv[1] == "--fit":
        fit()
    elif sys.argv[1] == "--coverage":
        x = panel(f"c16_{sys.argv[2]}_{sys.argv[3]}", False)
        print(f"PRIMARY16 coverage {sys.argv[2]}..{sys.argv[3]}: {len(x)} games with a usable 16:00 state (outcomes not read)")
    elif sys.argv[1] == "--score":
        score(f"c16_{sys.argv[2]}_{sys.argv[3]}", sys.argv[2], sys.argv[3])
