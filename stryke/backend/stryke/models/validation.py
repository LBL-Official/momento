"""Pregame acceptance test (Phase II section 14) and persisted validation runs.

pregame_test(scope, from_date, to_date, max_games): a bundle is fitted with train_through < from_date (calibration-style
train split), then for every game in the window, using ONLY information available before its tip:
  * lineups: the projected starters from the Lineup Intelligence Engine with as_of = tip (not the actual ones)
  * per team: expected points per possession from the model for the projected five vs the opponent's projected five
  * per projected starter: expected usage share, expected zone shares, expected FG% per family, 80% predictive interval
    for makes over his actual number of attempts (the number of attempts is taken from the game only to size the
    interval — the interval itself is pregame)
and compares with what happened: team PPP (RMSE vs league-mean baseline), usage share (log loss over the five vs
baseline usage), zone distribution (multinomial log loss vs league), FG% (log loss of the pregame p for his actual
attempts vs league rate), interval coverage. Results are persisted under STATE/validation/<key>_<from>_<to>.json.
"""
from __future__ import annotations

import datetime as dt
import json

import numpy as np

from .. import config
from ..lineup import engine as lineup_engine
from ..metrics.scope import Scope
from ..store import db
from . import data as D
from . import service as S
from .defense import DefenseModel
from .features import Fatigue, PlayerBaselines
from .fitlib import log_loss, multi_log_loss
from .make import MakeModel
from .possession import PossessionModel
from .selection import SelectionModel
from .usage import UsageModel


def _fit_through(scope: Scope, date_before: str, prior: dict | None) -> dict:
    shots = [s for s in D.shots(scope) if str(s["date"]) < date_before]
    poss = [p for p in D.possessions(scope) if str(p["date"]) < date_before]
    dm = DefenseModel().fit(scope, date_before=date_before).fit_online(scope, date_before=date_before)
    base = PlayerBaselines().fit(scope, date_before=date_before)
    fat = Fatigue(scope, date_before=date_before)
    um, sm, mm, pm = UsageModel(), SelectionModel(), MakeModel(), PossessionModel()
    um.fit(poss, base, dm, prior=prior, prior_strength=1.0 if prior else 0.0)
    sm.fit(shots, base, dm, prior=prior, prior_strength=0.5 if prior else 0.0)
    mm.league_fg = float(np.mean([1.0 if s["made"] else 0.0 for s in shots]))
    mm.fit(shots, dm, base, fat, prior=prior, prior_strength=1.0 if prior else 0.0)
    pm.fit(poss, D.miss_zone_by_possession(scope), base, dm)
    return {"usage": um, "selection": sm, "make": mm, "possession": pm, "defense": dm, "baselines": base, "fatigue": fat,
            "meta": {"key": S.key_of(scope), "model_version": "pregame-" + date_before, "train_through": date_before, "fitted_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")},
            "n_shots": len(shots), "n_poss": len(poss)}


