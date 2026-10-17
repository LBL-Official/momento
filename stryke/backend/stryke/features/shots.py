"""Family B — shot selection & quality: xSV (quality + conversion specs), CSMR, SDD, SDD-Drift, SGP, SSS.

Shot quality model = league zone/geometry/mechanics surface (the make model's shooter-agnostic β surface) plus a
small logistic layer on DEFENCE and GAME-STATE context only (no shooter identity, no shooter-talent proxies, no
teammate usage), fitted by IRLS on the bundle's training shots and cached next to the bundle. The conversion model
is the bundle's full make model (player offsets + context). Expected values for a player's shots always come from a
bundle whose training ended before the Scope cutoff (service.eligible_bundle) or the latest champion when no cutoff
is set; the shot's own outcome is never an input."""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict

import numpy as np

from .. import config
from ..metrics.scope import Scope
from ..models import service as MS
from ..models.features import game_state_features
from ..models.data import FAMILY
from . import frames as F
from . import stats as S

ZONES = ("ra", "paint", "mid_short", "mid_long", "corner3", "atb3")
FAMILIES = ("dunk", "putback", "layup", "floater", "hook", "stepback", "pullup", "turnaround", "jump")


# ------------------------------------------------------------------ bundle resolution
def bundle_for(scope: Scope) -> dict | None:
    if scope.as_of is not None:
        return MS.eligible_bundle(Scope(season=scope.season, stype=scope.stype), scope.as_of)
    return MS.load(Scope(season=scope.season, stype=scope.stype))


def _clock_rem(period, clock_s):
    return float(clock_s or 0.0)


def _quality_x(s: dict, dm) -> list[float]:
    L = dm.lineup(s.get("def_lineup") or "", s.get("gid"))
    is3 = 1.0 if s["is3"] else 0.0
    x2 = 1.0 - is3
    st = game_state_features(s.get("period") or 1, _clock_rem(s.get("period"), s.get("clock_s")), s.get("score_diff") or 0)
    return [L["rim_prevent"] * x2, L["rim_lower"] * x2, L["paint_lower"] * x2, L["mid_lower"] * x2, L["three_prevent"] * x3(is3), L["three_lower"] * is3, L["team_rim_lower"] * x2, L["team_three_lower"] * is3] + st


def x3(is3):
    return is3


class QualityModel:
    """Logistic layer on top of the league surface: logit P(make) = η_surface(shot) + c0 + C·δ, C = defence + game state."""

    def __init__(self, delta0: float = 0.0, delta: list[float] | None = None, cmean=None, csd=None, n: int = 0, metrics: dict | None = None):
        self.delta0, self.delta = delta0, np.array(delta or [0.0] * 13)
        self.cmean = np.array(cmean) if cmean is not None else np.zeros(13); self.csd = np.array(csd) if csd is not None else np.ones(13)
        self.n, self.metrics = n, metrics or {}

    def predict(self, make, dm, shots: list[dict]) -> np.ndarray:
        if not shots:
            return np.array([])
        eta = make.surface(shots)
        C = (np.array([_quality_x(s, dm) for s in shots]) - self.cmean) / self.csd
        return 1 / (1 + np.exp(-(eta + self.delta0 + C @ self.delta)))

    def to_dict(self):
        return {"delta0": self.delta0, "delta": self.delta.tolist(), "cmean": self.cmean.tolist(), "csd": self.csd.tolist(), "n": self.n, "metrics": self.metrics}


_QCACHE: dict[str, QualityModel] = {}


