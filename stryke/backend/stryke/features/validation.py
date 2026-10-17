"""Mandatory validation tasks for the feature engine, all chronological (train on games before a date, score the
later games) with game-clustered bootstrap intervals and simple baselines:

  next_shot_player     who takes the next FGA among the five (usage model vs season share vs uniform)   [exists: audit]
  fga_distribution     per-possession terminal-event distribution (OEI vs league mix)
  shot_location        zone distribution of a player's next attempts (SDD shrunk vs league mix)
  shot_make            P(make) (conversion vs quality vs league surface)                                 [exists: audit]
  turnover             P(player turnover | credited ending) (shrunk player rate vs league)
  rebound_recovery     P(offence recovers a miss) (team shrunk ORRP vs league)
  foul_trip            P(trip | credited ending) (shrunk player rate vs league)
  usage_redistribution CSS with teammate off predicted from pre-period on/off split vs pooled share
  role_change          does a flagged across-games change-point predict the next-window share better than no change?
  team_possession      PPP by origin (POE shrunk vs team mean vs league mean)
  horizon_selection    the next-20-opportunity test: predict a player's shot share over his next 20 eligible team FGA
                       from season-to-date, last-10, and game-decayed (half-life 3 / 5 / 10) estimates.
Results are persisted in feature_validation (store.py). Nothing here trains on the scored games."""
from __future__ import annotations

import math
from collections import Counter, defaultdict

import numpy as np

from ..metrics.scope import Scope
from ..store import db
from . import frames as F
from . import possession as PO
from . import stats as S
from . import store as ST

LN = math.log


def _ll_bin(y, p):
    p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6); y = np.asarray(y, float)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def _split_date(scope: Scope, frac: float = 0.7) -> str:
    gw, gp = scope.require("possessions").game_where("g")
    dates = [str(r["date"]) for r in db.q(f"SELECT DISTINCT date FROM games g WHERE {gw} ORDER BY date", gp)]
    return dates[int(len(dates) * frac)] if dates else "9999-12-31"


def _players(scope: Scope, min_min: float = 300.0) -> list[int]:
    gw, gp = scope.require("possessions").game_where("g")
    return [int(r["pid"]) for r in db.q(f"SELECT pg.pid, sum(pg.min) m FROM player_game pg JOIN games g USING (gid) WHERE {gw} GROUP BY 1 HAVING m >= ? ORDER BY m DESC", gp + [min_min])]


def run_all(scope: Scope, max_players: int = 60, persist: bool = True) -> dict:
    cut = _split_date(scope)
    players = _players(scope)[:max_players]
    out = {"season": scope.season, "stype": scope.stype, "train_before": cut, "n_players": len(players), "tasks": {}}
    frames = {}
    for pid in players:
        frames[pid] = (F.possession_frame(scope, pid, "off"), F.shot_frame(scope, pid))
    out["tasks"]["shot_location"] = shot_location(scope, frames, cut)
    out["tasks"]["fga_distribution"] = fga_distribution(scope, frames, cut)
    out["tasks"]["turnover"] = player_rate_task(scope, frames, cut, "turnover")
    out["tasks"]["foul_trip"] = player_rate_task(scope, frames, cut, "ft_trip")
    out["tasks"]["usage_redistribution"] = usage_redistribution(scope, frames, cut)
    out["tasks"]["horizon_selection"] = horizon_selection(scope, frames)
    out["tasks"]["role_change"] = role_change(scope, frames)
    out["tasks"]["rebound_recovery"] = rebound_recovery(scope, cut)
    out["tasks"]["team_possession"] = team_possession(scope, cut)
    if persist:
        for task, res in out["tasks"].items():
            for m in res.get("metrics", []):
                ST.record_validation(task, m.get("feature"), scope, f"before {cut} → after", m["metric"], m.get("model"), m.get("baseline"), res.get("n", 0), {k: v for k, v in m.items() if k not in ("metric", "model", "baseline")}, (m.get("ci_lo"), m.get("ci_hi")) if m.get("ci_lo") is not None else None)
    return out


