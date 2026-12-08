"""NCAAB shot-quality bundle (small, deterministic, fit on the 2026-27 shots in scope only).

[STRYKE-NCAAB replacement for the NBA `models.service` bundle: no defence-lineup features, no player make-model offsets
from a trained model zoo. Everything is fit here from the derived shot table, point-in-time by Scope.game_where.]

  league surface  logit P(make) = spatial/mechanics block  (zone11, piecewise-linear distance within 2s and 3s,
                  |angle|, mechanics flags)                                   -> shooter- and game-state-agnostic
  quality spec    surface + game-state block (half/OT, late-period, score diff) -> no shooter identity, no outcome
  conversion spec quality + shrunk shooter offset (random-effect logit offset per player, ridge = 1/tau2)

Ridge IRLS (numpy), training sample capped at 150k located shots (seeded). The bundle is cached in memory per
(season, as_of date, derived data version). It is trained on the same scope it is scored on (as_of makes it PIT:
only games known before the cutoff). The conversion spec is therefore in-sample for the player's own shots;
this is disclosed in the payload (`in_sample`)."""
from __future__ import annotations

import hashlib
import math
import threading

import numpy as np

from . import db
from .scope import Scope

MODEL_VERSION = "ncaab-make-1.0.0"
ZONE11 = ("ra", "paint_l", "paint_r", "mid_short", "mid_l", "mid_r", "mid_long", "corner3_l", "corner3_r", "wing3_l", "wing3_r", "atb3_c")
MECH = ("dunk", "layup", "hook", "floater", "running", "pullup", "stepback", "turnaround", "fadeaway", "tip", "driving", "alley_oop", "bank", "reverse")
KNOTS2 = (2.0, 4.0, 8.0, 12.0, 16.0)
KNOTS3 = (22.0, 24.0, 26.0, 29.0)
MAX_TRAIN = 150000
_lock = threading.RLock()
_CACHE: dict = {}


def _row_get(s, k, default=0):
    v = s.get(k)
    return default if v is None else v


def surface_matrix(shots: list[dict]) -> np.ndarray:
    n = len(shots)
    cols = []
    z = np.array([s.get("zone11") or "" for s in shots])
    for zz in ZONE11[1:]:                       # ra = reference
        cols.append((z == zz).astype(float))
    d = np.array([float(_row_get(s, "dist", 0.0)) for s in shots])
    is3 = np.array([1.0 if s.get("is3") else 0.0 for s in shots])
    for k in KNOTS2:
        cols.append((1 - is3) * np.maximum(d - k, 0.0) / 10.0)
    cols.append((1 - is3) * d / 10.0)
    for k in KNOTS3:
        cols.append(is3 * np.maximum(d - k, 0.0) / 10.0)
    cols.append(is3)
    cols.append(np.abs(np.array([float(_row_get(s, "angle", 0.0)) for s in shots])) / 90.0)
    for m in MECH:
        cols.append(np.array([1.0 if s.get(f"m_{m}") else 0.0 for s in shots]))
    cols.append(np.array([1.0 if s.get("m_putback") else 0.0 for s in shots]))
    return np.column_stack([np.ones(n)] + cols) if n else np.zeros((0, 1 + len(ZONE11) - 1 + len(KNOTS2) + 1 + len(KNOTS3) + 1 + 1 + len(MECH) + 1))


def context_matrix(shots: list[dict]) -> np.ndarray:
    per = np.array([int(_row_get(s, "period", 1)) for s in shots])
    clk = np.array([float(_row_get(s, "clock_s", 0.0)) for s in shots])
    sd = np.clip(np.array([float(_row_get(s, "score_diff", 0.0)) for s in shots]), -25, 25)
    home = np.array([1.0 if s.get("is_home") else 0.0 for s in shots])
    return np.column_stack([(per == 2).astype(float), (per >= 3).astype(float), ((per == 2) & (clk < 120)).astype(float), sd / 10.0, (sd / 10.0) ** 2, home]) if len(shots) else np.zeros((0, 6))


def _irls(X: np.ndarray, y: np.ndarray, lam: float = 2.0, offset: np.ndarray | None = None, iters: int = 15) -> np.ndarray:
    w = np.zeros(X.shape[1])
    off = np.zeros(len(y)) if offset is None else offset
    P = lam * np.eye(X.shape[1]); P[0, 0] = 0.0
    for _ in range(iters):
        pr = 1 / (1 + np.exp(-(off + X @ w)))
        W = pr * (1 - pr) + 1e-9
        H = X.T @ (X * W[:, None]) + P
        g = X.T @ (y - pr) - P @ w
        step = np.linalg.solve(H, g)
        w += step
        if np.abs(step).max() < 1e-7:
            break
    return w


def _load(scope: Scope) -> list[dict]:
    gw, gp = scope.require("shots").game_where("g")
    cols = ", ".join(["s.gid", "s.action_number", "s.pid", "s.period", "s.clock_s", "s.score_diff", "s.is3", "s.made", "s.pts", "s.dist", "s.angle", "s.zone", "s.zone11", "s.m_putback", "(g.home = s.team) AS is_home"] + [f"s.m_{m}" for m in MECH])
    return db.q(f"SELECT {cols} FROM shots s JOIN games g USING (gid) WHERE {gw} AND s.located AND s.pid IS NOT NULL", gp)


