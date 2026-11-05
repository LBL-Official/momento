"""PREREG.md "Inference and decision rule" steps 1-2: the univariate DEV scan with family-wise permutation control.

DEV ONLY. Reads data/signals_dev.parquet, data/features_dev.parquet and the frozen data/cutpoints.json (commit 8e25a23a).
No HOLDOUT file (signals_holdout, features_holdout, games_holdout, live_trades) is opened.

Step 1 (scan). Buckets come from the frozen cut points: tertiles low x <= q1 / mid q1 < x <= q2 / high x > q2, NaN its own
'missing' bucket; fixed bins F1, F3alt, F4 segment, F6, F16 as in cutpoints.json. For each of the four outcomes
(exit stop22 | hold) x (fill through | touch), every feature x bucket gets n, win rate (net > 0), EV per filled trade in
cents per contract after fees with a bootstrap 95% CI (10,000 resamples, baseline.boot_ci), per-signal EV (unfilled = 0)
and Delta vs all. PRIMARY outcome = stop22 + through.

Step 2 (candidates, family-wise control). Candidate filters, per prereg:
  - "drop bucket b" for every non-empty bucket of every bucketing (the missing bucket included);
  - for the ordered (tertile) features: "keep only the top tertile" and "keep only the bottom tertile".
  Statistic Delta = EV(kept) - EV(all) over filled trades; a candidate is eligible only if kept n >= 25% of all filled.
  Permutation: the outcome (net per filled trade) is permuted over the filled signals (one signal per game) 2,000 times;
  each time Delta is recomputed for every eligible candidate of every feature jointly and the maximum is taken.
  Adjusted p = share of permuted maxima >= the observed Delta (single-step max-T). A candidate goes to validation only if
  adjusted p < 0.10, at most 3 (smallest adjusted p). Selection uses the PRIMARY outcome only; the other three outcomes get
  their own family-wise p for information.
  Interpretation recorded: "ordered features" = the 14 tertile-bucketed features (the prereg's "tertile" wording). A
  sensitivity family that also adds keep-top/keep-bottom bin for the ordered fixed-bin features F1, F3alt, F16 is computed
  and labelled SENSITIVITY (it does not drive selection).

Writes out/dev_buckets.csv, out/dev_candidates.csv, out/dev_scan_meta.json.

Run: ROLLER/.venv/bin/python research/first80_bucket_ev_v7/scan_univariate.py
"""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import v7common as C
from baseline import boot_ci, breakeven

OUTDIR = C.HERE / "out"
OUTDIR.mkdir(exist_ok=True)
N_BOOT = 10_000
N_PERM = 2_000
PERM_SEED = 20261105
MIN_KEPT_FRAC = 0.25
ALPHA_ADJ = 0.10
MAX_SELECT = 3
COMBOS = [("stop", "through"), ("stop", "touch"), ("hold", "through"), ("hold", "touch")]
PRIMARY = ("stop", "through")

# bucketing name -> (feature column, feature id)
TERTILE_ORDER = ["F2_move_from_open", "F3_margin", "F4_secs_left", "F5_lead_vs_time", "F7_total_pts", "F8_pace", "F9_spread_dev",
                 "F10_total_dev", "F11a_3pm_diff", "F11b_3pct_diff", "F12_reb_diff", "F13_min_since_le70", "F14_vol_1m_std",
                 "F15_swing_15m"]


def fmt(v):
    return f"{v:.4g}"


