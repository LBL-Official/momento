"""One-shot evaluation of the FROZEN rules (FROZEN_MANIFEST.json / rules.py) on the 2025-26 NBA replay (research-exposed).
No retuning. Identical execution assumptions for baseline and filtered (paired on the same eligible rows).

Variants (unit = net cents per filled contract after fees):
  stop_through (PRIMARY), stop_touch, hold_through, hold_touch.
Outputs: out/dev_eval.csv, out/dev_eval_monthly.csv, out/dev_eval.json, out/dev_baseline_by_variant.json

Run: ROLLER/.venv/bin/python research/first80_conditional_filters_v1/evaluate_dev.py
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

import rules as R

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
NPERM, NBOOT, SEED = 20000, 5000, 20261117
ALPHA = 0.05 / len(R.RULES)
VARIANTS = {"stop_through": ("filled_through", "net_stop_through"), "stop_touch": ("filled_touch", "net_stop_touch"),
            "hold_through": ("filled_through", "net_hold_through"), "hold_touch": ("filled_touch", "net_hold_touch")}


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def dd(v):
    c = np.concatenate([[0.0], np.cumsum(v)])
    return float((np.maximum.accumulate(c) - c).max())


def boot_delta(v, skip, dates, rng):
    ud, inv = np.unique(dates, return_inverse=True)
    kv = np.bincount(inv, weights=np.where(skip, 0, v), minlength=len(ud))
    kn = np.bincount(inv, weights=(~skip).astype(float), minlength=len(ud))
    av = np.bincount(inv, weights=v, minlength=len(ud))
    an = np.bincount(inv, minlength=len(ud)).astype(float)
    out = np.empty(NBOOT)
    for b in range(NBOOT):
        p = rng.integers(0, len(ud), len(ud))
        k, a = kn[p].sum(), an[p].sum()
        out[b] = (kv[p].sum() / k - av[p].sum() / a) if k > 0 else np.nan
    return out


def main():
    man = json.loads((HERE / "FROZEN_MANIFEST.json").read_text())
    assert sha(HERE / "rules.py") == man["code_sha256"]["rules.py"], "rules.py changed after the freeze"
    sg = pd.read_parquet(HERE / "data/signals_dev.parquet")
    fe = pd.read_parquet(HERE / "data/features_dev.parquet").merge(pd.read_parquet(HERE / "data/extra_features_dev.parquet"), on="signal_id", how="left")
    df = sg.merge(fe, on="signal_id", how="left").sort_values("trigger_ts").reset_index(drop=True)
    df["month"] = df.game_date.astype(str).str[:7]
    rng = np.random.default_rng(SEED)
    rows, monthly, base_info = [], [], {}
    for var, (fcol, ncol) in VARIANTS.items():
        d0 = df[(df[fcol] == True) & df[ncol].notna()].reset_index(drop=True)
        base_info[var] = {"filled": int(len(d0)), "ev_c": float(d0[ncol].mean()), "win_rate": float((d0[ncol] > 0).mean()), "total_net_c": float(d0[ncol].sum()),
                          "max_drawdown_c_cum": dd(d0[ncol].values)}
        for name in R.RULES:
            ev, sk = R.evaluate(d0, name)
            e = d0[ev].reset_index(drop=True)
            s = sk[ev]
            v = e[ncol].values
            dates = e.game_date.astype(str).values
            n, k = len(e), int((~s).sum())
            if k == 0 or k == n:
                rows.append({"variant": var, "rule": name, "n_eligible": n, "n_missing": int((~ev).sum()), "n_skipped": int(s.sum()), "note": "rule skips nothing or everything"})
                continue
            evb, evk, evs = v.mean(), v[~s].mean(), (v[s].mean() if s.any() else np.nan)
            delta = evk - evb
            # random-skip permutation (same number skipped, drawn from the eligible rows)
            ns = int(s.sum())
            if ns:
                idx = np.argsort(rng.random((NPERM, n)), axis=1)[:, :ns]
                tot = v.sum()
                kept_sum = tot - v[idx].sum(1)
                pd_ = kept_sum / (n - ns) - v.mean()
                p_perm = float((pd_ >= delta).mean())
            else:
                p_perm = np.nan
            bd = boot_delta(v, s, dates, rng)
            lo_n, hi_n = np.nanpercentile(bd, [2.5, 97.5])
            lo_b, hi_b = np.nanpercentile(bd, [100 * ALPHA / 2, 100 * (1 - ALPHA / 2)])
            # split halves at the median game date
            med = np.sort(np.unique(dates))[len(np.unique(dates)) // 2]
            halves = {}
            for hn, hm in (("h1", dates < med), ("h2", dates >= med)):
                if hm.sum() and (~s[hm]).sum() and s[hm].sum():
                    halves[hn] = float(v[hm & ~s].mean() - v[hm].mean())
                else:
                    halves[hn] = np.nan
            # leave the 3 most-helpful dates out (gain = -sum of skipped nets on that date)
            gain = pd.Series(np.where(s, -v, 0.0)).groupby(dates).sum().sort_values(ascending=False)
            top3 = set(gain.index[:3])
            m3 = np.array([dt not in top3 for dt in dates])
            d3 = float(v[m3 & ~s].mean() - v[m3].mean()) if (m3 & ~s).sum() else np.nan
            # drawdown / losing streak (chronological)
            dd_b, dd_f = dd(v), dd(v[~s])
            wins_s, loss_s = int((v[s] > 0).sum()), int((v[s] <= 0).sum())
            rows.append({"variant": var, "rule": name, "n_eligible": n, "n_missing": int((~ev).sum()), "n_kept": k, "n_skipped": ns, "skipped_wins": wins_s, "skipped_losses": loss_s,
                         "retention": k / n, "games_dates_eligible": f"{n}/{len(np.unique(dates))}", "ev_base_c": evb, "ev_kept_c": evk, "ev_skipped_c": evs, "delta_ev_c": delta,
                         "total_net_c_base": float(v.sum()), "total_net_c_kept": float(v[~s].sum()), "profit_retained": float(v[~s].sum() / v.sum()) if v.sum() != 0 else np.nan,
                         "win_rate_base": float((v > 0).mean()), "win_rate_kept": float((v[~s] > 0).mean()),
                         "boot95_lo": lo_n, "boot95_hi": hi_n, f"boot_bonf_lo": lo_b, "boot_bonf_hi": hi_b, "p_random_skip": p_perm,
                         "delta_h1": halves["h1"], "delta_h2": halves["h2"], "delta_drop_top3_dates": d3, "maxdd_base_c": dd_b, "maxdd_kept_c": dd_f})
            for mo in sorted(e.month.unique()):
                mm = (e.month == mo).values
                monthly.append({"variant": var, "rule": name, "month": mo, "n": int(mm.sum()), "skipped": int((s & mm).sum()),
                                "delta_ev_c": float(v[mm & ~s].mean() - v[mm].mean()) if (mm & ~s).sum() and mm.sum() else np.nan})
    res = pd.DataFrame(rows)
    res.to_csv(OUT / "dev_eval.csv", index=False)
    pd.DataFrame(monthly).to_csv(OUT / "dev_eval_monthly.csv", index=False)
    (OUT / "dev_baseline_by_variant.json").write_text(json.dumps(base_info, indent=1))

    # classification against the frozen criteria
    cls = []
    live = man["discovery_sample_stats"]
    for name in R.RULES:
        r = res[(res.rule == name)].set_index("variant")
        if "delta_ev_c" not in r.columns or "stop_through" not in r.index or pd.isna(r.loc["stop_through"].get("delta_ev_c", np.nan)):
            cls.append({"rule": name, "class": "UNSUPPORTED", "why": "skips nothing/everything or not evaluable on 2025-26"})
            continue
        p = r.loc["stop_through"]
        crit = {
            "a_primary_delta_pos_sig": bool(p.delta_ev_c > 0 and p.p_random_skip <= ALPHA and p.boot_bonf_lo > 0),
            "b_all4_variants_pos": bool(all(r.loc[v].get("delta_ev_c", np.nan) > 0 for v in VARIANTS if v in r.index)),
            "c_both_halves_pos": bool(p.delta_h1 > 0 and p.delta_h2 > 0),
            "d_retention_ge_50": bool(p.retention >= 0.5),
            "e_kept_ev_pos": bool(p.ev_kept_c > 0),
            "f_total_profit_not_reduced": bool(p.total_net_c_kept >= p.total_net_c_base),
            "g_drop_top3_dates_pos": bool(p.delta_drop_top3_dates > 0)}
        nominal = bool(p.delta_ev_c > 0 and p.p_random_skip < 0.05)
        live_dir = live[name]["delta_ev_c"]
        live_same_sign = None if live_dir is None or abs(live_dir) < 1e-9 else bool(live_dir > 0)
        if all(crit.values()):
            klass = "HISTORICALLY_ROBUST_NEEDS_PROSPECTIVE" + ("; shadow-ready" if live_same_sign else "; live direction not supportive")
        elif nominal:
            klass = "EXPLORATORY"
        else:
            klass = "UNSUPPORTED"
        cls.append({"rule": name, "class": klass, "criteria": crit, "nominal_p_lt_0.05": nominal, "live_discovery_delta_c": live_dir,
                    "primary": {k: (float(p[k]) if isinstance(p[k], (int, float, np.floating)) else p[k]) for k in ("n_eligible", "n_skipped", "skipped_wins", "skipped_losses", "ev_base_c", "ev_kept_c", "delta_ev_c", "p_random_skip", "boot95_lo", "boot95_hi")}})
    (OUT / "dev_eval.json").write_text(json.dumps({"alpha_bonferroni": ALPHA, "n_perm": NPERM, "n_boot": NBOOT, "seed": SEED, "baseline": base_info, "classification": cls,
                                                    "rules_sha256": man["code_sha256"]["rules.py"]}, indent=1, default=str))
    pd.set_option("display.width", 250, "display.max_columns", 40)
    print(json.dumps(base_info, indent=1))
    print(res[res.variant == "stop_through"][["rule", "n_eligible", "n_missing", "n_skipped", "skipped_wins", "skipped_losses", "ev_base_c", "ev_kept_c", "ev_skipped_c", "delta_ev_c", "boot95_lo", "boot95_hi", "p_random_skip", "delta_h1", "delta_h2", "delta_drop_top3_dates"]].round(2).to_string())
    print(res.pivot(index="rule", columns="variant", values="delta_ev_c").round(2).to_string())
    for c in cls:
        print(c["rule"], "->", c["class"])


if __name__ == "__main__":
    main()