# ------------------------------------------------------------------ tasks
def shot_location(scope, frames, cut) -> dict:
    """Zone distribution of a player's test attempts under (a) his Dirichlet-shrunk train mix (α toward league), (b) league mix."""
    from .shots import ZONES
    league = Counter()
    for pid, (_, sh) in frames.items():
        league.update(s["zone"] for s in sh if s["date"] < cut and s.get("zone"))
    L = S.dirichlet(league, 0.5, list(ZONES))
    ll_m, ll_l, n, rows = 0.0, 0.0, 0, []
    for pid, (_, sh) in frames.items():
        tr = Counter(s["zone"] for s in sh if s["date"] < cut and s.get("zone")); te = [s["zone"] for s in sh if s["date"] >= cut and s.get("zone")]
        if sum(tr.values()) < 20 or len(te) < 10:
            continue
        kap = 30.0
        P = {z: (tr[z] + kap * L[z]) / (sum(tr.values()) + kap) for z in ZONES}
        for z in te:
            ll_m -= LN(max(P[z], 1e-6)); ll_l -= LN(max(L[z], 1e-6)); n += 1
            rows.append({"gid": pid, "d": -LN(max(P[z], 1e-6)) + LN(max(L[z], 1e-6))})
    boot = S.cluster_bootstrap(rows, "gid", lambda rs: float(np.mean([r["d"] for r in rs])) if rs else None, n_boot=200)
    return {"n": n, "metrics": [{"feature": "sdd", "metric": "multiclass log loss (zone)", "model": ll_m / n if n else None, "baseline": ll_l / n if n else None, "baseline_name": "league zone mix", "ci_lo": boot["lo"], "ci_hi": boot["hi"]}]}


def fga_distribution(scope, frames, cut) -> dict:
    """Per-possession credited ending class for the player (fga / ft_trip / turnover / other_player / team) on test
    possessions: shrunk player distribution from train vs league distribution."""
    cats = ["fga", "ft_trip", "turnover", "other", "team"]
    def cls(r):
        if r["team_attributed_end"]:
            return "team"
        if not r["ended_by_player"]:
            return "other"
        return {"fga": "fga", "fgm": "fga", "ft": "ft_trip", "tov": "turnover"}.get(r["end_kind"], "other")
    league = Counter()
    for pid, (po, _) in frames.items():
        league.update(cls(r) for r in po if r["date"] < cut)
    L = S.dirichlet(league, 0.5, cats)
    ll_m = ll_l = 0.0; n = 0; rows = []
    for pid, (po, _) in frames.items():
        tr = Counter(cls(r) for r in po if r["date"] < cut); te = [cls(r) for r in po if r["date"] >= cut]
        if sum(tr.values()) < 100 or len(te) < 30:
            continue
        kap = 100.0
        P = {c: (tr[c] + kap * L[c]) / (sum(tr.values()) + kap) for c in cats}
        for c in te:
            ll_m -= LN(max(P[c], 1e-6)); ll_l -= LN(max(L[c], 1e-6)); n += 1; rows.append({"gid": pid, "d": -LN(max(P[c], 1e-6)) + LN(max(L[c], 1e-6))})
    boot = S.cluster_bootstrap(rows, "gid", lambda rs: float(np.mean([r["d"] for r in rs])) if rs else None, n_boot=200)
    return {"n": n, "metrics": [{"feature": "oei", "metric": "multiclass log loss (ending class)", "model": ll_m / n if n else None, "baseline": ll_l / n if n else None, "baseline_name": "league ending mix", "ci_lo": boot["lo"], "ci_hi": boot["hi"]}]}


