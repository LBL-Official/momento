"""Rules interface for MACHINE-NCAAB + a PROVISIONAL 2026-27 NCAA men's config.

The simulation kernel reads EVERY game-mechanics fact through the `RulesEngine` protocol below — period count and
lengths, overtime, possession entitlement at period starts (alternating-possession arrow vs jump ball), team-foul
bonus thresholds and trip types (one-and-one vs two shots), foul-count reset points, the shot clock bound on
possession durations, and disqualification. No NBA quarter/bonus/clock logic exists in the kernel
(transfer-matrix rows 4–6, docs/research_lab/MACHINE_TRANSFER_MATRIX.md).

The canonical engine is `ncaab/rules/` (season-versioned, built by the rules workstream; NCAAB_EXPANSION_PLAN.md §2).
It was NOT yet available when this scaffold was built, so `ProvisionalRules2026_27` below is a **PROVISIONAL**
stand-in. When `ncaab/rules/` lands, implement this protocol as a thin adapter over it and delete the provisional
class; `tests/test_rules.py::test_rules_swap` proves the kernel takes everything from the interface.

PROVISIONAL 2026-27 NCAA men's values, web-verified 2026-11-03:
  - The official "2025-26 and 2026-27 Men's Basketball Rules Changes" PDF
    (ncaaorg.s3.amazonaws.com/championships/sports/basketball/rules/men/2025-26PRMBB_RulesChanges.pdf) changes only
    officiating/uniform/review items (shot-clock failure handling, headbands, continuous motion, flagrant review,
    bench interference, throw-in spots, basket interference, dead-ball music, suspensions, coach's challenge).
    It does NOT change: halves, the bonus, the shot clock, five-foul disqualification, or overtime.
  - Therefore 2026-27 NCAA men's play: two 20:00 halves; 30 s shot clock, reset to 20 s on an offensive rebound;
    bonus one-and-one at team fouls 7–9 of a half, two shots from the 10th; team fouls reset at halftime and carry
    from the second half into every overtime; five personal fouls disqualify; each extra period is 5:00 and begins
    with a jump ball; the alternating-possession arrow governs the start of the second half and all held balls, and
    flips on every use.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

PROVISIONAL = "PROVISIONAL"
CANONICAL = "ncaab/rules adapter"


class RulesEngine(Protocol):
    """Everything the kernel may know about league mechanics. All times in seconds."""

    league: str                   # "ncaab"
    season: str                   # "2026-27" — rules are season-versioned
    rules_version: str            # e.g. "ncaab-rules-provisional/2026-27"
    status: str                   # PROVISIONAL | canonical

    n_regulation_periods: int     # 2 halves
    ot_slots: int                 # overtime periods tracked in period tables

    def period_length_s(self, period: int) -> float: ...
    def regulation_end_s(self) -> float: ...
    def max_possession_s(self) -> float: ...
    def period_start_possession(self, period: int) -> str:
        """'jump' | 'arrow' — how the period's opening possession is decided (period 1 and NCAA OT: jump)."""
    def arrow_after_jump(self, jump_winner: int) -> int:
        """Which side (0/1) holds the alternating-possession arrow after a jump ball (NCAA: the loser)."""
    def team_fouls_reset(self, new_period: int) -> bool:
        """True when team-foul counts reset entering `new_period` (NCAA: at the half; OT carries the 2nd-half count)."""
    def trip_kind(self, def_team_fouls: int) -> str:
        """'shooting' | 'one_and_one' | 'two' — the free-throw trip type given the defence's team-foul count
        INCLUDING the foul that caused this trip."""
    def foul_out_limit(self) -> int: ...


