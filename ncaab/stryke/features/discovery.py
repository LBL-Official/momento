"""[STRYKE-NCAAB fork of stryke/features/discovery.py (NBA, read-only reference).] College: support thresholds rescaled to a college
player-season, k-means / PCA are local numpy (no STRYKE learning package), the placeholder transition_share axis is dropped, on-court
team totals come from the derived possessions (the college box has no on/off columns), zone features use located shots only.

Automated feature discovery (Phase 2): controlled interaction screening with FDR control and chronological
held-out predictive gain; unsupervised player archetypes with stability; lineup archetypes; sequence pattern mining.
Discovered features are registered in the feature store (store.py) with definition, support, evidence and version."""
from __future__ import annotations

import math
from collections import Counter, defaultdict

import numpy as np

from . import db
from . import fam_common as FC
from . import frames as F
from . import stats as S
from .scope import Scope

# candidate conditioning dimensions for player shot-share interactions (configuration-driven, bounded)
CANDIDATES = [
    {"id": "css_x_origin", "dim": "origin", "target": "shot share", "label": "player × possession origin"},
    {"id": "css_x_period", "dim": "period", "target": "shot share", "label": "player × period"},
    {"id": "css_x_margin", "dim": "margin_band", "target": "shot share", "label": "player × score margin"},
    {"id": "css_x_home", "dim": "is_home", "target": "shot share", "label": "player × home/away"},
    {"id": "css_x_stint", "dim": "stint_bin", "target": "shot share", "label": "player × stint age"},
    {"id": "css_x_teammate", "dim": "teammate", "target": "shot share", "label": "player × teammate on/off"},
    {"id": "css_x_opp", "dim": "opp", "target": "shot share", "label": "player × opponent"},
    {"id": "three_x_margin", "dim": "margin_band", "target": "three-point share", "label": "three-point share × score margin"},
    {"id": "three_x_origin", "dim": "origin", "target": "three-point share", "label": "three-point share × possession origin"},
    {"id": "rim_x_teammate", "dim": "teammate", "target": "rim share", "label": "rim share × teammate on/off"},
]
MIN_SUPPORT = 20          # NBA: 30; a college player has ~1/3 of the attempts


def _dim_value(r: dict, dim: str, teammate: int | None = None):
    if dim == "stint_bin":
        a = r.get("stint_age_s")
        return None if a is None else ("0-4" if a < 240 else "4-8" if a < 480 else "8+")
    if dim == "teammate":
        return "on" if teammate in r["off_pids"] else "off"
    if dim == "opp":
        return r.get("def") if "def" in r else r.get("opp")
    return r.get(dim)


