"""MACHINE-NCAAB market-relative evaluation, contract `ncaab-market-eval/1.0` (pure statistics; no I/O except `evaluate`).

Recorded transposition of machine/backend/machine/market_eval.py (NBA `machine-market-eval/1.0`; definitions in
machine/docs/MACHINE_MARKET_EVALUATION.md), cut down to what a prospective 2026-27 college sample can support:
  win probability   Brier, log loss, accuracy (Wilson 95%), Brier skill vs 50%, calibration (10% bins, n per bin, low_sample
                    flag n<10, ECE/MCE, logistic slope/intercept when n >= MIN_FIT), paired comparison against each market
                    benchmark with a DAY-CLUSTERED bootstrap interval (1000 resamples, fixed seed)
  margin / total    model mean vs actual: bias, MAE, RMSE; paired against the spread-implied margin / market total
  cover             P(home covers) at the sportsbook line known at the run's cutoff vs the ATS result (pushes excluded)
Benchmarks per source (sportsbook, kalshi): opening, at_forecast (known at cutoff), closing. They stay SEPARATE: closing is never
used to stand for what existed at forecast time. Kalshi is a benchmark source like the sportsbooks (owner 2026-12-03: no longer private; `include_private` is kept only for API compatibility and ignored).
Sample sizes are in every block; a verdict ("better"/"worse") needs n_paired >= MIN_VERDICT, else `insufficient_sample`; the top
level `status` says `no_data` / `exploratory` (n < MIN_VERDICT) / `evaluable`. Nothing is imputed: a game without a market
snapshot is simply absent from that comparison and counted in `n`. Population = frozen pre-tip forecasts (shadow.py), i.e. every
forecast was produced before tip by the deployed model of that day; no replay, no backtest, never trained on its own sample.
"""
from __future__ import annotations

import math

import numpy as np

CONTRACT = "ncaab-market-eval/1.0"
CLIP = 0.5 / 10_000
MIN_VERDICT = 30        # paired games before a better/worse verdict can be stated
MIN_FIT = 30            # games before the logistic calibration fit is reported
LOW_BIN = 10
BOOT = 1000
BENCH = ("opening", "at_forecast", "closing")


def _clip(p):
    return np.clip(np.asarray(p, float), CLIP, 1 - CLIP)


def brier(p, y):
    return (np.asarray(p, float) - np.asarray(y, float)) ** 2


def log_loss(p, y):
    p, y = _clip(p), np.asarray(y, float)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def wilson(k: int, n: int, z: float = 1.959964) -> dict:
    if n == 0:
        return {"k": 0, "n": 0, "rate": None, "lo": None, "hi": None}
    ph = k / n
    d = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / d
    h = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / d
    return {"k": int(k), "n": int(n), "rate": ph, "lo": c - h, "hi": c + h}


def logistic_fit(x: np.ndarray, y: np.ndarray, iters: int = 50) -> np.ndarray | None:
    """y ~ a + b x by Newton with a small ridge; None when degenerate (one class / no spread)."""
    if len(y) < 2 or y.min() == y.max() or np.ptp(x) < 1e-9:
        return None
    X = np.column_stack([np.ones_like(x), x])
    w = np.zeros(2)
    for _ in range(iters):
        p = 1 / (1 + np.exp(-X @ w))
        g = X.T @ (y - p) - 1e-6 * w
        H = X.T @ (X * (p * (1 - p))[:, None]) + 1e-6 * np.eye(2)
        step = np.linalg.solve(H, g)
        w += step
        if np.abs(step).max() < 1e-9:
            break
    return w


def calibration(p, y, width: float = 0.1) -> dict:
    p, y = np.asarray(p, float), np.asarray(y, float)
    edges = np.round(np.arange(0.0, 1.0 + width / 2, width), 6)
    bins, ece, mce = [], 0.0, 0.0
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (p >= lo) & ((p < hi) if hi < 1 else (p <= hi))
        n = int(m.sum())
        if n == 0:
            continue
        mp, obs = float(p[m].mean()), float(y[m].mean())
        w = wilson(int(y[m].sum()), n)
        bins.append({"lo": float(lo), "hi": float(hi), "n": n, "mean_forecast": mp, "observed": obs, "diff": obs - mp,
                     "wilson_lo": w["lo"], "wilson_hi": w["hi"], "low_sample": n < LOW_BIN})
        ece += n / len(p) * abs(obs - mp)
        mce = max(mce, abs(obs - mp))
    out = {"bins": bins, "ece": ece if bins else None, "mce": mce if bins else None, "n": int(len(p))}
    if len(p) >= MIN_FIT:
        lg = np.log(_clip(p) / (1 - _clip(p)))
        w = logistic_fit(lg, y)
        out["slope_intercept"] = ({"intercept": float(w[0]), "slope": float(w[1]),
                                   "reading": "slope < 1 over-confident, > 1 under-confident (perfect: intercept 0, slope 1)"}
                                  if w is not None else None)
    else:
        out["slope_intercept"] = {"status": "insufficient_sample", "n": int(len(p)), "min": MIN_FIT}
    return out


