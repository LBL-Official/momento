"""Q2-opening-five investigation and the validated Q1-rule mixture (pre-MACHINE mandate section 13).

Question: why does the exact-five top-1 of the rotation model fall below the Q1-rule (the five on court at the Q1
buzzer) in some seasons while its proper scores are better? Measured, not presumed:
  continuity      share of team-games whose realised Q2-opening five equals the Q1-buzzer five (all eligible games;
                  a structural statistic of how teams use the quarter break)
  model mass      probability the model puts on the Q1-buzzer five; its rank; entropy of the opening distribution
  mixture         p_mix(L) = w·p_model(L) + (1−w)·1[L = Q1-buzzer five]; w is chosen by held-out log likelihood on
                  season S (games after the model's split date) and APPLIED to season S+1 (opener_mix.json), so the
                  reported season-S+1 gains are out of sample.
Unlisted fives keep their share of the model's remaining mass (p = remaining / (#distinct sampled − #listed + 1)),
never renormalised away."""
from __future__ import annotations

import datetime as dt
import json
import math
from collections import defaultdict

import numpy as np

from .. import config
from ..rotation import labels as LB
from ..rotation import training as RT
from ..rotation import features as RF
from ..availability import snapshot as SN
from ..store import db

OUT = config.STATE / "readiness"
GRID = tuple(round(x, 2) for x in np.linspace(0.0, 1.0, 21))


def continuity(seasons: list[str]) -> dict:
    rows = db.q("""WITH q1 AS (SELECT gid, arg_max(home_lineup, end_s) hl, arg_max(away_lineup, end_s) al FROM segments WHERE period = 1 AND end_s > start_s GROUP BY 1),
                        q2 AS (SELECT gid, arg_min(home_lineup, start_s) hl, arg_min(away_lineup, start_s) al FROM segments WHERE period = 2 AND end_s > start_s GROUP BY 1)
                   SELECT g.season, count(*) n, avg(CASE WHEN q1.hl = q2.hl THEN 1.0 ELSE 0 END) home_same, avg(CASE WHEN q1.al = q2.al THEN 1.0 ELSE 0 END) away_same
                   FROM games g JOIN q1 USING (gid) JOIN q2 USING (gid) LEFT JOIN game_quality q ON q.gid = g.gid
                   WHERE g.season IN (SELECT UNNEST(?::VARCHAR[])) AND g.stype = 'regular' AND g.final AND NOT coalesce(q.quarantined, FALSE) GROUP BY 1 ORDER BY 1""", [list(seasons)])
    return {r["season"]: {"games": r["n"], "share_q2_opener_equals_q1_buzzer_five": (r["home_same"] + r["away_same"]) / 2} for r in rows}