def quality_model(bundle: dict) -> QualityModel:
    """Fit (once per bundle) the shooter-agnostic context layer on the bundle's training shots with IRLS; cached on disk."""
    bid = bundle["meta"].get("bundle_id") or bundle["meta"].get("key") or "legacy"
    if bid in _QCACHE:
        return _QCACHE[bid]
    p = (config.MODELS / "bundles" / bid / "quality.json") if bundle["meta"].get("bundle_id") else (config.MODELS / f"{bundle['meta'].get('season')}_{bundle['meta'].get('stype')}" / "quality.json")
    if p.exists():
        q = QualityModel(**json.loads(p.read_text())); _QCACHE[bid] = q
        return q
    make, dm = bundle["make"], bundle["defense"]
    tt = bundle["meta"].get("train_through")
    sc = Scope(season=bundle["meta"]["season"], stype=bundle["meta"]["stype"], date_to=tt)
    from ..models import data as D
    shots = [s for s in D.shots(sc) if s.get("def_lineup")]
    if len(shots) > 60000:
        rng = np.random.default_rng(0); idx = rng.choice(len(shots), 60000, replace=False); shots = [shots[i] for i in sorted(idx)]
    if len(shots) < 500:
        q = QualityModel(n=len(shots)); _QCACHE[bid] = q
        return q
    eta = make.surface(shots)
    Craw = np.array([_quality_x(s, dm) for s in shots])
    cmean, csd = Craw.mean(0), Craw.std(0) + 1e-9
    C = (Craw - cmean) / csd
    y = np.array([1.0 if s["made"] else 0.0 for s in shots])
    X = np.column_stack([np.ones(len(y)), C])
    w = np.zeros(X.shape[1]); lam = 1.0
    for _ in range(12):
        z = eta + X @ w
        pr = 1 / (1 + np.exp(-z))
        W = pr * (1 - pr) + 1e-9
        H = X.T @ (X * W[:, None]) + lam * np.eye(X.shape[1])
        g = X.T @ (y - pr) - lam * w
        step = np.linalg.solve(H, g)
        w += step
        if np.abs(step).max() < 1e-6:
            break
    pr = 1 / (1 + np.exp(-(eta + X @ w)))
    ll_q = float(-np.mean(y * np.log(pr + 1e-12) + (1 - y) * np.log(1 - pr + 1e-12)))
    pl = 1 / (1 + np.exp(-eta)); ll_l = float(-np.mean(y * np.log(pl + 1e-12) + (1 - y) * np.log(1 - pl + 1e-12)))
    q = QualityModel(float(w[0]), w[1:].tolist(), cmean.tolist(), csd.tolist(), len(y), {"train_logloss": ll_q, "league_surface_logloss": ll_l, "brier": float(np.mean((pr - y) ** 2))})
    try:
        p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(q.to_dict()))
    except OSError:
        pass
    _QCACHE[bid] = q
    return q


# ------------------------------------------------------------------ FEATURE 07 — Expected Shot Value
def xsv(scope: Scope, pid: int, shots: list[dict] | None = None, bundle: dict | None = None) -> dict:
    shots = shots if shots is not None else F.shot_frame(scope, pid)
    bundle = bundle or bundle_for(scope)
    valued = [s for s in shots if s.get("dist") is not None and s.get("zone")]
    if bundle is None or not valued:
        return {"feature": "xsv", "pid": pid, "unsupported": True, "reason": "no eligible bundle before the cutoff" if bundle is None else "no located attempts", "n": len(valued)}
    make, dm, base = bundle["make"], bundle["defense"], bundle["baselines"]
    for s in valued:
        s.setdefault("pid", pid); s.setdefault("date", s.get("date"))
    qm = quality_model(bundle)
    p_q = qm.predict(make, dm, valued)
    p_l = make.predict(valued, dm, base, bundle.get("fatigue"), level="league")
    try:
        p_c = make.predict(valued, dm, base, bundle.get("fatigue"), level="full")
    except Exception:  # noqa: BLE001
        p_c = make.predict(valued, dm, base, bundle.get("fatigue"), level="player")
    v = np.array([3.0 if s["is3"] else 2.0 for s in valued])
    y = np.array([float(s["pts"]) for s in valued])
    made = np.array([1.0 if s["made"] else 0.0 for s in valued])
    per_shot = {}
    for s, a, b, c in zip(valued, p_q, p_c, p_l):
        per_shot[(s["gid"], s["action_number"])] = {"xpts_quality": float((3 if s["is3"] else 2) * a), "xpts_conversion": float((3 if s["is3"] else 2) * b), "p_quality": float(a), "p_conversion": float(b), "p_league": float(c)}
    by_zone = defaultdict(lambda: {"n": 0, "x_q": 0.0, "x_c": 0.0, "pts": 0.0, "made": 0.0})
    for s, a, b in zip(valued, p_q, p_c):
        d = by_zone[s["zone"]]; vv = 3 if s["is3"] else 2
        d["n"] += 1; d["x_q"] += vv * a; d["x_c"] += vv * b; d["pts"] += s["pts"]; d["made"] += 1 if s["made"] else 0
    return {"feature": "xsv", "pid": pid, "n": len(valued), "bundle_id": bundle["meta"].get("bundle_id") or bundle["meta"].get("key") or "legacy", "train_through": bundle["meta"].get("train_through"),
            "quality_model": {"n_train": qm.n, **qm.metrics}, "conversion_level": getattr(make, "serve_level", "full"),
            "xpts_per_fga_quality": float((v * p_q).mean()), "xpts_per_fga_conversion": float((v * p_c).mean()), "xpts_per_fga_league_surface": float((v * p_l).mean()),
            "actual_pts_per_fga": float(y.mean()), "fg_pct": float(made.mean()), "expected_fg_quality": float(p_q.mean()), "expected_fg_conversion": float(p_c.mean()),
            "by_zone": {z: {"n": d["n"], "xpts_quality": d["x_q"] / d["n"], "xpts_conversion": d["x_c"] / d["n"], "actual": d["pts"] / d["n"], "fg_pct": d["made"] / d["n"]} for z, d in by_zone.items()},
            "per_shot": per_shot, "quality": _q(len(valued), 50, 200)}