def _cluster_ci(diff: np.ndarray, days: list[str]) -> dict:
    """Mean of `diff` with a day-clustered bootstrap 95% interval (games on a night share news, schedule and market state)."""
    n = len(diff)
    mean = float(diff.mean()) if n else None
    if n < 2:
        return {"mean": mean, "lo": None, "hi": None, "n": n}
    ud = sorted(set(days))
    idx = {d: np.array([i for i, x in enumerate(days) if x == d]) for d in ud}
    rng = np.random.default_rng(20261201)
    ms = np.empty(BOOT)
    for b in range(BOOT):
        pick = rng.integers(0, len(ud), len(ud))
        ms[b] = diff[np.concatenate([idx[ud[i]] for i in pick])].mean()
    return {"mean": mean, "lo": float(np.quantile(ms, 0.025)), "hi": float(np.quantile(ms, 0.975)), "n": n, "n_days": len(ud)}


def _verdict(ci: dict, n: int) -> str:
    if n < MIN_VERDICT or ci["lo"] is None:
        return "insufficient_sample"
    if ci["hi"] < 0:
        return "better"            # diff = model - benchmark on a loss: negative = model better
    if ci["lo"] > 0:
        return "worse"
    return "not distinguishable from noise"


def forecaster_block(p, y) -> dict:
    p, y = np.asarray(p, float), np.asarray(y, float)
    n = len(y)
    if n == 0:
        return {"n": 0}
    b = float(brier(p, y).mean())
    return {"n": n, "brier": b, "log_loss": float(log_loss(p, y).mean()), "brier_skill_vs_50": 1 - b / 0.25,
            "accuracy": wilson(int(((p >= 0.5) == (y == 1)).sum()), n), "mean_forecast": float(p.mean()), "home_win_rate": float(y.mean())}


def compare(rows: list[dict], bench: str) -> dict:
    """Paired MACHINE vs `bench` on the games where both exist. diff = MACHINE - benchmark loss (negative = MACHINE better)."""
    pr = [r for r in rows if r.get("bench_p", {}).get(bench) is not None]
    if not pr:
        return {"n_paired": 0, "verdict": "insufficient_sample", "note": "no games with this benchmark"}
    m = np.array([r["p_home"] for r in pr]); b = np.array([r["bench_p"][bench] for r in pr]); y = np.array([r["y"] for r in pr])  # noqa: E702
    days = [r["date_et"] for r in pr]
    out = {"n_paired": len(pr), "machine": forecaster_block(m, y), "benchmark": forecaster_block(b, y)}
    for name, fn in (("brier", brier), ("log_loss", log_loss)):
        d = fn(m, y) - fn(b, y)
        ci = _cluster_ci(d, days)
        out[f"diff_{name}"] = ci | {"relative": (1 - float(fn(m, y).mean()) / float(fn(b, y).mean())) if fn(b, y).mean() > 0 else None}
        out[f"verdict_{name}"] = _verdict(ci, len(pr))
    out["verdict"] = out["verdict_brier"]
    out["favourite_agreement"] = float(((m >= 0.5) == (b >= 0.5)).mean())
    return out


def _err(x: np.ndarray) -> dict:
    if len(x) == 0:
        return {"n": 0}
    return {"n": int(len(x)), "bias": float(x.mean()), "mae": float(np.abs(x).mean()), "rmse": float(np.sqrt((x ** 2).mean()))}


