"""Phase II quantitative verification (acceptance audit). Everything here is computed on chronological holdouts with
every fitted object built from training dates only; performance differences carry game-clustered bootstrap intervals.

run_season(scope): per-observation holdout losses for make / zone / usage / possession / OREB (model vs baselines),
ECE, bootstrap CIs, by-zone and rare-location checks, interval coverage, usage CI coverage.
ablations(scope): refit each model with a feature group removed and score the same holdout.
possession_accounting(scope): identity checks of points per possession and the xPPP composition.
machine_checks(scope): validity / normalization / determinism of the Machine v1 interface on real historical states.
"""
from __future__ import annotations

import json

import numpy as np

from ..metrics.scope import Scope
from ..store import db
from . import data as D
from .defense import DefenseModel
from .features import Fatigue, PlayerBaselines
from .fitlib import softmax
from .make import MakeModel, CTX_NAMES
from .possession import PossessionModel, FEATURE_NAMES as POSS_FEATURES, OIDX
from .selection import SelectionModel, FEATURE_NAMES as SEL_FEATURES, _shot_ctx
from .usage import UsageModel, FEATURE_NAMES as USE_FEATURES

B = 600


def _split(scope, holdout_frac=0.2):
    shots = D.shots(scope)
    poss = D.possessions(scope)
    last_train, first_hold = D.split_dates(shots, 1 - holdout_frac)
    tr_s = [s for s in shots if str(s["date"]) <= last_train]
    ho_s = [s for s in shots if str(s["date"]) > last_train]
    tr_p = [p for p in poss if str(p["date"]) <= last_train]
    ho_p = [p for p in poss if str(p["date"]) > last_train]
    dm = DefenseModel().fit(scope, date_before=first_hold).fit_online(scope, date_before=first_hold)
    base = PlayerBaselines().fit(scope, date_before=first_hold)
    fat = Fatigue(scope)
    mz = D.miss_zone_by_possession(scope)
    mv = D.made_value_by_possession(scope)
    return dict(shots=shots, poss=poss, tr_s=tr_s, ho_s=ho_s, tr_p=tr_p, ho_p=ho_p, dm=dm, base=base, fat=fat, mz=mz, mv=mv, last_train=last_train, first_hold=first_hold,
                games_train=len({s["gid"] for s in tr_s}), games_hold=len({s["gid"] for s in ho_s}))


def boot_diff(la: np.ndarray, lb: np.ndarray, gids: np.ndarray, nboot: int = B, seed: int = 0) -> dict:
    """Mean(la - lb) with a game-clustered bootstrap CI (negative = model a better when losses)."""
    rng = np.random.default_rng(seed)
    d = la - lb
    ug, inv = np.unique(gids, return_inverse=True)
    sums = np.bincount(inv, weights=d, minlength=len(ug))
    cnts = np.bincount(inv, minlength=len(ug)).astype(float)
    stats = []
    for _ in range(nboot):
        idx = rng.integers(0, len(ug), len(ug))
        stats.append(sums[idx].sum() / cnts[idx].sum())
    stats = np.array(stats)
    return {"mean_diff": float(d.mean()), "ci95": [float(np.quantile(stats, 0.025)), float(np.quantile(stats, 0.975))], "p_worse": float((stats >= 0).mean()), "n_games": int(len(ug))}


def ece(p: np.ndarray, y: np.ndarray, bins: int = 10) -> float:
    edges = np.linspace(0, 1, bins + 1)
    out = 0.0
    for i in range(bins):
        m = (p >= edges[i]) & (p < edges[i + 1] if i < bins - 1 else p <= edges[i + 1])
        if m.sum():
            out += m.mean() * abs(p[m].mean() - y[m].mean())
    return float(out)


def _ll(p):
    return -np.log(np.clip(p, 1e-9, 1))


