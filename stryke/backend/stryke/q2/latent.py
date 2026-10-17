"""Scoring dependence and latent game states (pre-MACHINE mandate section 8). Hypotheses (momentum, hot hand, game-level
scoring environments) are tested, not assumed. Every test uses realised Q2 data of non-quarantined games; predictive
comparisons are chronological (train seasons < test season) with game-clustered intervals.

  1 overdispersion        Are team Q2 points more variable than independent possessions imply?
                          independent: Var(pts | n) = n σ²  (σ² = per-possession variance, train seasons)
                          latent game effect: Var = n σ² + n² τ²  (τ² by method of moments on train seasons)
                          held-out Gaussian log score of the realised Q2 points under both (mean = n·μ_team, prior games)
  2 serial dependence     Does a team's previous Q2 possession (scored or not) change P(score) beyond the possession origin?
                          held-out log loss: origin-only vs origin × own-previous-scored (beta-binomial shrinkage)
  3 path permutation test Under exchangeability of the game's own scoring events (same teams, points and times; order of
                          who scored permuted), how unusual are the observed largest run, longest drought, lead changes,
                          margin excursion range and time to first ±5? A significant excess of runs over the null is
                          evidence of persistence that independent possession sampling would miss.
  4 joint home/away       handled in the benchmark walk-forward: M5 with the fitted ρ vs the same model with ρ = 0."""
from __future__ import annotations

import datetime as dt
import json
import math
from collections import defaultdict

import numpy as np

from .. import config
from ..features import stats as S
from ..store import db
from . import store as QS

LATENT_VERSION = "q2-latent-1.0.0"
OUT = config.STATE / "readiness"


def _poss(seasons: list[str]) -> list[dict]:
    return db.q("""SELECT p.gid, g.season, g.date, p.off, p.poss_idx, p.pts, p.outcome, p.start_s,
                          lag(p.outcome) OVER w AS prev_outcome, lag(p.period) OVER w AS prev_period
                   FROM possessions p JOIN games g USING (gid) LEFT JOIN game_quality q ON q.gid = g.gid
                   WHERE g.season IN (SELECT UNNEST(?::VARCHAR[])) AND g.stype = 'regular' AND g.final AND NOT coalesce(q.quarantined, FALSE) AND p.period = 2
                   WINDOW w AS (PARTITION BY p.gid ORDER BY p.poss_idx)
                   ORDER BY g.date, p.gid, p.poss_idx""", [list(seasons)])


def overdispersion(train: list[str], test: list[str]) -> dict:
    tr = _poss(train); te = _poss(test)
    def team_games(rows):
        tg = defaultdict(lambda: [0, 0.0, None, None])
        for r in rows:
            k = (r["gid"], r["off"]); t = tg[k]; t[0] += 1; t[1] += (r["pts"] or 0); t[2] = r["date"]; t[3] = r["season"]
        return tg
    pts = np.array([(r["pts"] or 0) for r in tr], float)
    mu, sig2 = float(pts.mean()), float(pts.var())
    tg = team_games(tr)
    n = np.array([v[0] for v in tg.values()], float); y = np.array([v[1] for v in tg.values()], float)
    resid2 = (y - n * mu) ** 2
    # E[resid²] = n σ² + n² τ² (+ between-team variance, absorbed into τ² here: the test uses the same structure)
    A = np.column_stack([n, n ** 2]); coef, *_ = np.linalg.lstsq(A, resid2, rcond=None)
    tau2 = float(max(coef[1], 0.0)); sig2_fit = float(max(coef[0], 1e-6))
    tg_te = team_games(te)
    recs = []
    for (gid, team), (nn, yy, date, season) in tg_te.items():
        m = nn * mu
        for name, var in (("independent", nn * sig2), ("latent_game_effect", nn * sig2_fit + nn * nn * tau2)):
            recs.append({"gid": gid, "model": name, "v": 0.5 * math.log(2 * math.pi * var) + (yy - m) ** 2 / (2 * var), "z": (yy - m) / math.sqrt(var)})
    out = {"train": train, "test": test, "mu_pts_per_poss": mu, "sigma2_per_poss": sig2, "fit": {"sigma2": sig2_fit, "tau2": tau2}, "dispersion_ratio_train": float(resid2.sum() / (n * sig2).sum())}
    for name in ("independent", "latent_game_effect"):
        rs = [r for r in recs if r["model"] == name]
        b = S.cluster_bootstrap(rs, "gid", lambda q: float(np.mean([x["v"] for x in q])), n_boot=150)
        z = np.array([r["z"] for r in rs])
        out[name] = {"neg_logscore": b["point"], "lo": b["lo"], "hi": b["hi"], "n": len(rs), "z_sd": float(z.std()), "cov80": float(np.mean(np.abs(z) <= 1.2816))}
    d = [{"gid": a["gid"], "d": b_["v"] - a["v"]} for a, b_ in zip([r for r in recs if r["model"] == "independent"], [r for r in recs if r["model"] == "latent_game_effect"])]
    bb = S.cluster_bootstrap(d, "gid", lambda q: float(np.mean([x["d"] for x in q])), n_boot=150)
    out["latent_minus_independent"] = {"mean": bb["point"], "lo": bb["lo"], "hi": bb["hi"], "latent_better": bb["hi"] < 0}
    return out


