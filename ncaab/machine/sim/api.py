"""Public interface of the possession simulator: LiveState / checkpoint snapshot -> Start, contract calibration, one joint set of paths ->
summary + settlement ladder. Output of one `forecast` = ONE set of paths; winner, margin, team totals, full-game totals, spreads, OT and the ladder are
all functions of the same arrays (`Paths`), so they reconcile by construction.
"""
from __future__ import annotations
import json
import os
import numpy as np

from . import fit as F, kernel as K

DEFAULT_PARAMS = os.environ.get("NCAAB_SIM_PARAMS", os.path.expanduser("~/MomentoArchive/ncaab/sim/params_dev"))
BOX_FTA = 0.44
EFF_SIGMA, EFF_COMMON = 0.09, 0.05      # latent uncertainty of a team-form contract, frozen on DEV 2026-11-10..17 before the EVAL run (val/FROZEN_SIGMAS.txt)


def load_model(prefix: str | None = None) -> K.Model:
    return K.Model(F.load(prefix or DEFAULT_PARAMS))


def start_from_state(st: dict) -> K.Start:
    """A supervisor checkpoint `state` (lcommon LiveState.canon(); home perspective, possession / arrow +1 home, -1 away, 0 unknown) -> Start.
    The halftime snapshot sits at period 1, clock 0 (END_PERIOD): it is advanced to the 2H opening (full clock, team fouls reset, arrow possession)."""
    side = lambda v: None if not v else (0 if v > 0 else 1)  # noqa: E731
    period, clock = int(st["period"]), float(st["clock_s"])
    fouls = tuple(int(x) for x in st.get("team_fouls", (0, 0)))
    pos, arrow = side(st.get("possession", 0)), side(st.get("arrow", 0))
    sk = None
    if period == 1 and clock <= 0:
        period, clock, fouls, sk = 2, 1200, (0, 0), 3
        pos = arrow if arrow is not None else None            # the arrow holder takes the 2H opening possession; the arrow then flips
        arrow = None if arrow is None else 1 - arrow
        s = K.Start(period, int(clock), int(st["home"]), int(st["away"]), pos, arrow, fouls, sk)
        return s
    return K.Start(period, int(round(clock)), int(st["home"]), int(st["away"]), pos, arrow, fouls, sk)


def poss_box(P: K.Paths):
    return P.fga - P.oreb + P.tov + BOX_FTA * P.fta


def calibrate(model: K.Model, mu_home: float, mu_away: float, pace: float | None, seed: int = 20261203, n: int = 3000, rounds: int = 4,
              eff_sigma: float = EFF_SIGMA, pace_sigma: float = 0.0, start: K.Start | None = None, share: float = 0.75, eff_common: float = EFF_COMMON) -> tuple[K.Tilt, dict]:
    """Moment-match the simulator to a pregame contract: per-team make multipliers -> expected points, a clock scale -> expected box possessions per
    team (full game from the tip). Common random numbers across rounds (same seed), so the secant steps are not noise. Returns (Tilt, diagnostics)."""
    start = start or K.Start()
    pm, ds = np.ones(2), 1.0
    hist = []
    for r in range(rounds):
        t = K.Tilt(pm_mult=tuple(pm), dur_scale=ds)
        P = K.simulate(model, start, seed, n_total=n, block_size=500, tilt=t)
        sh, sa = float(P.home_final.mean()), float(P.away_final.mean())
        pb = float(poss_box(P).mean())
        hist.append((sh, sa, pb))
        if pace:
            ds *= (pb / pace) ** 1.0 if r < rounds - 1 or True else 1.0
        pm = pm * np.array([1 + (mu_home / sh - 1) / share, 1 + (mu_away / sa - 1) / share])
    t = K.Tilt(pm_mult=tuple(pm), dur_scale=ds, eff_sigma=eff_sigma, pace_sigma=pace_sigma, eff_common=eff_common)
    return t, {"rounds": hist, "target": [mu_home, mu_away, pace]}


def run(model: K.Model, start: K.Start, tilt: K.Tilt, seed: int, n: int = 10000, block_size: int = 500) -> K.Paths:
    return K.simulate(model, start, seed, n_total=n, block_size=block_size, tilt=tilt)


def _q(x, qs=(0.05, 0.25, 0.5, 0.75, 0.95)):
    return {f"q{int(q * 100):02d}": float(np.quantile(x, q)) for q in qs}