def screen_player(scope: Scope, pid: int, poss: list[dict] | None = None, shots: list[dict] | None = None, q: float = 0.10) -> dict:
    """For each candidate: stratified binomial LR test (does the stratum change the target?), BH-adjusted; then a
    chronological split (first 70% of games train, last 30% test) comparing the held-out log loss of the stratified
    (shrunk) estimate against the pooled estimate. A candidate is 'retained' only if it passes BH AND improves
    held-out log loss."""
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    shots = shots if shots is not None else F.shot_frame(scope, pid)
    games = sorted({(r["date"], r["gid"]) for r in poss})
    if len(games) < 6:
        return {"pid": pid, "unsupported": True, "reason": "fewer than 6 games"}
    cut = games[int(len(games) * 0.7)][0]
    results = []
    mates = Counter(q for r in poss for q in r["off_pids"] if q != pid)
    top_mates = [m for m, _ in mates.most_common(4)]
    for cand in CANDIDATES:
        targets = []
        if cand["target"] == "shot share":
            rows = poss; k_fn = lambda r: r["p_fga"]; n_fn = lambda r: r["fga"]
        elif cand["target"] == "three-point share":
            rows = shots; k_fn = lambda s: 1 if s["is3"] else 0; n_fn = lambda s: 1
        else:
            rows = FC.located(shots); k_fn = lambda s: 1 if s["zone"] == "ra" else 0; n_fn = lambda s: 1
        tms = top_mates if cand["dim"] == "teammate" else [None]
        for tm in tms:
            strata = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])      # k_train, n_train, k_test, n_test
            for r in rows:
                v = _dim_value(r, cand["dim"], tm)
                if v is None:
                    continue
                st = strata[str(v)]
                if r["date"] < cut:
                    st[0] += k_fn(r); st[1] += n_fn(r)
                else:
                    st[2] += k_fn(r); st[3] += n_fn(r)
            strata = {k: v for k, v in strata.items() if v[1] + v[3] >= MIN_SUPPORT}
            if len(strata) < 2:
                continue
            K = sum(v[0] for v in strata.values()); N = sum(v[1] for v in strata.values())
            if N < 2 * MIN_SUPPORT:
                continue
            p0 = K / N
            # LR test on the training split
            ll_pool = sum(_binll(v[0], v[1], p0) for v in strata.values())
            ll_strat = sum(_binll(v[0], v[1], v[0] / v[1]) for v in strata.values() if v[1] > 0)
            lr = 2 * (ll_strat - ll_pool); dfree = len(strata) - 1
            pval = _chi2_sf(lr, dfree)
            # held-out: shrunk stratum estimates (kappa 50) vs pooled
            kap = 30.0
            ll_test_pool = ll_test_strat = 0.0; n_test = 0
            for v in strata.values():
                if v[3] <= 0:
                    continue
                p_s = (v[0] + kap * p0) / (v[1] + kap)
                ll_test_pool += _binll(v[2], v[3], p0); ll_test_strat += _binll(v[2], v[3], p_s); n_test += v[3]
            gain = (ll_test_strat - ll_test_pool) / n_test if n_test else None       # nats per trial, positive = stratified better
            results.append({"candidate": cand["id"], "label": cand["label"] + (f" ({F.player_names([tm]).get(tm)})" if tm else ""), "teammate": tm, "target": cand["target"], "strata": {k: {"train_rate": v[0] / v[1] if v[1] else None, "n_train": int(v[1]), "n_test": int(v[3]), "test_rate": v[2] / v[3] if v[3] else None} for k, v in strata.items()},
                            "lr": lr, "df": dfree, "p": pval, "heldout_gain_nats_per_trial": gain, "n_test": int(n_test), "train_cutoff_date": cut})
    flags = S.benjamini_hochberg([r["p"] for r in results], q=q)
    for r, fl in zip(results, flags):
        r["bh_pass"] = bool(fl)
        r["retained"] = bool(fl and (r["heldout_gain_nats_per_trial"] or 0) > 0)
        r["verdict"] = "retained" if r["retained"] else ("in-sample only" if fl else "no evidence")
    results.sort(key=lambda r: (not r["retained"], r["p"]))
    return {"pid": pid, "n_candidates": len(results), "retained": sum(1 for r in results if r["retained"]), "fdr_q": q, "candidates": results,
            "method": "stratified binomial LR (train 70% chronological) + BH FDR + held-out log-loss gain of shrunk stratified estimate vs pooled (κ = 30)"}


def _binll(k, n, p):
    p = min(max(p, 1e-6), 1 - 1e-6)
    return k * math.log(p) + (n - k) * math.log(1 - p)


def _chi2_sf(x: float, k: int) -> float:
    """Survival function of chi-square with k df (Wilson–Hilferty normal approximation; exact for k=1,2)."""
    if x <= 0:
        return 1.0
    if k == 1:
        return math.erfc(math.sqrt(x / 2))
    if k == 2:
        return math.exp(-x / 2)
    z = ((x / k) ** (1 / 3) - (1 - 2 / (9 * k))) / math.sqrt(2 / (9 * k))
    return 0.5 * math.erfc(z / math.sqrt(2))


# ------------------------------------------------------------------ player archetypes (unsupervised, with stability)
ARCH_FEATURES = ["css", "three_share", "rim_share", "pullup_share", "trips_per_100", "tov_per_100", "oreb_share", "assisted_share", "fga_per_min"]