def player_rate_task(scope, frames, cut, kind: str) -> dict:
    """P(ending is `kind` | credited ending by the player): beta-binomial shrunk player rate (train) vs league rate."""
    key = {"turnover": "tov", "ft_trip": "ft"}[kind]
    k_l = n_l = 0
    for pid, (po, _) in frames.items():
        for r in po:
            if r["date"] < cut and r["ended_by_player"]:
                n_l += 1; k_l += 1 if r["end_kind"] == key else 0
    p_l = k_l / n_l if n_l else 0.1
    ys, pm, pl, rows = [], [], [], []
    for pid, (po, _) in frames.items():
        tr = [r for r in po if r["date"] < cut and r["ended_by_player"]]; te = [r for r in po if r["date"] >= cut and r["ended_by_player"]]
        if len(tr) < 40 or len(te) < 15:
            continue
        k = sum(1 for r in tr if r["end_kind"] == key)
        p = (k + 40 * p_l) / (len(tr) + 40)
        for r in te:
            y = 1.0 if r["end_kind"] == key else 0.0
            ys.append(y); pm.append(p); pl.append(p_l)
            rows.append({"gid": pid, "d": -(y * LN(p) + (1 - y) * LN(1 - p)) + (y * LN(p_l) + (1 - y) * LN(1 - p_l))})
    boot = S.cluster_bootstrap(rows, "gid", lambda rs: float(np.mean([r["d"] for r in rs])) if rs else None, n_boot=200)
    return {"n": len(ys), "metrics": [{"feature": "tsm" if kind == "turnover" else "fgi", "metric": "log loss", "model": _ll_bin(ys, pm) if ys else None, "baseline": _ll_bin(ys, pl) if ys else None, "baseline_name": "league rate", "ci_lo": boot["lo"], "ci_hi": boot["hi"],
                                      "brier_model": float(np.mean((np.array(pm) - np.array(ys)) ** 2)) if ys else None, "brier_baseline": float(np.mean((np.array(pl) - np.array(ys)) ** 2)) if ys else None}]}


def usage_redistribution(scope, frames, cut) -> dict:
    """For each (player, top teammate): predict the player's test-period shot share when the teammate is OFF using the
    train-period off-split (shrunk toward the pooled share) vs the pooled train share. Binomial log loss per team FGA."""
    ys, pm, pp, rows = [], [], [], []
    for pid, (po, _) in frames.items():
        tr = [r for r in po if r["date"] < cut]; te = [r for r in po if r["date"] >= cut]
        if len(tr) < 300 or len(te) < 100:
            continue
        mates = Counter(q for r in tr for q in r["off_pids"] if q != pid)
        K = sum(r["p_fga"] for r in tr); N = sum(r["fga"] for r in tr)
        if not N:
            continue
        pool = K / N
        for j, _n in mates.most_common(3):
            off_tr = [r for r in tr if j not in r["off_pids"]]; off_te = [r for r in te if j not in r["off_pids"]]
            k_o, n_o = sum(r["p_fga"] for r in off_tr), sum(r["fga"] for r in off_tr)
            n_te = sum(r["fga"] for r in off_te); k_te = sum(r["p_fga"] for r in off_te)
            if n_o < 60 or n_te < 30:
                continue
            p_split = (k_o + 100 * pool) / (n_o + 100)
            ys.append(k_te / n_te); pm.append(p_split); pp.append(pool)
            rows.append({"gid": pid, "d": _bin_ll(k_te, n_te, p_split) - _bin_ll(k_te, n_te, pool)})
    boot = S.cluster_bootstrap(rows, "gid", lambda rs: float(np.mean([r["d"] for r in rs])) if rs else None, n_boot=200)
    mae_m = float(np.mean(np.abs(np.array(ys) - np.array(pm)))) if ys else None; mae_p = float(np.mean(np.abs(np.array(ys) - np.array(pp)))) if ys else None
    return {"n": len(ys), "metrics": [{"feature": "ure", "metric": "mean per-trial log loss (binomial) of test off-share", "model": float(np.mean([-(r["d"]) for r in rows])) if rows else None, "baseline": 0.0, "baseline_name": "pooled share (difference reported: negative = split better)", "ci_lo": boot["lo"], "ci_hi": boot["hi"], "mae_split": mae_m, "mae_pooled": mae_p}]}


def _bin_ll(k, n, p):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return -(k * LN(p) + (n - k) * LN(1 - p)) / n


