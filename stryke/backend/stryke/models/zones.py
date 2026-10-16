"""Hot-zone rating (COLD / NEUTRAL / HOT / LETHAL / INSUFFICIENT) from the empirical-Bayes adjusted zone rate.

    z = (adjusted PPA − league PPA) / posterior SD(PPA)
    posterior SD(PPA) = shot value × SD of the Beta posterior of the zone make rate
Thresholds (documented constants, see metrics/registry.py 'hot_zone'):
    n < MIN_N              -> INSUFFICIENT (no rating; the UI shows an uncertainty mark)
    z >= 2 and n >= N_LETHAL -> LETHAL
    z >= 1                 -> HOT
    z <= -1                -> COLD
    otherwise              -> NEUTRAL
A rating is evidence relative to the league baseline in that zone, not raw FG%.
"""
from __future__ import annotations

import math

MIN_N = 8
N_LETHAL = 25
Z_HOT, Z_LETHAL, Z_COLD = 1.0, 2.0, -1.0


def posterior_sd(n: int, k_made: int, prior: float, kappa: float) -> float | None:
    if prior is None:
        return None
    a = k_made + kappa * prior
    b = (n - k_made) + kappa * (1 - prior)
    if a <= 0 or b <= 0:
        return None
    return math.sqrt(a * b / ((a + b) ** 2 * (a + b + 1)))


def rate_zone(n: int, made: int, adj_fg: float | None, league_fg: float | None, kappa: float, value: int) -> dict:
    sd_fg = posterior_sd(n, made, league_fg, kappa) if league_fg is not None else None
    if adj_fg is None or league_fg is None or sd_fg is None or sd_fg <= 0:
        return {"rating": "INSUFFICIENT", "z": None, "adj_ppa": None, "league_ppa": None, "sd_ppa": None, "n": n}
    adj_ppa, lg_ppa, sd_ppa = adj_fg * value, league_fg * value, sd_fg * value
    z = (adj_ppa - lg_ppa) / sd_ppa
    if n < MIN_N:
        rating = "INSUFFICIENT"
    elif z >= Z_LETHAL and n >= N_LETHAL:
        rating = "LETHAL"
    elif z >= Z_HOT:
        rating = "HOT"
    elif z <= Z_COLD:
        rating = "COLD"
    else:
        rating = "NEUTRAL"
    return {"rating": rating, "z": round(z, 2), "adj_ppa": adj_ppa, "league_ppa": lg_ppa, "sd_ppa": sd_ppa, "n": n,
            "thresholds": {"min_n": MIN_N, "n_lethal": N_LETHAL, "z_hot": Z_HOT, "z_lethal": Z_LETHAL, "z_cold": Z_COLD}}