def player_vectors(scope: Scope, min_min: float = 100.0) -> tuple[np.ndarray, list[int], list[str]]:
    """One row per player with >= min_min minutes and >= 25 located shots: usage, shot mix, foul trips, turnovers, OREB share, assisted share.
    On-court team totals (FGA, possessions, OREB) come from the derived possessions; unlocated shots are excluded from the zone mix."""
    gw, gp = scope.require("possessions").game_where("g")
    oc = FC.player_on_court(scope)
    rows = db.q(f"""
        WITH pg AS (SELECT pg.pid, max(pg.name) AS nm, sum(pg.min) AS mins, sum(pg.fga) AS fga, sum(pg.fg3a) AS fg3a, sum(pg.tov) AS tov, sum(pg.oreb) AS oreb
                    FROM player_game pg JOIN games g USING (gid) WHERE {gw} AND pg.min IS NOT NULL GROUP BY 1),
             sh AS (SELECT s.pid, count(*) n, sum(CASE WHEN s.zone = 'ra' THEN 1 ELSE 0 END) rim, sum(CASE WHEN s.m_pullup OR s.m_stepback THEN 1 ELSE 0 END) pull
                    FROM shots s JOIN games g USING (gid) WHERE {gw} AND s.located GROUP BY 1),
             am AS (SELECT s.pid, sum(CASE WHEN s.made AND s.assist_pid IS NOT NULL AND s.assist_pid <> 0 THEN 1 ELSE 0 END) ast_made, sum(CASE WHEN s.made THEN 1 ELSE 0 END) made
                    FROM shots s JOIN games g USING (gid) WHERE {gw} GROUP BY 1),
             tr AS (SELECT t.pid, count(*) trips FROM ft_trips t JOIN games g USING (gid) WHERE {gw} AND t.type = 'shooting' GROUP BY 1)
        SELECT pg.*, sh.n, sh.rim, sh.pull, am.ast_made, am.made, coalesce(tr.trips, 0) trips FROM pg JOIN sh USING (pid) LEFT JOIN am USING (pid) LEFT JOIN tr USING (pid)
        WHERE pg.mins >= ? AND sh.n >= 25 ORDER BY pg.pid""", gp * 4 + [min_min])
    X, pids, names = [], [], []
    for r in rows:
        o = oc.get(int(r["pid"]))
        if not o or not o["team_fga"] or not o["poss"]:
            continue
        X.append([r["fga"] / o["team_fga"], r["fg3a"] / max(1, r["fga"]), r["rim"] / r["n"], r["pull"] / r["n"], 100 * r["trips"] / o["poss"], 100 * r["tov"] / o["poss"],
                  r["oreb"] / max(1, o["team_oreb"]), (r["ast_made"] / r["made"]) if r["made"] else 0.5, r["fga"] / r["mins"]])
        pids.append(int(r["pid"])); names.append(r["nm"])
    return np.array(X), pids, names