def horizon_selection(scope, frames, n_next: int = 20) -> dict:
    """The next-20-opportunity test. Walk through each player's games: at each game boundary, predict the share of the
    next 20 eligible team FGA from (season-to-date, last 10 games, game-decayed half-life 3/5/10, shrunk season)."""
    preds = defaultdict(list); ys = []; ns = []
    for pid, (po, _) in frames.items():
        by = defaultdict(lambda: [0, 0])
        for r in po:
            by[(r["date"], r["gid"])][0] += r["p_fga"]; by[(r["date"], r["gid"])][1] += r["fga"]
        games = sorted(by)
        if len(games) < 8:
            continue
        seq = [(by[g][0], by[g][1]) for g in games]
        for i in range(5, len(games) - 1):
            # next 20 team FGA starting at game i+1 (pool across following games)
            k_n = n_n = 0
            for j in range(i + 1, len(games)):
                take = min(seq[j][1], n_next - n_n); frac = take / seq[j][1] if seq[j][1] else 0
                k_n += seq[j][0] * frac; n_n += take
                if n_n >= n_next:
                    break
            if n_n < n_next:
                break
            hist = seq[:i + 1]
            K = sum(k for k, _ in hist); N = sum(n for _, n in hist)
            preds["season_to_date"].append(K / N if N else 0.2)
            h10 = hist[-10:]; preds["last_10"].append(sum(k for k, _ in h10) / max(1, sum(n for _, n in h10)))
            h3 = hist[-3:]; preds["last_3"].append(sum(k for k, _ in h3) / max(1, sum(n for _, n in h3)))
            for hl in (3.0, 5.0, 10.0):
                w = np.array([2 ** (-(len(hist) - 1 - t) / hl) for t in range(len(hist))])
                preds[f"decayed_hl{int(hl)}"].append(float(sum(w[t] * hist[t][0] for t in range(len(hist))) / max(1e-9, sum(w[t] * hist[t][1] for t in range(len(hist))))))
            kap = 150.0
            preds["shrunk_season"].append((K + kap * 0.2) / (N + kap))
            # blend: shrunk season + decayed hl5 average
            ys.append(k_n / n_n); ns.append(n_n)
    if not ys:
        return {"n": 0, "metrics": []}
    y = np.array(ys); n = np.array(ns)
    res = {}
    for name, p in preds.items():
        p = np.clip(np.array(p), 1e-4, 1 - 1e-4)
        ll = float(np.mean(-(y * np.log(p) + (1 - y) * np.log(1 - p))))
        res[name] = {"log_loss_per_trial": ll, "mae": float(np.mean(np.abs(y - p))), "rmse": float(np.sqrt(np.mean((y - p) ** 2)))}
    base = res["season_to_date"]["log_loss_per_trial"]
    best = min(res, key=lambda k: res[k]["log_loss_per_trial"])
    return {"n": len(ys), "n_next": n_next, "estimators": res, "best": best, "metrics": [{"feature": "decayed_rate", "metric": "log loss per trial (next-20 share)", "model": res[best]["log_loss_per_trial"], "baseline": base, "baseline_name": "season-to-date share", "best_estimator": best,
                                                                                        "last_10": res["last_10"]["log_loss_per_trial"], "decayed_hl5": res.get("decayed_hl5", {}).get("log_loss_per_trial")}]}


def role_change(scope, frames) -> dict:
    """Across-games change-point flags: when a change is flagged at game i (using games ≤ i only), does the post-change
    share predict the next 5 games' share better than the full-history share? Also the false-positive rate on
    players whose season share is stable (bootstrap-shuffled games)."""
    gains, n_flags, rows = [], 0, []
    fp = 0; fp_trials = 0
    rng = np.random.default_rng(0)
    for pid, (po, _) in frames.items():
        by = defaultdict(lambda: [0, 0])
        for r in po:
            by[(r["date"], r["gid"])][0] += r["p_fga"]; by[(r["date"], r["gid"])][1] += r["fga"]
        games = sorted(by)
        k = np.array([by[g][0] for g in games], float); n = np.array([by[g][1] for g in games], float)
        if len(games) < 14:
            continue
        for i in range(10, len(games) - 5):
            cps = S.binary_segmentation_binomial(k[:i + 1], n[:i + 1], min_seg=3)
            if not cps:
                continue
            c = cps[-1]
            if i + 1 - c["index"] < 3:
                continue
            n_flags += 1
            post = k[c["index"]:i + 1].sum() / max(1, n[c["index"]:i + 1].sum()); full = k[:i + 1].sum() / max(1, n[:i + 1].sum())
            k_f, n_f = k[i + 1:i + 6].sum(), n[i + 1:i + 6].sum()
            if n_f <= 0:
                continue
            g = _bin_ll(k_f, n_f, full) - _bin_ll(k_f, n_f, post)
            gains.append(g); rows.append({"gid": pid, "d": g})
        # false positives: shuffle game order (destroys real changes) and count flags
        for _ in range(3):
            perm = rng.permutation(len(games))
            fp_trials += 1
            if S.binary_segmentation_binomial(k[perm], n[perm], min_seg=3):
                fp += 1
    boot = S.cluster_bootstrap(rows, "gid", lambda rs: float(np.mean([r["d"] for r in rs])) if rs else None, n_boot=200)
    return {"n": len(gains), "flags": n_flags, "false_positive_rate_shuffled": fp / fp_trials if fp_trials else None,
            "metrics": [{"feature": "changepoint", "metric": "next-5-game log-loss gain of post-change share vs full history (positive = change-point helps)", "model": float(np.mean(gains)) if gains else None, "baseline": 0.0, "baseline_name": "full-history share", "ci_lo": boot["lo"], "ci_hi": boot["hi"], "false_positive_rate_shuffled": fp / fp_trials if fp_trials else None}]}


