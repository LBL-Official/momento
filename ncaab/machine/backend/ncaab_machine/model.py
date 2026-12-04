"""Team-level possession model for MACHINE-NCAAB v0.

Adapted from machine/backend/machine/probs.py @ 5d8f2586 (claude/stoic-chaplygin-203b16), transfer-matrix rows 3, 7, 8
(docs/research_lab/MACHINE_TRANSFER_MATRIX.md):
  - row 3 (class 1, verbatim math): the terminal-outcome -> per-action solve under offensive-rebound continuation
    (`action_dist`, `terminal_probs`), so the simulated terminal distribution equals the fitted one exactly;
  - row 7 (class 3 left out / class 4 pending): the NBA 15-state-class factorization is a property of STRYKE-NBA's
    models and is NOT copied. College state classes are declared here (`class_of`); v0 has ONE base class because no
    college state-effect estimates exist yet. The probe->verify->derive mechanism returns when STRYKE-NCAAB serves
    per-state inference;
  - row 8 (class 2): per-outcome duration quantile inverse-CDF, with the bound supplied by the rules engine
    (30 s college shot clock) instead of the NBA (0, 40] s.

v0 is TEAM-level: no player identities, no lineups, no player tables downstream (matrix row 28: unmodelled stats are
absent, never zero-filled). Zones are reduced to (two, three). Coefficients come from `estimation.py` — college data
only, 2026-27 only; until they exist the league priors below are PROVISIONAL placeholders for synthetic tests and are
tagged as such in every output.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

OUTCOMES = ("fga", "ft_trip", "turnover")
SHOTS = ("two", "three")
SHOT_VALUE = np.array([2, 3], dtype=np.int64)

# ------------------------------------------------------------------ state classes (league-defined; v0: base only)
N_CLASSES = 1
BASE_CLASS = 0


def class_of(period, clock_rem, abs_margin):
    """College state classes. v0: a single base class — no college state-effect estimates exist yet (2026-27 data
    pending). The signature matches the NBA engine's so state-dependent college classes slot in without kernel
    changes; adding classes requires fitted college state effects plus the probe-verification step (matrix row 7)."""
    return np.zeros(np.broadcast(np.asarray(period), np.asarray(clock_rem), np.asarray(abs_margin)).shape, dtype=np.int64)


# V1.2 state classes (fitted from 2026-27 PBP, release ncaab-machine-mcs1/1.2.0): defence team-fouls bucket at possession start
# (0-6 pre-bonus, 7-9 one-and-one, 10+ double bonus: NCAA men's rules) x late flag (last 4:00 of a half or any OT). 6 classes.
STATE_CLASSES = 6
LATE_S = 240.0


STATE_CLASSES_V2 = 15
ENDGAME_S = 60.0
CLOSE_LEAD = 8


def state_class_v2(def_fouls, clock_rem, period, margin_off):
    """15 classes = defence-fouls bucket (3) x phase, where phase 0 = more than 4:00 left, phase 1 = last 4:00 except the endgame, phase 2 = ENDGAME
    (last 60 s of the 2nd half or any OT) split by the OFFENCE's margin: 2a leading by 1-8, 2b trailing by 1-8 or tied, 2c more than 8 apart.
    index = bucket*5 + {0: phase0, 1: phase1, 2: endgame lead, 3: endgame trail/tied, 4: endgame far}."""
    df = np.asarray(def_fouls); clk = np.asarray(clock_rem); per = np.asarray(period); mg = np.asarray(margin_off)
    bucket = (df >= 7).astype(np.int64) + (df >= 10)
    endgame = (clk < ENDGAME_S) & (per >= 2)
    late = (clk < LATE_S) | (per > 2)
    sub = np.where(endgame, np.where(np.abs(mg) > CLOSE_LEAD, 4, np.where(mg > 0, 2, 3)), np.where(late, 1, 0))
    return bucket * 5 + sub


def state_class(def_fouls, clock_rem, period):
    """class = 2*bucket + late. `def_fouls` = the DEFENCE's team fouls in the current half (carried into OT) at possession start."""
    df = np.asarray(def_fouls)
    bucket = (df >= 7).astype(np.int64) + (df >= 10)
    late = ((np.asarray(clock_rem) < LATE_S) | (np.asarray(period) > 2)).astype(np.int64)
    return 2 * bucket + late