def summary(P: K.Paths) -> dict:
    s = P.start
    rem_h, rem_a = P.home_final - s.home, P.away_final - s.away
    reg_h, reg_a = P.home_reg - s.home, P.away_reg - s.away
    tot = P.home_final + P.away_final
    pb = poss_box(P)
    hist, edges = np.histogram(P.home_reg + P.away_reg - s.home - s.away, bins=np.arange(-0.5, (P.home_reg + P.away_reg).max() + 1.5))
    return {
        "n_paths": int(P.n), "start": {"period": s.period, "clock": s.clock, "home": s.home, "away": s.away},
        "p_home": float((P.home_final > P.away_final).mean()), "p_ot": float((P.n_ot > max(0, s.period - 2)).mean()),
        "remaining_points": {"home": {"mean": float(rem_h.mean()), "sd": float(rem_h.std()), **_q(rem_h)}, "away": {"mean": float(rem_a.mean()), "sd": float(rem_a.std()), **_q(rem_a)},
                             "combined": {"mean": float((rem_h + rem_a).mean()), "sd": float((rem_h + rem_a).std()), **_q(rem_h + rem_a)},
                             "regulation_combined": {"mean": float((reg_h + reg_a).mean()), "sd": float((reg_h + reg_a).std())}},
        "final": {"margin": {"mean": float((P.home_final - P.away_final).mean()), "sd": float((P.home_final - P.away_final).std())}, "total": {"mean": float(tot.mean()), "sd": float(tot.std()), **_q(tot)}},
        "expected_remaining": {"box_possessions_per_team": [float(pb[:, 0].mean()), float(pb[:, 1].mean())], "ft_points": [float(P.ft_pts[:, 0].mean()), float(P.ft_pts[:, 1].mean())],
                               "points_per_possession": [float(rem_h.mean() / max(P.poss[:, 0].mean(), 1e-9)), float(rem_a.mean() / max(P.poss[:, 1].mean(), 1e-9))],
                               "possessions_total": {"mean": float(P.poss.sum(1).mean()), "p10": float(np.quantile(P.poss.sum(1), 0.1)), "p90": float(np.quantile(P.poss.sum(1), 0.9))}},
        "dist_regulation_combined": {"lo": 0, "step": 1, "counts": hist.tolist()},
        "sim_diag": P.diag,
    }


def ladder(P: K.Paths, strikes: list[float], block_size: int = 500) -> list[dict]:
    """Totals ladder from the SAME paths. under = final total (incl. overtime) < strike; over = total > strike (half-integer strikes: no push).
    additional_needed = floor(strike) + 1 - current total. ot_contribution_over = P(over) that exists only through overtime (regulation total <= strike).
    mc_se: binomial standard error; mc_se_block: from the spread of block means (checks that blocks are exchangeable)."""
    s = P.start
    tot = P.home_final + P.away_final
    reg = P.home_reg + P.away_reg
    out = []
    for k in sorted(strikes):
        under = tot < k
        over = tot > k
        p_u = float(under.mean())
        bm = [under[P.block == b].mean() for b in np.unique(P.block)]
        out.append({"strike": k, "additional_needed": int(np.floor(k)) + 1 - (s.home + s.away), "p_under": p_u, "p_over": float(over.mean()),
                    "ot_contribution_over": float((over & (reg <= k)).mean()), "mc_se": float(np.sqrt(p_u * (1 - p_u) / P.n)),
                    "mc_se_block": float(np.std(bm, ddof=1) / np.sqrt(len(bm))) if len(bm) > 1 else None})
    return out


def spread_probs(P: K.Paths, lines: list[float]) -> list[dict]:
    """P(home covers -line) = P(home margin > line): same paths, half-integer lines."""
    m = P.home_final - P.away_final
    return [{"line": l, "p_home_covers": float((m > l).mean())} for l in lines]


def media_marks(period: int, clock: float) -> list[int]:
    """Scheduled TV-timeout marks (minutes left in the half: 16, 12, 8, 4) still ahead of (period, clock) in a regulation half. A media timeout falls at
    the first dead ball after a mark; it consumes no game clock and the simulator gives it no scoring effect (no evidence of one; documented), so the
    marks are bookkeeping for checkpoint labelling, never an input to the draw."""
    if period > 2:
        return []
    return [m for m in K.MEDIA_MARKS_MIN if clock > m * 60]


def ladder_inputs(P: K.Paths) -> dict:
    """Arrays for lcommon.ladder.paths_from_arrays: regulation points scored after the start, overtime points (0 without OT), per-path means.
    Valid for starts in regulation (a start inside overtime has no regulation remainder; not supported)."""
    s = P.start
    if s.period > 2:
        raise ValueError("start inside overtime: no regulation remainder")
    return {"start_home": s.home, "start_away": s.away, "rem_home": (P.home_reg - s.home).astype(int), "rem_away": (P.away_reg - s.home * 0 - s.away).astype(int),
            "ot_home": (P.home_final - P.home_reg).astype(int), "ot_away": (P.away_final - P.away_reg).astype(int),
            "poss_per_path": float(P.poss.sum(1).mean()), "ppp": [float((P.home_reg - s.home).mean() / max(P.poss[:, 0].mean(), 1e-9)), float((P.away_reg - s.away).mean() / max(P.poss[:, 1].mean(), 1e-9))],
            "ft_points_mean": [float(P.ft_pts[:, 0].mean()), float(P.ft_pts[:, 1].mean())]}
