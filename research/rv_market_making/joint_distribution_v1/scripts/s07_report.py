"""Aggregate the backtest: leaderboard with game-clustered CIs, freeze on train+validation, test, controls,
paper (frictionless) decomposition, fills and adverse selection, game-by-game P&L, example trades.

Net P&L is per INITIATED basket (unfilled and partially filled episodes included at their realised P&L).
Outputs in out/: leaderboard.csv, results.json, frozen_spec.json, game_pnl.csv, examples.json
Usage: s07_report.py [--forward]   (--forward only evaluates the already frozen spec on games not in the 145)
"""
import collections, csv, glob, json, os, sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from jd.common import OUT, WORK, split_of  # noqa: E402

RNG = np.random.default_rng(11)
# Games that tipped after the development extract (2026-11-11 00:30Z onward). Their settled results were not in the
# development catalog; they are evaluated only by the frozen specification.
FORWARD_GAMES = {f"KXNBAGAME-26NOV10{x}" for x in ("MILNYK", "BOSPHI", "LACPHX", "MIAUTA", "ORLSAC", "OKCPOR")}


def boot_ci(vals, games, n=2000):
    """Mean and game-clustered bootstrap 95% CI (resample games, keep each game's episodes together)."""
    vals = np.asarray(vals, float); games = np.asarray(games)
    ok = np.isfinite(vals); vals, games = vals[ok], games[ok]
    if len(vals) == 0:
        return None, None, None
    ug, inv = np.unique(games, return_inverse=True)
    s = np.bincount(inv, weights=vals, minlength=len(ug)); c = np.bincount(inv, minlength=len(ug)).astype(float)
    idx = RNG.integers(0, len(ug), (n, len(ug)))
    m = s[idx].sum(1) / c[idx].sum(1)
    return float(vals.mean()), float(np.quantile(m, 0.025)), float(np.quantile(m, 0.975))


def load(pattern):
    runs = collections.defaultdict(list); paper = []; full = {}
    for f in sorted(glob.glob(pattern)):
        g = os.path.basename(f)[:-6]
        if g in FORWARD_GAMES and os.environ.get("JD_FORWARD") != "1":
            continue                      # reserved for the forward test: never enters a development table
        sp = split_of(g)
        for line in open(f):
            r = json.loads(line)
            if r["kind"] == "paper":
                r["split"] = sp; paper.append(r); continue
            key = (r["thr"], r["control"], r["builder"], r["entry"], r["complete"], r["exit"], r["mode"])
            mo = [m for m, fl in zip(r.get("mo", []), r.get("fills", [])) if fl[6] == 1 and fl[3] == "BUY"]
            runs[key].append((g, sp, r["i"], r["team"], r.get("pnl", 0.0) if r["status"] != "CENSORED" else np.nan, r.get("fees", 0.0),
                              r["status"], r.get("fill_P", 0.0), r.get("fill_H", np.nan), r.get("capital", 0.0),
                              r.get("delta_H", np.nan), r.get("delta_A", np.nan), mo, r.get("n_legs", 0)))
            full[(g, r["i"], r["team"]) + key] = None
    return runs, paper


def get_row(rows, thr, strat, mode, split, control=False):
    return next((r for r in rows if r["thr"] == thr and r["strategy"] == strat and r["mode"] == mode and r["split"] == split and r["control"] == control), None)