def run_season(scope: Scope, prior: dict | None = None, prior_strength: dict | None = None, progress=None) -> dict:
    say = progress or (lambda *_: None)
    S = _split(scope)
    ps = prior_strength or {"usage": 0.0, "selection": 0.0, "make": 0.0}
    out = {"scope": {"season": scope.season, "stype": scope.stype}, "split": {"train_through": S["last_train"], "holdout_from": S["first_hold"], "train_games": S["games_train"],
           "holdout_games": S["games_hold"], "train_shots": len(S["tr_s"]), "holdout_shots": len(S["ho_s"]), "train_poss": len(S["tr_p"]), "holdout_poss": len(S["ho_p"])}}
    gid_s = np.array([s["gid"] for s in S["ho_s"]])
    y = np.array([1.0 if s["made"] else 0.0 for s in S["ho_s"]])
    # ---- make
    say("make")
    mm = MakeModel()
    mm.league_fg = float(np.mean([1.0 if s["made"] else 0.0 for s in S["tr_s"]]))
    mm.fit(S["tr_s"], S["dm"], S["base"], S["fat"], prior=prior, prior_strength=ps["make"])
    p = {lvl: mm.predict(S["ho_s"], S["dm"], S["base"], S["fat"], lvl) for lvl in ("league", "player", "full")}
    ll = {lvl: _ll(np.where(y > 0, p[lvl], 1 - p[lvl])) for lvl in p}
    out["make"] = {"n": int(len(y)), "logloss": {k: float(v.mean()) for k, v in ll.items()}, "brier": {k: float(((p[k] - y) ** 2).mean()) for k in p},
                   "ece": {k: ece(p[k], y) for k in p}, "full_vs_player": boot_diff(ll["full"], ll["player"], gid_s), "full_vs_league": boot_diff(ll["full"], ll["league"], gid_s),
                   "player_vs_league": boot_diff(ll["player"], ll["league"], gid_s)}
    # by zone and rare locations
    zones = np.array([s["zone"] for s in S["ho_s"]])
    dist = np.array([s["dist"] for s in S["ho_s"]])
    out["make"]["by_zone"] = {z: {"n": int((zones == z).sum()), "ll_full": float(ll["full"][zones == z].mean()), "ll_player": float(ll["player"][zones == z].mean()), "ll_league": float(ll["league"][zones == z].mean()), "ece_full": ece(p["full"][zones == z], y[zones == z])} for z in D.ZONES}
    rare = dist >= 28
    out["make"]["rare_28ft_plus"] = {"n": int(rare.sum()), "ll_full": float(ll["full"][rare].mean()) if rare.any() else None, "ll_league": float(ll["league"][rare].mean()) if rare.any() else None, "obs_rate": float(y[rare].mean()) if rare.any() else None, "pred_full": float(p["full"][rare].mean()) if rare.any() else None}
    # player-family predictive coverage (90%) on holdout counts for players with >= 30 holdout attempts in a family
    fam = np.array([D.FAMILY[z] for z in zones])
    pids = np.array([s["pid"] for s in S["ho_s"]])
    hit = n = 0
    rng = np.random.default_rng(2)
    for pid in np.unique(pids):
        for f in D.FAMILIES:
            m = (pids == pid) & (fam == f)
            if m.sum() < 30:
                continue
            pf = p["full"][m]
            draws = []
            for _ in range(400):
                draws.append((rng.random(len(pf)) < pf).sum())
            lo, hi = np.quantile(draws, 0.05), np.quantile(draws, 0.95)
            hit += lo <= y[m].sum() <= hi
            n += 1
    out["make"]["family_predictive_coverage_90"] = {"n_player_families": n, "coverage": (hit / n) if n else None}
    # ---- zone selection
    say("selection")
    sm = SelectionModel()
    sm.fit(S["tr_s"], S["base"], S["dm"], prior=prior, prior_strength=ps["selection"])
    zs = np.array([D.ZIDX[s["zone"]] for s in S["ho_s"]])
    Pm = np.array([sm.probs(s["pid"], _shot_ctx(s, S["base"], S["dm"])) for s in S["ho_s"]])
    Pp = np.array([sm.probs(s["pid"]) for s in S["ho_s"]])
    Pl = np.tile(sm.league, (len(zs), 1))
    llm, llp, lll = _ll(Pm[np.arange(len(zs)), zs]), _ll(Pp[np.arange(len(zs)), zs]), _ll(Pl[np.arange(len(zs)), zs])
    out["zone"] = {"n": int(len(zs)), "logloss": {"context": float(llm.mean()), "player": float(llp.mean()), "league": float(lll.mean())},
                   "context_vs_player": boot_diff(llm, llp, gid_s), "player_vs_league": boot_diff(llp, lll, gid_s),
                   "ece_rim_share": ece(Pm[:, D.ZIDX["ra"]], (zs == D.ZIDX["ra"]).astype(float)), "ece_three_share": ece(Pm[:, D.ZIDX["atb3"]] + Pm[:, D.ZIDX["corner3"]], np.isin(zs, [D.ZIDX["atb3"], D.ZIDX["corner3"]]).astype(float))}
    # ---- usage
    say("usage")
    um = UsageModel()
    um.fit(S["tr_p"], S["base"], S["dm"], prior=prior, prior_strength=ps["usage"])
    X, pids5, yy = um._build(S["ho_p"], S["base"], S["dm"])
    gid_p = np.array([p_["gid"] for p_ in S["ho_p"] if len([q for q in (p_["off_lineup"] or "").split("-") if q]) == 5 and p_["end_pid"] in [int(q) for q in p_["off_lineup"].split("-")]])
    P = um.predict_rows(pids5, X)
    bb = np.array([[S["base"].get(int(q))["usg"] for q in row] for row in pids5])
    Pb = bb / bb.sum(1, keepdims=True)
    llm = _ll(P[np.arange(len(yy)), yy])
    llp = _ll(Pb[np.arange(len(yy)), yy])
    llu = np.full(len(yy), -np.log(0.2))
    onehot = np.zeros_like(P)
    onehot[np.arange(len(yy)), yy] = 1
    seen = {p_["off_lineup"] for p_ in S["tr_p"]}
    unseen = np.array([p_["off_lineup"] not in seen for p_ in S["ho_p"] if len([q for q in (p_["off_lineup"] or "").split("-") if q]) == 5 and p_["end_pid"] in [int(q) for q in p_["off_lineup"].split("-")]])
    out["usage"] = {"n": int(len(yy)), "logloss": {"context": float(llm.mean()), "player": float(llp.mean()), "uniform": float(llu.mean())},
                    "context_vs_player": boot_diff(llm, llp, gid_p), "player_vs_uniform": boot_diff(llp, llu, gid_p), "ece_all_pairs": ece(P.ravel(), onehot.ravel()),
                    "unseen_lineups": {"n": int(unseen.sum()), "context": float(llm[unseen].mean()), "player": float(llp[unseen].mean()), "diff": boot_diff(llm[unseen], llp[unseen], gid_p[unseen])} if unseen.any() else None}
    # usage CI coverage: per player with >= 150 holdout on-court possessions, observed share vs model mean p +- (epistemic + binomial)
    hit = n = 0
    for pid in np.unique(pids5):
        m = (pids5 == pid)
        k = m.any(1)
        if k.sum() < 150:
            continue
        pm_ = P[m]
        obs = (onehot[m]).sum()
        mean = pm_.sum()
        sd = np.sqrt((pm_ * (1 - pm_)).sum() + (um.u_sd.get(int(pid), 0.3) * pm_ * (1 - pm_)).sum() ** 2 / max(1, k.sum()))
        hit += abs(obs - mean) <= 1.96 * sd
        n += 1
    out["usage"]["player_share_coverage_95"] = {"n_players": n, "coverage": (hit / n) if n else None}
    # ---- possession
    say("possession")
    pm = PossessionModel()
    pm.fit(S["tr_p"], S["mz"], S["base"], S["dm"], made_value=S["mv"])
    pp = [p_ for p_ in S["ho_p"] if p_["outcome"] in OIDX and p_["off_lineup"] and p_["def_lineup"]]
    yo = np.array([OIDX[p_["outcome"]] for p_ in pp])
    gid_o = np.array([p_["gid"] for p_ in pp])
    Po = pm.probs(pm._design(pp, S["base"], S["dm"]))
    Pl = np.tile(pm.league, (len(yo), 1))
    llm, lll = _ll(Po[np.arange(len(yo)), yo]), _ll(Pl[np.arange(len(yo)), yo])
    out["possession"] = {"n": int(len(yo)), "logloss": {"model": float(llm.mean()), "league": float(lll.mean())}, "model_vs_league": boot_diff(llm, lll, gid_o),
                         "ece_turnover": ece(Po[:, 2], (yo == 2).astype(float)), "ece_ft_trip": ece(Po[:, 1], (yo == 1).astype(float)),
                         "observed_outcome_shares": {k: float((yo == i).mean()) for k, i in (("fga", 0), ("ft_trip", 1), ("turnover", 2))}, "mean_predicted": {k: float(Po[:, i].mean()) for k, i in (("fga", 0), ("ft_trip", 1), ("turnover", 2))}}
    ev = pm.evaluate(S["ho_p"], S["mz"], S["base"], S["dm"])
    out["oreb"] = {k: ev[k] for k in ev if k.startswith("oreb")}
    out["pts_by_outcome_train"] = pm.pts_by_outcome
    return out