def _season_rows(season: str, n_games: int = 120) -> list[dict]:
    reg = RT.registry()
    cands = [(k.split("@", 1)[1], v) for k, v in reg.items() if k.startswith(f"{season}_regular@")]
    if not cands:
        return []
    split, mid = max(cands); m = RT.load(mid)
    gids = [r["gid"] for r in db.q("""SELECT g.gid FROM games g LEFT JOIN game_quality q USING (gid) WHERE g.season = ? AND g.stype = 'regular' AND g.final AND g.date >= ? AND coalesce(q.eligible_reconstructed, TRUE)
                                      ORDER BY g.date, g.gid""", [season, dt.date.fromisoformat(split)])]
    step = max(1, len(gids) // n_games); gids = gids[::step][:n_games]
    out = []
    for gid in gids:
        snap = SN.build(gid, "q1_end", persist=False)
        if snap.get("unsupported"):
            continue
        rows = RF.rows_from_snapshot(snap); facts = LB.q2_facts(gid)
        for team in (snap["home"], snap["away"]):
            tr = [r for r in rows if r["team"] == team]
            if len(tr) < 5:
                continue
            f = m.forecast(tr, n_samples=800, seed=5, n_paths=10)
            q1five = "-".join(str(p) for p in sorted(r["pid"] for r in tr if r["on_court_q1_end"])) if sum(1 for r in tr if r["on_court_q1_end"]) == 5 else None
            actual = facts.get(team, {}).get("q2_open_lineup")
            listed = {L["lineup"]: L["p"] for L in f["q2_opening_lineups"]}
            unlisted_share = f["remaining_probability_mass"] / max(1, f["n_distinct_openers_sampled"] - len(listed) + 1)
            p_model_actual = listed.get(actual, unlisted_share)
            p_model_q1 = listed.get(q1five, unlisted_share) if q1five else None
            rank_q1 = next((i + 1 for i, L in enumerate(f["q2_opening_lineups"]) if L["lineup"] == q1five), None)
            out.append({"gid": gid, "team": team, "actual": actual, "q1five": q1five, "p_model_actual": max(p_model_actual, 1e-4), "p_model_q1five": p_model_q1, "rank_q1five": rank_q1,
                        "model_top1": f["q2_opening_lineups"][0]["lineup"] if f["q2_opening_lineups"] else None, "entropy": f["opening_entropy_nats"]})
    return out


def _ll(rows, w):
    return float(np.mean([-math.log(max(w * r["p_model_actual"] + (1 - w) * (1.0 if (r["q1five"] and r["actual"] == r["q1five"]) else 0.0), 1e-4)) for r in rows]))


def run(seasons: list[str], n_games: int = 120, persist: bool = True, progress=None, rows_by_season: dict | None = None) -> dict:
    res = {"version": "rotation-openers-1.0.0", "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "continuity": continuity(seasons), "seasons": {}}
    best_w = {}
    for s in seasons:
        if progress:
            progress(f"openers {s}")
        rows = rows_by_season[s] if rows_by_season is not None and s in rows_by_season else _season_rows(s, n_games)
        if not rows:
            res["seasons"][s] = {"unsupported": True}
            continue
        grid = {str(w): _ll(rows, w) for w in GRID}
        w_star = float(min(GRID, key=lambda w: _ll(rows, w)))
        best_w[s] = (w_star, len(rows))
        eq = [r for r in rows if r["q1five"]]
        res["seasons"][s] = {"team_games": len(rows), "share_actual_equals_q1five": float(np.mean([1.0 if r["actual"] == r["q1five"] else 0.0 for r in eq])) if eq else None,
                             "model_mass_on_q1five_mean": float(np.mean([r["p_model_q1five"] for r in eq if r["p_model_q1five"] is not None])) if eq else None,
                             "model_q1five_rank1_share": float(np.mean([1.0 if r["rank_q1five"] == 1 else 0.0 for r in eq])) if eq else None,
                             "model_top1_hit": float(np.mean([1.0 if r["model_top1"] == r["actual"] else 0.0 for r in rows])), "q1rule_top1_hit": float(np.mean([1.0 if r["q1five"] == r["actual"] else 0.0 for r in rows])),
                             "logloss_model": grid["1.0"], "logloss_q1rule_eps": _ll(rows, 0.0), "w_star_in_sample": w_star, "logloss_w_star_in_sample": grid[str(w_star)], "grid": grid,
                             "entropy_mean": float(np.mean([r["entropy"] for r in rows]))}
    # out-of-sample: apply w estimated on the previous season
    ordered = sorted(best_w)
    mix = {}
    for i, s in enumerate(ordered[1:], 1):
        prev = ordered[i - 1]; w = best_w[prev][0]
        mix[s] = {"w": w, "estimated_on": prev, "n": best_w[prev][1]}
        r = res["seasons"][s]
        rows_ll = r["grid"]
        r["oos_mixture"] = {"w_from_previous_season": w, "logloss_mixture": rows_ll[str(w)], "logloss_model": rows_ll["1.0"], "gain_vs_model": rows_ll["1.0"] - rows_ll[str(w)]}
    nxt = None
    if ordered:
        last = ordered[-1]; y = int(last[:4]) + 1; nxt = f"{y}-{str(y + 1)[-2:]}"
        mix[nxt] = {"w": best_w[last][0], "estimated_on": last, "n": best_w[last][1]}
    res["opener_mix"] = mix
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "rotation_openers.json").write_text(json.dumps(res, indent=1, default=str))
        (RT.DIR / "opener_mix.json").write_text(json.dumps(mix, indent=1))
    return res


def latest() -> dict | None:
    p = OUT / "rotation_openers.json"
    return json.loads(p.read_text()) if p.exists() else None