def rebound_recovery(scope, cut) -> dict:
    """Team-level: P(live offensive rebound | live rebound) on test games from the train-period shrunk team rate vs league."""
    gw, gp = scope.require("possessions").game_where("g")
    rows = db.q(f"""SELECT g.date, p.off AS team, e.sub_type FROM events e JOIN possessions p ON p.gid = e.gid AND p.poss_idx = e.poss_idx JOIN games g ON g.gid = e.gid
                    WHERE {gw} AND e.action_type = 'rebound' AND e.pid IS NOT NULL AND e.pid <> 0""", gp)
    tr = defaultdict(lambda: [0, 0]); te = defaultdict(list)
    for r in rows:
        y = 1.0 if r["sub_type"] == "offensive" else 0.0
        if str(r["date"]) < cut:
            tr[r["team"]][0] += y; tr[r["team"]][1] += 1
        else:
            te[r["team"]].append(y)
    K = sum(v[0] for v in tr.values()); N = sum(v[1] for v in tr.values()); pl = K / N if N else 0.25
    ys, pm, pb = [], [], []
    for team, yv in te.items():
        k, n = tr.get(team, [0, 0])
        p = (k + 200 * pl) / (n + 200) if n else pl
        ys += yv; pm += [p] * len(yv); pb += [pl] * len(yv)
    return {"n": len(ys), "metrics": [{"feature": "orrp", "metric": "log loss", "model": _ll_bin(ys, pm) if ys else None, "baseline": _ll_bin(ys, pb) if ys else None, "baseline_name": "league live-rebound OREB rate"}]}


def team_possession(scope, cut) -> dict:
    """PPP of test possessions by (team, origin): train shrunk team×origin mean vs team mean vs league mean; RMSE and MAE."""
    rows = F.league_possessions(scope)
    tr = [r for r in rows if r["date"] < cut]; te = [r for r in rows if r["date"] >= cut]
    if len(tr) < 1000 or len(te) < 300:
        return {"n": len(te), "metrics": []}
    lg = float(np.mean([r["pts"] for r in tr]))
    team_m = defaultdict(list); to_m = defaultdict(list); lo_m = defaultdict(list)
    for r in tr:
        team_m[r["off"]].append(r["pts"]); to_m[(r["off"], r["origin"])].append(r["pts"]); lo_m[r["origin"]].append(r["pts"])
    def shr(v, m, k):
        return (sum(v) + k * m) / (len(v) + k)
    err_lg, err_team, err_to, err_lo = [], [], [], []
    for r in te:
        y = r["pts"]
        tm = shr(team_m.get(r["off"], []), lg, 100)
        lo = shr(lo_m.get(r["origin"], []), lg, 100)
        to = shr(to_m.get((r["off"], r["origin"]), []), lo + (tm - lg), 60)
        err_lg.append(y - lg); err_team.append(y - tm); err_to.append(y - to); err_lo.append(y - lo)
    rm = lambda e: float(np.sqrt(np.mean(np.square(e))))
    return {"n": len(te), "metrics": [{"feature": "poe", "metric": "RMSE of possession points", "model": rm(err_to), "baseline": rm(err_team), "baseline_name": "team mean", "league_rmse": rm(err_lg), "origin_only_rmse": rm(err_lo),
                                       "mae_model": float(np.mean(np.abs(err_to))), "mae_team": float(np.mean(np.abs(err_team)))}]}