# ------------------------------------------------------------------ ablations
MAKE_GROUPS = {"defensive_personnel": [i for i, n in enumerate(CTX_NAMES) if n.startswith("def_") or n.startswith("team_")],
               "teammate_lineup": [i for i, n in enumerate(CTX_NAMES) if n.startswith("off_") or n == "usage_intensity"],
               "fatigue": [i for i, n in enumerate(CTX_NAMES) if n in ("played_frac", "back_to_back", "prev_game_min_frac")],
               "game_state": [i for i, n in enumerate(CTX_NAMES) if n in ("period4", "close_le5", "blowout_ge16", "late_q4", "last30s")]}
USE_GROUPS = {"teammate_composition": list(range(0, 7)), "defensive_personnel": list(range(7, 12)), "game_state": list(range(12, 17)), "role_interactions": [17, 18]}
SEL_GROUPS = {"defensive_personnel": list(range(0, 6)), "teammate_lineup": [6, 7, 8, 9], "game_state": list(range(10, 15)), "interaction": [15]}
POSS_GROUPS = {"offense_composition": list(range(0, 5)), "defensive_personnel": list(range(5, 23)), "game_state": list(range(23, 28))}


def _masked(cls_fit, mask_idx, nf):
    mask = np.ones(nf)
    mask[mask_idx] = 0.0
    return mask


