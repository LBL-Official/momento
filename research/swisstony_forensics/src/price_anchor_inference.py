"""Phase V: which reference value best explains SwissTony's entry prices?

Every candidate anchor R is computed strictly from public trades BEFORE the
fill's block (no book depth exists publicly, so book microprice is not
testable). For a buy of token k at p the edge versus R is R_k - p.

Past-only anchors   mid_pre (trade-implied mid), last_pre, VWAP 60/300/900 s,
                    EWMA half-life 30/120/600 s
Hindsight anchors   mid at +10/+60/+300/+1800 s and the resolution payout.
                    They are not tradable rules; they measure how much of his
                    edge is information the past tape did not contain.

Separation test: each anchor's edge is used as a score to tell SwissTony's
taker buys from a 1.5M random sample of other wallets' taker buys in the same
markets (AUC). An anchor he actually uses should separate well; if hindsight
anchors separate far better than every past anchor, his reference is not a
function of the Polymarket tape.

Threshold rule: on the chronologically first 70% of games, theta = 10th
percentile of (R - p) over his taker buys; on the last 30% we report the share
of his buys and of crowd buys that clear theta (selectivity), per anchor.

Output data/normalized/anchor_results.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM  # noqa: E402

PAST = {"mid_pre": "eff", "last_pre": "eff_last", "vwap60": "dev_vwap60", "vwap300": "dev_vwap300",
        "vwap900": "dev_vwap900", "ewma30": "dev_ewma30", "ewma120": "dev_ewma120", "ewma600": "dev_ewma600"}
FUTURE = {"mid_+10s": "mk_10", "mid_+60s": "mk_60", "mid_+300s": "mk_300", "mid_+1800s": "mk_1800",
          "payout": "to_res"}


def auc(pos: np.ndarray, neg: np.ndarray) -> float:
    """Mann-Whitney AUC via ranks (ties averaged)."""
    from scipy.stats import rankdata
    x = np.r_[pos, neg]
    r = rankdata(x)
    return float((r[: len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def main() -> None:
    con = duckdb.connect()
    cols = ", ".join(sorted(set(PAST.values()) | set(FUTURE.values())))
    base = f"""select league, role, game_key, notional, {cols} from read_parquet('{{p}}')
               where mid_pre is not null and staleness_s <= 300"""
    sw = con.execute(base.format(p=NORM / "fill_markouts.parquet")).df()
    cr = con.execute(base.format(p=NORM / "crowd_markouts.parquet")).df()
    games = con.execute(f"""select game_key, min(ts) t from read_parquet('{NORM / 'fill_markouts.parquet'}')
                            group by 1 order by 2""").df()
    out = {"n_swiss": len(sw), "n_crowd": len(cr), "by_league": {}}
    for lg in sorted(sw.league.dropna().unique()):
        s_lg, c_lg = sw[sw.league == lg], cr[cr.league == lg]
        g = games[games.game_key.isin(s_lg.game_key.unique())].game_key.tolist()
        cut = set(g[: int(len(g) * 0.7)])
        res = {}
        for name, col in {**PAST, **FUTURE}.items():
            r = {}
            for role in ("TAKER", "MAKER"):
                x = s_lg[s_lg.role == role]
                v = x[col].dropna()
                w = x.loc[v.index, "notional"]
                if len(v) == 0:
                    continue
                r[role] = {"n": int(len(v)), "wmean_edge_cents": float(100 * np.average(v, weights=w)),
                           "median_edge_cents": float(100 * v.median()), "share_positive": float((v > 0).mean()),
                           "p10_cents": float(100 * v.quantile(0.1))}
            xt = s_lg[s_lg.role == "TAKER"][col].dropna().to_numpy()
            xc = c_lg[col].dropna().to_numpy()
            if len(xt) and len(xc):
                rng = np.random.default_rng(0)
                xt_s = rng.choice(xt, min(len(xt), 200_000), replace=False)
                xc_s = rng.choice(xc, min(len(xc), 200_000), replace=False)
                r["crowd_taker"] = {"n": int(len(xc)), "median_edge_cents": float(100 * np.median(xc)),
                                    "share_positive": float((xc > 0).mean())}
                r["auc_swiss_taker_vs_crowd"] = auc(xt_s, xc_s)
                tr = s_lg[(s_lg.role == "TAKER") & s_lg.game_key.isin(cut)][col].dropna()
                te = s_lg[(s_lg.role == "TAKER") & ~s_lg.game_key.isin(cut)][col].dropna()
                ce = c_lg[~c_lg.game_key.isin(cut)][col].dropna()
                if len(tr) and len(te) and len(ce):
                    th = float(tr.quantile(0.1))
                    r["oos_threshold_rule"] = {"theta_cents": 100 * th, "swiss_test_share_clearing": float((te >= th).mean()),
                                               "crowd_test_share_clearing": float((ce >= th).mean()),
                                               "test_games": len(set(g) - cut)}
            res[name] = r
        out["by_league"][lg] = res
    (NORM / "anchor_results.json").write_text(json.dumps(out, indent=1))
    for lg, res in out["by_league"].items():
        print(f"== {lg}")
        for name, r in res.items():
            t = r.get("TAKER", {})
            m = r.get("MAKER", {})
            print(f"  {name:11s} taker wmean {t.get('wmean_edge_cents', float('nan')):6.2f}c pos {t.get('share_positive', float('nan')):.2f}"
                  f" | maker wmean {m.get('wmean_edge_cents', float('nan')):6.2f}c pos {m.get('share_positive', float('nan')):.2f}"
                  f" | crowd med {r.get('crowd_taker', {}).get('median_edge_cents', float('nan')):6.2f}c"
                  f" | AUC {r.get('auc_swiss_taker_vs_crowd', float('nan')):.3f}")


if __name__ == "__main__":
    main()
