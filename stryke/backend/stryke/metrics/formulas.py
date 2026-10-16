"""Pure statistical formulas. Every function returns None when its denominator is zero or an input is missing:
an unavailable value is never shown as 0. The methodology page (registry.py) quotes these definitions."""
from __future__ import annotations

from .. import config

FTW = config.FT_POSSESSION_WEIGHT


def _n(x):
    return None if x is None else float(x)


def div(num, den, scale: float = 1.0):
    num, den = _n(num), _n(den)
    if num is None or den is None or den <= 0:
        return None
    return num / den * scale


def per_min(x, minutes):
    return div(x, minutes)


def per_poss(x, poss, scale: float = 100.0):
    return div(x, poss, scale)


def tsa(fga, fta):
    """True-shooting attempts = FGA + 0.44 x FTA."""
    if fga is None or fta is None:
        return None
    return fga + FTW * fta


def ts_pct(pts, fga, fta):
    """TS% = PTS / (2 x (FGA + 0.44 x FTA))."""
    t = tsa(fga, fta)
    return div(pts, None if t is None else 2 * t)


def efg_pct(fgm, fg3m, fga):
    """eFG% = (FGM + 0.5 x 3PM) / FGA."""
    if fgm is None or fg3m is None:
        return None
    return div(fgm + 0.5 * fg3m, fga)


def tov_pct(tov, fga, fta):
    """TOV% = TOV / (FGA + 0.44 x FTA + TOV)."""
    t = tsa(fga, fta)
    if t is None or tov is None:
        return None
    return div(tov, t + tov)


def usage_events(fga, fta, tov):
    """Conventional possession-consuming events: FGA + 0.44 x FTA + TOV."""
    t = tsa(fga, fta)
    if t is None or tov is None:
        return None
    return t + tov


def usg_pct(fga, fta, tov, on_fga, on_fta, on_tov):
    """USG% = player usage events / team usage events while the player was on court (event-count estimate)."""
    return div(usage_events(fga, fta, tov), usage_events(on_fga, on_fta, on_tov))


def ast_pct(ast, on_fgm_t, fgm):
    """AST% = AST / (teammates' FGM while on court) = AST / (team FGM on court - own FGM)."""
    if on_fgm_t is None or fgm is None:
        return None
    return div(ast, on_fgm_t - fgm)


def ast_to_tov(ast, tov):
    return div(ast, tov)


def reb_pct(reb, on_reb_t, on_reb_o):
    if on_reb_t is None or on_reb_o is None:
        return None
    return div(reb, on_reb_t + on_reb_o)


def ftr(fta, fga):
    return div(fta, fga)


def fg3ar(fg3a, fga):
    return div(fg3a, fga)


def pts_per_fga(pts, fga):
    return div(pts, fga)


def pts_per_tsa(pts, fga, fta):
    return div(pts, tsa(fga, fta))


def rating(pts, poss):
    """Points per 100 possessions."""
    return per_poss(pts, poss, 100.0)


def pace(poss, minutes, per: float = 48.0):
    """Possessions per 48 minutes (one side's possessions over the lineup's minutes)."""
    return div(poss, minutes, per)


def fg_pct(fgm, fga):
    return div(fgm, fga)


def share(x, total):
    return div(x, total)


def delta(a, b):
    if a is None or b is None:
        return None
    return a - b