def ablations(scope: Scope, prior: dict | None = None, prior_strength: dict | None = None, progress=None) -> dict:
    """Refit with a feature group zeroed (both fit and predict) and score the same holdout. Also: no shot-location surface
    (distance/angle replaced by zone + mechanics only) and no cross-season prior (recency)."""
    say = progress or (lambda *_: None)
    S = _split(scope)
    ps = prior_strength or {"usage": 0.0, "selection": 0.0, "make": 0.0}
    y = np.array([1.0 if s["made"] else 0.0 for s in S["ho_s"]])
    gid_s = np.array([s["gid"] for s in S["ho_s"]])
    res: dict = {"make": {}, "usage": {}, "zone": {}, "possession": {}}

    def make_fit(mask=None, no_location=False, prior_w=None):
        m = MakeModel()
        m.mask = mask
        m.no_location = no_location
        m.league_fg = float(np.mean([1.0 if s["made"] else 0.0 for s in S["tr_s"]]))
        m.fit(S["tr_s"], S["dm"], S["base"], S["fat"], prior=prior, prior_strength=ps["make"] if prior_w is None else prior_w)
        p = m.predict(S["ho_s"], S["dm"], S["base"], S["fat"], "full")
        return _ll(np.where(y > 0, p, 1 - p))
    say("make ablations")
    full = make_fit()
    res["make"]["full"] = float(full.mean())
    for g, idx in MAKE_GROUPS.items():
        l = make_fit(mask=_masked(None, idx, len(CTX_NAMES)))
        res["make"]["minus_" + g] = {"logloss": float(l.mean()), "vs_full": boot_diff(l, full, gid_s)}
    l = make_fit(no_location=True)
    res["make"]["minus_shot_location"] = {"logloss": float(l.mean()), "vs_full": boot_diff(l, full, gid_s)}
    if prior:
        l = make_fit(prior_w=0.0)
        res["make"]["minus_prior_recency"] = {"logloss": float(l.mean()), "vs_full": boot_diff(l, full, gid_s)}
    say("usage ablations")

    def use_fit(mask=None, prior_w=None):
        m = UsageModel()
        m.mask = mask
        m.fit(S["tr_p"], S["base"], S["dm"], prior=prior, prior_strength=ps["usage"] if prior_w is None else prior_w)
        X, pids5, yy = m._build(S["ho_p"], S["base"], S["dm"])
        P = m.predict_rows(pids5, X)
        return _ll(P[np.arange(len(yy)), yy])
    gid_p = np.array([p_["gid"] for p_ in S["ho_p"] if len([q for q in (p_["off_lineup"] or "").split("-") if q]) == 5 and p_["end_pid"] in [int(q) for q in p_["off_lineup"].split("-")]])
    full = use_fit()
    res["usage"]["full"] = float(full.mean())
    for g, idx in USE_GROUPS.items():
        l = use_fit(mask=_masked(None, idx, len(USE_FEATURES)))
        res["usage"]["minus_" + g] = {"logloss": float(l.mean()), "vs_full": boot_diff(l, full, gid_p)}
    if prior:
        l = use_fit(prior_w=0.0)
        res["usage"]["minus_prior_recency"] = {"logloss": float(l.mean()), "vs_full": boot_diff(l, full, gid_p)}
    say("selection ablations")
    zs = np.array([D.ZIDX[s["zone"]] for s in S["ho_s"]])

    def sel_fit(mask=None, prior_w=None):
        m = SelectionModel()
        m.mask = mask
        m.fit(S["tr_s"], S["base"], S["dm"], prior=prior, prior_strength=ps["selection"] if prior_w is None else prior_w)
        P = np.array([m.probs(s["pid"], _shot_ctx(s, S["base"], S["dm"])) for s in S["ho_s"]])
        return _ll(P[np.arange(len(zs)), zs])
    full = sel_fit()
    res["zone"]["full"] = float(full.mean())
    for g, idx in SEL_GROUPS.items():
        l = sel_fit(mask=_masked(None, idx, len(SEL_FEATURES)))
        res["zone"]["minus_" + g] = {"logloss": float(l.mean()), "vs_full": boot_diff(l, full, gid_s)}
    say("possession ablations")
    pp = [p_ for p_ in S["ho_p"] if p_["outcome"] in OIDX and p_["off_lineup"] and p_["def_lineup"]]
    yo = np.array([OIDX[p_["outcome"]] for p_ in pp])
    gid_o = np.array([p_["gid"] for p_ in pp])

    def poss_fit(mask=None):
        m = PossessionModel()
        m.mask = mask
        m.fit(S["tr_p"], S["mz"], S["base"], S["dm"], made_value=S["mv"])
        P = m.probs(m._design(pp, S["base"], S["dm"]))
        return _ll(P[np.arange(len(yo)), yo])
    full = poss_fit()
    res["possession"]["full"] = float(full.mean())
    for g, idx in POSS_GROUPS.items():
        l = poss_fit(mask=_masked(None, idx, len(POSS_FEATURES)))
        res["possession"]["minus_" + g] = {"logloss": float(l.mean()), "vs_full": boot_diff(l, full, gid_o)}
    return res


