"""Overtime diagnosis: why is simulated P(OT) ~2.4 % while the 308-game EVAL sample showed 6.2 %?  Research only, no network, writes new files only.

Stages (each saved to val/ot_diagnosis.json; the doc docs/sim/OT_DIAGNOSIS.md is rendered from that JSON, no hand-typed numbers):
  real   : real OT rate by group (DEV, EVAL 677, EVAL 308 subset of the validation, all) + weekly, Wilson CIs
  states : from the first 2H segment with <= T s left (T = 600/300/180/60), league-neutral teams, no contract (as endgame_check.py):
           P(tied at end of regulation) sim vs real, overall (Poisson-binomial z) and by |margin| bin, DEV (IN-SAMPLE: tables were fitted on it) and EVAL
  margin : distribution of the final REGULATION margin |m| in 0..3 sim vs real (from the same states) and from the tip
  sigma  : effect of the latent sigmas (eff_sigma 0.09, eff_common 0.05) on P(tie): from states and from the tip
  stats  : exact binomial tail of 19/308 and 39/677 under candidate base rates, DEV-vs-EVAL Fisher test
Run (ncaab/machine):  python sim/ot_diagnosis.py compute [n_paths] ; python sim/ot_diagnosis.py doc
"""
from __future__ import annotations
import json, math, os, sys, pathlib, time
import numpy as np, pandas as pd
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sim import api, kernel as K, fit as F  # noqa: E402
D = os.path.expanduser("~/MomentoArchive/ncaab/sim/")
OUT = D + "val/ot_diagnosis.json"
DOC = ROOT / "docs/sim/OT_DIAGNOSIS.md"
TS = (600, 300, 180, 60)
BINS = [(-1, 0, "tied"), (0, 3, "1-3"), (3, 6, "4-6"), (6, 10, "7-10"), (10, 1000, "11+")]
SIGMAS = {"sigma 0 / 0 (as endgame_check)": (0.0, 0.0), "eff 0.09 only": (0.09, 0.0), "common 0.05 only": (0.0, 0.05), "frozen 0.09 / 0.05": (0.09, 0.05),
          "double 0.18 / 0.10": (0.18, 0.10)}


def wilson(k, n, z=1.96):
    if n == 0: return (float("nan"),) * 2
    p = k / n; d = 1 + z * z / n; c = p + z * z / (2 * n); h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - h) / d, (c + h) / d)


def binom_tail(k, n, p):  # P(X >= k) and P(X <= k)
    pm = [math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * math.log(p) + (n - i) * math.log1p(-p)) for i in range(n + 1)]
    return sum(pm[k:]), sum(pm[:k + 1])


def fisher_two_sided(a, n1, b, n2):
    tot = a + b; N = n1 + n2
    lp = lambda x: math.lgamma(n1 + 1) - math.lgamma(x + 1) - math.lgamma(n1 - x + 1) + math.lgamma(n2 + 1) - math.lgamma(tot - x + 1) - math.lgamma(n2 - tot + x + 1) - (math.lgamma(N + 1) - math.lgamma(tot + 1) - math.lgamma(N - tot + 1))
    lo, hi = max(0, tot - n2), min(tot, n1)
    p0 = math.exp(lp(a))
    return float(sum(math.exp(lp(x)) for x in range(lo, hi + 1) if math.exp(lp(x)) <= p0 * (1 + 1e-9)))


def games():
    g = pd.read_parquet(D + "games.parquet"); g["date_et"] = g.date_et.astype(str)
    g["ot"] = (g.periods > 2).astype(int)
    g["reg_margin"] = np.where(g.ot == 1, 0, g.home_final - g.away_final)
    g["grp"] = np.where(g.date_et <= F.DEV_END, "DEV", "EVAL")
    ev = set(json.loads(l)["gid"] for l in open(D + "val/eval_main.jsonl"))
    g["eval308"] = g.game_id.astype(str).isin(ev)
    return g