def build_bucketings(feat: pd.DataFrame, cut: dict):
    """[(name, feature_id, column, labels Series, ordered level list, is_tertile, ordered_fixed, rule text per label)]"""
    out = []
    idx = feat.index

    def add(name, fid, col, lab, levels, tertile, ordered_fixed, rules):
        lab = lab.astype(object)
        lv = [l for l in levels if l in set(lab)] + (["missing"] if (lab == "missing").any() else [])
        unknown = set(lab) - set(levels) - {"missing"}
        assert not unknown, (name, unknown)
        rules = dict(rules)
        rules.setdefault("missing", f"{col} is missing")
        out.append(dict(name=name, fid=fid, col=col, lab=lab, levels=lv, tertile=tertile, ordered_fixed=ordered_fixed, rules=rules))

    fx = cut["fixed"]
    # F1 fixed bins, closed left, '>=80' guard
    b = fx["F1_open_price"]
    x = feat["F1_open_price"].astype(float)
    lab = pd.Series("missing", index=idx, dtype=object)
    rules = {}
    for lo, hi, l in zip(b["edges"][:-1], b["edges"][1:], b["labels"]):
        lab[(x >= lo) & (x < hi)] = l
        rules[l] = f"{lo} <= F1_open_price < {hi}"
    lab[x >= b["edges"][-1]] = b["above"]
    rules[b["above"]] = f"F1_open_price >= {b['edges'][-1]}"
    assert not ((x < b["edges"][0]) & x.notna()).any()
    add("F1_open_price", "F1", "F1_open_price", lab, b["labels"] + [b["above"]], False, True, rules)

    def tert(col, fid):
        t = cut["tertiles"][col]
        q1, q2 = t["q1"], t["q2"]
        x = feat[col].astype(float)
        lab = pd.Series("missing", index=idx, dtype=object)
        lab[x <= q1] = "low"
        lab[(x > q1) & (x <= q2)] = "mid"
        lab[x > q2] = "high"
        add(col, fid, col, lab, ["low", "mid", "high"], True, False,
            {"low": f"{col} <= {fmt(q1)}", "mid": f"{fmt(q1)} < {col} <= {fmt(q2)}", "high": f"{col} > {fmt(q2)}"})

    def fixed_right(col, name, fid, b):
        x = feat[col].astype(float)
        lab = pd.Series("missing", index=idx, dtype=object)
        rules = {}
        for lo, hi, l in zip(b["edges"][:-1], b["edges"][1:], b["labels"]):
            lab[(x > lo) & (x <= hi)] = l
            rules[l] = f"{col} in {l}"
        assert not (x.notna() & (lab == "missing")).any(), name
        add(name, fid, col, lab, b["labels"], False, True, rules)

    fid_of = {c: c.split("_")[0] for c in TERTILE_ORDER}
    tert("F2_move_from_open", "F2")
    tert("F3_margin", "F3")
    fixed_right("F3_margin", "F3alt_margin", "F3", fx["F3_margin"])
    tert("F4_secs_left", "F4")
    seg = feat["F4_segment"].astype(object).where(feat["F4_segment"].notna(), "missing")
    add("F4_segment", "F4", "F4_segment", seg, list(fx["F4_segment"]["levels"]), False, False,
        {l: f"F4_segment == {l}" for l in fx["F4_segment"]["levels"]})
    tert("F5_lead_vs_time", "F5")
    h = feat["F6_home"]
    lab = pd.Series("missing", index=idx, dtype=object)
    lab[h.astype("boolean").fillna(False).astype(bool) & h.notna()] = "home"
    lab[(~h.astype("boolean").fillna(True).astype(bool)) & h.notna()] = "away"
    add("F6_home", "F6", "F6_home", lab, ["home", "away"], False, False, {"home": "signalled team is home", "away": "signalled team is away"})
    for col in TERTILE_ORDER[4:]:
        tert(col, fid_of[col])
    fixed_right("F16_lead_changes", "F16_lead_changes", "F16", fx["F16_lead_changes"])
    return out


def load_dev():
    cut = json.loads((C.OUT / "cutpoints.json").read_text())
    for p, h in cut["inputs_sha256"].items():
        assert p.endswith("_dev.parquet") and C.sha256(C.OUT / p) == h, f"{p} changed since the cut points were frozen"
    sig = pd.read_parquet(C.OUT / "signals_dev.parquet")
    feat = pd.read_parquet(C.OUT / "features_dev.parquet")
    assert set(sig["set"]) == {"DEV"}, set(sig["set"])
    df = sig.merge(feat, on="signal_id", how="left", validate="one_to_one", suffixes=("", "_feat"))
    df = df[df.tradable.astype(bool)].reset_index(drop=True)
    return df, cut


def filled_mask(df, m):
    return df[f"filled_{m}"].astype("boolean").fillna(False).astype(bool).values


def ev_stats(y):
    y = np.asarray(y, float)
    if not len(y):
        return dict(n=0, win_rate=np.nan, ev=np.nan, ev_ci_lo=np.nan, ev_ci_hi=np.nan)
    lo, hi = boot_ci(y, n=N_BOOT)
    return dict(n=int(len(y)), win_rate=float((y > 0).mean()), ev=float(y.mean()), ev_ci_lo=lo, ev_ci_hi=hi)


