"""Walk-forward training across seasons and within a season, with nested chronological validation.

run(seasons, step_days): for each season in order, for cutoffs c_0 < c_1 < ... (every step_days from the first game
+ warmup), fit a cutoff bundle on games before c_k (prior = the previous season's full bundle, itself eligible), score
the games in [c_k, c_{k+1}) that the bundle has never seen, and record per-step metrics. The holdout used INSIDE
each fit (for prior strength / serve levels / hp) is the last 20% of the pre-cutoff games, never the evaluation window,
so hyperparameters are not chosen on the games they are scored on (nested chronological validation).
Season weighting: the prior strength chosen per fit is the learned amount of transfer from the previous season.
Results persist under STATE/walkforward/<season>.json (resumable per cutoff).
"""
from __future__ import annotations

import datetime as dt
import json

import numpy as np

from .. import config
from ..metrics.scope import Scope
from ..models import data as D
from ..models import service as S
from ..models.selection import _shot_ctx
from ..store import db

OUT = config.STATE / "walkforward"


def _ll(p):
    return -np.log(np.clip(p, 1e-9, 1))


def score_window(b: dict, scope: Scope, d0: str, d1: str) -> dict:
    shots = [s for s in D.shots(scope) if d0 <= str(s["date"]) < d1]
    poss = [p for p in D.possessions(scope) if d0 <= str(p["date"]) < d1]
    out = {"window": [d0, d1], "games": len({s["gid"] for s in shots}), "shots": len(shots), "poss": len(poss)}
    if shots:
        y = np.array([1.0 if s["made"] else 0.0 for s in shots])
        p = b["make"].predict(shots, b["defense"], b["baselines"], b["fatigue"], "serve")
        out["make_ll"] = float(_ll(np.where(y > 0, p, 1 - p)).mean())
        out["make_ll_league"] = float(_ll(np.where(y > 0, b["make"].league_fg, 1 - b["make"].league_fg)).mean())
        zs = np.array([D.ZIDX[s["zone"]] for s in shots])
        P = np.array([b["selection"].probs(s["pid"], _shot_ctx(s, b["baselines"], b["defense"])) for s in shots])
        out["zone_ll"] = float(_ll(P[np.arange(len(zs)), zs]).mean())
        out["zone_ll_league"] = float(_ll(b["selection"].league[zs]).mean())
    if poss:
        X, pids5, yy = b["usage"]._build(poss, b["baselines"], b["defense"])
        if len(yy):
            P = b["usage"].predict_rows(pids5, X)
            out["usage_ll"] = float(_ll(P[np.arange(len(yy)), yy]).mean())
            out["usage_ll_uniform"] = float(-np.log(0.2))
    return out


def run(season: str, stype: str = "regular", step_days: int = 30, warmup_days: int = 30, max_steps: int | None = None, progress=None) -> dict:
    say = progress or (lambda *_: None)
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{season}_{stype}.json"
    try:
        res = json.loads(path.read_text())
    except (OSError, ValueError):
        res = {"season": season, "stype": stype, "step_days": step_days, "steps": []}
    scope = Scope(season=season, stype=stype)
    gw, gp = scope.game_where("g")
    r = db.q(f"SELECT min(date) d0, max(date) d1 FROM games g WHERE {gw}", gp)[0]
    if not r["d0"]:
        return res
    d0, d1 = r["d0"], r["d1"]
    cut = d0 + dt.timedelta(days=warmup_days)
    done = {s["cutoff"] for s in res["steps"]}
    n = 0
    while cut <= d1:
        nxt = min(cut + dt.timedelta(days=step_days), d1 + dt.timedelta(days=1))
        cs = cut.isoformat()
        if cs not in done:
            say(f"{season} cutoff {cs}")
            sc = Scope(season=season, stype=stype, as_of=dt.datetime.combine(cut, dt.time(0, 0), tzinfo=dt.timezone.utc))
            try:
                meta = S.fit(sc, publish=True)
                b = S.load(sc, bundle_id=meta["bundle_id"])
                step = {"cutoff": cs, "bundle_id": meta["bundle_id"], "train_through": meta["train_through"], "train_games": meta["lineage"]["games"]["n"], "prior": meta["lineage"]["prior_bundle"],
                        "prior_strength": meta["prior_strength"], "serve_levels": meta["serve_levels"], "seconds": meta["seconds"], **score_window(b, scope, cs, nxt.isoformat())}
            except ValueError as e:   # not enough data: cold-start baseline window
                step = {"cutoff": cs, "bundle_id": None, "cold_start": str(e), **score_window_cold(scope, cs, nxt.isoformat())}
            res["steps"].append(step)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(res, indent=1, default=str))
            tmp.replace(path)
            n += 1
            if max_steps and n >= max_steps:
                break
        cut = nxt
    res["summary"] = summarize(res)
    path.write_text(json.dumps(res, indent=1, default=str))
    return res


def score_window_cold(scope: Scope, d0: str, d1: str) -> dict:
    """Cold start (not enough pre-cutoff data): the labelled baseline is league rates from the pre-cutoff games only."""
    shots = [s for s in D.shots(scope) if d0 <= str(s["date"]) < d1]
    pre = [s for s in D.shots(scope) if str(s["date"]) < d0]
    lg = float(np.mean([1.0 if s["made"] else 0.0 for s in pre])) if pre else 0.46
    y = np.array([1.0 if s["made"] else 0.0 for s in shots]) if shots else np.array([])
    return {"window": [d0, d1], "games": len({s["gid"] for s in shots}), "shots": len(shots), "make_ll": None, "make_ll_league": float(_ll(np.where(y > 0, lg, 1 - lg)).mean()) if len(y) else None, "baseline": "league rate from pre-cutoff games"}


def summarize(res: dict) -> dict:
    steps = [s for s in res["steps"] if s.get("make_ll") is not None]
    if not steps:
        return {"n_steps": 0}
    w = np.array([s["shots"] for s in steps], float)
    def wm(k):
        v = np.array([s.get(k) if s.get(k) is not None else np.nan for s in steps], float)
        m = ~np.isnan(v)
        return float(np.average(v[m], weights=w[m])) if m.any() else None
    return {"n_steps": len(steps), "make_ll": wm("make_ll"), "make_ll_league": wm("make_ll_league"), "zone_ll": wm("zone_ll"), "zone_ll_league": wm("zone_ll_league"),
            "usage_ll": wm("usage_ll"), "usage_ll_uniform": wm("usage_ll_uniform"), "prior_strengths": [s.get("prior_strength") for s in steps]}


def results() -> list[dict]:
    out = []
    if OUT.exists():
        for p in sorted(OUT.glob("*.json")):
            try:
                r = json.loads(p.read_text())
                out.append({"season": r["season"], "stype": r["stype"], "n_steps": len(r["steps"]), "summary": r.get("summary") or summarize(r), "steps": [{k: v for k, v in s.items() if k != "serve_levels"} for s in r["steps"]]})
            except ValueError:
                pass
    return out