def real_stage(g):
    rows = {}
    for name, m in [("DEV (<= 2026-11-17)", g.grp == "DEV"), ("EVAL all (>= 2026-11-18)", g.grp == "EVAL"), ("EVAL validation subset", g.eval308), ("all 2026-27", g.grp != "")]:
        k, n = int(g.ot[m].sum()), int(m.sum()); lo, hi = wilson(k, n)
        rows[name] = {"k": k, "n": n, "rate": k / n, "lo": lo, "hi": hi}
    g = g.copy(); g["wk"] = pd.to_datetime(g.date_et).dt.to_period("W-SUN").astype(str)
    wk = []
    for w, s in g.groupby("wk"):
        k, n = int(s.ot.sum()), len(s); lo, hi = wilson(k, n); wk.append({"week": w, "k": k, "n": n, "rate": k / n, "lo": lo, "hi": hi})
    return {"groups": rows, "weekly": wk}


def one_state(model, r, T, n, tilt, g_row):
    m = int(r.margin_off if r.off_home else -r.margin_off)
    st = K.Start(period=2, clock=int(r.start_clock), home=60 + max(m, 0), away=60 + max(-m, 0), possession=0 if r.off_home else 1, arrow=None,
                 team_fouls=(int(r.off_tf), int(r.def_tf)) if r.off_home else (int(r.def_tf), int(r.off_tf)), seg_kind=1)
    P = K.simulate(model, st, int(r.game_id) % 2 ** 31, n_total=n, tilt=tilt)
    rm = P.home_reg - P.away_reg - m
    return m, P.home_reg - P.away_reg


def states_df(T):
    seg = pd.read_parquet(D + "segments.parquet"); seg["game_id"] = seg.game_id.astype(str)
    s = seg[(seg.period == 2) & (seg.start_clock <= T)]
    return s.groupby("game_id").head(1)


def simulate_states(model, g, T, n, tilt):
    gi = g.set_index(g.game_id.astype(str))
    out = []
    for r in states_df(T).itertuples():
        gr = gi.loc[r.game_id]
        m, rm = one_state(model, r, T, n, tilt, gr)
        ad = np.abs(rm)
        out.append({"gid": r.game_id, "grp": gr.grp, "eval308": bool(gr.eval308), "m0": m, "p_tie": float((rm == 0).mean()), "real_tie": int(gr.ot), "real_regm": int(gr.reg_margin) * (1),
                    "sim_abs": [float((ad == j).mean()) for j in range(4)], "sim_sd": float(rm.std())})
    return pd.DataFrame(out)


def agg_state(df, label_mask):
    d = df[label_mask]
    n = len(d); k = int(d.real_tie.sum()); e = float(d.p_tie.sum()); v = float((d.p_tie * (1 - d.p_tie)).sum())
    lo, hi = wilson(k, n)
    return {"n": n, "real_k": k, "real_rate": k / max(n, 1), "real_lo": lo, "real_hi": hi, "sim_rate": e / max(n, 1), "sim_expected": e, "z": (k - e) / math.sqrt(v) if v > 0 else float("nan")}


def by_bin(df):
    rows = []
    for lo_, hi_, nm in BINS:
        a = df.m0.abs(); d = df[(a > lo_) & (a <= hi_)]
        if len(d) == 0: continue
        k = int(d.real_tie.sum()); lo, hi = wilson(k, len(d))
        rows.append({"bin": nm, "n": len(d), "sim_p": float(d.p_tie.mean()), "real_k": k, "real_rate": k / len(d), "lo": lo, "hi": hi})
    return rows


def margin_dist(df):
    d = df
    real = [float((d.real_regm.abs() == j).mean()) for j in range(4)]
    sim = np.mean(np.array(d.sim_abs.tolist()), axis=0).tolist()
    ks = [int((d.real_regm.abs() == j).sum()) for j in range(4)]
    return {"n": len(d), "real_k": ks, "real": real, "real_ci": [wilson(k, len(d)) for k in ks], "sim": sim}