def scan_buckets(df, bks):
    rows = []
    for ex, m in COMBOS:
        fm = filled_mask(df, m)
        ycol = f"net_{ex}_{m}"
        y_all = df.loc[fm, ycol].astype(float).values
        ev_all = float(y_all.mean())
        ev_sig_all = float(y_all.sum() / len(df))
        for bk in bks:
            for order, l in enumerate(bk["levels"]):
                in_b = (bk["lab"] == l).values
                sel = in_b & fm
                y = df.loc[sel, ycol].astype(float).values
                rest = df.loc[~in_b & fm, ycol].astype(float).values
                st = ev_stats(y)
                r = dict(combo=f"{ex}_{m}", exit=ex, fill=m, primary=(ex, m) == PRIMARY, feature_id=bk["fid"], feature=bk["name"],
                         bucket=l, bucket_order=order, rule=bk["rules"].get(l, ""), n_signals=int(in_b.sum()),
                         fill_rate=float(sel.sum() / in_b.sum()) if in_b.sum() else np.nan, **st,
                         ev_per_signal=float(y.sum() / in_b.sum()) if in_b.sum() else np.nan,
                         n_all=int(len(y_all)), ev_all=ev_all, ev_per_signal_all=ev_sig_all,
                         delta_vs_all=st["ev"] - ev_all if st["n"] else np.nan,
                         ev_rest=float(rest.mean()) if len(rest) else np.nan,
                         breakeven_win_rate_realized=breakeven(y) if st["n"] else None,
                         mean_fill_price=float(df.loc[sel, f"fill_price_{m}"].astype(float).mean()) if st["n"] else np.nan)
                if ex == "stop":
                    r["stop_fire_rate"] = float(df.loc[sel, f"stop_fired_{m}"].astype(bool).mean()) if st["n"] else np.nan
                rows.append(r)
    return pd.DataFrame(rows)


def candidate_defs(bks, extended=False):
    """[(name, feature, kind, bucket, kept-membership array over df rows, kept rule)]"""
    out = []
    for bk in bks:
        lab = bk["lab"].values
        for l in bk["levels"]:
            out.append((f"{bk['name']}:drop:{l}", bk["name"], "drop", l, lab != l, f"NOT ({bk['rules'].get(l, l)})"))
        if bk["tertile"]:
            out.append((f"{bk['name']}:keep_only:high", bk["name"], "keep_top", "high", lab == "high", bk["rules"]["high"]))
            out.append((f"{bk['name']}:keep_only:low", bk["name"], "keep_bottom", "low", lab == "low", bk["rules"]["low"]))
        elif extended and bk["ordered_fixed"]:
            lv = [x for x in bk["levels"] if x != "missing"]
            out.append((f"{bk['name']}:keep_only:{lv[-1]}", bk["name"], "keep_top_bin", lv[-1], lab == lv[-1], bk["rules"][lv[-1]]))
            out.append((f"{bk['name']}:keep_only:{lv[0]}", bk["name"], "keep_bottom_bin", lv[0], lab == lv[0], bk["rules"][lv[0]]))
    return out