# ------------------------------------------------------------------ possession accounting
def possession_accounting(scope: Scope) -> dict:
    gw, gp = scope.game_where("g")
    r = db.q(f"""WITH fg AS (SELECT gid, poss_idx, sum(pts) fg_pts, sum(CASE WHEN and_one THEN 1 ELSE 0 END) and_ones FROM shots WHERE poss_idx IS NOT NULL GROUP BY 1,2),
                 ft AS (SELECT gid, poss_idx, sum(made) ft_made FROM ft_trips WHERE poss_idx IS NOT NULL GROUP BY 1,2)
                 SELECT count(*) n, sum(p.pts) pts, sum(coalesce(fg.fg_pts,0)) fg_pts, sum(coalesce(ft.ft_made,0)) ft_pts, sum(p.pts_tech_def) tech_def,
                        sum(CASE WHEN p.pts <> coalesce(fg.fg_pts,0) + coalesce(ft.ft_made,0) THEN 1 ELSE 0 END) mismatches,
                        sum(CASE WHEN p.oreb > 0 THEN p.pts ELSE 0 END) pts_in_continued, sum(CASE WHEN p.oreb > 0 THEN 1 ELSE 0 END) n_continued, sum(coalesce(fg.and_ones,0)) and_ones
                 FROM possessions p JOIN games g USING (gid) LEFT JOIN fg ON fg.gid = p.gid AND fg.poss_idx = p.poss_idx LEFT JOIN ft ON ft.gid = p.gid AND ft.poss_idx = p.poss_idx
                 WHERE {gw}""", gp)[0]
    by = db.q(f"""SELECT outcome, count(*) n, avg(pts) ppp, sum(pts) pts FROM possessions p JOIN games g USING (gid) WHERE {gw} GROUP BY 1 ORDER BY 2 DESC""", gp)
    # mismatch detail: a technical FT shot by the defence lands in pts_tech_def, not pts (expected mismatch source = 0 after accounting)
    r2 = db.q(f"""WITH fg AS (SELECT gid, poss_idx, sum(pts) fg_pts FROM shots WHERE poss_idx IS NOT NULL GROUP BY 1,2),
                  ft AS (SELECT gid, poss_idx, sum(CASE WHEN team = p2.off THEN made ELSE 0 END) ft_off FROM ft_trips t JOIN possessions p2 USING (gid, poss_idx) WHERE t.poss_idx IS NOT NULL GROUP BY 1,2)
                  SELECT sum(CASE WHEN p.pts <> coalesce(fg.fg_pts,0) + coalesce(ft.ft_off,0) THEN 1 ELSE 0 END) mismatches_offence_ft_only, count(*) n
                  FROM possessions p JOIN games g USING (gid) LEFT JOIN fg ON fg.gid = p.gid AND fg.poss_idx = p.poss_idx LEFT JOIN ft ON ft.gid = p.gid AND ft.poss_idx = p.poss_idx WHERE {gw}""", gp)[0]
    tot = r["pts"] or 1
    return {"possessions": r["n"], "points": r["pts"], "fg_points": r["fg_pts"], "ft_points_all_trips": r["ft_pts"], "and_one_shots": r["and_ones"], "tech_points_to_defence": r["tech_def"],
            "identity_pts_eq_fg_plus_ft_mismatches": r["mismatches"], "identity_with_offence_ft_only_mismatches": r2["mismatches_offence_ft_only"],
            "share_fg": r["fg_pts"] / tot, "share_ft": r["ft_pts"] / tot, "points_in_continued_possessions": r["pts_in_continued"], "continued_possessions": r["n_continued"],
            "ppp_by_outcome": [{"outcome": b["outcome"], "n": b["n"], "ppp": b["ppp"]} for b in by],
            "observed_ppp": r["pts"] / r["n"]}