def ot_scoring(g, model, n=40000):
    seg = pd.read_parquet(D + "segments.parquet"); seg["game_id"] = seg.game_id.astype(str)
    last = seg[seg.period == 2].groupby("game_id").tail(1).set_index("game_id")   # file order is chronological; seg_idx is NOT (index within a possession)
    gg = g.copy(); gg["game_id"] = gg.game_id.astype(str)
    gg = gg[gg.ot == 1]; gg["reg_tot"] = gg.game_id.map(last.home_score + last.away_score)
    gg = gg.dropna(subset=["reg_tot"]); gg["n_ot"] = gg.periods - 2
    gg["ppt"] = (gg.home_final + gg.away_final - gg.reg_tot) / (2 * gg.n_ot)
    ok = gg.reg_tot >= 0
    out = {"real": {}}
    for nm, m in [("DEV (in-sample)", gg.grp == "DEV"), ("EVAL all", gg.grp == "EVAL"), ("EVAL validation subset", gg.eval308), ("all", gg.grp != "")]:
        d = gg[m]; x = d.ppt.values
        out["real"][nm] = {"n_games": len(d), "mean_pts_per_team_per_ot": float(x.mean()) if len(x) else None, "se": float(x.std(ddof=1) / math.sqrt(len(x))) if len(x) > 1 else None,
                           "n_periods": int(d.n_ot.sum()), "pts_per_team_per_period_pooled": float(((d.home_final + d.away_final - d.reg_tot).sum()) / (2 * d.n_ot.sum())) if len(d) else None}
    out["real_regulation_total_sanity"] = float(gg.reg_tot.mean())
    res = {}
    for nm, (es, ec) in {"neutral sigma 0 / 0": (0.0, 0.0), "frozen 0.09 / 0.05": (0.09, 0.05)}.items():
        P = K.simulate(model, K.Start(), 20261204, n_total=n, tilt=K.Tilt(eff_sigma=es, eff_common=ec))
        m = P.n_ot > 0
        pts = (P.home_final + P.away_final - P.home_reg - P.away_reg)[m]
        res[nm] = {"n_ot_paths": int(m.sum()), "pts_per_team_per_period_pooled": float(pts.sum() / (2 * P.n_ot[m].sum())), "mean_n_ot": float(P.n_ot[m].mean()),
                   "share_double_ot_or_more": float((P.n_ot[m] > 1).mean())}
    out["sim"] = res
    out["real_share_multi_ot"] = {"k": int((gg.n_ot > 1).sum()), "n": len(gg)}
    return out


def validation_game_level(g):
    v = [json.loads(l) for l in open(D + "val/eval_main.jsonl")]
    gi = g.set_index(g.game_id.astype(str)); out = {}
    for cp in ("pregame", "halftime", "media_2h"):
        rows = [(x["sim"]["p_ot"], int(gi.loc[x["gid"]].ot)) for x in v if x["cp"] == cp]
        p = np.array([r[0] for r in rows]); y = np.array([r[1] for r in rows]); n = len(p); k = int(y.sum()); e = float(p.sum()); var = float((p * (1 - p)).sum())
        lo, hi = wilson(k, n)
        # game-level bootstrap CI on the observed-minus-simulated rate
        rng = np.random.default_rng(1); idx = rng.integers(0, n, (4000, n)); diff = (y[idx].mean(1) - p[idx].mean(1))
        out[cp] = {"n_games": n, "obs_k": k, "obs_rate": k / n, "obs_lo": lo, "obs_hi": hi, "sim_rate": e / n, "expected": e, "z": (k - e) / math.sqrt(var), "diff_boot_lo": float(np.quantile(diff, .025)),
                   "diff_boot_hi": float(np.quantile(diff, .975)), "p_ge": binom_tail(k, n, e / n)[0]}
    return out