def archetypes(scope: Scope, k_range=(4, 5, 6, 7, 8), n_boot: int = 20, seed: int = 0) -> dict:
    X, pids, names = player_vectors(scope)
    if len(pids) < 30:
        return {"unsupported": True, "reason": f"only {len(pids)} players with enough exposure"}
    Z = (X - X.mean(0)) / (X.std(0) + 1e-9)
    Zp = FC.pca(Z, k=4)[0]
    best = None
    for k in k_range:
        labels, cents, inertia = _km(Zp, k, seed)
        sil = _silhouette(Zp, labels)
        # stability: bootstrap re-clusterings, adjusted Rand vs the full solution on shared points
        rng = np.random.default_rng(seed); aris = []
        for _ in range(n_boot):
            idx = rng.choice(len(pids), len(pids), replace=True)
            l2, _, _ = _km(Zp[idx], k, int(rng.integers(0, 1e6)))
            aris.append(_ari(labels[idx], l2))
        rec = {"k": k, "silhouette": sil, "stability_ari": float(np.mean(aris)), "inertia": inertia}
        if best is None or (sil - 0.5 * (1 - rec["stability_ari"])) > (best["silhouette"] - 0.5 * (1 - best["stability_ari"])):
            best = rec | {"labels": labels, "centroids": cents}
    labels = best["labels"]
    desc = []
    for c in range(best["k"]):
        m = labels == c
        prof = X[m].mean(0)
        desc.append({"cluster": c, "n": int(m.sum()), "profile": {f: float(v) for f, v in zip(ARCH_FEATURES, prof)}, "label": _arch_label(prof), "members": [names[i] for i in np.where(m)[0][:8]]})
    # soft assignment uncertainty: distance ratio to nearest vs second centroid
    d = np.linalg.norm(Zp[:, None, :] - best["centroids"][None, :, :], axis=2)
    srt = np.sort(d, axis=1)
    conf = 1 - srt[:, 0] / (srt[:, 1] + 1e-9)
    return {"k": best["k"], "silhouette": best["silhouette"], "stability_ari": best["stability_ari"], "candidates_tried": list(k_range), "features": ARCH_FEATURES, "clusters": desc,
            "assignments": {str(p): {"cluster": int(l), "confidence": float(cf), "name": nm} for p, l, cf, nm in zip(pids, labels, conf, names)},
            "note": "k chosen by silhouette penalized by bootstrap instability; archetypes are learned structure, not observed labels"}


def _km(Z, k, seed):
    labels, cents, inertia = FC.kmeans(Z, k, seed=seed)
    return np.asarray(labels), np.asarray(cents), inertia


def _silhouette(Z, labels):
    n = len(Z)
    if n < 3 or len(set(labels.tolist())) < 2:
        return 0.0
    if n > 1200:                                        # seeded subsample keeps the n x n distance matrix small (RAM cap)
        sel = np.random.default_rng(0).choice(n, 1200, replace=False)
        Z, labels, n = Z[sel], labels[sel], 1200
    D = np.linalg.norm(Z[:, None, :] - Z[None, :, :], axis=2)
    s = []
    for i in range(n):
        same = labels == labels[i]; same[i] = False
        a = D[i, same].mean() if same.any() else 0.0
        b = min(D[i, labels == c].mean() for c in set(labels.tolist()) if c != labels[i])
        s.append((b - a) / max(a, b, 1e-9))
    return float(np.mean(s))


def _ari(a, b):
    a = np.asarray(a); b = np.asarray(b)
    n = len(a)
    from itertools import combinations
    def comb2(x):
        return x * (x - 1) / 2
    ca = Counter(a.tolist()); cb = Counter(b.tolist()); cab = Counter(zip(a.tolist(), b.tolist()))
    sum_ab = sum(comb2(v) for v in cab.values()); sum_a = sum(comb2(v) for v in ca.values()); sum_b = sum(comb2(v) for v in cb.values())
    exp = sum_a * sum_b / comb2(n) if n > 1 else 0
    mx = 0.5 * (sum_a + sum_b)
    return float((sum_ab - exp) / (mx - exp)) if mx != exp else 1.0


def _arch_label(p):
    f = dict(zip(ARCH_FEATURES, p))
    tags = []
    if f["css"] >= 0.24: tags.append("primary")
    elif f["css"] <= 0.12: tags.append("low-usage")
    if f["three_share"] >= 0.5: tags.append("perimeter")
    if f["rim_share"] >= 0.45: tags.append("rim")
    if f["pullup_share"] >= 0.3: tags.append("pull-up creator")
    if f["oreb_share"] >= 0.3: tags.append("offensive rebounder")
    if f["assisted_share"] >= 0.75: tags.append("assisted finisher")
    if f["trips_per_100"] >= 5: tags.append("foul-drawer")
    return " / ".join(tags) or "balanced"


