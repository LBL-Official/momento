"""Summarise a replay_rows.json: validity, coverage, runtime, deadline, and DESCRIPTIVE scores (log loss / Brier vs the pregame M1 probability).

The cell status is mechanics only: VALIDATED_MECHANICS (>= 90 % of decisions served OK, every forecast on time), DEGRADED (served, but the method
declares a limitation on its own output), NOT_RUNNABLE (mostly unavailable). Scores are paired differences with a game-clustered bootstrap; on a sample
this small and this early in the season they are not evidence of skill and are never used to rank methods for deployment.
    python -m lcommon.analyze <replay_rows.json> <out.json>
"""
from __future__ import annotations
import json, sys, collections
import numpy as np

BUCKETS = [("tip", lambda r: r["trigger"] == "TIP"), ("1H_tv", lambda r: r["trigger"] == "MEDIA_TIMEOUT" and r["elapsed_s"] < 1200),
           ("halftime", lambda r: r["trigger"] == "HALFTIME"), ("2H_tv_early", lambda r: r["trigger"] == "MEDIA_TIMEOUT" and 1200 <= r["elapsed_s"] < 1800),
           ("2H_tv_late", lambda r: r["trigger"] == "MEDIA_TIMEOUT" and r["elapsed_s"] >= 1800)]
EPS = 1e-4


def ll(p, y):
    p = np.clip(p, EPS, 1 - EPS)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def boot(delta, games, reps=400, seed=7):
    rng = np.random.default_rng(seed)
    ug = np.unique(games)
    per = {g: delta[games == g] for g in ug}
    m = []
    for _ in range(reps):
        pick = rng.choice(ug, len(ug))
        v = np.concatenate([per[g] for g in pick])
        m.append(v.mean())
    return float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def scores(rs):
    p = np.array([r["p_home"] for r in rs], float)
    y = np.array([r["y_home"] for r in rs], float)
    b = np.array([r["p_pregame"] for r in rs], float)
    games = np.array([r["game_id"] for r in rs])
    d = ll(p, y) - ll(b, y)
    lo, hi = boot(d, games) if len(set(games)) > 2 else (None, None)
    return {"n": len(rs), "n_games": int(len(set(games))), "logloss": float(ll(p, y).mean()), "logloss_pregame": float(ll(b, y).mean()), "brier": float(((p - y) ** 2).mean()),
            "brier_pregame": float(((b - y) ** 2).mean()), "dlogloss_vs_pregame": float(d.mean()), "dlogloss_ci95": [lo, hi]}


def main(src, dst):
    rows = [r for r in json.load(open(src)) if "method" in r]
    errs = [r for r in json.load(open(src)) if "error" in r]
    by = collections.defaultdict(list)
    for r in rows:
        by[r["method"]].append(r)
    out = {"schema": "ncaab-live-replay-summary/1", "n_rows": len(rows), "n_games": len({r["game_id"] for r in rows}), "contract_errors": len(errs), "methods": {}, "cells": {}}
    for m, rs in sorted(by.items()):
        served = [r for r in rs if r["status"] in ("OK", "DEGRADED") and r["p_home"] is not None]
        st = collections.Counter(r["status"] for r in rs)
        fl = collections.Counter(f for r in served for f in r["flags"])
        rt = np.array([r["runtime_s"] for r in rs])
        o = {"n_decisions": len(rs), "status": dict(st), "unavailable_reasons": dict(collections.Counter(r["err"] for r in rs if r["err"])), "flags": dict(fl.most_common(8)),
             "runtime_s": {"p50": float(np.percentile(rt, 50)), "p95": float(np.percentile(rt, 95)), "max": float(rt.max())}, "on_time_rate": float(np.mean([bool(r["on_time"]) for r in rs]))}
        if served:
            o["scores_all"] = scores(served)
            o["scores_by_bucket"] = {n: scores([r for r in served if f(r)]) for n, f in BUCKETS if any(f(r) for r in served)}
            o["pregame_vs_actual_note"] = "pregame p is the M1 probability; negative dlogloss = the live forecast beat it on this sample"
        out["methods"][m] = o
    if "L5" in by:
        q = [r for r in by["L5"] if r["n_quotes"] > 0 and r["status"] == "OK" and r["p_home"] is not None]
        l3 = {(r["game_id"], r["seq"]): r for r in by.get("L3", [])}
        pair = [(r, l3[(r["game_id"], r["seq"])]) for r in q if (r["game_id"], r["seq"]) in l3 and l3[(r["game_id"], r["seq"])]["p_home"] is not None]
        used = [(a, b) for a, b in pair if a["channel"] == "market_informed"]
        if used:
            y = np.array([a["y_home"] for a, _ in used]); p5 = np.array([a["p_home"] for a, _ in used]); p3 = np.array([b["p_home"] for _, b in used])
            d = ll(p5, y) - ll(p3, y)
            out["l5_vs_support"] = {"n": len(used), "n_games": len({a["game_id"] for a, _ in used}), "dlogloss_L5_minus_L3": float(d.mean()),
                                    "ci95": list(boot(d, np.array([a["game_id"] for a, _ in used])))}
        out["l5_coverage"] = {"decisions": len(by["L5"]), "with_quotes": len(q), "market_informed": len(used)}
    for m, o in out["methods"].items():
        tot = o["n_decisions"]
        ok = o["status"].get("OK", 0)
        deg = o["status"].get("DEGRADED", 0)
        un = o["status"].get("UNAVAILABLE", 0)
        lid = m.split("_")[0] if m.startswith("L") and "_" not in m[:3] else m
        cell = f"M1x{m}"                                                      # L8 variants first get their own cell name, merged below
        if un / tot > 0.5:
            s, why = "NOT_RUNNABLE", f"{un}/{tot} decisions unavailable: {o['unavailable_reasons']}"
        elif deg / tot > 0.5 or o["flags"].get("PRIOR_ONLY") and False:
            s, why = "DEGRADED", f"{deg}/{tot} decisions DEGRADED by declaration; flags {list(o['flags'])[:4]}"
        elif (ok + deg) / tot >= 0.9 and o["on_time_rate"] == 1.0:
            s, why = "VALIDATED_MECHANICS", f"{ok + deg}/{tot} served, all on time; mechanics only"
        else:
            s, why = "DEGRADED", f"served {ok + deg}/{tot}, on_time {o['on_time_rate']:.2f}"
        out["cells"][cell] = {"status": s, "reason": why, "evidence": {"decisions": tot, "games": o.get("scores_all", {}).get("n_games"), "runtime_p95_s": o["runtime_s"]["p95"]}}
    v = {k: out["cells"].pop(k) for k in list(out["cells"]) if k.startswith("M1xL8_")}
    if v:
        head = v.get("M1xL8_LEARNED_STATE_ONLY") or next(iter(v.values()))
        out["cells"]["M1xL8"] = {**head, "variants": {k.split("x", 1)[1]: {"status": x["status"], "reason": x["reason"]} for k, x in v.items()}}
    json.dump(out, open(dst, "w"), indent=1, sort_keys=True)
    print(json.dumps({k: (v if k != "methods" else {m: {x: o[x] for x in ("n_decisions", "status", "runtime_s", "on_time_rate")} for m, o in v.items()}) for k, v in out.items() if k != "cells"}, indent=1)[:3000])
    for k, v in out["cells"].items():
        print(k, v["status"], v["reason"])


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
