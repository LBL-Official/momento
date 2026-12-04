"""Availability (injuries, suspensions) and in-game removals as live inputs.

Pregame: AvailItem rows (status, p_out, value) come from the availability layer (ncaab/machine/availability + STRYKE-NCAAB
`availability_signals`); ABSENCE OF A REPORT IS NOT AVAILABILITY -- an unlisted player is unknown and gets no adjustment, and the
forecast says so (flag AVAILABILITY_UNREPORTED when no item exists for a team).
In game: a player with five fouls (DQ) or an ejection leaves for the rest of the game (state.dq); the loss is his value for the
remaining minutes. `value_pts40` is the TEAM-LEVEL net points per 40 minutes lost when that player is absent. There is no fitted
mapping from box scores to that number yet: the default valuation is PROVISIONAL_UNFITTED (see value_from_box) and every forecast that
uses it is flagged INJURY_VALUE_PROVISIONAL. Foul trouble (4 fouls) is carried as a state feature, not as a point shift.
"""
from __future__ import annotations
from .interface import AvailItem

BETA_DEFAULT = 0.5          # PROVISIONAL, UNFITTED: team points per 40 min per unit of (player game-score/40 above replacement)
REPLACEMENT_GMSC40 = 6.0
BETA_BOX = BETA_DEFAULT      # overwritten by the fitted lineup coefficient when l6/artifacts/l6_beta.json exists (see beta())


def beta() -> float:
    import json, pathlib
    f = pathlib.Path(__file__).resolve().parents[1] / "l6" / "artifacts" / "l6_beta.json"
    if f.exists() and BETA_BOX == BETA_DEFAULT:
        return float(json.loads(f.read_text())["beta"])
    return BETA_BOX


def beta_status() -> str:
    import pathlib
    f = pathlib.Path(__file__).resolve().parents[1] / "l6" / "artifacts" / "l6_beta.json"
    return "FITTED_ON_2026-27_DEV_LINEUP_SEGMENTS" if f.exists() else "PROVISIONAL_UNFITTED"



def game_score40(pts, fgm, fga, ftm, fta, oreb, dreb, stl, ast, blk, pf, tov, minutes) -> float:
    gs = pts + 0.4 * fgm - 0.7 * fga - 0.4 * (fta - ftm) + 0.7 * oreb + 0.3 * dreb + stl + 0.7 * ast + 0.7 * blk - 0.4 * pf - tov
    return gs / max(minutes, 1.0) * 40.0


def value_from_box(gmsc40_prior: float, minutes_prior: float) -> float:
    """PROVISIONAL, UNFITTED map: points per 40 lost when the player is absent = BETA_BOX x (his prior-games game-score/40 above replacement)
    x his share of 40 minutes, floored at 0 (beta from beta()). Built only from games before the decision (PIT) by the caller."""
    return max(0.0, beta() * (gmsc40_prior - REPLACEMENT_GMSC40) * min(minutes_prior / 40.0, 1.0))


def margin_shift(snap, rem_frac: float) -> tuple[float, list]:
    """Expected change of the REMAINING-regulation home margin (points) from availability, and the flags that explain it.
    rem_frac = remaining regulation seconds / 2400."""
    st, flags, shift = snap.state, [], 0.0
    teams_with_items = {a.team_id for a in snap.avail}
    seen_dq = set()
    for a in snap.avail:
        p = 1.0 if a.athlete_id in st.dq else a.p_out
        if a.athlete_id in st.dq:
            seen_dq.add(a.athlete_id)
        loss = p * a.value_pts40 * rem_frac
        shift += -loss if a.team_id == st.home_id else loss if a.team_id == st.away_id else 0.0
        if a.value_pts40:
            flags.append("INJURY_VALUE_PROVISIONAL")
    for aid in st.dq:
        if aid not in seen_dq:
            flags.append("DQ_UNVALUED")                   # a fouled-out player without a value: no shift, declared
    for tid in (st.home_id, st.away_id):
        if tid not in teams_with_items:
            flags.append("AVAILABILITY_UNREPORTED")
    return shift, sorted(set(flags))


def foul_trouble(state, limit: int = 4) -> dict:
    """Players on the court with >= `limit` personal fouls (the live state a rotation-aware method would act on)."""
    out = {}
    for t, ids in state.on_court.items():
        out[t] = sorted(a for a in ids if state.player_fouls.get(a, 0) >= limit and a not in state.dq)
    return out