# ------------------------------------------------------------------ lineup archetypes
def lineup_archetypes(scope: Scope, min_poss: int = 25, k: int = 4) -> dict:
    gw, gp = scope.require("possessions").game_where("g")
    rows = db.q(f"""SELECT p.off AS team, p.off_lineup AS lineup, count(*) n, avg(p.pts) ppp, avg(p.end_s - p.start_s) dur, avg(p.oreb) oreb, avg(p.tov) tov,
                           sum(p.fg3a) * 1.0 / nullif(sum(p.fga), 0) three_share
                    FROM possessions p JOIN games g USING (gid) WHERE {gw} AND len(string_split(p.off_lineup, '-')) = 5 GROUP BY 1, 2 HAVING count(*) >= ?""", gp + [min_poss])
    if len(rows) < 2 * k:
        return {"unsupported": True, "reason": f"only {len(rows)} lineups with >= {min_poss} possessions (a five-man college lineup rarely repeats)"}
    sh = db.q(f"""SELECT s.off_lineup AS lineup, s.pid, count(*) n, sum(CASE WHEN s.zone = 'ra' THEN 1 ELSE 0 END) rim, sum(CASE WHEN s.located THEN 1 ELSE 0 END) loc
                  FROM shots s JOIN games g USING (gid) WHERE {gw} AND s.off_lineup IN (SELECT UNNEST(?::VARCHAR[])) GROUP BY 1, 2""", gp + [[r["lineup"] for r in rows]])
    by = defaultdict(dict); rim = Counter(); loc = Counter()
    for x in sh:
        if x["pid"] is None:
            continue
        by[x["lineup"]][int(x["pid"])] = x["n"]; rim[x["lineup"]] += x["rim"]; loc[x["lineup"]] += x["loc"]
    ent = {}
    for r in rows:
        five = F.lineup_pids(r["lineup"]); c = by.get(r["lineup"], {}); tot = sum(c.get(q, 0) for q in five)
        ent[r["lineup"]] = S.entropy_norm([c.get(q, 0) / tot for q in five]) if tot else None
        r["rim_share"] = rim[r["lineup"]] / loc[r["lineup"]] if loc[r["lineup"]] else None
    feats = ["entropy_fga", "rim_share", "three_share", "oreb_rate", "tov_rate", "duration_s"]
    X = np.array([[ent[r["lineup"]] or 0.8, r["rim_share"] or 0, r["three_share"] or 0, r["oreb"], r["tov"], r["dur"]] for r in rows], float)
    Z = (X - X.mean(0)) / (X.std(0) + 1e-9)
    labels, cents, _ = _km(Z, k, 0)
    names = F.player_names(sorted({q for r in rows for q in F.lineup_pids(r["lineup"])}))
    clusters = []
    for c in range(k):
        m = labels == c
        if not m.any():
            continue
        prof = X[m].mean(0)
        clusters.append({"cluster": c, "n": int(m.sum()), "profile": dict(zip(feats, [float(v) for v in prof])), "ppp": float(np.average([r["ppp"] for r, mm in zip(rows, m) if mm], weights=[r["n"] for r, mm in zip(rows, m) if mm])),
                         "label": _lineup_label(dict(zip(feats, prof))), "examples": [{"team": r["team"], "names": [names.get(q) for q in F.lineup_pids(r["lineup"])], "poss": r["n"]} for r, mm in zip(rows, m) if mm][:4]})
    return {"k": k, "n_lineups": len(rows), "min_poss": min_poss, "features": feats, "clusters": clusters, "silhouette": _silhouette(Z, labels),
            "note": "structural tendencies from PBP only: no spacing or defensive-positioning claims; lineups reconstructed from substitution plays"}

def _lineup_label(f):
    tags = []
    tags.append("concentrated usage" if f["entropy_fga"] < 0.85 else "distributed usage")
    tags.append("rim-heavy" if f["rim_share"] >= 0.33 else ("perimeter-heavy" if f["three_share"] >= 0.45 else "mixed shots"))
    if f["oreb_rate"] >= 0.3: tags.append("high OREB")
    if f["tov_rate"] >= 0.15: tags.append("turnover-prone")
    tags.append("fast" if f["duration_s"] <= 16.5 else "slower")
    return ", ".join(tags)