def margin_total(rows: list[dict], bench: str) -> dict:
    out = {}
    for key, mk, ak in (("margin", "mean_margin", "act_margin"), ("total", "mean_total", "act_total")):
        rows = [r for r in rows if r[mk] is not None]
        mine = np.array([r[mk] - r[ak] for r in rows])
        pr = [r for r in rows if r.get("bench_" + key, {}).get(bench) is not None]
        blk = {"machine_vs_actual": _err(mine)}
        if pr:
            mm = np.array([r[mk] - r[ak] for r in pr]); bm = np.array([r["bench_" + key][bench] - r[ak] for r in pr])  # noqa: E702
            d = np.abs(mm) - np.abs(bm)
            ci = _cluster_ci(d, [r["date_et"] for r in pr])
            blk["paired"] = {"n_paired": len(pr), "machine": _err(mm), "market": _err(bm), "diff_abs_error": ci,
                             "verdict": _verdict(ci, len(pr))}
        else:
            blk["paired"] = {"n_paired": 0, "verdict": "insufficient_sample", "note": "no market line for these games"}
        out[key] = blk
    return out


def cover(rows: list[dict]) -> dict:
    """P(home cover) at the sportsbook line known at cutoff vs the ATS result."""
    ps, ys = [], []
    for r in rows:
        c = r.get("cover_row")
        if c is None:
            continue
        need = -c["home_line"]
        if float(need).is_integer() and r["act_margin"] == need:
            continue                                           # push
        ps.append(c["p_home_cover"] / max(c["p_home_cover"] + c["p_away_cover"], 1e-9))
        ys.append(1.0 if r["act_margin"] > need else 0.0)
    if not ps:
        return {"n": 0, "status": "insufficient_sample", "note": "no forecast carried a market line at its cutoff"}
    p, y = np.array(ps), np.array(ys)
    return {"n": len(y), **forecaster_block(p, y), "calibration": calibration(p, y, 0.2),
            "status": "exploratory" if len(y) < MIN_VERDICT else "evaluable"}


def build_rows(records: list[dict], source: str) -> list[dict]:
    rows = []
    for rec in records:
        o = rec.get("outcome")
        if not o:
            continue
        hs, as_ = o["home_score"], o["away_score"]
        if hs == as_:
            continue
        r = {"gid": rec["gid"], "date_et": rec.get("date_et") or rec["tip"][:10], "p_home": float(rec["p_home"]), "first_p_home": rec.get("first_p_home"),
             "y": 1.0 if hs > as_ else 0.0, "act_margin": hs - as_, "act_total": hs + as_, "mean_margin": (rec.get("margin") or {}).get("mean"),
             "mean_total": (rec.get("total") or {}).get("mean"), "classification": rec.get("classification"), "release_id": rec.get("release_id"),
             "n_runs": rec.get("n_runs_pre_tip"), "bench_p": {}, "bench_margin": {}, "bench_total": {}}
        snaps = (rec.get("market") or {}).get(source) or {}
        for b in BENCH:
            s = snaps.get(b)
            if s and s.get("p_home") is not None:
                r["bench_p"][b] = float(s["p_home"])
                if s.get("spread_home") is not None:
                    r["bench_margin"][b] = -float(s["spread_home"])
                if s.get("total") is not None:
                    r["bench_total"][b] = float(s["total"])
        cv = rec.get("cover_at_market_line")
        if source == "sportsbook" and cv:
            r["cover_row"] = cv[0]
        rows.append(r)
    return rows