def family(df, cands, ex, m, seed):
    """Observed Delta, raw and family-wise adjusted permutation p for every eligible candidate (one outcome)."""
    fm = filled_mask(df, m)
    y = df.loc[fm, f"net_{ex}_{m}"].astype(float).values
    n_all = len(y)
    rows, M = [], []
    for name, feat, kind, b, kept, rule in cands:
        k = kept[fm]
        nk = int(k.sum())
        if nk == n_all or nk == 0:  # empty bucket in this population: no-op filter, not a candidate
            continue
        elig = nk >= MIN_KEPT_FRAC * n_all
        rows.append(dict(name=name, feature=feat, kind=kind, bucket=b, rule_kept=rule, n_all=n_all, n_kept=nk,
                         kept_frac=nk / n_all, eligible=elig))
        M.append(k)
    M = np.array(M, float)
    nk = M.sum(1)
    ev_all = y.mean()
    obs = M @ y / nk - ev_all
    elig = np.array([r["eligible"] for r in rows])
    rng = np.random.default_rng(seed)
    perm_ix = np.argsort(rng.random((N_PERM, n_all)), axis=1)  # N_PERM independent permutations of the filled signals
    Yp = y[perm_ix].T  # n_all x N_PERM
    D = M @ Yp / nk[:, None] - ev_all  # every candidate's Delta under each permutation (EV(all) is permutation invariant)
    maxima = D[elig].max(0)
    # EXPLORATORY (not in the prereg): studentized max-T. Under the permutation null Delta_c has sd
    # sigma * sqrt((n - n_k) / (n_k (n - 1))) (sampling without replacement), so z_c = Delta_c / sd_c puts large-kept "drop"
    # filters and one-tertile "keep" filters on one scale. Reported only to show whether the prereg (raw Delta) statistic
    # hides a signal; it never drives selection.
    sd = y.std() * np.sqrt((n_all - nk) / (nk * (n_all - 1)))
    Z, z_obs = D / sd[:, None], obs / sd
    maxima_z = Z[elig].max(0)
    eps = 1e-9
    for i, r in enumerate(rows):
        r["delta"] = float(obs[i])
        r["raw_p"] = float((D[i] >= obs[i] - eps).mean())
        r["adj_p"] = float((maxima >= obs[i] - eps).mean()) if r["eligible"] else np.nan
        r["adj_p_plus1"] = float(((maxima >= obs[i] - eps).sum() + 1) / (N_PERM + 1)) if r["eligible"] else np.nan
        r["z_EXPLORATORY"] = float(z_obs[i])
        r["adj_p_studentized_EXPLORATORY"] = float((maxima_z >= z_obs[i] - eps).mean()) if r["eligible"] else np.nan
    q = np.quantile(maxima, [0.5, 0.9, 0.95, 0.99])
    info = dict(n_all=int(n_all), ev_all=float(ev_all), n_candidates=int(len(rows)), n_eligible=int(elig.sum()),
                observed_max_delta=float(obs[elig].max()), observed_max_name=rows[int(np.flatnonzero(elig)[obs[elig].argmax()])]["name"],
                perm_max_delta_quantiles={"p50": float(q[0]), "p90": float(q[1]), "p95": float(q[2]), "p99": float(q[3])},
                fwer_p_of_observed_max=float((maxima >= obs[elig].max() - eps).mean()),
                EXPLORATORY_studentized={"observed_max_z": float(z_obs[elig].max()),
                                         "observed_max_z_name": rows[int(np.flatnonzero(elig)[z_obs[elig].argmax()])]["name"],
                                         "perm_max_z_p95": float(np.quantile(maxima_z, 0.95)),
                                         "fwer_p_of_observed_max_z": float((maxima_z >= z_obs[elig].max() - eps).mean())})
    return pd.DataFrame(rows), info


def enrich(df, cdf, ex, m):
    """Per-candidate kept / dropped EV with bootstrap CI and per-signal EV (one outcome)."""
    fm = filled_mask(df, m)
    ycol = f"net_{ex}_{m}"
    y_sig = np.where(fm, df[ycol].astype(float).fillna(0.0).values, 0.0)
    out = []
    for r in cdf.to_dict("records"):
        kept = r.pop("_kept")
        yk = df.loc[kept & fm, ycol].astype(float).values
        yd = df.loc[~kept & fm, ycol].astype(float).values
        st = ev_stats(yk)
        r.update(ev_all=float(df.loc[fm, ycol].astype(float).mean()), win_all=float((df.loc[fm, ycol].astype(float) > 0).mean()),
                 ev_kept=st["ev"], ev_kept_ci_lo=st["ev_ci_lo"], ev_kept_ci_hi=st["ev_ci_hi"], win_kept=st["win_rate"],
                 n_dropped=int(len(yd)), ev_dropped=float(yd.mean()) if len(yd) else np.nan,
                 win_dropped=float((yd > 0).mean()) if len(yd) else np.nan,
                 n_signals_kept=int(kept.sum()), ev_per_signal_all=float(y_sig.mean()), ev_per_signal_kept=float(y_sig[kept].mean()),
                 breakeven_win_rate_kept=breakeven(yk))
        out.append(r)
    return pd.DataFrame(out)