def xppp_holdout_check(scope: Scope, bundle: dict, min_poss: int = 12) -> dict:
    """Group holdout possessions by (offensive five, defensive five, period bucket) and compare model xPPP with the
    observed mean; weighted RMSE vs the league-mean baseline. Uses the SERVED bundle (fitted on all games), so this is
    an in-sample sanity check of the composition's bias, not an out-of-sample test (the pregame test is that)."""
    from . import service as S_
    poss = D.possessions(scope)
    groups: dict = {}
    for p_ in poss:
        if p_["outcome"] not in OIDX or not p_["off_lineup"] or not p_["def_lineup"]:
            continue
        key = (p_["off_lineup"], p_["def_lineup"], min(p_["period"] or 1, 4))
        groups.setdefault(key, []).append(p_["pts"] or 0)
    rows = []
    lg = np.mean([p_["pts"] or 0 for p_ in poss if p_["outcome"] in OIDX])
    for (ok, dk, per), pts in groups.items():
        if len(pts) < min_poss:
            continue
        off = [int(x) for x in ok.split("-")]
        dfl = [int(x) for x in dk.split("-")]
        if len(off) != 5 or len(dfl) != 5:
            continue
        st = S_.infer_state(bundle, off, dfl, per, 360.0, 0)
        rows.append((st["xppp"], float(np.mean(pts)), len(pts)))
        if len(rows) >= 400:
            break
    x = np.array([r[0] for r in rows]); o = np.array([r[1] for r in rows]); w = np.array([r[2] for r in rows], float)
    return {"groups": len(rows), "min_poss": min_poss, "weighted_rmse_model": float(np.sqrt(np.average((x - o) ** 2, weights=w))), "weighted_rmse_league_mean": float(np.sqrt(np.average((lg - o) ** 2, weights=w))),
            "mean_xppp": float(np.average(x, weights=w)), "mean_obs": float(np.average(o, weights=w)), "corr": float(np.corrcoef(x, o)[0, 1]) if len(x) > 2 else None, "league_ppp": float(lg)}