def report(records: list[dict], include_private: bool = False) -> dict:
    scored = [r for r in records if r.get("outcome")]
    out = {"contract": CONTRACT, "population": {
        "frozen_forecasts": len(records), "with_outcome": len(scored), "awaiting_outcome": len(records) - len(scored),
        "rule": "newest pre-tip run received at or before tip (published forecast); first pre-tip run reported as first_forecast",
        "classification": _count(records, "classification"), "release": _count(records, "release_id"),
        "n_runs_pre_tip": _count(records, "n_runs_pre_tip")}}
    n = len(scored)
    out["status"] = "no_data" if n == 0 else ("exploratory" if n < MIN_VERDICT else "evaluable")
    out["status_note"] = (f"{n} scored games; verdicts require >= {MIN_VERDICT} paired games; below that all numbers are descriptive."
                          if n < MIN_VERDICT else f"{n} scored games.")
    sources = ["sportsbook", "kalshi"]
    base = build_rows(records, "sportsbook")
    if base:
        p = np.array([r["p_home"] for r in base]); y = np.array([r["y"] for r in base])  # noqa: E702
        out["machine"] = {**forecaster_block(p, y), "calibration": calibration(p, y)}
        fr = [r for r in base if r["first_p_home"] is not None]
        fp = np.array([r["first_p_home"] for r in fr]); fy = np.array([r["y"] for r in fr])  # noqa: E702
        out["first_forecast"] = forecaster_block(fp, fy) | {"note": "first pre-tip run; difference to `machine` = effect of lineup reruns"}
        out["margin_total_vs_actual"] = {"margin": _err(np.array([r["mean_margin"] - r["act_margin"] for r in base if r["mean_margin"] is not None])),
                                         "total": _err(np.array([r["mean_total"] - r["act_total"] for r in base if r["mean_total"] is not None]))}
        out["by_month"] = _by_month(base)
    out["markets"] = {}
    for s in sources:
        rows = build_rows(records, s)
        blk = {"games_with_any_snapshot": sum(1 for r in rows if r["bench_p"])}
        for b in BENCH:
            blk[b] = {"comparison": compare(rows, b), **margin_total(rows, b)}
        if s == "sportsbook":
            blk["cover_at_forecast_line"] = cover(rows)
        blk["quality"] = market_quality(records, s)
        pm = [(r["bench_p"]["closing"], r["y"], r["date_et"]) for r in rows if "closing" in r["bench_p"]]
        if pm:
            pp, yy = np.array([x[0] for x in pm]), np.array([x[1] for x in pm])
            blk["market_calibration_closing"] = {"n": len(pm), **forecaster_block(pp, yy), "calibration": calibration(pp, yy)}
        out["markets"][s] = blk
    if not any(v["games_with_any_snapshot"] for v in out["markets"].values()):
        out["markets_note"] = "no market snapshot attached to any scored game: comparisons are unavailable, not zero"
    return out


def market_quality(records: list[dict], source: str) -> dict:
    """Freshness and missing-quote counts for one market source over the scored games (spec: freshness and missing quotes shown beside every comparison)."""
    n = len(records)
    snaps = [((r.get("market") or {}).get(source) or {}) for r in records if r.get("outcome")]
    ns = len(snaps)
    miss = lambda k: sum(1 for x in snaps if not x.get(k))  # noqa: E731
    age_f = [x["at_forecast"]["minutes_before_cutoff"] for x in snaps if x.get("at_forecast") and x["at_forecast"].get("minutes_before_cutoff") is not None]
    age_c = [x["closing"]["minutes_before_tip"] for x in snaps if x.get("closing") and x["closing"].get("minutes_before_tip") is not None]
    q = lambda xs, p: float(np.quantile(xs, p)) if xs else None  # noqa: E731
    return {"scored_games": ns, "with_any_capture": sum(1 for x in snaps if x.get("n_captures")), "missing_opening": miss("opening"), "missing_at_forecast": miss("at_forecast"),
            "missing_closing": miss("closing"), "closing_unavailable_reasons": {k: sum(1 for x in snaps if x.get("close_unavailable") == k) for k in sorted({x.get("close_unavailable") for x in snaps if x.get("close_unavailable")})},
            "at_forecast_age_min": {"n": len(age_f), "median": q(age_f, 0.5), "p90": q(age_f, 0.9)}, "closing_age_min": {"n": len(age_c), "median": q(age_c, 0.5), "p90": q(age_c, 0.9)},
            "opening_known_at_cutoff": sum(1 for x in snaps if (x.get("opening") or {}).get("known_at_cutoff"))}


def _count(records, key):
    c: dict = {}
    for r in records:
        c[str(r.get(key))] = c.get(str(r.get(key)), 0) + 1
    return c


def _by_month(rows):
    g: dict = {}
    for r in rows:
        g.setdefault(r["date_et"][:7], []).append(r)
    return [{"month": m, **forecaster_block([x["p_home"] for x in v], [x["y"] for x in v])} for m, v in sorted(g.items())]


def model_vs_model(per_model_records: dict[str, list[dict]]) -> dict:
    """Paired Brier difference between every two models on the games both forecast (a - b; negative = a better)."""
    rows = {m: {r["gid"]: r for r in build_rows(recs, "sportsbook")} for m, recs in per_model_records.items()}
    out = {}
    ms = sorted(rows)
    for i, a in enumerate(ms):
        for b in ms[i + 1:]:
            g = sorted(set(rows[a]) & set(rows[b]))
            if not g:
                out[f"{a}_vs_{b}"] = {"n_paired": 0, "verdict": "insufficient_sample"}
                continue
            pa = np.array([rows[a][x]["p_home"] for x in g]); pb = np.array([rows[b][x]["p_home"] for x in g]); y = np.array([rows[a][x]["y"] for x in g])  # noqa: E702
            ci = _cluster_ci(brier(pa, y) - brier(pb, y), [rows[a][x]["date_et"] for x in g])
            out[f"{a}_vs_{b}"] = {"n_paired": len(g), "diff_brier": ci, "verdict": _verdict(ci, len(g)),
                                  "note": "models may share inputs; this is NOT an independent-vote test (V1 spec: no double counting)"}
    return out