# ------------------------------------------------------------------ terminal-outcome solve (forked verbatim, row 3)
def action_dist(t: np.ndarray, cont: np.ndarray) -> np.ndarray:
    """Per-action (fga, ft_trip, turnover) distribution whose terminal distribution with continuation `cont` equals t."""
    tf = t[..., 0]
    den = 1.0 - cont * (1.0 - tf)
    D = (1.0 - cont) / den
    return np.stack([tf / den, t[..., 1] * D, t[..., 2] * D], axis=-1)


PROVISIONAL_LEAGUE = {
    # PROVISIONAL D1 men's league-level placeholders for synthetic tests ONLY (tagged on every output that used them).
    # They are replaced by estimation.py fits on 2026-27 college data; none of these numbers is a forecastable claim.
    "pace_per_40": 68.0,            # team possessions per 40 minutes
    "t": [0.715, 0.125, 0.16],      # terminal (fga, ft_trip, turnover) shares of a possession
    "q3": 0.40,                     # 3PA share of FGAs
    "p_make2": 0.50,
    "p_make3": 0.345,
    "p_oreb": 0.28,                 # offensive-rebound continuation probability on a missed FGA
    "ftp": 0.71,
    "and1": 0.045,                  # P(and-one FT | made FG)
    "p_three_shot": 0.03,           # P(three-shot trip | shooting-foul trip)
    "p_common_foul": 0.10,          # per-possession non-shooting defensive foul (feeds the bonus count only)
    # duration quantiles (q10, q25, q50, q75, q90) per outcome, seconds — PROVISIONAL shapes under a 30 s shot clock
    "duration_q": {"fga": [5.0, 9.0, 14.5, 21.0, 27.0], "ft_trip": [6.0, 10.0, 15.5, 22.0, 28.0], "turnover": [3.0, 6.5, 11.0, 17.0, 24.0]},
}


@dataclass
class TeamSideParams:
    """Matchup-resolved possession parameters of ONE offence (vs the given defence), per state class."""
    t: np.ndarray            # (C, 3) terminal (fga, ft_trip, turnover)
    q3: np.ndarray           # (C,) 3PA share
    pm: np.ndarray           # (C, 2) make prob (two, three)
    por: float               # oreb continuation on a missed FGA
    ftp: float
    and1: float
    p_three_shot: float
    p_common_foul: float
    ftp_adj: np.ndarray | None = None      # (C,) logit offsets of the free-throw % per state class (V1.3); None = none