# ------------------------------------------------------------------ Machine interface checks
def machine_checks(scope: Scope, n_states: int = 6) -> dict:
    from . import machine
    gw, gp = scope.game_where("g")
    segs = db.q(f"""SELECT s.gid, g.date, g.home, g.away, s.period, s.start_s, s.home_lineup, s.away_lineup, s.home_pts, s.away_pts FROM segments s JOIN games g USING (gid)
                    WHERE {gw} AND s.home_n = 5 AND s.away_n = 5 AND s.end_s - s.start_s > 120 ORDER BY g.date DESC, s.gid, s.seg_idx LIMIT ?""", gp + [n_states])
    states = []
    for sg in segs:
        states.append({"id": sg["gid"] + ":" + str(sg["period"]), "off": [int(x) for x in sg["home_lineup"].split("-")], "def": [int(x) for x in sg["away_lineup"].split("-")], "period": sg["period"],
                       "clock_rem": 400.0, "score_diff": 0, "possession_state": "live", "_gid": sg["gid"], "_date": str(sg["date"]), "_home": sg["home"], "_away": sg["away"]})
    r1 = machine.infer(scope, states)
    r2 = machine.infer(scope, states)
    checks = []
    for st, a, b in zip(states, r1["results"], r2["results"]):
        roster = {r["pid"]: r["team"] for r in db.q("SELECT pid, team FROM player_game WHERE gid = ?", [st["_gid"]])}
        off_ok = all(roster.get(p) == st["_home"] for p in st["off"])
        def_ok = all(roster.get(p) == st["_away"] for p in st["def"])
        overlap = bool(set(st["off"]) & set(st["def"]))
        use = [p["p_use"] for p in a["players"]]
        zone_sums = [sum(z["p_zone"] for z in p["zones"].values()) for p in a["players"]]
        pm_range = all(0 < z["p_make"] < 1 and 0 < z["p_oreb_if_miss"] < 1 for p in a["players"] for z in p["zones"].values())
        out_sum = sum(a["outcome"].values())
        det = json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)
        checks.append({"id": st["id"], "game_date": st["_date"], "train_through": r1["train_through"], "cutoff_before_game": r1["train_through"] < st["_date"],
                       "valid_ids_off": off_ok, "valid_ids_def": def_ok, "no_overlap": not overlap, "usage_sum": round(sum(use), 6), "zone_sums": [round(z, 6) for z in zone_sums],
                       "outcome_sum": round(out_sum, 6), "probabilities_in_range": pm_range and all(0 < u < 1 for u in use), "has_uncertainty": all("p_use_sd" in p for p in a["players"]),
                       "deterministic": det, "xppp": round(a["xppp"], 4), "model_version": r1["model_version"], "lineage_present": bool(r1.get("lineage"))})
    return {"schema": r1["schema"], "n": len(checks), "checks": checks, "all_pass": all(all(c[k] for k in ("valid_ids_off", "valid_ids_def", "no_overlap", "probabilities_in_range", "has_uncertainty", "deterministic")) and abs(c["usage_sum"] - 1) < 1e-6 and abs(c["outcome_sum"] - 1) < 1e-6 and all(abs(z - 1) < 1e-6 for z in c["zone_sums"]) for c in checks)}