@dataclass(frozen=True)
class ConfigRules:
    """A RulesEngine from a season-versioned config table (used for the provisional 2026-27 rules and for test fakes)."""

    league: str = "ncaab"
    season: str = "2026-27"
    rules_version: str = "ncaab-rules-provisional/2026-27"
    status: str = PROVISIONAL
    n_regulation_periods: int = 2
    regulation_period_s: float = 1200.0            # 20:00 halves
    ot_period_s: float = 300.0                     # 5:00 extra periods
    ot_slots: int = 6
    shot_clock_s: float = 30.0
    shot_clock_oreb_reset_s: float = 20.0
    max_possession_extra_s: float = 5.0            # trips/stoppages can stretch a possession a little past the shot clock
    bonus_one_and_one_from: int = 7                # 7th–9th team foul of a half: one-and-one
    bonus_two_from: int = 10                       # 10th team foul: two shots
    one_and_one_exists: bool = True
    fouls_reset_each_regulation_period: bool = True
    fouls_carry_into_ot: bool = True               # NCAA: OT extends the 2nd half's foul count
    ot_opens_with: str = "jump"                    # NCAA: each extra period begins with a jump ball
    regulation_periods_open_with: str = "arrow"    # periods after the 1st
    foul_out: int = 5
    sources: tuple = (
        "2025-26 and 2026-27 Men's Basketball Rules Changes (NCAA PROP; no change to halves/bonus/shot clock/5 fouls/OT)",
        "NCAA men's rules book 2025-26 carried values: Rule 5 (periods/OT), Rule 6 (jump ball, alternating possession), Rule 8/10 (bonus, five fouls), Rule 2/9 (30 s shot clock, 20 s OREB reset)",
    )

    def period_length_s(self, period: int) -> float:
        return self.regulation_period_s if period <= self.n_regulation_periods else self.ot_period_s

    def regulation_end_s(self) -> float:
        return self.n_regulation_periods * self.regulation_period_s

    def max_possession_s(self) -> float:
        return self.shot_clock_s + self.max_possession_extra_s

    def period_start_possession(self, period: int) -> str:
        if period == 1:
            return "jump"
        if period > self.n_regulation_periods:
            return self.ot_opens_with
        return self.regulation_periods_open_with

    def arrow_after_jump(self, jump_winner: int) -> int:
        return 1 - jump_winner

    def team_fouls_reset(self, new_period: int) -> bool:
        if new_period <= self.n_regulation_periods:
            return self.fouls_reset_each_regulation_period
        return not self.fouls_carry_into_ot

    def trip_kind(self, def_team_fouls: int) -> str:
        if def_team_fouls >= self.bonus_two_from:
            return "two"
        if self.one_and_one_exists and def_team_fouls >= self.bonus_one_and_one_from:
            return "one_and_one"
        return "shooting"

    def foul_out_limit(self) -> int:
        return self.foul_out

    def describe(self) -> dict:
        return {"league": self.league, "season": self.season, "rules_version": self.rules_version, "status": self.status,
                "n_regulation_periods": self.n_regulation_periods, "period_s": self.regulation_period_s, "ot_s": self.ot_period_s,
                "shot_clock_s": self.shot_clock_s, "shot_clock_oreb_reset_s": self.shot_clock_oreb_reset_s,
                "bonus": {"one_and_one_from": self.bonus_one_and_one_from if self.one_and_one_exists else None, "two_from": self.bonus_two_from},
                "fouls_reset": {"each_regulation_period": self.fouls_reset_each_regulation_period, "carry_into_ot": self.fouls_carry_into_ot},
                "ot_opens_with": self.ot_opens_with, "foul_out": self.foul_out, "sources": list(self.sources)}


def provisional_2026_27() -> ConfigRules:
    """The PROVISIONAL 2026-27 NCAA men's rules (module docstring). Replace with the ncaab/rules adapter when it lands."""
    return ConfigRules()