class ParamTable:
    """Kernel-facing table: two offences (0 = home offence, 1 = away offence) x N_CLASSES.

    Mirrors the NBA ProbTable's cumulative-CDF layout (acdf/zcdf) and the exact action solve; `provenance` carries
    where every number came from (estimation def_hash or PROVISIONAL)."""

    def __init__(self, sides: list[TeamSideParams], duration_q: dict, max_possession_s: float, provenance: dict):
        assert len(sides) == 2
        self.provenance = provenance
        self.n_classes = int(np.asarray(sides[0].t).shape[0])
        C = self.n_classes
        self.ftp = np.array([s.ftp for s in sides])
        lg = lambda p: np.log(p / (1 - p))       # noqa: E731
        self.ftp_c = np.stack([1.0 / (1.0 + np.exp(-(lg(s.ftp) + (np.zeros(C) if s.ftp_adj is None else np.asarray(s.ftp_adj, float))))) for s in sides])   # (2, C)
        self.por = np.array([s.por for s in sides])
        self.and1 = np.array([s.and1 for s in sides])
        self.p_three_shot = np.array([s.p_three_shot for s in sides])
        self.p_common_foul = np.array([s.p_common_foul for s in sides])
        self.zcdf = np.zeros((2, C, 2))
        self.pm = np.zeros((2, C, 2))
        self.acdf = np.zeros((2, C, 3))
        self.t = np.zeros((2, C, 3))
        for s_i, s in enumerate(sides):
            t = np.asarray(s.t, float)
            t = t / t.sum(axis=-1, keepdims=True)
            self.t[s_i] = t
            pz = np.stack([1.0 - s.q3, s.q3], -1)                       # (C, 2)
            pm = np.clip(np.asarray(s.pm, float), 0.0, 1.0)
            cont = (pz * (1.0 - pm)).sum(-1) * s.por                    # (C,) continuation prob
            a = action_dist(t, cont)
            ac = np.cumsum(a, -1)
            ac[..., -1] = 1.0
            zc = np.cumsum(pz, -1)
            zc[..., -1] = 1.0
            self.acdf[s_i], self.zcdf[s_i], self.pm[s_i] = ac, zc, pm
        self.dur_p = np.array([0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0])
        self.dur_knots = {}
        hi = float(max_possession_s)
        for o in OUTCOMES:
            q = duration_q.get(o)
            if not q:
                raise ValueError(f"no duration quantiles for {o}")
            q = np.asarray(q, float)
            if q.ndim == 1:                                        # one set of quantiles shared by every class (v0 / 1.0.0 / 1.1.0)
                q = np.tile(q, (C, 1))
            if q.shape != (C, 5):
                raise ValueError(f"duration quantiles for {o} must be (5,) or ({C}, 5), got {q.shape}")
            self.dur_knots[o] = np.minimum(np.c_[np.zeros(C), q, np.full(C, hi)], hi)       # (C, 7)

    def classes(self, period, clock_rem, def_fouls, margin_off=None):
        """State class of each live path: base (zeros) for single-class tables; 6 = foul-bucket x late (1.2.x); 15 = bucket x phase/endgame-by-lead (1.3)."""
        if self.n_classes == 1:
            return np.zeros(np.broadcast(np.asarray(period), np.asarray(clock_rem), np.asarray(def_fouls)).shape, dtype=np.int64)
        if self.n_classes == STATE_CLASSES_V2:
            return state_class_v2(def_fouls, clock_rem, period, margin_off)
        return state_class(def_fouls, clock_rem, period)

    def duration(self, outcome_idx: np.ndarray, u: np.ndarray, cls: np.ndarray | None = None) -> np.ndarray:
        """Piecewise-linear inverse CDF through the duration quantiles (per class when the table has classes), bounded by the shot clock."""
        out = np.empty(len(u))
        cls = np.zeros(len(u), np.int64) if cls is None else cls
        for oi, o in enumerate(OUTCOMES):
            m = outcome_idx == oi
            if m.any():
                for c in np.unique(cls[m]):
                    mc = m & (cls == c)
                    out[mc] = np.interp(u[mc], self.dur_p, self.dur_knots[o][c])
        return np.maximum(out, 1e-3)

    def terminal_probs(self, side: int, ci: int) -> np.ndarray:
        """Terminal distribution implied by the stored action distribution (equals the fitted t by construction)."""
        a = np.diff(np.concatenate([[0.0], self.acdf[side, ci]]))
        pz = np.diff(np.concatenate([[0.0], self.zcdf[side, ci]]))
        cont = float((pz * (1.0 - self.pm[side, ci])).sum() * self.por[side])
        den = 1.0 - a[0] * cont
        return np.array([a[0] * (1 - cont), a[1], a[2]]) / den

    def describe(self) -> dict:
        return {"n_classes": N_CLASSES, "provenance": self.provenance,
                "terminal": {s: self.terminal_probs(i, BASE_CLASS).tolist() for i, s in enumerate(("home_off", "away_off"))},
                "duration_knots": {o: v.tolist() for o, v in self.dur_knots.items()}, "n_classes": self.n_classes, "duration_knot_p": self.dur_p.tolist()}


def provisional_table(max_possession_s: float, jitter: dict | None = None) -> ParamTable:
    """A ParamTable from the PROVISIONAL league placeholders (synthetic tests / benchmarks only). `jitter` optionally
    shifts one side's parameters, e.g. {'p_make2': +0.02} on the home offence, to create an asymmetric test game."""
    L = PROVISIONAL_LEAGUE
    sides = []
    for s in range(2):
        j = jitter if (jitter and s == 0) else {}
        sides.append(TeamSideParams(
            t=np.tile(np.array(L["t"]) + np.array(j.get("t", [0, 0, 0])), (N_CLASSES, 1)),
            q3=np.full(N_CLASSES, L["q3"] + j.get("q3", 0.0)),
            pm=np.tile([L["p_make2"] + j.get("p_make2", 0.0), L["p_make3"] + j.get("p_make3", 0.0)], (N_CLASSES, 1)),
            por=L["p_oreb"] + j.get("p_oreb", 0.0), ftp=L["ftp"] + j.get("ftp", 0.0), and1=L["and1"],
            p_three_shot=L["p_three_shot"], p_common_foul=L["p_common_foul"]))
    return ParamTable(sides, L["duration_q"], max_possession_s,
                      provenance={"source": "PROVISIONAL_LEAGUE placeholders", "status": "PROVISIONAL",
                                  "note": "synthetic tests and benchmarks only; replaced by estimation.py fits on 2026-27 college data"})