def compute(n=3000):
    g = games(); model = api.load_model(); res = {"n_paths": n, "real": real_stage(g)}
    res["states"], res["bins"], res["margin"] = {}, {}, {}
    raw = {}
    t0 = time.time()
    for T in TS:
        df = simulate_states(model, g, T, n, K.Tilt()); raw[T] = df
        res["states"][T] = {"DEV (in-sample)": agg_state(df, df.grp == "DEV"), "EVAL all": agg_state(df, df.grp == "EVAL"), "EVAL validation subset": agg_state(df, df.eval308), "all": agg_state(df, df.grp != "")}
        res["bins"][T] = {"DEV (in-sample)": by_bin(df[df.grp == "DEV"]), "EVAL all": by_bin(df[df.grp == "EVAL"])}
        res["margin"][T] = {"DEV (in-sample)": margin_dist(df[df.grp == "DEV"]), "EVAL all": margin_dist(df[df.grp == "EVAL"])}
        print("T", T, "done", round(time.time() - t0), "s", flush=True)
    # sigma effect: from states at 600 s (EVAL all + DEV), and from the tip (neutral, 20000 paths)
    res["sigma"] = {"states_600": {}, "tip": {}}
    gE = g[g.grp == "EVAL"]
    for nm, (es, ec) in SIGMAS.items():
        df = simulate_states(model, g, 600, n, K.Tilt(eff_sigma=es, eff_common=ec)) if (es, ec) != (0.0, 0.0) else raw[600]
        res["sigma"]["states_600"][nm] = {**agg_state(df, df.grp == "EVAL"), "sim_sd_margin": float(df[df.grp == "EVAL"].sim_sd.mean())}
        P = K.simulate(model, K.Start(), 20261203, n_total=20000, tilt=K.Tilt(eff_sigma=es, eff_common=ec))
        regm = P.home_reg - P.away_reg
        res["sigma"]["tip"][nm] = {"p_tie": float((regm == 0).mean()), "sd_margin_reg": float(regm.std()), "p_abs": [float((np.abs(regm) == j).mean()) for j in range(4)]}
        print("sigma", nm, round(time.time() - t0), "s", flush=True)
    # real margin distribution from the tip view (unconditional on teams): reported next to the tip sim
    res["real_margin_all"] = {"n": len(g), "sd": float(g.reg_margin.std()), "abs_k": [int((g.reg_margin.abs() == j).sum()) for j in range(4)], "abs": [float((g.reg_margin.abs() == j).mean()) for j in range(4)]}
    # validation-run p_ot (contract-calibrated) for reference
    v = [json.loads(l) for l in open(D + "val/eval_main.jsonl")]
    res["validation_p_ot"] = {cp: float(np.mean([x["sim"]["p_ot"] for x in v if x["cp"] == cp])) for cp in ("pregame", "halftime", "media_2h")}
    res["ot_scoring"] = ot_scoring(g, model); res["validation_game_level"] = validation_game_level(g)
    # stats
    r = res["real"]["groups"]
    cand = {"validation sim pregame": res["validation_p_ot"]["pregame"], "tip neutral sim": res["sigma"]["tip"]["frozen 0.09 / 0.05"]["p_tie"], "DEV observed": r["DEV (<= 2026-11-17)"]["rate"],
            "state-sim implied (T=600, EVAL)": res["states"][600]["EVAL all"]["sim_rate"], "historical D-I (external assumption)": 0.055}
    res["stats"] = {"base_rates": {}, "fisher_dev_vs_eval": fisher_two_sided(r["DEV (<= 2026-11-17)"]["k"], r["DEV (<= 2026-11-17)"]["n"], r["EVAL all (>= 2026-11-18)"]["k"], r["EVAL all (>= 2026-11-18)"]["n"])}
    for cn, p in cand.items():
        res["stats"]["base_rates"][cn] = {"p": p}
        for gn in ("EVAL validation subset", "EVAL all (>= 2026-11-18)", "all 2026-27", "DEV (<= 2026-11-17)"):
            k, n = r[gn]["k"], r[gn]["n"]; up, lo = binom_tail(k, n, p)
            res["stats"]["base_rates"][cn][gn] = {"k": k, "n": n, "expected": n * p, "p_ge": up, "p_le": lo}
    json.dump(res, open(OUT, "w"), indent=1, default=lambda o: float(o) if isinstance(o, (np.floating, np.integer)) else str(o))
    print("saved", OUT)