class CanonicalRulesAdapter:
    """RulesEngine over the canonical season-versioned engine `ncaab/rules/` (landed 2026-11-03; built from the
    official NCAA 2026-27 Men's Basketball Rules Book with per-rule citations). This adapter exposes exactly the
    queries the kernel needs; the canonical engine remains the source of truth for everything else (shot-clock reset
    classes, backcourt counts, timeouts, challenges). `max_possession_extra_s` stays a simulation allowance (trips
    stretch a possession past the shot clock), not a rule."""

    def __init__(self, season: str = "2026-27", max_possession_extra_s: float = 5.0):
        import sys as _sys
        from pathlib import Path as _P
        _root = str(_P(__file__).resolve().parents[4])           # repo root (ncaab/machine/backend/ncaab_machine/rules.py -> parents[4])
        if _root not in _sys.path:
            _sys.path.insert(0, _root)
        from ncaab.rules import BonusState, PeriodKind, PeriodStart, load   # needs pyyaml
        self._B, self._K, self._P = BonusState, PeriodKind, PeriodStart
        self.eng = load(season)
        self.league = "ncaab"
        self.season = self.eng.season
        self.rules_version = f"ncaab-rules/{self.eng.season}"
        self.status = CANONICAL
        self.n_regulation_periods = int(self.eng.config["periods"]["regulation_periods"])
        self.ot_slots = 6
        self._extra = float(max_possession_extra_s)

    def period_length_s(self, period: int) -> float:
        return self.eng.period_minutes(period) * 60.0

    def regulation_end_s(self) -> float:
        return self.eng.regulation_seconds()

    def max_possession_s(self) -> float:
        return self.eng.shot_clock_seconds + self._extra

    def period_start_possession(self, period: int) -> str:
        return "jump" if self.eng.period_start(period) is self._P.JUMP_BALL else "arrow"

    def arrow_after_jump(self, jump_winner: int) -> int:
        # Rule 6-3.4: the team NOT obtaining initial control gets the first AP throw-in
        assert self.eng.config["possession_arrow"]["established_by"] == "opening_jump_ball_loser"
        return 1 - jump_winner

    def team_fouls_reset(self, new_period: int) -> bool:
        if new_period <= 1:
            return True
        return self.eng.foul_count_bucket(new_period) != self.eng.foul_count_bucket(new_period - 1)

    def trip_kind(self, def_team_fouls: int) -> str:
        s = self.eng.bonus_state(def_team_fouls)
        return {self._B.DOUBLE: "two", self._B.ONE_AND_ONE: "one_and_one", self._B.NONE: "shooting"}[s]

    def foul_out_limit(self) -> int:
        return int(self.eng.config["fouls"]["disqualification_at"])

    def describe(self) -> dict:
        return {"league": self.league, "season": self.season, "rules_version": self.rules_version, "status": self.status,
                "engine": "ncaab/rules (canonical, season-versioned, rules-book citations)",
                "n_regulation_periods": self.n_regulation_periods, "period_s": self.period_length_s(1),
                "ot_s": self.period_length_s(self.n_regulation_periods + 1), "shot_clock_s": self.eng.shot_clock_seconds,
                "foul_out": self.foul_out_limit(), "sources": self.eng.config.get("sources")}


def active_rules(season: str = "2026-27"):
    """The canonical ncaab/rules adapter, always. The repo root is put on sys.path by the adapter itself, so no caller has to. If the canonical
    engine cannot be loaded (e.g. pyyaml missing) this FAILS LOUDLY instead of silently simulating under the PROVISIONAL config; set
    NCAAB_ALLOW_PROVISIONAL_RULES=1 to opt in to the provisional fallback (recorded in `status`)."""
    import os
    try:
        return CanonicalRulesAdapter(season)
    except Exception as e:  # noqa: BLE001
        if os.environ.get("NCAAB_ALLOW_PROVISIONAL_RULES") == "1":
            return provisional_2026_27()
        raise RuntimeError(f"canonical ncaab/rules adapter unavailable ({type(e).__name__}: {e}); install pyyaml / check the repo layout, "
                           "or set NCAAB_ALLOW_PROVISIONAL_RULES=1 to accept the provisional config") from e
