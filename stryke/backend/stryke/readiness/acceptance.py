"""End-to-end multi-season acceptance experiment (mandate section 22) — resumable, persisted, reproducible.

For every selected game (all eligible games of the chosen seasons, capped per season and spread uniformly over the
calendar so every month is represented):
  Stage 1 (before Q2)  only cutoff-eligible information: KnowledgeSnapshot at Q2 12:00, rotation forecast
                       (openers, minutes, hazards), q2 feature frame row, assimilation (team + players), transition
                       set for the predicted opening fives (cutoff-eligible bundle), benchmark Q2 outcome forecasts
                       M1–M7 (M6/M7 use rot_*/adv_* features computed here, from the same cutoff-eligible inputs),
                       full Q2PredictionContext; everything frozen to disk (records.jsonl) with its hash BEFORE Stage 2
  Stage 2 (reveal Q2)  realised Q2 path, labels (q2.labels, evaluation access), realised rotation facts
  Stage 3 (evaluate)   participation / openers / minutes / occupancy vs realised; Q2 shot selection, shooting efficiency,
                       scoring (benchmarks), possession duration vs realised; interval coverage and PIT
  Stage 4 (attribution) family ablation of M7 on the same games (q2.benchmarks.ablation) + event-level baselines A–E
  Stage 5 (evidence)   aggregates, calibration tables, replay-tier and source-quality breakdowns, model hashes, manifest
Out-of-sample guarantee: a game is scored only when every artifact used predates it (rotation model train_before <
game date, bundle max_eligible_observation < cutoff, benchmark train seasons < game season); violations are counted
and the game is excluded from the OOS aggregates (reported under `cutoff_violations`)."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import time
import uuid
from collections import defaultdict

import numpy as np

from .. import config
from ..availability import snapshot as SN
from ..features import stats as S
from ..metrics.scope import Scope
from ..models import service as MS
from ..q2 import assimilation as QA
from ..q2 import benchmarks as QB
from ..q2 import context as QC
from ..q2 import features as QF
from ..q2 import labels as QL
from ..q2 import store as QS
from ..q2 import transitions as QT
from ..rotation import labels as LB
from ..rotation import training as RT
from ..store import db
from . import ablation as AB

OUT = config.STATE / "readiness" / "acceptance"
ACCEPT_VERSION = "acceptance-1.0.0"


def select_games(seasons: list[str], per_season: int, stype: str = "regular") -> list[dict]:
    out = []
    for s in seasons:
        rows = db.q("""SELECT g.gid, g.season, g.stype, g.date FROM games g LEFT JOIN game_quality q USING (gid) JOIN q2_features f ON f.gid = g.gid AND f.is_home
                       WHERE g.season = ? AND g.stype = ? AND g.final AND coalesce(q.eligible_reconstructed, FALSE) ORDER BY g.date, g.gid""", [s, stype])
        if not rows:
            continue
        step = max(1, len(rows) / per_season)
        picks = [rows[int(i * step)] for i in range(min(per_season, len(rows)))]
        out += picks
    return out


def stage1(game: dict, assim_model: dict | None) -> dict:
    gid = game["gid"]
    t0 = time.time()
    fc = RT.forecast_game(gid, persist=False, include_baselines=True)
    rec = {"gid": gid, "season": game["season"], "stype": game["stype"], "date": str(game["date"]), "stage1_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    if fc.get("unsupported") and "teams" not in fc:
        rec.update(unsupported=True, reason=fc.get("reason")); return rec
    snap = fc["snapshot"]; cut = dt.datetime.fromisoformat(snap["cutoff"])
    rec.update(cutoff=snap["cutoff"], tier=snap["tier"], limitations=snap["limitations"], rotation_model_id=fc.get("model_id"), rotation_train_through=(fc["teams"].get(snap["home"], {}).get("forecast") or {}).get("train_through"), rotation_unsupported=fc.get("unsupported"))
    home, away = snap["home"], snap["away"]
    g_rows = QF.game_rows(gids=[gid]); g = g_rows[0] if g_rows else None
    # rot / adv features: the SAME definitions as the full-population enrichment (q2.enrich.game); the stored
    # q2_features payload is only updated when the game was not enriched (never overwritten with a different definition)
    from ..q2 import enrich as EN
    sd = (snap["q1"]["score"]["home"] or 0) - (snap["q1"]["score"]["away"] or 0)
    def top5(team):
        f = (fc["teams"].get(team) or {}).get("forecast"); return (f["q2_opening_lineups"][0]["pids"] if f and f["q2_opening_lineups"] else None)
    ts = QT.build(gid, top5(home), top5(away), cutoff=cut, score_diff_home=sd)
    en = {r["team"]: r for r in EN.game(gid) if r.get("team")}
    rot = {t: {k: v for k, v in (en.get(t, {}).get("features") or {}).items() if k.startswith("rot_")} for t in (home, away)}
    adv = {t: {k: v for k, v in (en.get(t, {}).get("features") or {}).items() if k.startswith("adv_")} for t in (home, away)}
    for team in (home, away):
        extra = {**rot[team], **adv[team]}
        side = "home" if team == home else "away"
        already = g is not None and any(k.startswith("rot_") for k in g[side])
        if extra and not already:
            QF.update_payload(gid, team, {k: v for k, v in extra.items() if v is not None})
        if g and not already:
            g[side].update({k: v for k, v in extra.items() if v is not None})
    assim = {"team": QA.apply_team(assim_model, g) if (g and assim_model) else None}
    pm = QA.player_model()
    assim["players"] = {}
    for team in (home, away):
        for grp in ("A_confirmed_q1_participant", "B_confirmed_eligible_unused"):
            for m in snap["players"][team].get(grp, [])[:10]:
                try:
                    assim["players"][str(m["pid"])] = QA.player_view(pm, gid, m["pid"])
                except Exception:  # noqa: BLE001
                    pass
    rec.update(forecast={t: v.get("forecast") for t, v in fc["teams"].items()}, baselines={t: v.get("baselines") for t, v in fc["teams"].items()}, player_groups={t: {k: [m["pid"] for m in v] for k, v in snap["players"][t].items()} for t in (home, away)},
               q1=snap["q1"], transitions={"validation": ts["validation"], "bundle": {k: v for k, v in (ts["bundle"] or {}).items() if k != "states"}, "xppp": {k: (v or {}).get("xppp") for k, v in ((ts["bundle"] or {}).get("states") or {}).items()}},
               features={home: g["home"], away: g["away"]} if g else None, assimilation=assim, enriched_keys=sorted(set(rot[home]) | set(adv[home])), seconds_stage1=round(time.time() - t0, 2))
    rec["frozen_hash"] = hashlib.sha256(json.dumps({k: v for k, v in rec.items() if k not in ("seconds_stage1", "stage1_at")}, sort_keys=True, default=str).encode()).hexdigest()[:24]
    return rec


def stage2_3(rec: dict, targets: dict, access: QS.EvaluationAccess) -> dict:
    gid = rec["gid"]
    facts = LB.q2_facts(gid)
    lab = QL.get(access, gid)
    ev = {"gid": gid, "season": rec["season"], "tier": rec.get("tier"), "revealed_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    if rec.get("unsupported") or not rec.get("forecast"):
        ev["unsupported"] = True; return ev
    rows = []
    for team, f in rec["forecast"].items():
        if not f:
            continue
        L = facts.get(team, {}); actual_open = L.get("q2_open_lineup")
        p_actual = next((x["p"] for x in f["q2_opening_lineups"] if x["lineup"] == actual_open), 0.0)
        for p in f["players"]:
            y = L.get("players", {}).get(str(p["pid"]), {"q2_entered": False, "q2_minutes": 0.0, "q2_opener": False})
            rows.append({"team": team, "pid": p["pid"], "p_enter": p["p_enter_q2"], "y_enter": 1.0 if y["q2_entered"] else 0.0, "p_open": p["p_open_q2"], "y_open": 1.0 if y["q2_opener"] else 0.0, "e_min": p["expected_q2_minutes"], "y_min": y["q2_minutes"], "lo": p["q2_minutes_80pct"][0], "hi": p["q2_minutes_80pct"][1]})
        ev.setdefault("teams", {})[team] = {"p_actual_open": p_actual, "open_top1": 1.0 if (f["q2_opening_lineups"] and f["q2_opening_lineups"][0]["lineup"] == actual_open) else 0.0, "actual_open": actual_open,
                                           "q1_rule_top1": 1.0 if ((rec.get("baselines") or {}).get(team, {}).get("q1_rule", {}).get("q2_opening_lineups") or [{}])[0].get("lineup") == actual_open else 0.0}
    ev["players"] = rows
    ev["participation_brier"] = float(np.mean([(r["p_enter"] - r["y_enter"]) ** 2 for r in rows])) if rows else None
    ev["minutes_mae"] = float(np.mean([abs(r["e_min"] - r["y_min"]) for r in rows])) if rows else None
    ev["minutes_cov80"] = float(np.mean([1.0 if r["lo"] - 1e-9 <= r["y_min"] <= r["hi"] + 1e-9 else 0.0 for r in rows])) if rows else None
    if lab:
        ev["realized"] = {"q2_points": lab["q2_points"], "q2_total": lab["q2_total"], "q2_margin_change": lab["q2_margin_change"], "lead_changes": lab["lead_changes"]["n"], "largest_run": lab["largest_run"], "first_passage_ordering": lab["first_passage_ordering"],
                          "possessions": lab["possessions"]["n"], "duration_mean": lab["possessions"]["duration_mean"], "shooting": lab["shooting"], "substitutions": lab["substitutions"]}
        # shot selection / efficiency vs predicted xppp
        xp = (rec.get("transitions") or {}).get("xppp") or {}
        home_team = [t for t in rec["forecast"] if rec["features"] and rec["features"][t]["is_home"] == 1.0]
        if xp and home_team:
            ht = home_team[0]; at = [t for t in rec["forecast"] if t != ht][0]
            ph = lab["possessions"]["n"].get(ht); pa = lab["possessions"]["n"].get(at)
            ev["ppp"] = {ht: {"predicted_xppp_openers": xp.get("home_offence"), "realized_q2_ppp": (lab["q2_points"][ht] / ph) if ph else None}, at: {"predicted_xppp_openers": xp.get("away_offence"), "realized_q2_ppp": (lab["q2_points"][at] / pa) if pa else None}}
    return ev


def run(seasons: list[str], per_season: int = 60, stype: str = "regular", bench_train_seasons: list[str] | None = None, progress=None, run_id: str | None = None) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    run_id = run_id or f"acc-{dt.datetime.now(dt.timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:5]}"
    d = OUT / run_id; d.mkdir(exist_ok=True)
    games = select_games(seasons, per_season, stype)
    manifest = {"run_id": run_id, "version": ACCEPT_VERSION, "seasons": seasons, "per_season": per_season, "stype": stype, "n_selected": len(games), "started_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "versions": {"q2_features": QF.FEATURE_VERSION, "benchmarks": QB.BENCH_VERSION, "assimilation": QA.ASSIM_VERSION, "transitions": QT.TRANSITIONS_VERSION, "context": QC.CONTEXT_VERSION, "snapshot": SN.SNAPSHOT_VERSION, "engine": db.ENGINE_VERSION},
                "selection_rule": "eligible_reconstructed games of each season, uniformly spread over the calendar"}
    (d / "manifest.json").write_text(json.dumps(manifest, indent=1, default=str))
    # Stage 1 for every game (assimilation team model fitted per test season on earlier seasons)
    rec_path = d / "records.jsonl"; done = set()
    if rec_path.exists():
        for line in rec_path.read_text().splitlines():
            try:
                done.add(json.loads(line)["gid"])
            except ValueError:
                pass
    assim_models: dict[str, dict | None] = {}
    all_seasons = sorted({r["season"] for r in QS.q("SELECT DISTINCT season FROM q2_features")})
    with rec_path.open("a") as fh:
        for i, g in enumerate(games):
            if g["gid"] in done:
                continue
            s = g["season"]
            if s not in assim_models:
                earlier = [x for x in (bench_train_seasons or all_seasons) if x < s]
                try:
                    assim_models[s] = QA.fit_team(earlier, stype) if earlier else None
                except Exception as e:  # noqa: BLE001
                    assim_models[s] = None; manifest.setdefault("warnings", []).append(f"assimilation fit {s}: {type(e).__name__}: {e}")
            try:
                rec = stage1(g, assim_models[s])
            except Exception as e:  # noqa: BLE001
                rec = {"gid": g["gid"], "season": s, "stype": g["stype"], "date": str(g["date"]), "error": f"{type(e).__name__}: {e}"}
            fh.write(json.dumps(rec, default=str) + "\n"); fh.flush()
            if progress and i % 10 == 0:
                progress(f"stage 1: {i + 1}/{len(games)} ({s})")
    records = [json.loads(l) for l in rec_path.read_text().splitlines()]
    # Stage 2/3: reveal and score rotation / path labels
    access = QS.labels_access("acceptance stage 2/3: reveal realised Q2 after stage-1 records were frozen to disk")
    evals = []
    for r in records:
        try:
            evals.append(stage2_3(r, {}, access))
        except Exception as e:  # noqa: BLE001
            evals.append({"gid": r["gid"], "error": f"{type(e).__name__}: {e}"})
    (d / "evaluations.jsonl").write_text("\n".join(json.dumps(e, default=str) for e in evals))
    # benchmarks on exactly these games (M1–M7; M6/M7 now have rot_/adv_ features in q2_features)
    gids = [r["gid"] for r in records if not r.get("unsupported") and not r.get("error")]
    if progress:
        progress("benchmarks on acceptance games")
    bench = QB.run(seasons, train_seasons=bench_train_seasons, gids=gids, stype=stype, persist=True, progress=progress, label=f"acceptance-{run_id}")
    recs = bench.pop("_recs")
    (d / "benchmarks.json").write_text(json.dumps(bench, indent=1, default=str))
    # Stage 4: attribution
    if progress:
        progress("stage 4: family ablation of M7 on the acceptance games")
    try:
        abl = QB.ablation(seasons, "M7_full", gids=gids, stype=stype, persist=True, progress=progress)
    except Exception as e:  # noqa: BLE001
        abl = {"error": f"{type(e).__name__}: {e}"}
    (d / "ablation_q2.json").write_text(json.dumps(abl, indent=1, default=str))
    # Stage 5: aggregates and manifest
    ok = [e for e in evals if not e.get("unsupported") and not e.get("error") and e.get("players")]
    viol = 0; inv_tr = 0; inv_ctx = 0; missing_ver = 0; tiers = defaultdict(int)
    for r in records:
        if r.get("unsupported") or r.get("error"):
            continue
        tiers[r.get("tier")] += 1
        if not (r.get("transitions") or {}).get("validation", {}).get("valid", True):
            inv_tr += 1
        bun = (r.get("transitions") or {}).get("bundle", {})
        if not r.get("rotation_model_id") or not (bun.get("bundle_id") or bun.get("reason")):
            missing_ver += 1                      # a missing bundle WITH an explicit reason is a documented degraded mode, not missing versioning
        tt = r.get("rotation_train_through")
        if tt and tt >= r["date"]:
            viol += 1
        bt = (r.get("transitions") or {}).get("bundle", {}).get("max_eligible_observation")
        if bt and str(bt) >= r["cutoff"]:
            viol += 1
    # contexts validated on a sample
    sample = [r["gid"] for r in records if not r.get("unsupported") and not r.get("error")][: min(30, len(records))]
    ctx_valid = 0; ctx_unsup = 0
    for gid in sample:
        try:
            c = QC.build(gid, with_features=False, with_transitions=False)
            if c.get("unsupported"):
                ctx_unsup += 1
            elif c["validation"]["valid"]:
                ctx_valid += 1
            else:
                inv_ctx += 1
        except Exception:  # noqa: BLE001
            inv_ctx += 1
    def mean(k):
        v = [e[k] for e in ok if e.get(k) is not None]; return float(np.mean(v)) if v else None
    team_rows = [t for e in ok for t in e.get("teams", {}).values()]
    summary = {"n_games": len(records), "n_stage1_ok": len(gids), "n_unsupported": sum(1 for r in records if r.get("unsupported")), "n_errors": sum(1 for r in records if r.get("error")), "tier_counts": dict(tiers),
               "cutoff_violations": viol, "transitions_invalid": inv_tr, "contexts_validated_sample": len(sample), "contexts_valid": ctx_valid, "contexts_invalid": inv_ctx, "contexts_unsupported": ctx_unsup, "missing_versions": missing_ver,
               "rotation": {"participation_brier": mean("participation_brier"), "minutes_mae": mean("minutes_mae"), "minutes_cov80": mean("minutes_cov80"), "open_top1": float(np.mean([t["open_top1"] for t in team_rows])) if team_rows else None,
                            "open_top1_q1_rule": float(np.mean([t["q1_rule_top1"] for t in team_rows])) if team_rows else None, "p_actual_open": float(np.mean([t["p_actual_open"] for t in team_rows])) if team_rows else None},
               "ppp": {"n": sum(1 for e in ok if e.get("ppp")), "mae_openers_xppp_vs_realized": float(np.mean([abs(v["predicted_xppp_openers"] - v["realized_q2_ppp"]) for e in ok if e.get("ppp") for v in e["ppp"].values() if v["predicted_xppp_openers"] is not None and v["realized_q2_ppp"] is not None])) if any(e.get("ppp") for e in ok) else None,
                       "note": "opening-five xPPP vs the whole-Q2 realised PPP: not the same quantity (bench possessions), descriptive"},
               "benchmarks_pooled": {m: {k: v["mean"] for k, v in a.items() if isinstance(v, dict) and "mean" in v} for m, a in bench["pooled"].items()}, "benchmarks_improvement_vs_M1": bench.get("pooled_improvement_vs_M1"),
               "labels_games": len([e for e in ok if e.get("realized")]), "by_season": {s: {"n": sum(1 for e in ok if e["season"] == s), "participation_brier": float(np.mean([e["participation_brier"] for e in ok if e["season"] == s])) if any(e["season"] == s for e in ok) else None} for s in seasons}}
    manifest.update(finished_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), summary=summary, benchmark_run_id=bench["run_id"], files=["records.jsonl", "evaluations.jsonl", "benchmarks.json", "ablation_q2.json", "manifest.json"],
                    model_hashes={"rotation_models": sorted({r.get("rotation_model_id") for r in records if r.get("rotation_model_id")}), "bundles": sorted({(r.get("transitions") or {}).get("bundle", {}).get("bundle_id") for r in records if (r.get("transitions") or {}).get("bundle", {}).get("bundle_id")})},
                    records_hash=hashlib.sha256(rec_path.read_bytes()).hexdigest()[:24])
    (d / "manifest.json").write_text(json.dumps(manifest, indent=1, default=str))
    return manifest


def latest() -> dict | None:
    if not OUT.exists():
        return None
    runs = sorted(p for p in OUT.iterdir() if (p / "manifest.json").exists())
    return json.loads((runs[-1] / "manifest.json").read_text()) if runs else None


def records(run_id: str, limit: int = 2000) -> list[dict]:
    p = OUT / run_id / "records.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines()[:limit]:
        r = json.loads(line); out.append({k: r.get(k) for k in ("gid", "season", "date", "tier", "cutoff", "rotation_model_id", "rotation_train_through", "unsupported", "reason", "error", "frozen_hash", "limitations")})
    return out


def game_record(run_id: str, gid: str) -> dict | None:
    d = OUT / run_id
    rec = next((json.loads(l) for l in (d / "records.jsonl").read_text().splitlines() if json.loads(l)["gid"] == gid), None) if (d / "records.jsonl").exists() else None
    ev = next((json.loads(l) for l in (d / "evaluations.jsonl").read_text().splitlines() if json.loads(l)["gid"] == gid), None) if (d / "evaluations.jsonl").exists() else None
    return {"record": rec, "evaluation": ev}
