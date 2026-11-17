"""DISCOVERY on the recorded live NBA FIRST80 trades (canonical ledger; decision-time features). Steps 3-5 of the brief.

Sample    : is_primary & NBA & decision_time_basis == TRIGGER_TIME, entry >= 70c, size >= 10 contracts (anomalies out).
Outcome   : net_c_per_contract (cash net / contracts, after fees) as REALISED under the version's own exit regime
            (HOLD before 2026-10-23 20:00Z, STOP22 after). Win = net > 0.
Boundaries: FIXED basketball-meaningful cut points written below BEFORE any outcome is split (BINS). No quantile is learned.
Inference : clustering by game date (one trade per game, so game clusters = trades; the date cluster is the stronger one),
            Wilson interval on win rate, date-cluster bootstrap on mean net c/contract, and a family-wise permutation test over
            EVERY candidate filter (drop-bucket, keep-bucket) of EVERY feature: adj p = share of permuted max-Delta >= observed.
Outputs   : out/discovery_buckets.csv, out/discovery_candidates.csv, out/search_ledger.json (every feature, bin, candidate),
            out/discovery_meta.json. Post-entry quantities are NOT features here.

Run: ROLLER/.venv/bin/python research/first80_conditional_filters_v1/discovery.py
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
OUT.mkdir(exist_ok=True)
SEED, NPERM, NBOOT = 20261116, 5000, 4000
MIN_KEEP_FRAC = 0.25

# feature -> (label, edges ascending). Buckets are (-inf,e1], (e1,e2], ..., (ek,inf). Fixed, interpretable boundaries.
BINS = {
    "F3_margin": ("lead of the signalled team at the trigger (pts)", [0, 5, 9]),
    "F4_secs_left": ("regulation seconds left at the trigger", [1080, 1440, 1800]),
    "F5_lead_vs_time": ("margin / sqrt(min left + 1)", [0.5, 1.5, 2.5]),
    "F1_open_price": ("tip-off price of the team (c)", [50, 65, 75]),
    "F2_move_from_open": ("trigger price - tip-off price (c)", [15, 30]),
    "F9_spread_dev": ("margin minus pregame-spread expectation (pts)", [-4, 4]),
    "F10_total_dev": ("total pts minus pregame-total pace (pts)", [-5, 5]),
    "F7_total_pts": ("total points scored so far", [90, 110, 130]),
    "F8_pace": ("possessions per 48 so far", [96, 102]),
    "F11a_3pm_diff": ("team 3PM - opp 3PM", [-1, 1]),
    "F12_reb_diff": ("team REB - opp REB", [-3, 3]),
    "F13_min_since_le70": ("min since the team's last print <= 70", [2, 6]),
    "F14_vol_1m_std": ("std of 1-min price changes, 10 min (c)", [2, 4]),
    "F15_swing_15m": ("max-min price, 15 min (c)", [10, 20]),
    "F16_lead_changes": ("lead changes so far", [2, 6]),
    "G1_run5": ("team margin change, last 5 game-min", [-3, 3]),
    "G2_run10": ("team margin change, last 10 game-min", [-4, 4]),
    "G4_drawdown": ("lead given back from the peak (pts)", [0, 4]),
    "G3_max_lead": ("largest lead before the trigger (pts)", [5, 10, 15]),
    "G6_tov_diff": ("opp TOV - team TOV", [-2, 2]),
    "G9_ts_diff_shrunk": ("shrunk TS% diff (pts of TS%)", [-3, 3]),
}
CATEGORICAL = {"F6_home": ("home team", {True: "home", False: "away"}), "decision_segment": ("window segment at the trigger", None)}


def wilson(w, n, z=1.96):
    if n == 0:
        return (np.nan, np.nan)
    p = w / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (c - h, c + h)


def dstr(e):
    return e.split("-")[1][:7]


def game_date(ev):
    s = ev.split("-")[1][:7]  # 26NOV16
    mon = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"].index(s[2:5]) + 1
    return date(2000 + int(s[:2]), mon, int(s[5:7])).isoformat()


def bucket_labels(x, edges):
    out = np.full(len(x), "missing", dtype=object)
    ok = ~np.isnan(x)
    idx = np.searchsorted(np.array(edges), x[ok], side="left")  # (e_{i-1}, e_i]
    names = [f"<= {edges[0]:g}"] + [f"({edges[i-1]:g}, {edges[i]:g}]" for i in range(1, len(edges))] + [f"> {edges[-1]:g}"]
    out[ok] = np.array(names, dtype=object)[idx]
    return out, names


def boot_ci(v, groups, rng, nb=NBOOT):
    if len(v) == 0:
        return (np.nan, np.nan)
    ug, inv = np.unique(groups, return_inverse=True)
    sums = np.bincount(inv, weights=v, minlength=len(ug))
    cnts = np.bincount(inv, minlength=len(ug))
    ms = np.empty(nb)
    for b in range(nb):
        pick = rng.integers(0, len(ug), len(ug))
        ms[b] = sums[pick].sum() / max(cnts[pick].sum(), 1)
    return tuple(np.percentile(ms, [2.5, 97.5]))


def streak_dd(v_chrono):
    if len(v_chrono) == 0:
        return (0, 0.0)
    ls = best = 0
    for x in v_chrono:
        ls = ls + 1 if x <= 0 else 0
        best = max(best, ls)
    cum = np.cumsum(v_chrono)
    dd = float((np.maximum.accumulate(np.concatenate([[0], cum])) - np.concatenate([[0], cum])).max())
    return (best, dd)


def summarise(d, groups, rng, total_net_c, total_n):
    n = len(d)
    w = int((d.net > 0).sum())
    lo, hi = wilson(w, n)
    v = d.net_c_per_contract.values
    cl = boot_ci(v, groups, rng) if n else (np.nan, np.nan)
    wins, losses = d[d.net > 0], d[d.net <= 0]
    ls, dd = streak_dd(d.sort_values("opened_ms").net_c_per_contract.values)
    return {"n_trades": n, "n_games": d.event_id.nunique(), "n_dates": d.gdate.nunique(), "wins": w, "losses": n - w,
            "stop_exits": int(d.stop_exit.sum()), "win_rate": w / n if n else np.nan, "wr_wilson_lo": lo, "wr_wilson_hi": hi,
            "net_usd": float(d.net.sum()), "ev_c_per_contract": float(v.mean()) if n else np.nan, "ev_ci_lo": cl[0], "ev_ci_hi": cl[1],
            "net_per_dollar_at_risk": float(d.net.sum() / d.entry_cost.sum()) if n else np.nan,
            "avg_win_c": float(wins.net_c_per_contract.mean()) if len(wins) else np.nan,
            "avg_loss_c": float(losses.net_c_per_contract.mean()) if len(losses) else np.nan,
            "retention_trades": n / total_n if total_n else np.nan, "profit_share": float(d.net_c_per_contract.sum() / total_net_c) if total_net_c else np.nan,
            "longest_nonwin_streak": ls, "max_drawdown_c_cum": dd}


def main():
    df = pd.read_parquet(HERE / "data/canonical_ledger.parquet")
    d = df[df.is_primary & (df.lg == "NBA") & (df.decision_time_basis == "TRIGGER_TIME") & ~df.flag_anomalous_entry & ~df.flag_tiny_size].copy()
    d["gdate"] = d.event_id.map(game_date)
    d = d.sort_values("opened_ms").reset_index(drop=True)
    rng = np.random.default_rng(SEED)
    n_all = len(d)
    tot_c = d.net_c_per_contract.sum()
    meta = {"sample_n": n_all, "games": int(d.event_id.nunique()), "dates": int(d.gdate.nunique()), "period": [d.gdate.min(), d.gdate.max()],
            "exit_regime_counts": d.exit_regime.value_counts().to_dict(), "version_counts": d.version.value_counts().to_dict(),
            "seed": SEED, "n_perm": NPERM, "n_boot": NBOOT, "min_keep_frac": MIN_KEEP_FRAC}
    meta["baseline"] = summarise(d, d.gdate.values, rng, tot_c, n_all)
    rows, cand, ledger = [], [], []
    members = {}  # (feature, bucket) -> boolean mask
    for f, (lab, edges) in BINS.items():
        b, names = bucket_labels(d[f].astype(float).values, edges)
        d["_b_" + f] = b
        cov = float((b != "missing").mean())
        ledger.append({"feature": f, "label": lab, "kind": "numeric", "edges": edges, "coverage": cov})
        for nm in names + ["missing"]:
            m = b == nm
            if m.sum() == 0:
                continue
            members[(f, nm)] = m
            s = summarise(d[m], d.gdate.values[m], rng, tot_c, n_all)
            rows.append({"feature": f, "bucket": nm, "coverage_feature": cov, **s})
    for f, (lab, mp) in CATEGORICAL.items():
        col = d[f].map(mp) if mp else d[f]
        ledger.append({"feature": f, "label": lab, "kind": "categorical", "coverage": float(col.notna().mean())})
        for nm in sorted(col.dropna().unique()):
            m = (col == nm).values
            members[(f, str(nm))] = m
            rows.append({"feature": f, "bucket": str(nm), "coverage_feature": float(col.notna().mean()), **summarise(d[m], d.gdate.values[m], rng, tot_c, n_all)})
    bk = pd.DataFrame(rows)
    bk["small_bucket_exploratory"] = bk.n_trades < 20
    bk.to_csv(OUT / "discovery_buckets.csv", index=False)

    # candidate filters: drop bucket / keep bucket, kept share >= 25%
    v = d.net_c_per_contract.values
    ev_all = v.mean()
    cands = []
    for (f, nm), m in members.items():
        if nm == "missing":
            continue
        for kind, keep in (("drop", ~m), ("keep_only", m)):
            if keep.sum() < MIN_KEEP_FRAC * n_all or keep.sum() == n_all or keep.sum() == 0:
                continue
            cands.append({"feature": f, "bucket": nm, "kind": kind, "keep": keep})
    K = np.array([c["keep"] for c in cands])
    cnt = K.sum(1)
    obs = (K @ v) / cnt - ev_all
    perm_max = np.empty(NPERM)
    prng = np.random.default_rng(SEED + 1)
    for p in range(NPERM):
        vp = prng.permutation(v)
        perm_max[p] = ((K @ vp) / cnt - vp.mean()).max()
    for c, o, k in zip(cands, obs, cnt):
        keep = c.pop("keep")
        dk, dr = d[keep], d[~keep]
        wl, wd = int((dk.net > 0).sum()), int((dr.net > 0).sum())
        c.update({"n_kept": int(k), "n_dropped": int(n_all - k), "dropped_wins": wd, "dropped_losses": int(n_all - k - wd), "kept_wins": wl,
                  "kept_losses": int(k - wl), "ev_kept_c": float(dk.net_c_per_contract.mean()), "ev_dropped_c": float(dr.net_c_per_contract.mean()) if len(dr) else np.nan,
                  "delta_ev_c": float(o), "net_usd_kept": float(dk.net.sum()), "net_usd_all": float(d.net.sum()),
                  "profit_retained_c": float(dk.net_c_per_contract.sum() / tot_c), "adj_p_fwer": float((perm_max >= o).mean()),
                  "adj_p_plus1": float(((perm_max >= o).sum() + 1) / (NPERM + 1))})
    cd = pd.DataFrame(cands).sort_values("delta_ev_c", ascending=False)
    cd.to_csv(OUT / "discovery_candidates.csv", index=False)
    meta["n_candidates"] = len(cd)
    meta["perm_max_delta_quantiles"] = {q: float(np.quantile(perm_max, q)) for q in (0.5, 0.9, 0.95, 0.99)}
    meta["best_candidate"] = cd.iloc[0][["feature", "bucket", "kind", "delta_ev_c", "adj_p_fwer", "n_kept"]].to_dict()
    meta["n_with_adj_p_lt_0.10"] = int((cd.adj_p_fwer < 0.10).sum())
    (OUT / "discovery_meta.json").write_text(json.dumps(meta, indent=1, default=str))
    (OUT / "search_ledger.json").write_text(json.dumps({"features_and_bins": ledger, "n_bucket_rows": len(bk), "n_candidate_filters": len(cd),
                                                         "note": "every numeric feature, its fixed edges and every drop/keep candidate that met the 25% retention floor were tested in ONE family"}, indent=1, default=str))
    print(json.dumps({k: meta[k] for k in ("sample_n", "games", "dates", "period", "exit_regime_counts", "version_counts", "n_candidates", "n_with_adj_p_lt_0.10", "perm_max_delta_quantiles", "best_candidate")}, indent=1, default=str))
    print(json.dumps(meta["baseline"], indent=1, default=str))
    print(cd.head(12)[["feature", "bucket", "kind", "n_kept", "ev_kept_c", "ev_dropped_c", "delta_ev_c", "dropped_wins", "dropped_losses", "adj_p_fwer"]].to_string())


if __name__ == "__main__":
    main()
