"""Shared helpers for the college possession / lineup / temporal / discovery feature modules (fork B).

Kept in one place: college stint age with a halftime reset, the on-court exposure table used to FIT priors from the
2026-27 data in scope (never earlier seasons), numpy k-means / PCA (the NBA code imports STRYKE's learning package),
and the located-shot filter (ESPN college shots without coordinates have no honest zone)."""
from __future__ import annotations

import numpy as np

from . import db
from .scope import Scope

ZONES = ("ra", "paint", "mid_short", "mid_long", "corner3", "atb3")
HALF_S = 1200.0


def q_label(n, low, high):
    return "insufficient" if n < low * 0.5 else "low" if n < low else "moderate" if n < high else "high"


def located(shots: list[dict]) -> list[dict]:
    """Shots with ESPN coordinates (zone / distance are only defined for these)."""
    return [s for s in shots if s.get("located")]


def stint_age_s(row: dict, tkey: str = "start_s") -> float | None:
    """Stint age with a halftime reset: a stint that spans the 15-minute halftime is two bouts of play, and the
    derived stint table counts elapsed game time straight through it. Age restarts at the second-half tip."""
    a = row.get("stint_age_s")
    if a is None:
        return None
    t = row.get(tkey)
    if t is None:
        return a
    start = t - a
    if (row.get("period") or 1) >= 2 and start < HALF_S <= t:
        return max(0.0, t - HALF_S)
    return a


_ON_CACHE: dict[str, dict] = {}


def player_on_court(scope: Scope) -> dict[int, dict]:
    """pid -> {poss, secs, team_fga, team_oreb, team_pts} while on court on offence, from the derived possessions
    (every possession of the scope; PIT through scope.game_where)."""
    from .scope import Scope as _S
    sc = scope.require("possessions")
    k = sc.key()
    if k in _ON_CACHE:
        return _ON_CACHE[k]
    gw, gp = sc.game_where("g")
    rows = db.q(f"""SELECT CAST(u.pid AS BIGINT) AS pid, count(*) AS poss, sum(p.end_s - p.start_s) AS secs, sum(p.fga) AS team_fga, sum(p.oreb) AS team_oreb, sum(p.pts) AS team_pts
                    FROM possessions p JOIN games g USING (gid), UNNEST(string_split(p.off_lineup, '-')) AS u(pid)
                    WHERE {gw} AND p.off_lineup IS NOT NULL GROUP BY 1""", gp)
    out = {int(r["pid"]): r for r in rows}
    if len(_ON_CACHE) > 8:
        _ON_CACHE.clear()
    _ON_CACHE[k] = out
    return out


# ------------------------------------------------------------------ numpy k-means / PCA
def pca(Z: np.ndarray, k: int = 4):
    Zc = Z - Z.mean(0)
    U, s, Vt = np.linalg.svd(Zc, full_matrices=False)
    k = min(k, Vt.shape[0])
    return Zc @ Vt[:k].T, Vt[:k], (s ** 2 / max(1, len(Z) - 1))[:k]


def kmeans(Z: np.ndarray, k: int, seed: int = 0, n_init: int = 6, iters: int = 60):
    rng = np.random.default_rng(seed)
    best = None
    for _ in range(n_init):
        cent = Z[rng.choice(len(Z), k, replace=False)].copy()
        for _ in range(iters):
            d = ((Z[:, None, :] - cent[None, :, :]) ** 2).sum(2)
            lab = d.argmin(1)
            new = np.array([Z[lab == j].mean(0) if (lab == j).any() else cent[j] for j in range(k)])
            if np.allclose(new, cent):
                break
            cent = new
        inertia = float(((Z - cent[lab]) ** 2).sum())
        if best is None or inertia < best[2]:
            best = (lab, cent, inertia)
    return best