def run_family(df, bks, extended, label):
    cands = candidate_defs(bks, extended=extended)
    kept_of = {c[0]: c[4] for c in cands}
    frames, infos = [], {}
    for j, (ex, m) in enumerate(COMBOS):
        cdf, info = family(df, cands, ex, m, PERM_SEED + j)
        cdf["_kept"] = cdf["name"].map(kept_of)
        cdf = enrich(df, cdf, ex, m)
        cdf.insert(0, "family", label)
        cdf.insert(1, "combo", f"{ex}_{m}")
        cdf.insert(2, "primary", (ex, m) == PRIMARY)
        frames.append(cdf)
        infos[f"{ex}_{m}"] = info
    return pd.concat(frames, ignore_index=True), infos


def top15(buckets, min_n=20, k=15):
    """EXPLORATORY display: PRIMARY buckets with n >= min_n ranked by |Delta vs all|, with the same bucket under the other outcomes."""
    p = buckets[buckets.primary & (buckets.n >= min_n)].copy()
    p["abs_delta"] = p.delta_vs_all.abs()
    p = p.sort_values("abs_delta", ascending=False).head(k)
    other = buckets.set_index(["combo", "feature", "bucket"])
    for c in ("stop_touch", "hold_through", "hold_touch"):
        p[f"ev_{c}"] = [other.ev.get((c, f, b), np.nan) for f, b in zip(p.feature, p.bucket)]
    return p[["feature", "bucket", "rule", "n", "win_rate", "ev", "ev_ci_lo", "ev_ci_hi", "delta_vs_all", "ev_rest", "stop_fire_rate",
              "ev_stop_touch", "ev_hold_through", "ev_hold_touch"]]