def get_bundle(scope: Scope) -> dict | None:
    """Bundle trained on every eligible located shot in the scope (None when too few)."""
    sc = Scope(season=scope.season, stype=scope.stype, as_of=scope.as_of, mode=scope.mode)
    dv = db.derived_version()
    key = (sc.season, sc.as_of.date().isoformat() if sc.as_of else "", sc.as_of.isoformat() if sc.as_of else "", dv)
    with _lock:
        if key in _CACHE:
            return _CACHE[key]
        for k in [k for k in _CACHE if k[0] == sc.season and k[3] != dv]:
            _CACHE.pop(k)
    rows = _load(sc)
    if len(rows) < 2000:
        with _lock:
            _CACHE[key] = None
        return None
    n_all = len(rows)
    if n_all > MAX_TRAIN:
        rng = np.random.default_rng(0)
        idx = np.sort(rng.choice(n_all, MAX_TRAIN, replace=False))
        train = [rows[i] for i in idx]
    else:
        train = rows
    y = np.array([1.0 if s["made"] else 0.0 for s in train])
    Xs = surface_matrix(train); Xc = context_matrix(train)
    w_s = _irls(Xs, y, lam=2.0)
    eta_s = Xs @ w_s
    p_s = 1 / (1 + np.exp(-eta_s))
    cm, csd = Xc.mean(0), Xc.std(0) + 1e-9
    Xcn = (Xc - cm) / csd
    Xq = np.column_stack([np.ones(len(y)), Xcn])
    w_c = _irls(Xq, y, lam=5.0, offset=eta_s)
    eta_q = eta_s + Xq @ w_c
    p_q = 1 / (1 + np.exp(-eta_q))
    ll = lambda p: float(-np.mean(y * np.log(p + 1e-12) + (1 - y) * np.log(1 - p + 1e-12)))   # noqa: E731
    # shooter offsets (random-effect logit): per player, one ridge Newton step on the quality logit
    pid = np.array([s["pid"] for s in train])
    resid = y - p_q; info = p_q * (1 - p_q)
    ids, inv = np.unique(pid, return_inverse=True)
    sr = np.bincount(inv, resid); si = np.bincount(inv, info); sn = np.bincount(inv)
    ok = sn >= 30
    # method of moments for tau^2: between-player variance of the raw offset beyond its sampling variance
    raw = sr[ok] / np.maximum(si[ok], 1e-9); var_s = 1.0 / np.maximum(si[ok], 1e-9)
    tau2 = float(max(np.average(raw ** 2 - var_s, weights=si[ok]) if ok.sum() >= 10 else 0.02, 0.004))
    lam_pl = 1.0 / tau2
    offsets = {int(i): float(r / (f + lam_pl)) for i, r, f in zip(ids, sr, si)}
    p_full = 1 / (1 + np.exp(-(eta_q + np.array([offsets[int(i)] for i in pid]))))
    last = db.q("SELECT max(date) d FROM games g WHERE " + sc.game_where("g")[0], sc.game_where("g")[1])[0]["d"]
    bid = hashlib.sha1(f"{MODEL_VERSION}|{sc.season}|{key[2]}|{dv}|{n_all}".encode()).hexdigest()[:10]
    bundle = {"meta": {"bundle_id": f"ncaab-{bid}", "key": f"ncaab-{bid}", "season": sc.season, "stype": sc.stype, "train_through": str(last) if last else None,
                       "model_version": MODEL_VERSION, "n_train": len(train), "n_eligible": n_all, "in_sample": True,
                       "lineage": f"fit on {len(train)} of {n_all} located {sc.season} shots with game knowledge time < {key[2] or 'now'}; no earlier season used",
                       "metrics": {"logloss_league": ll(p_s), "logloss_quality": ll(p_q), "logloss_conversion": ll(p_full), "logloss_constant": ll(np.full_like(y, y.mean())),
                                   "brier_quality": float(np.mean((p_q - y) ** 2)), "tau2_shooter": tau2, "n_shooters": int(ok.sum())}},
              "w_surface": w_s, "w_context": w_c, "cmean": cm, "csd": csd, "offsets": offsets, "tau2": tau2}
    with _lock:
        _CACHE[key] = bundle
    return bundle


def predict(bundle: dict, shots: list[dict], level: str = "quality") -> np.ndarray:
    """P(make) at level 'league' (surface), 'quality' (+ game state) or 'full' (+ shrunk shooter offset)."""
    if not shots:
        return np.array([])
    eta = surface_matrix(shots) @ bundle["w_surface"]
    if level in ("quality", "full"):
        Xc = (context_matrix(shots) - bundle["cmean"]) / bundle["csd"]
        eta = eta + np.column_stack([np.ones(len(shots)), Xc]) @ bundle["w_context"]
    if level == "full":
        eta = eta + np.array([bundle["offsets"].get(int(s.get("pid") or -1), 0.0) for s in shots])
    return 1 / (1 + np.exp(-eta))


def clear_cache() -> None:
    with _lock:
        _CACHE.clear()
