"""Shooting distributions (section 20.3): three different quantities, computed and labelled separately.

  historical      per-game FG% values over the player's games with >= min_att attempts in the zone / family:
                  mean, median, Q1, Q3, IQR, SD, game-to-game variance (observed dispersion of game outcomes)
  credible        Beta posterior interval of the player's underlying make PROBABILITY in that family
                  (from the make model's empirical-Bayes offset: k + kappa*pbar makes, n-k + kappa*(1-pbar) misses)
  predictive      Beta-Binomial interval for the FG% he would post over the next n attempts of this kind
                  (parameter uncertainty + binomial noise); and P(FG% >= threshold over n attempts)
Game-level FG% values are discrete and bounded, so no normal approximation is used anywhere.
"""
from __future__ import annotations

import numpy as np

from ..models import data as D
from ..store import db
from .scope import Scope
from .shrink import beta_ppf


def historical(scope: Scope, pid: int, zone_family: str | None = None, zone11: str | None = None, min_att: int = 3) -> dict:
    gw, gp = scope.game_where("g")
    w = [gw, "s.pid = ?"]
    gp = gp + [pid]
    if zone11:
        w.append("s.zone11 = ?")
        gp.append(zone11)
    elif zone_family:
        zs = [z for z, f in D.FAMILY.items() if f == zone_family]
        w.append("s.zone IN (SELECT UNNEST(?::VARCHAR[]))")
        gp.append(zs)
    rows = db.q(f"SELECT s.gid, g.date, count(*) n, sum(made::int) made FROM shots s JOIN games g USING (gid) WHERE {' AND '.join(w)} GROUP BY 1,2 ORDER BY 2", gp)
    vals = np.array([r["made"] / r["n"] for r in rows if r["n"] >= min_att])
    out = {"games": len(rows), "games_used": int(len(vals)), "min_attempts_per_game": min_att, "attempts": int(sum(r["n"] for r in rows)), "makes": int(sum(r["made"] for r in rows))}
    if len(vals) >= 3:
        q1, med, q3 = (float(np.quantile(vals, q)) for q in (0.25, 0.5, 0.75))
        out.update(mean=float(vals.mean()), median=med, q1=q1, q3=q3, iqr=q3 - q1, sd=float(vals.std(ddof=1)), variance=float(vals.var(ddof=1)),
                   p10=float(np.quantile(vals, 0.1)), p90=float(np.quantile(vals, 0.9)), series=[{"date": str(r["date"]), "n": r["n"], "made": r["made"]} for r in rows])
    else:
        out.update(note="fewer than 3 qualifying games: no dispersion statistics")
    return out


def credible(n: int, k: int, pbar: float, kappa: float, level: float = 0.9) -> dict:
    a, b = k + kappa * pbar, (n - k) + kappa * (1 - pbar)
    return {"level": level, "mean": a / (a + b), "lo": beta_ppf((1 - level) / 2, a, b), "hi": beta_ppf(1 - (1 - level) / 2, a, b), "a": a, "b": b, "eff_n": n, "kappa": kappa}


def predictive(n: int, k: int, pbar: float, kappa: float, n_future: int, level: float = 0.8, thresholds=(0.3, 0.4, 0.5, 0.6), seed: int = 7) -> dict:
    a, b = k + kappa * pbar, (n - k) + kappa * (1 - pbar)
    rng = np.random.default_rng(seed)
    ps = rng.beta(a, b, size=6000)
    ks = rng.binomial(n_future, ps)
    lo, hi = (1 - level) / 2, 1 - (1 - level) / 2
    return {"level": level, "n_future": n_future, "makes_lo": int(np.quantile(ks, lo)), "makes_hi": int(np.quantile(ks, hi)), "rate_lo": float(np.quantile(ks, lo) / n_future),
            "rate_hi": float(np.quantile(ks, hi) / n_future), "p_rate_ge": {str(t): float((ks / n_future >= t).mean()) for t in thresholds}}