def serial(train: list[str], test: list[str]) -> dict:
    def rows(seasons):
        out = []; last = {}
        cur = None
        for r in _poss(seasons):
            if r["gid"] != cur:
                last = {}; cur = r["gid"]
            origin = "start" if r["prev_period"] != 2 else (r["prev_outcome"] or "other")
            prev_own = last.get(r["off"])
            out.append({"gid": r["gid"], "origin": origin, "prev_own": "none" if prev_own is None else ("scored" if prev_own > 0 else "empty"), "y": 1.0 if (r["pts"] or 0) > 0 else 0.0})
            last[r["off"]] = r["pts"] or 0
        return out
    tr = rows(train); te = rows(test)
    lg = np.mean([r["y"] for r in tr])
    o = defaultdict(lambda: [0.0, 0]); op = defaultdict(lambda: [0.0, 0])
    for r in tr:
        o[r["origin"]][0] += r["y"]; o[r["origin"]][1] += 1
        op[(r["origin"], r["prev_own"])][0] += r["y"]; op[(r["origin"], r["prev_own"])][1] += 1
    p_o = {k: (v[0] + 20 * lg) / (v[1] + 20) for k, v in o.items()}
    p_op = {k: (v[0] + 200 * p_o.get(k[0], lg)) / (v[1] + 200) for k, v in op.items()}
    recs = []
    for r in te:
        a = p_o.get(r["origin"], lg); b = p_op.get((r["origin"], r["prev_own"]), a)
        la = -(r["y"] * math.log(a) + (1 - r["y"]) * math.log(1 - a)); lb = -(r["y"] * math.log(b) + (1 - r["y"]) * math.log(1 - b))
        recs.append({"gid": r["gid"], "d": lb - la, "a": la, "b": lb})
    bb = S.cluster_bootstrap(recs, "gid", lambda q: float(np.mean([x["d"] for x in q])), n_boot=150)
    table = {f"{k[0]}|{k[1]}": {"p_score": v, "n": op[k][1]} for k, v in sorted(p_op.items()) if op[k][1] >= 200}
    return {"train": train, "test": test, "n_test": len(te), "logloss_origin_only": float(np.mean([x["a"] for x in recs])), "logloss_origin_x_prev_own": float(np.mean([x["b"] for x in recs])),
            "delta": {"mean": bb["point"], "lo": bb["lo"], "hi": bb["hi"], "lag_helps": bb["hi"] < 0}, "rates": table}


def _path_stats(seq: list[tuple[float, int, int]]) -> dict:
    """seq = [(elapsed_q2_s, team_sign(+1 home / -1 away), pts)] in time order, margin starting at 0 (change)."""
    m = 0; mx = 0; mn = 0; run_team = 0; run = 0; best_run = 0; lead = 0; changes = 0; first5 = None
    last_t = {1: 0.0, -1: 0.0}; drought = 0.0
    for t, s, p in seq:
        m += s * p; mx = max(mx, m); mn = min(mn, m)
        if s == run_team:
            run += p
        else:
            run_team, run = s, p
        best_run = max(best_run, run)
        drought = max(drought, t - last_t[s]); last_t[s] = t
        sgn = 1 if m > 0 else -1 if m < 0 else 0
        if sgn != 0 and lead != 0 and sgn != lead:
            changes += 1
        if sgn != 0:
            lead = sgn
        if first5 is None and abs(m) >= 5:
            first5 = t
    for s in (1, -1):
        drought = max(drought, 720.0 - last_t[s])
    return {"largest_run": best_run, "longest_drought_s": drought, "margin_changes_sign": changes, "excursion_range": mx - mn, "time_to_first_5": first5 if first5 is not None else 720.0}