def stats(rows, split=None):
    rr = [x for x in rows if split is None or x[1] in split]
    if not rr:
        return None
    pnl = np.array([x[4] for x in rr], float); g = np.array([x[0] for x in rr])
    m, lo, hi = boot_ci(pnl, g)
    traded = np.array([x[6] == "TRADED" for x in rr])
    fP = np.array([x[7] for x in rr], float); fH = np.array([x[8] for x in rr], float)
    complete = (fP > 0.99) & (np.isnan(fH) | (fH > 0.8))
    cap = np.array([x[9] for x in rr], float)
    return dict(n=len(rr), games=len(set(g)), traded=int(traded.sum()), mean=m, lo=lo, hi=hi, total=float(np.nansum(pnl)),
                fees=float(sum(x[5] for x in rr)), win_rate_traded=float(np.mean(pnl[traded] > 0)) if traded.any() else None,
                fill_P=float(np.nanmean(fP)), fill_H=float(np.nanmean(fH)) if np.isfinite(fH).any() else None,
                complete=float(complete.mean()), partial=float((traded & ~complete).mean()),
                mean_traded=float(np.nanmean(pnl[traded])) if traded.any() else None,
                mean_complete=float(np.nanmean(pnl[complete])) if complete.any() else None,
                mean_partial=float(np.nanmean(pnl[traded & ~complete])) if (traded & ~complete).any() else None,
                worst=float(np.nanmin(pnl)), best=float(np.nanmax(pnl)), capital_traded=float(cap[traded].mean()) if traded.any() else 0.0,
                abs_delta_after_entry=float(np.nanmean(np.abs([x[10] for x in rr if x[6] == "TRADED"] or [np.nan]))))


