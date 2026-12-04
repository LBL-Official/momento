"""Per-model comparison on finished 2026-27 games (contract `ncaab-model-comparison/1.0`), from the PIT backfill (tools/backfill_models.py)
and the Kalshi quotes at forecast time (tools/kalshi_hist_quotes.py). Pure statistics; reuses evaluation.py primitives.

Population rules (stated, not tuned):
  - one forecast per (game, model) at cutoff = tip - 12 h with coefficients fitted strictly before min(game ET date, cutoff ET date);
  - a model is scored on the games where it produced a forecast (`ok`); `not_eligible`, `unavailable` (cold start) and `error` are COUNTED
    per model with reasons, never imputed;
  - head-to-head and the "common" block use only games where every compared model has a forecast;
  - a margin / total output is scored only if the model actually models it (a model whose margin is identically 0 is `not_modelled`);
  - intervals are day-clustered bootstrap (1 000 resamples, evaluation._cluster_ci); `date_balanced` weights each ET date equally;
  - a verdict needs >= MIN_VERDICT paired games (evaluation.MIN_VERDICT = 30), otherwise `insufficient_sample`;
  - Kalshi at forecast time = last hourly bar <= cutoff of the home/away winner contracts (mid, normalised); `closing` = last 1-min bar <= tip.
  - overconfidence flag: p >= 0.97 or p <= 0.03 reported with n, observed rate (Wilson 95 %) and the share of the model's forecasts.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from . import evaluation as EV

CONTRACT = "ncaab-model-comparison/1.0"
OVERCONF = 0.97
MIN_COMMON_COVERAGE = 0.5          # a model joins the common-set comparison only if it forecast >= 50 % of the finished games


def load(forecasts: Path, kalshi: Path | None = None) -> tuple[list[dict], dict]:
    rows = [json.loads(x) for x in Path(forecasts).read_text().splitlines() if x.strip()]
    k = {}
    if kalshi and Path(kalshi).exists():
        for x in Path(kalshi).read_text().splitlines():
            if x.strip():
                r = json.loads(x)
                k[r["gid"]] = r
    return rows, k


def _y(r) -> float:
    return 1.0 if r["home_score"] > r["away_score"] else 0.0


def _stats(rows: list[dict]) -> dict:
    """Metrics of one model on its scored rows (each has p_home, home/away score, date_et)."""
    n = len(rows)
    if n == 0:
        return {"n": 0}
    p = np.array([r["p_home"] for r in rows]); y = np.array([_y(r) for r in rows]); days = [r["date_et"] for r in rows]  # noqa: E702
    out = EV.forecaster_block(p, y) | {"calibration": EV.calibration(p, y)}
    b = EV.brier(p, y)
    ll = EV.log_loss(p, y)
    out["brier_ci"] = EV._cluster_ci(b, days)
    out["log_loss_ci"] = EV._cluster_ci(ll, days)
    byday = defaultdict(list)
    for r, bi, li in zip(rows, b, ll):
        byday[r["date_et"]].append((bi, li))
    out["date_balanced"] = {"n_dates": len(byday), "brier": float(np.mean([np.mean([x[0] for x in v]) for v in byday.values()])),
                            "log_loss": float(np.mean([np.mean([x[1] for x in v]) for v in byday.values()]))}
    mm = [r for r in rows if r.get("margin_mean") is not None]
    if mm and any(abs(r["margin_mean"]) > 1e-9 for r in mm):
        e = np.array([r["margin_mean"] - (r["home_score"] - r["away_score"]) for r in mm])
        out["margin"] = EV._err(e) | {"mae_ci": EV._cluster_ci(np.abs(e), [r["date_et"] for r in mm])}
        sd = [(r["margin_sd"], ee) for r, ee in zip(mm, e) if r.get("margin_sd")]
        if sd:
            out["margin"]["coverage_1sd"] = float(np.mean([abs(ee) <= s for s, ee in sd]))
            out["margin"]["n_sd"] = len(sd)
    else:
        out["margin"] = {"status": "not_modelled"}
    tt = [r for r in rows if r.get("total_mean") is not None]
    if tt and any(abs(r["total_mean"]) > 1e-9 for r in tt):
        e = np.array([r["total_mean"] - (r["home_score"] + r["away_score"]) for r in tt])
        out["total"] = EV._err(e) | {"mae_ci": EV._cluster_ci(np.abs(e), [r["date_et"] for r in tt])}
    else:
        out["total"] = {"status": "not_modelled"}
    hi = [(pp, yy) for pp, yy in zip(p, y) if pp >= OVERCONF or pp <= 1 - OVERCONF]
    k = sum(1 for pp, yy in hi if (pp >= OVERCONF and yy == 0) or (pp <= 1 - OVERCONF and yy == 1))
    out["overconfidence"] = {"threshold": OVERCONF, "n_extreme": len(hi), "share_of_forecasts": len(hi) / n,
                             "n_wrong": k, "wrong_rate": EV.wilson(k, len(hi)), "expected_wrong_rate_if_calibrated": float(np.mean([min(pp, 1 - pp) for pp, _ in hi])) if hi else None,
                             "flag": bool(hi) and EV.wilson(k, len(hi))["lo"] is not None and EV.wilson(k, len(hi))["lo"] > float(np.mean([min(pp, 1 - pp) for pp, _ in hi]))}
    return out


def _paired(a_rows: dict, b_rows: dict, pa=lambda r: r["p_home"], pb=lambda r: r["p_home"]) -> dict:
    g = sorted(set(a_rows) & set(b_rows))
    if not g:
        return {"n_paired": 0, "verdict": "insufficient_sample"}
    p1 = np.array([pa(a_rows[x]) for x in g]); p2 = np.array([pb(b_rows[x]) for x in g]); y = np.array([_y(a_rows[x]) for x in g])  # noqa: E702
    days = [a_rows[x]["date_et"] for x in g]
    out = {"n_paired": len(g), "a_brier": float(EV.brier(p1, y).mean()), "b_brier": float(EV.brier(p2, y).mean()),
           "a_log_loss": float(EV.log_loss(p1, y).mean()), "b_log_loss": float(EV.log_loss(p2, y).mean())}
    for nm, fn in (("brier", EV.brier), ("log_loss", EV.log_loss)):
        ci = EV._cluster_ci(fn(p1, y) - fn(p2, y), days)
        out[f"diff_{nm}"] = ci
        out[f"verdict_{nm}"] = EV._verdict(ci, len(g))
    out["verdict"] = out["verdict_brier"]
    out["note"] = "diff = a - b; negative = a better"
    return out


def build(rows: list[dict], kalshi: dict, meta: dict | None = None) -> dict:
    games = {r["gid"]: r for r in rows}
    models = sorted({r["model_id"] for r in rows})
    n_games = len(games)
    by_model: dict[str, dict[str, dict]] = {m: {} for m in models}
    status: dict[str, Counter] = {m: Counter() for m in models}
    reasons: dict[str, Counter] = {m: Counter() for m in models}
    for r in rows:
        status[r["model_id"]][r["status"]] += 1
        if r["status"] == "ok":
            by_model[r["model_id"]][r["gid"]] = r
        else:
            reasons[r["model_id"]][(r.get("reason") or "")[:60]] += 1
    out: dict = {"contract": CONTRACT, "meta": meta or {}, "population": {
        "finished_games": n_games, "dates": sorted({r["date_et"] for r in games.values()}),
        "neutral_games": sum(1 for g in games.values() if g.get("neutral")),
        "home_win_rate": float(np.mean([_y(g) for g in games.values()])) if games else None}}
    out["models"] = {}
    for m in models:
        ok = list(by_model[m].values())
        cold = sum(c for k, c in reasons[m].items() if "COLD_START" in k or "no completed" in k)
        out["models"][m] = {
            "version": next((r.get("model_version") for r in ok), None), "n_games_attempted": sum(status[m].values()), "n_scored": len(ok),
            "coverage": len(ok) / max(sum(status[m].values()), 1), "status_counts": dict(status[m]),
            "cold_start_count": cold, "top_reasons": dict(reasons[m].most_common(4)), "runtime_s_mean": float(np.mean([r["runtime_s"] for r in rows if r["model_id"] == m])),
            "metrics": _stats(ok)}
        if ok:
            ordered = sorted(ok, key=lambda r: (r["tip"], r["gid"]))
            h = len(ordered) // 2
            out["models"][m]["chronological"] = {"first_half": {"n": h, "dates": [ordered[0]["date_et"], ordered[h - 1]["date_et"]] if h else None,
                                                                **{k: v for k, v in _stats(ordered[:h]).items() if k in ("brier", "log_loss", "accuracy")}},
                                                 "second_half": {"n": len(ordered) - h, "dates": [ordered[h]["date_et"], ordered[-1]["date_et"]],
                                                                 **{k: v for k, v in _stats(ordered[h:]).items() if k in ("brier", "log_loss", "accuracy")}}}
    def common_block(cov: list[str], rule: str):
        common = sorted(set.intersection(*[set(by_model[m]) for m in cov])) if cov else []
        blk = {"models": cov, "n_games": len(common), "rule": rule,
               "dates": [min(games[g]["date_et"] for g in common), max(games[g]["date_et"] for g in common)] if common else None,
               "metrics": {m: _stats([by_model[m][g] for g in common]) for m in cov} if common else {},
               "head_to_head": {f"{a}_vs_{b}": _paired({g: by_model[a][g] for g in common}, {g: by_model[b][g] for g in common})
                                for i, a in enumerate(cov) for b in cov[i + 1:]} if common else {}}
        kg = [g for g in common if kalshi.get(g, {}).get("at_forecast")]
        if kg:
            kk = {g: {"p_home": kalshi[g]["at_forecast"]["p_home"], "date_et": games[g]["date_et"], "home_score": games[g]["home_score"], "away_score": games[g]["away_score"]} for g in kg}
            blk["with_kalshi_at_forecast"] = {"n_games": len(kg), "kalshi": _stats(list(kk.values())),
                                              "models": {m: {"metrics": {k: v for k, v in _stats([by_model[m][g] for g in kg]).items() if k in ("n", "brier", "log_loss", "accuracy", "overconfidence")},
                                                             "paired_vs_kalshi": _paired({g: by_model[m][g] for g in kg}, kk)} for m in cov}}
        else:
            blk["with_kalshi_at_forecast"] = {"n_games": 0}
        return blk
    cov = [m for m in models if out["models"][m]["coverage"] >= MIN_COMMON_COVERAGE]
    out["common"] = common_block(cov, f"models with coverage >= {MIN_COMMON_COVERAGE}; games where all have a forecast")
    out["head_to_head_common"] = out["common"]["head_to_head"]
    mature = [m for m in models if out["models"][m]["coverage"] >= 0.25]
    out["common_mature"] = common_block(mature, "models with coverage >= 0.25 (excludes M3 unless it reaches it); games where all have a forecast (later dates, after cold start)")
    # Kalshi
    kt = {}
    for lab in ("at_forecast", "closing"):
        kk = {g: {"p_home": k[lab]["p_home"], "date_et": games[g]["date_et"], "home_score": games[g]["home_score"], "away_score": games[g]["away_score"]}
              for g, k in kalshi.items() if g in games and k.get(lab)}
        blk = {"n_games_with_quote": len(kk), "kalshi": _stats(list(kk.values())) if kk else {"n": 0}, "models": {}}
        for m in models:
            sub = {g: by_model[m][g] for g in by_model[m] if g in kk}
            blk["models"][m] = {"n": len(sub), "paired_vs_kalshi": _paired(sub, kk) if sub else {"n_paired": 0, "verdict": "insufficient_sample"},
                                "model_on_same_games": _stats(list(sub.values())) if sub else {"n": 0}}
        kt[lab] = blk
    out["kalshi"] = {"source": "Kalshi public candlesticks (KXNCAAMBGAME winner markets), mapped via archive registry espn_game_id",
                     "coverage_note": f"{len(kalshi)} of {n_games} finished games have a mapped event",
                     "quote_age_min_at_forecast": ({"median": float(np.median([k["at_forecast"]["age_min"] for k in kalshi.values() if k.get("at_forecast")])),
                                                    "p90": float(np.quantile([k["at_forecast"]["age_min"] for k in kalshi.values() if k.get("at_forecast")], 0.9))}
                                                   if any(k.get("at_forecast") for k in kalshi.values()) else None), **kt}
    # per-date coverage table for the page
    byd: dict = defaultdict(lambda: {"games": 0, **{m: 0 for m in models}})
    for g in games.values():
        byd[g["date_et"]]["games"] += 1
    for m in models:
        for r in by_model[m].values():
            byd[r["date_et"]][m] += 1
    out["by_date"] = dict(sorted(byd.items()))
    return out


def to_markdown(rep: dict) -> str:
    f = lambda x, d=4: "—" if x is None else f"{x:.{d}f}"  # noqa: E731
    L = [f"# V1 model comparison — finished 2026-27 games ({rep['contract']})", "",
         f"Population: **{rep['population']['finished_games']} finished games**, {len(rep['population']['dates'])} ET dates "
         f"({rep['population']['dates'][0]} … {rep['population']['dates'][-1]}), {rep['population']['neutral_games']} neutral, home win rate {f(rep['population']['home_win_rate'], 3)}.",
         "One forecast per (game, model) at cutoff = tip − 12 h, point-in-time fit (train_through < min(game ET date, cutoff ET date)). "
         "`ok` forecasts are scored; ineligible / cold-start / error counted, never imputed. CIs: day-clustered bootstrap. Verdict needs ≥ 30 paired games.",
         f"Meta: {json.dumps(rep.get('meta', {}))}", "", "## 1. Per model (each on its own scored games)", "",
         "| model | version | scored / attempted | cold start | Brier | log loss | acc | BSS vs 50% | margin MAE | total MAE | p≥.97 or ≤.03 (n, wrong rate) |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for m, d in rep["models"].items():
        x = d["metrics"]
        if not x.get("n"):
            L.append(f"| {m} | {d['version']} | 0 / {d['n_games_attempted']} | {d['cold_start_count']} | — | — | — | — | — | — | — |")
            continue
        oc = x["overconfidence"]
        L.append(f"| {m} | {d['version']} | {d['n_scored']} / {d['n_games_attempted']} | {d['cold_start_count']} | {f(x['brier'])} [{f(x['brier_ci']['lo'])}, {f(x['brier_ci']['hi'])}] | {f(x['log_loss'])} | "
                 f"{f(x['accuracy']['rate'], 3)} | {f(x['brier_skill_vs_50'], 3)} | {f(x['margin'].get('mae'), 2) if 'mae' in x['margin'] else 'n/m'} | {f(x['total'].get('mae'), 2) if 'mae' in x['total'] else 'n/m'} | "
                 f"{oc['n_extreme']} ({oc['share_of_forecasts']:.1%}), wrong {oc['n_wrong']} = {f(oc['wrong_rate']['rate'], 3)}{' **OVERCONFIDENT**' if oc['flag'] else ''} |")
    L += ["", "Status counts / top reasons:", ""]
    for m, d in rep["models"].items():
        L.append(f"- **{m}** {d['status_counts']} {d['top_reasons']}")
    L += ["", f"## 2. Common set — {rep['common']['n_games']} games where {rep['common']['models']} all forecast", "",
          "| model | Brier | log loss | acc | margin MAE |", "|---|---|---|---|---|"]
    for m, x in rep["common"]["metrics"].items():
        L.append(f"| {m} | {f(x['brier'])} | {f(x['log_loss'])} | {f(x['accuracy']['rate'], 3)} | {f(x['margin'].get('mae'), 2) if 'mae' in x['margin'] else 'n/m'} |")
    L += ["", "Head-to-head (paired Brier, a − b, negative = a better):", ""]
    for k, v in rep["head_to_head_common"].items():
        L.append(f"- {k}: n={v['n_paired']}, diff {f(v['diff_brier']['mean'], 4)} [{f(v['diff_brier']['lo'], 4)}, {f(v['diff_brier']['hi'], 4)}] → {v['verdict']}")
    cm = rep["common_mature"]
    L += ["", f"## 2b. Mature common set — {cm['n_games']} games {cm['dates']} where {cm['models']} all forecast", "", "| model | Brier | log loss | acc | margin MAE | p≥.97/≤.03 n (wrong) |", "|---|---|---|---|---|---|"]
    for m, x in cm["metrics"].items():
        L.append(f"| {m} | {f(x['brier'])} | {f(x['log_loss'])} | {f(x['accuracy']['rate'], 3)} | {f(x['margin'].get('mae'), 2) if 'mae' in x['margin'] else 'n/m'} | {x['overconfidence']['n_extreme']} ({x['overconfidence']['n_wrong']}) |")
    L += ["", "Head-to-head vs the first model (paired Brier, negative = first listed better):", ""]
    for k, v in cm["head_to_head"].items():
        L.append(f"- {k}: n={v['n_paired']}, diff {f(v['diff_brier']['mean'], 4)} [{f(v['diff_brier']['lo'], 4)}, {f(v['diff_brier']['hi'], 4)}] → {v['verdict']}")
    wk = cm.get("with_kalshi_at_forecast", {})
    if wk.get("n_games"):
        L += ["", f"Mature set ∩ Kalshi quote at forecast: {wk['n_games']} games; Kalshi Brier {f(wk['kalshi'].get('brier'))}.", "", "| model | Brier | diff vs Kalshi [CI] | verdict |", "|---|---|---|---|"]
        for m, v in wk["models"].items():
            p = v["paired_vs_kalshi"]
            L.append(f"| {m} | {f(v['metrics'].get('brier'))} | {f(p['diff_brier']['mean'])} [{f(p['diff_brier']['lo'])}, {f(p['diff_brier']['hi'])}] | {p['verdict']} |")
    ka = rep["kalshi"]
    L += ["", "## 3. Versus Kalshi", "", f"{ka['coverage_note']}. Quote age at forecast: {ka['quote_age_min_at_forecast']}.", ""]
    for lab in ("at_forecast", "closing"):
        b = ka[lab]
        L += [f"### Kalshi {lab} — {b['n_games_with_quote']} games with a quote", "",
              f"Kalshi alone: Brier {f(b['kalshi'].get('brier'))}, log loss {f(b['kalshi'].get('log_loss'))}, acc {f((b['kalshi'].get('accuracy') or {}).get('rate'), 3)}", "",
              "| model | n paired | model Brier | Kalshi Brier | diff [95% CI] | verdict |", "|---|---|---|---|---|---|"]
        for m, v in b["models"].items():
            p = v["paired_vs_kalshi"]
            if p["n_paired"]:
                L.append(f"| {m} | {p['n_paired']} | {f(p['a_brier'])} | {f(p['b_brier'])} | {f(p['diff_brier']['mean'])} [{f(p['diff_brier']['lo'])}, {f(p['diff_brier']['hi'])}] | {p['verdict']} |")
            else:
                L.append(f"| {m} | 0 | — | — | — | insufficient_sample |")
        L.append("")
    L += ["## 4. Per-date coverage (games / forecasts per model)", "", "| date | games | " + " | ".join(rep["models"]) + " |", "|---|---|" + "---|" * len(rep["models"])]
    for d, v in rep["by_date"].items():
        L.append(f"| {d} | {v['games']} | " + " | ".join(str(v[m]) for m in rep["models"]) + " |")
    return "\n".join(L) + "\n"