# ------------------------------------------------------------------ FEATURE 08 — Contextual Shot-Making Residual
def csmr(scope: Scope, pid: int, shots: list[dict] | None = None, bundle: dict | None = None, xs: dict | None = None, league_kappa: float = 150.0) -> dict:
    shots = shots if shots is not None else F.shot_frame(scope, pid)
    xs = xs or xsv(scope, pid, shots, bundle)
    if xs.get("unsupported"):
        return {"feature": "csmr", "pid": pid, "unsupported": True, "reason": xs.get("reason")}
    rows = [(s, xs["per_shot"][(s["gid"], s["action_number"])]) for s in shots if (s["gid"], s["action_number"]) in xs["per_shot"]]
    res = np.array([s["pts"] - x["xpts_quality"] for s, x in rows])
    n = len(res)
    total = float(res.sum()); per = float(res.mean())
    w = n / (n + league_kappa)
    sd = float(res.std(ddof=1) / math.sqrt(n)) if n > 1 else None
    by_zone = defaultdict(list)
    for s, x in rows:
        by_zone[s["zone"]].append(s["pts"] - x["xpts_quality"])
    boot = S.cluster_bootstrap([{"gid": s["gid"], "r": s["pts"] - x["xpts_quality"]} for s, x in rows], "gid", lambda rs: float(np.mean([r["r"] for r in rs])) if rs else None, n_boot=200)
    return {"feature": "csmr", "pid": pid, "n": n, "total_points_above_expected": total, "per_fga": per, "per_fga_shrunk": per * w, "shrink_weight": w, "kappa": league_kappa,
            "se": sd, "boot_lo": boot["lo"], "boot_hi": boot["hi"], "by_zone": {z: {"n": len(v), "per_fga": float(np.mean(v)), "total": float(np.sum(v))} for z, v in by_zone.items()},
            "bundle_id": xs["bundle_id"], "train_through": xs["train_through"], "expectation": "shot-quality model (no shooter identity), bundle trained before the cutoff", "quality": _q(n, 50, 200)}


