"""Typed vocabulary for the NCAA men's rules engine.

College-only concepts (halves, one-and-one, possession arrow, 30-second clock with 20-second resets).
No NBA quarter/bonus/clock logic.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass


class PeriodKind(enum.Enum):
    FIRST_HALF = "first_half"
    SECOND_HALF = "second_half"
    EXTRA = "extra"


class PeriodStart(enum.Enum):
    JUMP_BALL = "jump_ball"
    ALTERNATING_POSSESSION = "alternating_possession"


class BonusState(enum.Enum):
    NONE = "none"
    ONE_AND_ONE = "one_and_one"   # Rule 8-2.1 (team fouls 7-9 in the half)
    DOUBLE = "double"             # Rule 8-2.2 (team fouls 10+ in the half)


class FoulKind(enum.Enum):
    PERSONAL = "personal"                 # common foul, neither flagrant nor player/team control
    SHOOTING = "shooting"                 # personal foul against a shooter
    PLAYER_CONTROL = "player_control"     # charge by the player in control
    TEAM_CONTROL = "team_control"
    LOOSE_BALL = "loose_ball"
    CLASS_A_TECHNICAL = "class_a_technical"
    CLASS_B_TECHNICAL = "class_b_technical"
    ADMINISTRATIVE_TECHNICAL = "administrative_technical"
    FLAGRANT_1 = "flagrant_1"
    FLAGRANT_2 = "flagrant_2"


@dataclass(frozen=True)
class FreeThrowAward:
    """Free throws awarded for one foul, resolved against the season's bonus rules."""

    attempts: int                 # free throws awarded now (for ONE_AND_ONE this is 1, the front end)
    bonus: bool                   # a second FT awarded only when the first is made (one-and-one front end)
    bonus_state: BonusState
    source: str


class ShotClockEvent(enum.Enum):
    """Stoppage/transition classes of Rule 2-11.6 (plus live continuations)."""

    # a: no reset
    DEFENSE_OUT_OF_BOUNDS = "defense_out_of_bounds"
    INJURY_OR_CONTACT_LENS = "injury_or_contact_lens"
    TIMEOUT_CONCLUDED = "media_or_charged_timeout_concluded"
    HELD_BALL_ARROW_FAVORS_OFFENSE = "held_ball_arrow_favors_offense"
    DOUBLE_FOUL_TEAM_CONTROL_RETAINED = "double_foul_team_control_retained"
    INADVERTENT_WHISTLE_TEAM_CONTROL = "inadvertent_whistle_team_control"
    TECHNICAL_ON_TEAM_IN_CONTROL = "technical_on_team_in_control"
    AP_ARROW_FAVORS_SHOOTING_TEAM_AFTER_AIRBALL = "ap_arrow_favors_shooting_team_after_airball"
    SIMULTANEOUS_OOB_ARROW_FAVORS_OFFENSE = "simultaneous_out_of_bounds_arrow_favors_offense"
    # b: reset to 30
    CHANGE_OF_TEAM_CONTROL_LIVE = "change_of_team_control_live"
    SCORE_BY_OPPONENT = "score_by_opponent"
    CONTROL_REESTABLISHED_IN_BACKCOURT_AFTER_LOSS = "control_reestablished_in_backcourt_after_loss"
    HELD_BALL_ARROW_FAVORS_DEFENSE_BACKCOURT = "held_ball_arrow_favors_defense_backcourt_throw_in"
    RIM_CONTACT_THEN_NONSHOOTING_TEAM_CONTROL = "rim_contact_then_nonshooting_team_control"
    DEFENSIVE_FOUL_BALL_IN_BACKCOURT = "defensive_foul_ball_in_backcourt"
    VIOLATION_DEFENSE_THROW_IN_BACKCOURT = "violation_defense_throw_in_backcourt"
    JUMP_BALL_OOB_BACKCOURT_THROW_IN = "jump_ball_out_of_bounds_backcourt_throw_in"
    # c: reset to 20 or time remaining, whichever is greater
    DEFENSIVE_FOUL_FRONTCOURT_THROW_IN = "defensive_foul_frontcourt_throw_in"
    DEFENSIVE_KICK_OR_FIST = "defensive_kick_or_fist"
    INADVERTENT_WHISTLE_NO_CONTROL_FRONTCOURT = "inadvertent_whistle_no_control_frontcourt"
    OFF_BALL_FOUL_TRY_MISSES_RIM_FRONTCOURT = "off_ball_foul_try_misses_rim_frontcourt"
    # d: reset to 20
    OFFENSIVE_REBOUND_FRONTCOURT = "offensive_rebound_frontcourt"
    LOOSE_BALL_FOUL_DEFENSE_AFTER_MISS_FRONTCOURT = "loose_ball_foul_defense_after_miss_frontcourt"
    OFFENSE_RETAINS_OOB_AFTER_RIM_CONTACT_FRONTCOURT = "offense_retains_oob_after_rim_contact_frontcourt"
    ARROW_FAVORS_OFFENSE_AFTER_RIM_CONTACT_FRONTCOURT = "arrow_favors_offense_after_rim_contact_frontcourt"
    DEFENSIVE_KICK_AFTER_RIM_CONTACT_FRONTCOURT = "defensive_kick_after_rim_contact_frontcourt"
    VIOLATION_OR_PC_FOUL_DEFENSE_THROW_IN_FRONTCOURT = "violation_or_pc_foul_defense_throw_in_frontcourt"
    DOUBLE_FOUL_ONE_FLAGRANT_OFFENSE_FRONTCOURT = "double_foul_one_flagrant_offense_frontcourt_throw_in"
    JUMP_BALL_OOB_FRONTCOURT_THROW_IN = "jump_ball_out_of_bounds_frontcourt_throw_in"
    BATTED_TO_BACKCOURT_OOB_BY_SHOOTING_TEAM = "batted_to_backcourt_oob_by_shooting_team"


class ShotClockReset(enum.Enum):
    NO_RESET = "no_reset"
    RESET_30 = "reset_30"
    RESET_20_OR_REMAINING = "reset_20_or_remaining"
    RESET_20 = "reset_20"


@dataclass(frozen=True)
class ShotClockAction:
    reset: ShotClockReset
    seconds: float | None         # resulting reading (None for NO_RESET when remaining is unknown/unchanged)
    source: str