def main():
    df, cut = load_dev()
    bks = build_bucketings(df, cut)
    t0 = datetime.now(timezone.utc)

    buckets = scan_buckets(df, bks)
    buckets.to_csv(OUTDIR / "dev_buckets.csv", index=False, float_format="%.6g")

    cand, info = run_family(df, bks, extended=False, label="PREREG")
    sens, info_s = run_family(df, bks, extended=True, label="SENSITIVITY_extended_fixed_bins")

    # selection: PRIMARY outcome, prereg family, eligible, adj p < 0.10, at most 3 by smallest adj p (ties: larger Delta)
    cand["selected_for_validation"] = False
    prim = cand[(cand.combo == f"{PRIMARY[0]}_{PRIMARY[1]}") & cand.eligible].sort_values(["adj_p", "delta"], ascending=[True, False])
    sel = prim[prim.adj_p < ALPHA_ADJ].head(MAX_SELECT)
    cand.loc[sel.index, "selected_for_validation"] = True
    cand["rank_primary"] = np.nan
    cand.loc[prim.index, "rank_primary"] = np.arange(1, len(prim) + 1)
    # cross-outcome view of each candidate (same filter, other outcomes)
    piv = cand.pivot_table(index="name", columns="combo", values=["delta", "adj_p"], aggfunc="first")
    piv.columns = [f"{a}_{b}" for a, b in piv.columns]
    cand = cand.merge(piv, left_on="name", right_index=True, how="left")
    cols_first = ["family", "combo", "primary", "rank_primary", "selected_for_validation", "name", "feature", "kind", "bucket", "rule_kept",
                  "n_all", "n_kept", "kept_frac", "eligible", "ev_all", "ev_kept", "ev_kept_ci_lo", "ev_kept_ci_hi", "ev_dropped", "delta",
                  "raw_p", "adj_p", "adj_p_plus1", "win_all", "win_kept", "win_dropped", "n_dropped", "breakeven_win_rate_kept",
                  "n_signals_kept", "ev_per_signal_all", "ev_per_signal_kept"]
    cand = cand[cols_first + [c for c in cand.columns if c not in cols_first]]
    cand = cand.sort_values(["primary", "combo", "eligible", "adj_p", "delta"], ascending=[False, True, False, True, False])
    cand.to_csv(OUTDIR / "dev_candidates.csv", index=False, float_format="%.6g")
    sens_prim = sens[(sens.combo == "stop_through") & sens.eligible].sort_values(["adj_p", "delta"], ascending=[True, False])
    sens_prim.to_csv(OUTDIR / "dev_candidates_sensitivity.csv", index=False, float_format="%.6g")

    try:
        commit = subprocess.run(["git", "-C", str(C.REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    except Exception:
        commit = None
    meta = {
        "run_utc": t0.isoformat(), "prereg_commit": "0cd208b9", "cutpoints_commit": "8e25a23a", "baseline_commit": "83505f35",
        "code_head_at_run": commit, "inputs_read": ["data/signals_dev.parquet", "data/features_dev.parquet", "data/cutpoints.json"],
        "holdout_files_opened": [], "inputs_sha256": {p: C.sha256(C.OUT / p) for p in ("signals_dev.parquet", "features_dev.parquet", "cutpoints.json")},
        "population": "DEV tradable signals (469); EV per filled trade under each fill model",
        "n_bootstrap": N_BOOT, "bootstrap": "percentile, baseline.boot_ci (seed 20261105)", "n_permutations": N_PERM,
        "perm_seed": {f"{e}_{m}": PERM_SEED + j for j, (e, m) in enumerate(COMBOS)},
        "permutation_unit": "net outcome per filled trade permuted over the filled signals (one signal per game); bucket membership fixed",
        "statistic": "Delta = EV(kept) - EV(all); eligible if kept n >= 25% of all filled; adjusted p = share of permuted max Delta (over all eligible candidates of all features) >= observed Delta",
        "selection": "PRIMARY stop22+through, PREREG family, adj p < 0.10, at most 3 by smallest adj p",
        "interpretation_notes": [
            "'ordered features' read as the 14 tertile-bucketed features (prereg says 'top/bottom tertile'); F1, F3alt, F16 keep-top/bottom-bin "
            "candidates are in the SENSITIVITY family only (out/dev_candidates_sensitivity.csv), which does not drive selection.",
            "'drop bucket b' includes the 'missing' bucket where present; empty buckets (e.g. F1 '>=80') are no-op filters and are not candidates.",
            "F4 enters twice (secs-left tertiles and the window segment), F3 twice (tertiles and <=0/1-9/>=10), as the prereg lists both.",
            "Adjusted p is the prereg 'share' (count/2000); adj_p_plus1 = (count+1)/(2000+1) is shown for reference only.",
            "Win = net > 0. Unfilled signals are excluded from EV per fill and count as 0 in ev_per_signal.",
            "EXPLORATORY (not in the prereg, never drives selection): z_EXPLORATORY / adj_p_studentized_EXPLORATORY, a studentized "
            "max-T on the same permutations (Delta / its permutation-null sd), to check whether the raw-Delta statistic hides a "
            "large-kept 'drop' filter.",
            "out/dev_top15_buckets.csv: PRIMARY buckets with n >= 20 ranked by |EV(bucket) - EV(all)| (descriptive; display rule chosen "
            "after the prereg, so EXPLORATORY).",
        ],
        "family_info_prereg": info, "family_info_sensitivity": info_s,
        "selected_for_validation": cand[cand.selected_for_validation][["name", "rule_kept", "n_kept", "ev_all", "ev_kept", "delta", "adj_p"]].to_dict("records"),
        "outputs_sha256": {p: C.sha256(OUTDIR / p) for p in ("dev_buckets.csv", "dev_candidates.csv", "dev_candidates_sensitivity.csv")},
    }
    top = top15(buckets)
    top.to_csv(OUTDIR / "dev_top15_buckets.csv", index=False, float_format="%.6g")
    meta["outputs_sha256"]["dev_top15_buckets.csv"] = C.sha256(OUTDIR / "dev_top15_buckets.csv")
    (OUTDIR / "dev_scan_meta.json").write_text(json.dumps(meta, indent=1, default=str))

    # console summary
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    for k, v in info.items():
        print(k, json.dumps(v))
    show = ["name", "n_kept", "ev_all", "ev_kept", "ev_kept_ci_lo", "ev_kept_ci_hi", "ev_dropped", "delta", "raw_p", "adj_p",
            "adj_p_studentized_EXPLORATORY"]
    print("\nPRIMARY stop22+through, top 15 candidates by adj p:")
    print(prim[show].head(15).to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    print("\nselected:", meta["selected_for_validation"])
    print("\nSENSITIVITY (extended) primary:", json.dumps(info_s["stop_through"]))
    print(sens_prim[show].head(5).to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    print("\nPRIMARY 15 most extreme buckets (n >= 20, by |EV - EV(all)|):")
    print(top.to_string(index=False, float_format=lambda v: f"{v:.3f}"))


if __name__ == "__main__":
    main()