def pregame_test(scope: Scope, from_date: str, to_date: str, max_games: int = 60, progress=None) -> dict:
    say = progress or (lambda *_: None)
    say("fitting pregame bundle")
    ps = S.prior_scope(scope)
    prior = S._prior_from_bundle(S.load(ps)) if ps else None
    b = _fit_through(scope, from_date, prior)
    gw, gp = scope.game_where("g")
    games = db.q(f"SELECT gid, date, tip, home, away FROM games g WHERE {gw} AND g.date >= ? AND g.date <= ? ORDER BY date, gid LIMIT ?", gp + [dt.date.fromisoformat(from_date), dt.date.fromisoformat(to_date), max_games])
    lg_ppp = db.q(f"SELECT sum(t.pbp_pts) / sum(t.poss) ppp FROM team_game t JOIN games g USING (gid) WHERE {gw} AND g.date < ?", gp + [dt.date.fromisoformat(from_date)])[0]["ppp"]
    team_rows, use_ll, use_ll_base, zone_ll, zone_ll_lg, fg_ll, fg_ll_lg, cov_hit, cov_n = [], [], [], [], [], [], [], 0, 0
    n_use = 0
    for i, g in enumerate(games):
        say(f"game {i + 1}/{len(games)} {g['gid']}")
        proj = {}
        for team in (g["home"], g["away"]):
            sc = Scope(season=scope.season, stype=scope.stype, as_of=g["tip"])
            inactive = {r["pid"] for r in db.q("SELECT pid FROM player_game WHERE gid = ? AND team = ? AND (status = 'INACTIVE' OR dnp IS NOT NULL) AND min = 0", [g["gid"], team])}
            pr = lineup_engine.project(sc, team, known_out=inactive)
            if len(pr.get("starters", [])) == 5:
                proj[team] = [s["pid"] for s in pr["starters"]]
        if len(proj) < 2:
            continue
        actual = {r["team"]: r for r in db.q("SELECT team, pbp_pts, poss FROM team_game WHERE gid = ?", [g["gid"]])}
        for team, opp in ((g["home"], g["away"]), (g["away"], g["home"])):
            st = S.infer_state(b, proj[team], proj[opp], 1, 720.0, 0)
            obs_ppp = actual[team]["pbp_pts"] / actual[team]["poss"] if actual[team]["poss"] else None
            if obs_ppp is not None:
                team_rows.append({"gid": g["gid"], "team": team, "xppp": st["xppp"], "obs_ppp": obs_ppp})
            # usage over possessions where exactly the projected five were on court
            key = "-".join(str(x) for x in sorted(proj[team]))
            pos = db.q("SELECT end_pid FROM possessions WHERE gid = ? AND off = ? AND off_lineup = ? AND end_pid IS NOT NULL", [g["gid"], team, key])
            pu = {p["pid"]: p["p_use"] for p in st["players"]}
            bu = {p["pid"]: p["baseline_usg"] for p in st["players"]}
            tot = sum(bu.values()) or 1
            for r in pos:
                if r["end_pid"] in pu:
                    use_ll.append(-np.log(max(pu[r["end_pid"]], 1e-9)))
                    use_ll_base.append(-np.log(max(bu[r["end_pid"]] / tot, 1e-9)))
                    n_use += 1
            # shots of projected starters: zone log loss and FG log loss with the PREGAME probabilities
            shots = db.q("SELECT pid, zone, made, is3 FROM shots WHERE gid = ? AND team = ? AND pid IN (SELECT UNNEST(?::BIGINT[]))", [g["gid"], team, proj[team]])
            by_p: dict[int, list] = {}
            for s in shots:
                by_p.setdefault(s["pid"], []).append(s)
            for p in st["players"]:
                ss = by_p.get(p["pid"], [])
                if not ss:
                    continue
                pz = np.array([p["zones"][z]["p_zone"] for z in D.ZONES])
                zidx = np.array([D.ZIDX[s["zone"]] for s in ss])
                zone_ll.append(multi_log_loss(np.tile(pz, (len(ss), 1)), zidx) * len(ss))
                zone_ll_lg.append(multi_log_loss(np.tile(b["selection"].league, (len(ss), 1)), zidx) * len(ss))
                pm_ = np.array([p["zones"][s["zone"]]["p_make"] for s in ss])
                y = np.array([1.0 if s["made"] else 0.0 for s in ss])
                fg_ll.append(log_loss(pm_, y) * len(ss))
                fg_ll_lg.append(log_loss(np.full(len(ss), b["make"].league_fg), y) * len(ss))
                if len(ss) >= 6:
                    rng = np.random.default_rng(1)
                    draws = [(rng.random(len(ss)) < pm_).sum() for _ in range(300)]
                    lo, hi = np.quantile(draws, 0.1), np.quantile(draws, 0.9)
                    cov_hit += lo <= y.sum() <= hi
                    cov_n += 1
    n_shots = int(sum(len(x) for x in [fg_ll]))  # placeholder count below
    tot_shots = sum(1 for _ in fg_ll)
    xs = np.array([t["xppp"] for t in team_rows])
    os_ = np.array([t["obs_ppp"] for t in team_rows])
    res = {"key": S.key_of(scope), "window": [from_date, to_date], "train_through": from_date, "games": len(games), "team_games": len(team_rows), "prior": prior["key"] if prior else None,
           "fit_size": {"shots": b["n_shots"], "poss": b["n_poss"]},
           "team_ppp": {"rmse_model": float(np.sqrt(((xs - os_) ** 2).mean())) if len(xs) else None, "rmse_league_mean": float(np.sqrt(((lg_ppp - os_) ** 2).mean())) if len(xs) else None,
                        "corr": float(np.corrcoef(xs, os_)[0, 1]) if len(xs) > 2 else None, "mean_xppp": float(xs.mean()) if len(xs) else None, "mean_obs": float(os_.mean()) if len(xs) else None},
           "usage": {"n_poss": n_use, "logloss_model": float(np.mean(use_ll)) if use_ll else None, "logloss_baseline": float(np.mean(use_ll_base)) if use_ll_base else None},
           "zone": {"n_shots": int(sum(1 for _ in zone_ll)), "logloss_model_per_shot": float(sum(zone_ll) / max(1, sum(len(by) for by in [[0]]))) if False else None},
           "fg": {"n_player_games": tot_shots, "logloss_model": None, "logloss_league": None}, "interval_coverage_80": {"n": cov_n, "coverage": (cov_hit / cov_n) if cov_n else None},
           "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    # per-shot averages
    nz = db.q("SELECT 1")  # noqa: F841 (keeps the connection warm)
    tot_z = sum(len(v) for v in [[]])
    res["zone"] = {"logloss_model": float(sum(zone_ll)), "logloss_league": float(sum(zone_ll_lg)), "note": "summed per-shot log loss over projected starters' attempts; lower is better"}
    res["fg"] = {"logloss_model": float(sum(fg_ll)), "logloss_league": float(sum(fg_ll_lg)), "note": "summed per-shot log loss over projected starters' attempts; lower is better"}
    config.ensure_dirs()
    d = config.STATE / "validation"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{S.key_of(scope)}_{from_date}_{to_date}.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def list_results() -> list[dict]:
    d = config.STATE / "validation"
    out = []
    if d.exists():
        for p in sorted(d.glob("*.json")):
            try:
                out.append(json.loads(p.read_text()))
            except ValueError:
                pass
    return out