def f(x, d=1): return f"{100 * x:.{d}f}%"


def doc():
    R = json.load(open(OUT)); L = []
    A = L.append
    A("# NCAAB possession simulator: overtime diagnosis (generated by sim/ot_diagnosis.py; every number below comes from `val/ot_diagnosis.json`)\n")
    A(f"Research only. Simulated from real states with {R['n_paths']} paths per state, league-neutral teams, no contract (same protocol as `sim/endgame_check.py`); DEV rows are IN-SAMPLE (the state tables were fitted on DEV games). Real regulation tie = the game went to overtime (`periods > 2`).\n")
    A("## 1. Observed overtime rate\n\n| group | OT / games | rate | Wilson 95 % |\n|---|---|---|---|")
    for k, v in R["real"]["groups"].items(): A(f"| {k} | {v['k']} / {v['n']} | {f(v['rate'])} | {f(v['lo'])} - {f(v['hi'])} |")
    A("\nBy week (Monday-Sunday):\n\n| week | OT / games | rate | Wilson 95 % |\n|---|---|---|---|")
    for v in R["real"]["weekly"]: A(f"| {v['week']} | {v['k']} / {v['n']} | {f(v['rate'])} | {f(v['lo'])} - {f(v['hi'])} |")
    A(f"\nValidation (contract-calibrated, from the tip / halftime / media) simulated P(OT): pregame {f(R['validation_p_ot']['pregame'])}, halftime {f(R['validation_p_ot']['halftime'])}, media_2h {f(R['validation_p_ot']['media_2h'])}.\n")
    A("## 2. P(tied at end of regulation): simulated from real states vs real\n\nz = (real count - sum of simulated probabilities) / sqrt(sum p(1-p)) (Poisson-binomial).\n")
    A("| T left (s) | group | n | sim rate | expected ties | real ties | real rate (95 %) | z |\n|---|---|---|---|---|---|---|---|")
    for T, d in R["states"].items():
        for gn, v in d.items(): A(f"| {T} | {gn} | {v['n']} | {f(v['sim_rate'])} | {v['sim_expected']:.1f} | {v['real_k']} | {f(v['real_rate'])} ({f(v['real_lo'])}-{f(v['real_hi'])}) | {v['z']:+.2f} |")
    A("\n### By |margin| at the state\n")
    for T, d in R["bins"].items():
        for gn, rows in d.items():
            A(f"\nT = {T} s, {gn}:\n\n| |margin| | n | sim P(tie) | real ties | real rate | Wilson 95 % |\n|---|---|---|---|---|---|")
            for v in rows: A(f"| {v['bin']} | {v['n']} | {f(v['sim_p'])} | {v['real_k']} | {f(v['real_rate'])} | {f(v['lo'])} - {f(v['hi'])} |")
    A("\n## 3. Final regulation margin |m| = 0..3: simulated from the real states vs real\n")
    for T, d in R["margin"].items():
        for gn, v in d.items():
            A(f"\nT = {T} s, {gn} (n = {v['n']}):\n\n| |m| | sim | real | real count | real Wilson 95 % |\n|---|---|---|---|---|")
            for j in range(4): A(f"| {j} | {f(v['sim'][j])} | {f(v['real'][j])} | {v['real_k'][j]} | {f(v['real_ci'][j][0])} - {f(v['real_ci'][j][1])} |")
    ra = R["real_margin_all"]
    A(f"\nFrom the tip (unconditional real margin sd {ra['sd']:.1f} includes team-quality spread; the neutral sim is the conditional case, so real should be flatter): real |m| = 0..3 over all {ra['n']} games: " + ", ".join(f(x) for x in ra["abs"]) + ".\n")
    A("## 4. Latent sigmas (eff_sigma / eff_common)\n\nFrom the 600-s states (EVAL all), and from the tip (20 000 neutral paths).\n")
    A("| setting | states: sim P(tie) | states: z vs real | states: sim sd of margin | tip: sim P(tie) | tip: sd regulation margin | tip: P(|m|=0,1,2,3) |\n|---|---|---|---|---|---|---|")
    for nm in R["sigma"]["tip"]:
        s, t = R["sigma"]["states_600"][nm], R["sigma"]["tip"][nm]
        A(f"| {nm} | {f(s['sim_rate'], 2)} | {s['z']:+.2f} | {s['sim_sd_margin']:.2f} | {f(t['p_tie'], 2)} | {t['sd_margin_reg']:.2f} | " + ", ".join(f(x, 2) for x in t["p_abs"]) + " |")
    O = R["ot_scoring"]
    A("\n## 5. Overtime scoring (points per team per 5-min overtime period)\n\n| group | OT games | OT periods | mean per game (se) | pooled |\n|---|---|---|---|---|")
    for nm, v in O["real"].items():
        A(f"| real {nm} | {v['n_games']} | {v['n_periods']} | " + (f"{v['mean_pts_per_team_per_ot']:.2f} ({v['se']:.2f})" if v["se"] is not None else "n/a") + f" | {v['pts_per_team_per_period_pooled']:.2f} |")
    for nm, v in O["sim"].items(): A(f"| sim {nm} ({v['n_ot_paths']} OT paths) | | | | {v['pts_per_team_per_period_pooled']:.2f} |")
    A(f"\nShare of OT games with more than one overtime: real {O['real_share_multi_ot']['k']} / {O['real_share_multi_ot']['n']}; sim " + ", ".join(f"{nm} {f(v['share_double_ot_or_more'])}" for nm, v in O["sim"].items()) + ".\n")
    A("## 6. Validation holdout, game level (contract-calibrated sim P(OT) per game vs observed)\n\nz is Poisson-binomial on the per-game simulated probabilities; the bootstrap resamples games for observed-minus-simulated rate.\n")
    A("| checkpoint | games | observed OT | Wilson 95 % | sim rate | z | boot 95 % of obs-sim | P(X >= k) |\n|---|---|---|---|---|---|---|---|")
    for cp, v in R["validation_game_level"].items(): A(f"| {cp} | {v['n_games']} | {v['obs_k']} ({f(v['obs_rate'])}) | {f(v['obs_lo'])} - {f(v['obs_hi'])} | {f(v['sim_rate'], 2)} | {v['z']:+.2f} | {f(v['diff_boot_lo'])} to {f(v['diff_boot_hi'])} | {v['p_ge']:.4f} |")
    A("\n## 7. How surprising is the OT count under a base rate\n\nExact binomial: P(X >= k) and P(X <= k).\n")
    A("| base rate | p | group | k / n | expected | P(X >= k) | P(X <= k) |\n|---|---|---|---|---|---|---|")
    for cn, v in R["stats"]["base_rates"].items():
        for gn, w in v.items():
            if gn == "p": continue
            A(f"| {cn} | {f(v['p'], 2)} | {gn} | {w['k']} / {w['n']} | {w['expected']:.1f} | {w['p_ge']:.4f} | {w['p_le']:.4f} |")
    A(f"\nDEV vs EVAL(all) OT rate, Fisher exact two-sided p = {R['stats']['fisher_dev_vs_eval']:.4f}.\n")
    pathlib.Path(DOC).write_text("\n".join(L) + "\n" + (pathlib.Path(str(DOC) + ".verdict").read_text() if pathlib.Path(str(DOC) + ".verdict").exists() else ""))
    print("wrote", DOC)


if __name__ == "__main__":
    if sys.argv[1] == "compute": compute(int(sys.argv[2]) if len(sys.argv) > 2 else 3000)
    elif sys.argv[1] == "ot":    # recompute only the overtime-scoring stage into the saved JSON
        R = json.load(open(OUT)); R["ot_scoring"] = ot_scoring(games(), api.load_model()); json.dump(R, open(OUT, "w"), indent=1); print("updated")
    else: doc()