def main():
    forward = "--forward" in sys.argv
    assert forward == (os.environ.get("JD_FORWARD") == "1"), "run --forward with JD_FORWARD=1"
    runs, paper = load(f"{WORK}/bt*/*.jsonl")
    name = lambda k: f"{k[2]}|{k[3]}|{k[4]}|{k[5]}"
    if forward:
        spec = json.load(open(f"{OUT}/frozen_spec.json"))
        out = {}
        for s in spec["frozen"]:
            for mode in ("CONS", "BASE", "OPT"):
                k = (s["thr"], False, *s["strategy"].split("|"), mode)
                if k in runs:
                    out[f"{s['strategy']}@thr{s['thr']}:{mode}"] = stats(runs[k])
        out["_games"] = sorted({x[0] for v in runs.values() for x in v})
        json.dump(out, open(f"{OUT}/forward_results.json", "w"), indent=1)
        print(json.dumps(out, indent=1)); return

    # ---- leaderboard -----------------------------------------------------------------------------------------
    rows = []
    for k, v in runs.items():
        thr, control, b, e, c, x, mode = k
        for sp_name, sp in (("all", None), ("train", ("train",)), ("validation", ("validation",)), ("dev", ("train", "validation")), ("test", ("test",))):
            s = stats(v, sp)
            if s:
                rows.append(dict(thr=thr, control=control, strategy=name(k), mode=mode, split=sp_name, **s))
    cols = ["thr", "control", "strategy", "mode", "split", "n", "games", "traded", "mean", "lo", "hi", "total", "fees", "win_rate_traded", "fill_P",
            "fill_H", "complete", "partial", "mean_traded", "mean_complete", "mean_partial", "worst", "best", "capital_traded", "abs_delta_after_entry"]
    with open(f"{OUT}/leaderboard.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, cols); w.writeheader()
        for r in sorted(rows, key=lambda r: (r["thr"], r["control"], r["split"], r["mode"], -(r["mean"] or -9))):
            w.writerow({c: (round(r[c], 4) if isinstance(r[c], float) else r[c]) for c in cols})

    # ---- freeze: best maker strategy on dev (train + validation), BASE fills, real episodes ----------------------
    def pick(pred, n=3):
        c = [r for r in rows if r["split"] == "dev" and r["mode"] == "BASE" and not r["control"] and pred(r)]
        return sorted(c, key=lambda r: -r["mean"])[:n]

    maker_only = pick(lambda r: "TAKER" not in r["strategy"])
    mixed = pick(lambda r: ("TAKER_HEDGE" in r["strategy"] or "PASSIVE_TAKER" in r["strategy"]) and "|TAKER|" not in r["strategy"])
    taker = pick(lambda r: "|TAKER|" in r["strategy"], 1)
    frozen = []
    for tag, lst in (("best_maker_only", maker_only[:1]), ("best_mixed_maker_taker", mixed[:1]), ("best_all_taker", taker)):
        for r in lst:
            frozen.append(dict(tag=tag, strategy=r["strategy"], thr=r["thr"], dev_mean=r["mean"], dev_lo=r["lo"], dev_hi=r["hi"], dev_n=r["n"]))
    for strat in ("SENSBAL|SIMUL|NONE|PASSIVE_SETTLE", "JDOPT|SIMUL|NONE|PASSIVE_SETTLE", "SENSBAL|TAKER_P|TAKER_HEDGE|PASSIVE_TAKER"):
        r = get_row(rows, 1.0, strat, "BASE", "dev")
        if r and not any(f["strategy"] == strat and f["thr"] == 1.0 for f in frozen):
            frozen.append(dict(tag="declared_primary", strategy=strat, thr=1.0, dev_mean=r["mean"], dev_lo=r["lo"], dev_hi=r["hi"], dev_n=r["n"]))
    spec = dict(frozen=frozen, selection="highest mean net $ per initiated basket on train+validation, BASE fill scenario; no parameter is changed after this",
                success_criterion="game-clustered 95% CI lower bound of net per initiated basket > 0 under BASE and CONS on unseen games, >= 60 games and "
                                  ">= 150 episodes, before any promotion; a second disjoint block is required after that",
                engine=dict(signal="|mu_X(B) - mu_X(A)| >= thr pts and z >= 2, in play, tau > 2/48; re-arm < thr/2 and 300 s",
                            entry_window_s=120, stage_s=60, exit_band="|d| <= 0.25 thr or sign flip", exit_window_s=300, latency_s=0.5,
                            primary_qty=10, jdopt=dict(max_legs=4, cap=40, leg_cap=20, delta_lim=0.04, vega_lim=0.6, loss_frac=0.6, strikes_per_ladder=6),
                            fees="taker 0.07 P(1-P); maker 0.0175 P(1-P) on KXNBASPREAD/KXNBATOTAL/KXNBAGAME, 0 on KXNBATEAMTOTAL"),
                multiple_testing=f"{len({(r['thr'], r['strategy']) for r in rows if not r['control']})} strategy x threshold cells were compared on dev")
    json.dump(spec, open(f"{OUT}/frozen_spec.json", "w"), indent=1)

    res = dict(n_games=len({x[0] for v in runs.values() for x in v}))
    get = lambda thr, strat, mode, split, control=False: next((r for r in rows if r["thr"] == thr and r["strategy"] == strat and r["mode"] == mode
                                                                and r["split"] == split and r["control"] == control), None)
    res["frozen_on_test"] = [dict(tag=f["tag"], strategy=f["strategy"], thr=f["thr"],
                                  **{f"{sp}_{m}": get(f["thr"], f["strategy"], m, sp) for sp in ("dev", "test", "all") for m in ("CONS", "BASE", "OPT")
                                     if get(f["thr"], f["strategy"], m, sp)}) for f in frozen]
    res["positive_ci_cells"] = [dict(thr=r["thr"], strategy=r["strategy"], mode=r["mode"], split=r["split"], mean=r["mean"], lo=r["lo"], hi=r["hi"], n=r["n"])
                                for r in rows if not r["control"] and r["lo"] is not None and r["lo"] > 0]
    top = {}
    for sp in ("dev", "test", "all"):
        for mode in ("CONS", "BASE", "OPT"):
            c = sorted([r for r in rows if r["split"] == sp and r["mode"] == mode and not r["control"] and r["thr"] == 1.0], key=lambda r: -r["mean"])
            top[f"{sp}:{mode}"] = [dict(strategy=r["strategy"], n=r["n"], traded=r["traded"], mean=round(r["mean"], 4), lo=round(r["lo"], 4), hi=round(r["hi"], 4),
                                        total=round(r["total"], 2), complete=round(r["complete"], 3), fill_P=round(r["fill_P"], 3)) for r in c]
    res["leaderboard_thr1"] = top
    # baselines side by side (thr 1.0, all games, BASE)
    base = {}
    for label, strat in (("single_leg_maker", "SINGLE|SIMUL|NONE|PASSIVE_SETTLE"), ("single_leg_taker", "SINGLE|TAKER|NONE|TAKER_EXIT"),
                         ("naive_equal_weight_maker", "NAIVE|SIMUL|NONE|PASSIVE_SETTLE"), ("sensitivity_balanced_maker", "SENSBAL|SIMUL|NONE|PASSIVE_SETTLE"),
                         ("sensitivity_balanced_taker", "SENSBAL|TAKER|NONE|TAKER_EXIT"), ("joint_optimised_maker", "JDOPT|SIMUL|NONE|PASSIVE_SETTLE"),
                         ("joint_optimised_dynamic", "JDOPT|DYN|NONE|PASSIVE_SETTLE"), ("direct_to_settlement_sensbal", "SENSBAL|SIMUL|NONE|SETTLE"),
                         ("direct_to_settlement_jdopt", "JDOPT|SIMUL|NONE|SETTLE"), ("direct_to_settlement_taker_sensbal", "SENSBAL|TAKER|NONE|SETTLE")):
        r = get(1.0, strat, "BASE", "all")
        if r:
            base[label] = {k: r[k] for k in ("n", "traded", "mean", "lo", "hi", "total", "fees", "fill_P", "fill_H", "complete", "mean_complete", "mean_partial", "worst", "best")}
    base["no_trade"] = dict(mean=0.0)
    res["baselines_thr1_BASE_all"] = base
    # residual-aware vs residual-unaware (matched controls)
    ctl = {}
    for k, v in runs.items():
        if k[1] and k[0] == 1.0:
            real = runs.get((k[0], False) + k[2:])
            if real:
                a, b = stats(real), stats(v)
                ctl[f"{name(k)}:{k[6]}"] = dict(real_mean=a["mean"], real_lo=a["lo"], real_hi=a["hi"], control_mean=b["mean"], control_lo=b["lo"], control_hi=b["hi"],
                                                real_fill_P=a["fill_P"], control_fill_P=b["fill_P"], n_real=a["n"], n_control=b["n"])
    res["residual_aware_vs_unaware_control"] = ctl
    # thresholds
    res["by_threshold_core"] = {f"{r['strategy']}@{r['thr']}:{r['mode']}": dict(n=r["n"], mean=r["mean"], lo=r["lo"], hi=r["hi"], complete=r["complete"])
                                for r in rows if r["split"] == "all" and not r["control"] and r["thr"] > 1.0}

    # ---- paper (frictionless at mid) ---------------------------------------------------------------------------
    pp = {}
    for b in ("SINGLE", "NAIVE", "SENSBAL", "JDOPT"):
        for ctrl in (False, True):
            P = [p for p in paper if p["builder"] == b and p["thr"] == 1.0 and p["control"] == ctrl]
            if not P:
                continue
            g = [p["game"] for p in P]
            f = lambda key: np.array([p.get(key, np.nan) if p.get(key) is not None else np.nan for p in P], float)
            dV = f("dV"); m, lo, hi = boot_ci(dV, g)
            ms, los, his = boot_ci(f("settle_pnl_mid"), g)
            ssb, ssp = np.nansum(f("shock_ss_basket")), np.nansum(f("shock_ss_primary"))
            pp[f"{b}{':control' if ctrl else ''}"] = dict(
                n=len(P), edge_mid_mean=float(np.nanmean(f("edge_mid"))), cost_mid_mean=float(np.nanmean(f("cost_mid"))),
                spread_cost_to_cross_mean=float(np.nanmean(f("cost_take") - f("cost_mid"))),
                converged_share=float(np.mean(np.isfinite(dV))), conv_s_median=float(np.nanmedian(f("conv_s"))),
                dV_mid_mean=m, dV_lo=lo, dV_hi=hi, dV_share_positive=float(np.nanmean(dV[np.isfinite(dV)] > 0)),
                dV_primary_mean=float(np.nanmean(f("dV_P"))), dV_hedge_mean=float(np.nanmean(f("dV_H"))),
                converged_without_gain_share=float(np.nanmean(dV[np.isfinite(dV)] <= 0)),
                settle_pnl_mid_mean=ms, settle_lo=los, settle_hi=his, settle_pnl_mid_sd=float(np.nanstd(f("settle_pnl_mid"))),
                model_terminal_sd=float(np.nanmean(f("terminal_sd"))), model_p_loss=float(np.nanmean(f("terminal_p_loss"))),
                worst_terminal_mean=float(np.nanmean(f("worst_terminal"))), abs_delta_H=float(np.nanmean(np.abs(f("delta_H")))),
                abs_delta_A=float(np.nanmean(np.abs(f("delta_A")))), abs_unhedged_delta=float(np.nanmean(np.abs(f("unhedged_delta_H")) + np.abs(f("unhedged_delta_A")))),
                abs_vega=float(np.nanmean(np.abs(f("vega")))),
                scoring_shock_variance_ratio_basket_vs_primary=float(ssb / ssp) if ssp > 0 else None)
    res["paper_frictionless_thr1"] = pp

    # ---- fills and adverse selection ---------------------------------------------------------------------------
    fa = {}
    for label, strat in (("SINGLE join", "SINGLE|SIMUL|NONE|PASSIVE_SETTLE"), ("SINGLE improve", "SINGLE|SIMUL_IMP|NONE|PASSIVE_TAKER"),
                         ("SENSBAL join", "SENSBAL|SIMUL|NONE|PASSIVE_SETTLE"), ("SENSBAL improve", "SENSBAL|SIMUL_IMP|TAKER_HEDGE|PASSIVE_TAKER"),
                         ("JDOPT join", "JDOPT|SIMUL|NONE|PASSIVE_SETTLE")):
        for ctrl in (False, True):
            for mode in ("CONS", "BASE", "OPT"):
                v = runs.get((1.0, ctrl, *strat.split("|"), mode))
                if not v:
                    continue
                mo = [m for x in v for m in x[12]]
                m30 = np.array([m[0] for m in mo if m[0] is not None], float); m120 = np.array([m[1] for m in mo if m[1] is not None], float)
                fa[f"{label}:{'control' if ctrl else 'signal'}:{mode}"] = dict(
                    episodes=len(v), primary_fill_rate=float(np.mean([x[7] for x in v])), hedge_fill_rate=float(np.nanmean([x[8] for x in v])) if np.isfinite([x[8] for x in v]).any() else None,
                    any_fill_share=float(np.mean([x[6] == "TRADED" for x in v])), maker_entry_fills=len(mo),
                    markout_30s_c=float(m30.mean()) if len(m30) else None, markout_120s_c=float(m120.mean()) if len(m120) else None,
                    markout_120s_share_negative=float(np.mean(m120 < 0)) if len(m120) else None)
    res["fills_and_adverse_selection"] = fa
    res["cannot_be_established"] = ["true queue position (no order-level data): CONS/BASE/OPT bracket it",
                                    "fills of an order that improves the touch: inferred from prints at or through the old touch; other makers' reaction to our quote is unknown",
                                    "depth beyond the best level (top-of-book extract)", "market impact of our own orders",
                                    "self-trade / post-only rejection behaviour on Kalshi beyond the stated rule"]

    # ---- game by game, frozen strategies -----------------------------------------------------------------------
    with open(f"{OUT}/game_pnl.csv", "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["strategy", "thr", "mode", "game", "split", "episodes", "traded", "net_pnl", "fees"])
        for f in frozen:
            for mode in ("CONS", "BASE", "OPT"):
                v = runs.get((f["thr"], False, *f["strategy"].split("|"), mode), [])
                by = collections.defaultdict(list)
                for x in v:
                    by[(x[0], x[1])].append(x)
                for (g, sp), xs in sorted(by.items()):
                    w.writerow([f["strategy"], f["thr"], mode, g, sp, len(xs), sum(x[6] == "TRADED" for x in xs), round(float(np.nansum([x[4] for x in xs])), 4),
                                round(sum(x[5] for x in xs), 4)])
    json.dump(res, open(f"{OUT}/results.json", "w"), indent=1)
    print(json.dumps(dict(frozen=frozen, frozen_on_test=res["frozen_on_test"], positive_ci_cells=res["positive_ci_cells"][:20], baselines=base), indent=1)[:6000])


if __name__ == "__main__":
    main()