LIVE_TARGETS = (0.25, 0.5, 0.75, 0.9)          # fraction of the 2400 s of regulation elapsed
KALSHI_MATCH_S = 120                            # a Kalshi snapshot counts for a live forecast if captured within 120 s before it


def _elapsed(rec: dict) -> float | None:
    st = rec.get("obs_state") or {}
    if st.get("period") is None or st.get("clock_s") is None:
        return None
    per, clk = int(st["period"]), float(st["clock_s"])
    return (per - 1) * 1200 + (1200 - clk) if per <= 2 else 2400.0 + (per - 3) * 300 + (300 - clk)


def live_report(live_records: list[dict], outcomes: dict[str, dict], market_rows: list[dict]) -> dict:
    """Per pairing (M x L) and game-time checkpoint: first live forecast at or after each fraction of regulation, vs the outcome
    and vs the Kalshi snapshot captured within KALSHI_MATCH_S before the forecast's receipt time. Sample sizes everywhere."""
    by_pair: dict = {}
    for r in live_records:
        by_pair.setdefault(r["pairing"], {}).setdefault(r["gid"], []).append(r)
    kal: dict = {}
    for m in market_rows:
        if m["source"] == "kalshi":
            kal.setdefault(m["gid"], []).append(m)
    out = {}
    for pair, games in sorted(by_pair.items()):
        blk = {"n_games": len(games), "checkpoints": {}}
        for tf in LIVE_TARGETS:
            P, Y, K, D = [], [], [], []
            for gid, recs in games.items():
                o = outcomes.get(gid)
                if not o or o["home_score"] == o["away_score"]:
                    continue
                recs = sorted((x for x in recs if _elapsed(x) is not None), key=lambda x: x["received_ns"])
                pick = next((x for x in recs if _elapsed(x) >= tf * 2400), None)
                if pick is None:
                    continue
                y = 1.0 if o["home_score"] > o["away_score"] else 0.0
                P.append(pick["p_home"]); Y.append(y); D.append(str(gid))
                ks = [k for k in kal.get(gid, []) if 0 <= pick["received_ns"] - k["captured_at_ns"] <= KALSHI_MATCH_S * 1e9]
                K.append(ks[-1]["p_home"] if ks else None)
            cp = {"n": len(P)}
            if P:
                p, y = np.array(P), np.array(Y)
                cp.update(forecaster_block(p, y))
                pk = [(a, b, c, d) for a, b, c, d in zip(P, K, Y, D) if b is not None]
                if pk:
                    a_, b_, y_, d_ = (np.array([x[i] for x in pk]) for i in range(4))
                    ci = _cluster_ci(brier(a_, y_) - brier(b_, y_), list(d_))        # games are the clusters here
                    cp["vs_kalshi"] = {"n_paired": len(pk), "machine_brier": float(brier(a_, y_).mean()), "kalshi_brier": float(brier(b_, y_).mean()),
                                       "diff_brier": ci, "verdict": _verdict(ci, len(pk))}
                else:
                    cp["vs_kalshi"] = {"n_paired": 0, "verdict": "insufficient_sample", "note": "no Kalshi snapshot within 120 s of these forecasts"}
            blk["checkpoints"][f"{int(tf * 100)}%"] = cp
        out[pair] = blk
    return out


def evaluate(shadow, include_private: bool = False, live=None) -> dict:
    rep = report(shadow.records(), include_private)
    rep["integrity"] = shadow.integrity
    rep["shadow"] = shadow.status()
    recs = shadow.model_records()
    per: dict = {}
    for r in recs:
        per.setdefault(r["model_id"], []).append(r)
    rep["models"] = {m: report(rs) for m, rs in sorted(per.items())}
    rep["model_vs_model"] = model_vs_model(per)
    rep["live"] = live_report(live.records(), shadow.outcomes(), shadow.market) if live is not None else {}
    return rep