def permutation(seasons: list[str], n_games: int = 1500, n_perm: int = 60, seed: int = 0) -> dict:
    acc = QS.labels_access("latent-state permutation test on realised Q2 scoring sequences (section 8 research)")
    gids = [r["gid"] for r in QS.q_labels(acc, "SELECT gid FROM q2_path_summary WHERE season IN (SELECT UNNEST(?::VARCHAR[])) AND stype = 'regular' AND quality = 'ok' ORDER BY gid", [list(seasons)])]
    rng = np.random.default_rng(seed); rng.shuffle(gids); gids = gids[:n_games]
    ev = QS.q_labels(acc, """SELECT p.gid, p.elapsed_q2_s, p.score_home_after - p.score_home_before dh, p.score_away_after - p.score_away_before da FROM q2_path_events p
                             WHERE p.gid IN (SELECT UNNEST(?::VARCHAR[])) AND (p.score_home_after > p.score_home_before OR p.score_away_after > p.score_away_before) ORDER BY p.gid, p.seq""", [gids])
    by = defaultdict(list)
    for e in ev:
        by[e["gid"]].append((float(e["elapsed_q2_s"]), 1 if e["dh"] > 0 else -1, int(e["dh"] if e["dh"] > 0 else e["da"])))
    # possession-level null: keep the alternating possession order and times; permute each team's possession point values
    # among that team's own Q2 possessions (independent possessions given the team, the game and the alternation)
    home = {r["gid"]: r["home"] for r in db.q("SELECT gid, home FROM games WHERE gid IN (SELECT UNNEST(?::VARCHAR[]))", [gids])}
    poss = db.q("SELECT gid, poss_idx, off, pts, end_s FROM possessions WHERE period = 2 AND gid IN (SELECT UNNEST(?::VARCHAR[])) ORDER BY gid, poss_idx", [gids])
    pby = defaultdict(list)
    for r in poss:
        pby[r["gid"]].append((float(r["end_s"]) - 720.0, 1 if r["off"] == home.get(r["gid"]) else -1, int(r["pts"] or 0)))
    keys = ("largest_run", "longest_drought_s", "margin_changes_sign", "excursion_range", "time_to_first_5")
    nulls = {"scoring_order": defaultdict(lambda: [[], [], []]), "possession_values": defaultdict(lambda: [[], [], []])}
    for gid, seq in by.items():
        if len(seq) < 6 or gid not in pby:
            continue
        o = _path_stats(seq)
        times = [x[0] for x in seq]; who = [(x[1], x[2]) for x in seq]
        ps = pby[gid]
        perms_a, perms_b = [], []
        for _ in range(n_perm):
            idx = rng.permutation(len(who)); perms_a.append(_path_stats([(times[i], who[j][0], who[j][1]) for i, j in enumerate(idx)]))
            vals = {1: [p for _, s_, p in ps if s_ == 1], -1: [p for _, s_, p in ps if s_ == -1]}
            for s_ in (1, -1):
                rng.shuffle(vals[s_])
            it = {1: iter(vals[1]), -1: iter(vals[-1])}
            perms_b.append(_path_stats([(t, s_, v) for t, s_, _p in ps for v in [next(it[s_])] if v > 0]))
        for name, perms in (("scoring_order", perms_a), ("possession_values", perms_b)):
            for k in keys:
                pv = np.array([p[k] for p in perms]); cell = nulls[name][k]
                cell[0].append(o[k]); cell[1].append(pv.mean()); cell[2].append(float((pv < o[k]).mean() + 0.5 * (pv == o[k]).mean()))
    out = {"seasons": seasons, "n_games": len(nulls["possession_values"]["largest_run"][0]), "n_perm": n_perm, "nulls": {}}
    for name, d in nulls.items():
        out["nulls"][name] = {}
        for k in keys:
            a = np.array(d[k][0]); b = np.array(d[k][1]); p = np.array(d[k][2])
            if not len(a):
                continue
            diff = a - b; se = diff.std() / math.sqrt(len(diff))
            out["nulls"][name][k] = {"observed_mean": float(a.mean()), "null_mean": float(b.mean()), "diff": float(diff.mean()), "diff_ci95": [float(diff.mean() - 1.96 * se), float(diff.mean() + 1.96 * se)],
                                     "mean_pit": float(p.mean()), "pit_hist": np.histogram(p, bins=10, range=(0, 1))[0].tolist(),
                                     "reading": "observed exceeds the null" if diff.mean() - 1.96 * se > 0 else "observed below the null" if diff.mean() + 1.96 * se < 0 else "consistent with the null"}
    out["interpretation"] = {"scoring_order": "permutes WHO scored at each scoring time (ignores possession alternation): a naive event-level independence null",
                             "possession_values": "keeps the alternating possession sequence and times and permutes each team's own possession point values: the independent-possession null a possession-based simulator implements. Agreement here means independent possession sampling reproduces runs, droughts, lead changes and excursions; a significant excess of runs would be evidence of persistence (momentum) that it would miss."}
    return out


def run(test_seasons: list[str], persist: bool = True, progress=None) -> dict:
    res = {"version": LATENT_VERSION, "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "overdispersion": {}, "serial": {}}
    all_s = [r["season"] for r in db.q("SELECT DISTINCT season FROM games WHERE stype = 'regular' ORDER BY season")]
    for s in test_seasons:
        prior = [x for x in all_s if x < s][-3:]
        if not prior:
            continue
        if progress:
            progress(f"latent {s}")
        res["overdispersion"][s] = overdispersion(prior, [s])
        res["serial"][s] = serial(prior, [s])
    if progress:
        progress("permutation test")
    res["permutation"] = permutation(test_seasons)
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "latent.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def latest() -> dict | None:
    p = OUT / "latent.json"
    return json.loads(p.read_text()) if p.exists() else None