# ------------------------------------------------------------------ FEATURE 09 — Shot-Diet Distribution
def sdd(scope: Scope, pid: int, shots: list[dict] | None = None, ctx: dict | None = None) -> dict:
    from .usage import _filter
    shots = shots if shots is not None else F.shot_frame(scope, pid)
    sub = _filter(shots, ctx)
    loc = [s for s in sub if s.get("dist") is not None]
    n = len(loc)
    zone = Counter(s["zone"] for s in loc); zone11 = Counter(s["zone11"] for s in loc if s.get("zone11")); fam = Counter(s["family"] for s in loc)
    dist_hist = Counter(int(min(s["dist"], 34)) for s in loc); ang_hist = Counter(int((s["angle"] or 0) // 10) * 10 for s in loc if s.get("angle") is not None)
    made = [s for s in loc if s["made"]]
    origin = Counter(s["origin"] for s in loc)
    return {"feature": "sdd", "pid": pid, "n": n, "context": ctx or {},
            "zone": S.dirichlet(zone, 0.5, list(ZONES)), "zone_counts": dict(zone), "zone11": S.dirichlet(zone11, 0.5, sorted(zone11)) if zone11 else {}, "family": S.dirichlet(fam, 0.5, list(FAMILIES)), "family_counts": dict(fam),
            "two_three": {"two": sum(1 for s in loc if not s["is3"]) / n, "three": sum(1 for s in loc if s["is3"]) / n} if n else {},
            "distance_hist_ft": {str(k): v / n for k, v in sorted(dist_hist.items())} if n else {}, "angle_hist_deg": {str(k): v / n for k, v in sorted(ang_hist.items())} if n else {},
            "assisted_share_of_makes": (sum(1 for s in made if s["assisted"]) / len(made)) if made else None, "assisted_label": "made shots only (PBP records assists on makes); never a shot-quality input",
            "putback_share": sum(1 for s in loc if s["family"] == "putback") / n if n else None, "post_oreb_share": sum(1 for s in loc if s["after_oreb"]) / n if n else None,
            "transition_proxy_share": sum(1 for s in loc if s["transition_proxy"]) / n if n else None, "origin": S.dirichlet(origin, 0.5, list(F.ORIGINS)),
            "quality": _q(n, 40, 150)}


# ------------------------------------------------------------------ FEATURE 10 — Shot-Diet Drift
def sdd_drift(scope: Scope, pid: int, shots: list[dict] | None = None, windows=(3, 10, 25), teammate: int | None = None) -> dict:
    shots = shots if shots is not None else F.shot_frame(scope, pid)
    loc = [s for s in shots if s.get("dist") is not None]
    games = sorted({(s["date"], s["gid"]) for s in loc})
    out = {"feature": "sdd_drift", "pid": pid, "n": len(loc), "windows": []}
    if len(games) < 4:
        out["unsupported"] = True; out["reason"] = "fewer than 4 games with located attempts"
        return out
    comps = {"zone": (lambda s: s["zone"], list(ZONES)), "family": (lambda s: s["family"], list(FAMILIES)), "two_three": (lambda s: "three" if s["is3"] else "two", ["two", "three"]),
             "distance_band": (lambda s: _dband(s["dist"]), ["0-4", "4-10", "10-16", "16-22", "22-26", "26+"])}
    for w in windows:
        if w >= len(games):
            continue
        recent = {g for _, g in games[-w:]}
        R = [s for s in loc if s["gid"] in recent]; B = [s for s in loc if s["gid"] not in recent]
        row = {"window": w, "n_recent": len(R), "n_base": len(B), "components": {}}
        for name, (fn, cats) in comps.items():
            P = S.dirichlet(Counter(fn(s) for s in R), 0.5, cats); Q = S.dirichlet(Counter(fn(s) for s in B), 0.5, cats)
            d = S.jsd(P, Q)
            # permutation p-value: shuffle game labels (game-level) and recompute
            pv = _perm_p(loc, games, w, fn, cats, d)
            row["components"][name] = {"jsd": d, "jsd_norm": d / S.LN2, "p_perm": pv, "recent": P, "base": Q, "largest_shift": max(cats, key=lambda c: abs(P[c] - Q[c])) if cats else None}
        out["windows"].append(row)
    if teammate:
        on = [s for s in loc if teammate in s["off_pids"]]; off = [s for s in loc if teammate not in s["off_pids"]]
        if len(on) >= 20 and len(off) >= 20:
            P = S.dirichlet(Counter(s["zone"] for s in on), 0.5, list(ZONES)); Q = S.dirichlet(Counter(s["zone"] for s in off), 0.5, list(ZONES))
            out["lineup_conditioned"] = {"teammate": teammate, "n_on": len(on), "n_off": len(off), "jsd_norm": S.jsd(P, Q) / S.LN2, "on": P, "off": Q}
    return out


def _dband(d):
    return "0-4" if d < 4 else "4-10" if d < 10 else "10-16" if d < 16 else "16-22" if d < 22 else "22-26" if d < 26 else "26+"


def _perm_p(loc, games, w, fn, cats, d_obs, n_perm: int = 150, seed: int = 0) -> float | None:
    if len(games) < 6:
        return None
    rng = np.random.default_rng(seed)
    by_game = defaultdict(list)
    for s in loc:
        by_game[s["gid"]].append(fn(s))
    gids = [g for _, g in games]
    more = 0
    for _ in range(n_perm):
        perm = rng.permutation(len(gids))
        rec = {gids[i] for i in perm[:w]}
        P = S.dirichlet(Counter(v for g in rec for v in by_game[g]), 0.5, cats); Q = S.dirichlet(Counter(v for g in gids if g not in rec for v in by_game[g]), 0.5, cats)
        if S.jsd(P, Q) >= d_obs:
            more += 1
    return (more + 1) / (n_perm + 1)


# ------------------------------------------------------------------ FEATURE 11 — Shot Geometry Preference
def sgp(scope: Scope, pid: int, shots: list[dict] | None = None, ctx: dict | None = None) -> dict:
    from .usage import _filter
    shots = shots if shots is not None else F.shot_frame(scope, pid)
    loc = [s for s in _filter(shots, ctx) if s.get("x") is not None and s.get("y") is not None and s.get("dist") is not None]
    n = len(loc)
    if n < 10:
        return {"feature": "sgp", "pid": pid, "n": n, "unsupported": True, "reason": "fewer than 10 located attempts"}
    d = np.array([s["dist"] for s in loc]); a = np.array([s["angle"] or 0.0 for s in loc]); x = np.array([s["x"] for s in loc]); y = np.array([s["y"] for s in loc])
    dg = np.arange(0, 32.5, 0.5); ag = np.arange(-90, 91, 5)
    kd = _kde(d, dg, 1.5); ka = _kde(a, ag, 10.0)
    left = int((x < -10).sum()); right = int((x > 10).sum())
    corner = int(sum(1 for s in loc if s["zone"] == "corner3")); wing = int(sum(1 for s in loc if s["zone"] == "atb3"))
    # 2-D density grid: 1-ft cells over half court (x -25..25, y 0..35) in tenths of feet units
    gx = np.arange(-250, 251, 10); gy = np.arange(0, 351, 10)
    H, _, _ = np.histogram2d(x, y, bins=[gx, gy])
    H = _smooth2(H / n)
    made = np.array([1.0 if s["made"] else 0.0 for s in loc])
    Hm, _, _ = np.histogram2d(x[made > 0], y[made > 0], bins=[gx, gy])
    return {"feature": "sgp", "pid": pid, "n": n, "context": ctx or {},
            "distance_density": [{"d": float(g), "f": float(v)} for g, v in zip(dg, kd)], "angle_density": [{"a": float(g), "f": float(v)} for g, v in zip(ag, ka)],
            "left_right_index": (left - right) / (left + right) if (left + right) else None, "n_left": left, "n_right": right, "corner_vs_wing": corner / (corner + wing) if (corner + wing) else None,
            "rim_share": float(np.mean(d <= 4)), "perimeter_share": float(np.mean(d >= 22)), "mean_distance": float(d.mean()), "median_distance": float(np.median(d)),
            "grid": {"x0": -250, "y0": 0, "cell": 10, "nx": len(gx) - 1, "ny": len(gy) - 1, "density": [[round(float(v), 6) for v in row] for row in H.T], "makes": [[int(v) for v in row] for row in Hm.T]},
            "quality": _q(n, 40, 150)}


def _kde(v: np.ndarray, grid: np.ndarray, bw: float) -> np.ndarray:
    z = (grid[:, None] - v[None, :]) / bw
    k = np.exp(-0.5 * z * z) / (bw * math.sqrt(2 * math.pi))
    return k.mean(1)


def _smooth2(H: np.ndarray) -> np.ndarray:
    K = np.array([[1, 2, 1], [2, 4, 2], [1, 2, 1]], float) / 16
    out = np.zeros_like(H)
    P = np.pad(H, 1)
    for i in range(3):
        for j in range(3):
            out += K[i, j] * P[i:i + H.shape[0], j:j + H.shape[1]]
    return out


# ------------------------------------------------------------------ FEATURE 12 — Shot Selection Surplus
def sss(scope: Scope, pid: int, shots: list[dict] | None = None, bundle: dict | None = None, xs: dict | None = None, league_ref: dict | None = None) -> dict:
    """Player mean xPTS (quality spec) minus the league expected xPTS of attempts taken in the same context strata
    (origin × period-half × margin band), weighted by the player's exposure to those strata."""
    shots = shots if shots is not None else F.shot_frame(scope, pid)
    xs = xs or xsv(scope, pid, shots, bundle)
    if xs.get("unsupported"):
        return {"feature": "sss", "pid": pid, "unsupported": True, "reason": xs.get("reason")}
    ref = league_ref or league_shot_reference(scope, bundle or bundle_for(scope))
    rows = [(s, xs["per_shot"][(s["gid"], s["action_number"])]["xpts_quality"]) for s in shots if (s["gid"], s["action_number"]) in xs["per_shot"]]
    if not rows:
        return {"feature": "sss", "pid": pid, "unsupported": True, "reason": "no valued attempts"}
    strata = Counter(_stratum(s) for s, _ in rows)
    n = len(rows)
    ref_x = sum(ref["strata"].get(k, ref["overall"]["xpts"]) * c for k, c in strata.items()) / n
    mean_x = float(np.mean([x for _, x in rows]))
    pz = S.dirichlet(Counter(s["zone"] for s, _ in rows), 0.5, list(ZONES))
    by_zone = {z: {"player": pz[z], "reference": ref["zone_mix"].get(z, 0.0), "delta_pp": (pz[z] - ref["zone_mix"].get(z, 0.0)) * 100} for z in ZONES}
    boot = S.cluster_bootstrap([{"gid": s["gid"], "x": x, "k": _stratum(s)} for s, x in rows], "gid", lambda rs: float(np.mean([r["x"] for r in rs]) - np.mean([ref["strata"].get(r["k"], ref["overall"]["xpts"]) for r in rs])) if rs else None, n_boot=150)
    return {"feature": "sss", "pid": pid, "n": n, "mean_xpts_quality": mean_x, "reference_xpts": ref_x, "surplus_per_fga": mean_x - ref_x, "total_surplus": (mean_x - ref_x) * n,
            "boot_lo": boot["lo"], "boot_hi": boot["hi"], "by_zone": by_zone, "reference": {"definition": "league attempts in the same (origin × period half × margin band) strata before the cutoff", "n_ref": ref["overall"]["n"], "bundle_id": xs["bundle_id"]},
            "quality": _q(n, 50, 200), "note": "the surplus belongs to the attempts the player took, not to the player causing them"}


def _stratum(s: dict) -> str:
    return f"{s.get('origin')}|{'late' if (s.get('period') or 1) >= 3 else 'early'}|{s.get('margin_band')}"


_REF_CACHE: dict[str, dict] = {}


def league_shot_reference(scope: Scope, bundle: dict | None) -> dict:
    """League xPTS(quality) by context stratum and league zone mix, from in-scope shots (the frame's own cutoff)."""
    key = f"{scope.key()}|{(bundle or {}).get('meta', {}).get('bundle_id')}"
    if key in _REF_CACHE:
        return _REF_CACHE[key]
    from ..store import db
    gw, gp = scope.require("shots").game_where("g")
    rows = db.q(f"""WITH pz AS (SELECT p.gid, p.poss_idx, p.period, p.outcome, LAG(p.outcome) OVER w AS prev_outcome, LAG(p.period) OVER w AS prev_period FROM possessions p JOIN games g USING (gid) WHERE {gw} WINDOW w AS (PARTITION BY p.gid ORDER BY p.poss_idx))
                    SELECT s.gid, s.action_number, s.pid, s.period, s.clock_s, s.score_diff, s.is3, s.made, s.pts, s.dist, s.angle, s.zone, s.zone11, s.mech_class, s.off_lineup, s.def_lineup, g.date,
                           CASE WHEN pz.prev_period IS NULL OR pz.prev_period <> pz.period THEN 'period_start' WHEN pz.prev_outcome = 'made_fg' THEN 'after_made_fg' WHEN pz.prev_outcome = 'missed_fg' THEN 'def_rebound'
                                WHEN pz.prev_outcome = 'turnover' THEN 'dead_tov' WHEN pz.prev_outcome = 'ft_trip' THEN 'after_ft' ELSE 'other' END AS origin
                    FROM shots s JOIN games g USING (gid) LEFT JOIN pz ON pz.gid = s.gid AND pz.poss_idx = s.poss_idx WHERE {gw} AND s.dist IS NOT NULL""", gp + gp)
    if len(rows) > 40000:
        rng = np.random.default_rng(1); idx = rng.choice(len(rows), 40000, replace=False); rows = [rows[i] for i in sorted(idx)]
    out = {"strata": {}, "zone_mix": {}, "overall": {"n": len(rows), "xpts": None}}
    if bundle and rows:
        for r in rows:
            r["margin_band"] = F.margin_band(r.get("score_diff")); r["date"] = str(r["date"])
        qm = quality_model(bundle)
        p = qm.predict(bundle["make"], bundle["defense"], rows)
        xp = np.array([3 if r["is3"] else 2 for r in rows]) * p
        agg = defaultdict(list)
        for r, x in zip(rows, xp):
            agg[_stratum(r)].append(float(x))
        out["strata"] = {k: float(np.mean(v)) for k, v in agg.items() if len(v) >= 30}
        out["overall"]["xpts"] = float(xp.mean())
    zc = Counter(r["zone"] for r in rows)
    out["zone_mix"] = S.dirichlet(zc, 0.5, list(ZONES)) if rows else {}
    _REF_CACHE[key] = out
    return out


def _q(n, low, high):
    return "insufficient" if n < low * 0.5 else "low" if n < low else "moderate" if n < high else "high"