# ------------------------------------------------------------------ sequence pattern mining
def sequences(scope: Scope, team: str | None = None, pid: int | None = None) -> dict:
    """Transition probabilities over possession-level event sequences: origin → terminal outcome, miss → OREB → next
    action, turnover type → opponent next outcome, substitution → shot-share shift; counts carried."""
    rows = F.team_frame(scope, team) if team else F.league_possessions(scope)
    if pid:
        rows = [r for r in rows if pid in F.lineup_pids(r.get("off_lineup"))]
    # origin -> outcome
    oo = defaultdict(Counter)
    for r in rows:
        oo[r["origin"]][r["outcome"] or "unknown"] += 1
    origin_outcome = {o: {"n": sum(c.values()), "p": S.dirichlet(c, 0.5, sorted(c))} for o, c in oo.items()}
    # outcome -> opponent next-possession points (bigram with scoring)
    nxt = defaultdict(list)
    for r in rows:
        if r.get("opp_next_pts") is not None:
            nxt[r["outcome"] or "unknown"].append(r["opp_next_pts"])
    outcome_next = {o: {"n": len(v), "opp_pts_next": float(np.mean(v)), "p_opp_scores": float(np.mean([x > 0 for x in v]))} for o, v in nxt.items() if len(v) >= 12}
    # miss -> OREB -> next action (trigram) from shots within OREB possessions
    gw, gp = scope.require("possessions").game_where("g")
    extra = " AND p.off = ?" if team else ""
    tri = db.q(f"""WITH ob AS (SELECT e.gid, e.poss_idx, min(e.elapsed_s) t FROM events e JOIN games g USING (gid) JOIN possessions p USING (gid, poss_idx) WHERE {gw}{extra} AND e.action_type = 'rebound' AND e.sub_type = 'offensive' GROUP BY 1, 2)
                   SELECT (SELECT s.zone FROM shots s WHERE s.gid = ob.gid AND s.poss_idx = ob.poss_idx AND s.elapsed_s <= ob.t ORDER BY s.elapsed_s DESC LIMIT 1) AS miss_zone,
                          coalesce((SELECT CASE WHEN s2.m_putback THEN 'putback' ELSE s2.zone END FROM shots s2 WHERE s2.gid = ob.gid AND s2.poss_idx = ob.poss_idx AND s2.elapsed_s > ob.t ORDER BY s2.elapsed_s LIMIT 1),
                                   (SELECT CASE WHEN e2.action_type = 'turnover' THEN 'turnover' WHEN e2.action_type = 'freethrow' THEN 'ft_trip' ELSE e2.action_type END FROM events e2 WHERE e2.gid = ob.gid AND e2.poss_idx = ob.poss_idx AND e2.elapsed_s > ob.t AND e2.action_type IN ('turnover', 'freethrow', 'foul') ORDER BY e2.elapsed_s LIMIT 1), 'none') AS next_action,
                          count(*) n
                   FROM ob GROUP BY 1, 2""", gp + ([team] if team else []))
    mo = defaultdict(Counter)
    for r in tri:
        mo[r["miss_zone"] or "unknown"][r["next_action"]] += r["n"]
    miss_oreb_next = {z: {"n": sum(c.values()), "p": S.dirichlet(c, 0.5, sorted(c))} for z, c in mo.items() if sum(c.values()) >= 12}
    # event-sequence entropy per origin (how predictable the terminal outcome is)
    ent = {o: {"entropy_norm": S.entropy_norm(list(v["p"].values())), "n": v["n"]} for o, v in origin_outcome.items()}
    return {"team": team, "pid": pid, "n_possessions": len(rows), "origin_to_outcome": origin_outcome, "outcome_to_opponent_next": outcome_next, "miss_zone_to_oreb_next_action": miss_oreb_next,
            "origin_outcome_entropy": ent, "note": "n-gram transition probabilities with Dirichlet smoothing (α = 0.5); counts carried; no touch or pass data"}
