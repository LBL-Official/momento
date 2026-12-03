"""Unit tests for the 2026-27 NCAA men's rules engine — one test per meaningful state transition.

Citations are to the NCAA 2026-27 Men's Basketball Rules Book and the NCAA.org 2026-05-08 administration
changes (backcourt count called at shot clock 19; clock must run before a second consecutive media timeout).
"""

import pytest

from ncaab.rules import (
    BonusState,
    FoulKind,
    PeriodKind,
    PeriodStart,
    RulesEngine,
    ShotClockEvent,
    ShotClockReset,
    available_seasons,
    load,
)


@pytest.fixture(scope="module")
def eng() -> RulesEngine:
    return load("2026-27")


def test_season_registry(eng):
    assert "2026-27" in available_seasons()
    assert eng.season == "2026-27"
    assert eng.config["ruleset"] == "ncaa_mens"
    # every rule group carries sources
    for group in ("periods", "shot_clock", "backcourt", "bonus", "fouls", "timeouts", "media_timeouts",
                  "challenges", "substitutions"):
        assert eng.config[group]["sources"], group


# ---- periods (Rule 5-6.1, 5-9, 6-3.5/6) -------------------------------------------------------------

def test_two_twenty_minute_halves_no_quarters(eng):
    assert eng.config["periods"]["regulation_periods"] == 2      # halves, never quarters
    assert eng.period_minutes(1) == 20.0 and eng.period_minutes(2) == 20.0
    assert eng.regulation_seconds() == 2400.0
    assert eng.period_kind(1) is PeriodKind.FIRST_HALF
    assert eng.period_kind(2) is PeriodKind.SECOND_HALF


def test_extra_periods_are_five_minutes(eng):
    assert eng.period_kind(3) is PeriodKind.EXTRA and eng.period_kind(5) is PeriodKind.EXTRA
    assert eng.period_minutes(3) == 5.0


def test_intermissions(eng):
    assert eng.intermission_minutes(2) == 15.0    # halftime, Rule 5-6.1
    assert eng.intermission_minutes(3) == 1.0     # before each extra period
    with pytest.raises(ValueError):
        eng.intermission_minutes(1)


def test_period_starts(eng):
    assert eng.period_start(1) is PeriodStart.JUMP_BALL                  # opening tip
    assert eng.period_start(2) is PeriodStart.ALTERNATING_POSSESSION     # Rule 6-3.6
    assert eng.period_start(3) is PeriodStart.JUMP_BALL                  # Rule 6-3.5 (every OT)
    assert eng.period_start(4) is PeriodStart.JUMP_BALL


def test_clock_stops_after_made_fg_last_59_9(eng):
    # Rule 5-11.9: second half and OT only, <= 59.9 s
    assert eng.clock_stops_after_made_fg(2, 59.9)
    assert eng.clock_stops_after_made_fg(3, 10.0)
    assert not eng.clock_stops_after_made_fg(2, 60.0)
    assert not eng.clock_stops_after_made_fg(1, 5.0)     # never in the first half


# ---- bonus (Rule 8-2): the one-and-one EXISTS in the 2026-27 men's game -----------------------------

def test_no_bonus_through_six_team_fouls(eng):
    for n in range(0, 7):
        assert eng.bonus_state(n) is BonusState.NONE


def test_one_and_one_from_seventh_through_ninth(eng):
    for n in (7, 8, 9):
        assert eng.bonus_state(n) is BonusState.ONE_AND_ONE
    award = eng.free_throws_for_foul(FoulKind.PERSONAL, team_fouls_this_half=7)
    assert award.attempts == 1 and award.bonus is True       # front end; second only if made


def test_double_bonus_from_tenth(eng):
    assert eng.bonus_state(10) is BonusState.DOUBLE
    award = eng.free_throws_for_foul(FoulKind.PERSONAL, team_fouls_this_half=10)
    assert award.attempts == 2 and award.bonus is False


def test_common_foul_before_bonus_no_free_throws(eng):
    award = eng.free_throws_for_foul(FoulKind.PERSONAL, team_fouls_this_half=4)
    assert award.attempts == 0 and award.bonus is False


def test_player_control_foul_never_bonus_fts(eng):
    # Rule 8-2.1/8-2.2 exception: player-/team-control fouls earn no bonus FTs even in the double bonus
    for n in (8, 12):
        award = eng.free_throws_for_foul(FoulKind.PLAYER_CONTROL, team_fouls_this_half=n)
        assert award.attempts == 0 and award.bonus is False


def test_loose_ball_foul_earns_bonus(eng):
    # Rule 8-2.1: "including loose ball fouls"
    award = eng.free_throws_for_foul(FoulKind.LOOSE_BALL, team_fouls_this_half=7)
    assert award.attempts == 1 and award.bonus is True


def test_shooting_fouls_ignore_bonus(eng):
    assert eng.free_throws_for_foul(FoulKind.SHOOTING, team_fouls_this_half=2).attempts == 2
    assert eng.free_throws_for_foul(FoulKind.SHOOTING, team_fouls_this_half=2, three_point_try=True).attempts == 3
    assert eng.free_throws_for_foul(FoulKind.SHOOTING, team_fouls_this_half=11, shot_made=True).attempts == 1


def test_team_fouls_reset_at_halftime_and_carry_into_ot(eng):
    # Rule 8-2 "in a half" + Rule 5-9.4 (extra period extends the second half)
    assert eng.foul_count_bucket(1) == 1
    assert eng.foul_count_bucket(2) == 2
    assert eng.foul_count_bucket(3) == 2
    assert eng.foul_count_bucket(4) == 2


def test_class_a_technical_counts_toward_team_fouls_class_b_does_not(eng):
    # Rule 8-2.3
    assert eng.counts_toward_team_fouls(FoulKind.CLASS_A_TECHNICAL)
    assert eng.counts_toward_team_fouls(FoulKind.PLAYER_CONTROL)       # PC fouls count in the total
    assert not eng.counts_toward_team_fouls(FoulKind.CLASS_B_TECHNICAL)
    assert not eng.counts_toward_team_fouls(FoulKind.ADMINISTRATIVE_TECHNICAL)


# ---- disqualification (Rule 4-12) -------------------------------------------------------------------

def test_five_fouls_disqualify(eng):
    assert not eng.is_disqualified(personal_and_class_a=4)
    assert eng.is_disqualified(personal_and_class_a=5)


def test_three_flagrant_1_disqualify(eng):
    assert eng.is_disqualified(personal_and_class_a=0, flagrant_1=3)
    assert not eng.is_disqualified(personal_and_class_a=0, flagrant_1=2)


def test_class_a_technical_counts_toward_dq(eng):
    assert eng.counts_toward_disqualification(FoulKind.CLASS_A_TECHNICAL)
    assert not eng.counts_toward_disqualification(FoulKind.CLASS_B_TECHNICAL)


# ---- shot clock (Rule 2-11) -------------------------------------------------------------------------

def test_thirty_second_clock(eng):
    assert eng.shot_clock_seconds == 30.0


def test_change_of_control_resets_to_30(eng):
    a = eng.shot_clock_for(ShotClockEvent.CHANGE_OF_TEAM_CONTROL_LIVE)
    assert a.reset is ShotClockReset.RESET_30 and a.seconds == 30.0


def test_offensive_rebound_resets_to_20(eng):
    # Rule 2-11.6.d.1 — the college offensive-rebound reset is 20, not the NBA's 14
    a = eng.shot_clock_for(ShotClockEvent.OFFENSIVE_REBOUND_FRONTCOURT)
    assert a.reset is ShotClockReset.RESET_20 and a.seconds == 20.0


def test_defensive_foul_frontcourt_is_20_or_remaining(eng):
    # Rule 2-11.6.c.1: whichever is greater
    assert eng.shot_clock_for(ShotClockEvent.DEFENSIVE_FOUL_FRONTCOURT_THROW_IN, remaining=7.0).seconds == 20.0
    assert eng.shot_clock_for(ShotClockEvent.DEFENSIVE_FOUL_FRONTCOURT_THROW_IN, remaining=26.0).seconds == 26.0
    with pytest.raises(ValueError):
        eng.shot_clock_for(ShotClockEvent.DEFENSIVE_FOUL_FRONTCOURT_THROW_IN)


def test_defense_out_of_bounds_no_reset(eng):
    # Rule 2-11.6.a.1
    a = eng.shot_clock_for(ShotClockEvent.DEFENSE_OUT_OF_BOUNDS, remaining=11.0)
    assert a.reset is ShotClockReset.NO_RESET and a.seconds == 11.0


def test_defensive_foul_backcourt_resets_30(eng):
    # Rule 2-11.6.b.5
    assert eng.shot_clock_for(ShotClockEvent.DEFENSIVE_FOUL_BALL_IN_BACKCOURT).seconds == 30.0


def test_every_reset_event_is_classified(eng):
    for ev in ShotClockEvent:
        a = eng.shot_clock_for(ev, remaining=12.0)
        assert a.reset in ShotClockReset


def test_shot_clock_off_under_30_and_reactivation_at_20(eng):
    # Rule 2-11.2 / 2-11.8
    assert not eng.shot_clock_on(game_clock_seconds=25.0)
    assert eng.shot_clock_on(game_clock_seconds=31.0)
    a = eng.shot_clock_for(ShotClockEvent.OFFENSIVE_REBOUND_FRONTCOURT, game_clock_seconds=25.0)
    assert a.seconds == 20.0                                    # reactivated for a d-class reset
    b = eng.shot_clock_for(ShotClockEvent.CHANGE_OF_TEAM_CONTROL_LIVE, game_clock_seconds=25.0)
    assert b.seconds is None                                    # stays off


# ---- backcourt (Rule 9-10 + NCAA 2026-05-08) --------------------------------------------------------

def test_backcourt_violation_called_at_19_in_2026_27(eng):
    # NEW 2026-27 administration: violation when the shot clock reaches 19, not 20
    assert eng.backcourt_violation_at() == 19.0
    assert eng.is_backcourt_violation(shot_clock_reading=19.0, ball_in_backcourt=True)
    assert not eng.is_backcourt_violation(shot_clock_reading=20.0, ball_in_backcourt=True)
    assert not eng.is_backcourt_violation(shot_clock_reading=19.0, ball_in_backcourt=False)


def test_backcourt_count_reset_exceptions(eng):
    # Rule 9-10: no reset when the defense causes the ball OOB, offense retains after held ball, or a
    # technical is assessed against the offense; always reset on an offense-charged timeout
    assert not eng.backcourt_count_resets_on("defense_causes_out_of_bounds")
    assert not eng.backcourt_count_resets_on("offense_retains_after_held_ball")
    assert not eng.backcourt_count_resets_on("technical_on_offense")
    assert eng.backcourt_count_resets_on("injury")
    assert eng.backcourt_count_resets_on("defense_causes_out_of_bounds", offense_charged_timeout=True)


# ---- timeouts and media timeouts (Rule 5-14) --------------------------------------------------------

def test_timeout_allocation_media_format(eng):
    t = eng.timeout_allocation(media_format=True)
    assert t["short_30s"] == 3 and t["long_60s"] == 1            # Rule 5-14.10.a/b
    assert t["short_30s_second_half_carryover_max"] == 2         # Rule 5-14.10.a.1
    assert t["extra_period_additional_30s"] == 1                 # Rule 5-14.10.f


def test_timeout_allocation_non_media(eng):
    t = eng.timeout_allocation(media_format=False)
    assert t["full_75s"] == 4 and t["short_30s"] == 2            # Rule 5-14.8


def test_media_timeout_marks(eng):
    assert eng.media_timeout_marks("three_per_half") == [15, 10, 5]     # Rule 5-14.10.c
    assert eng.media_timeout_marks("four_per_half") == [16, 12, 8, 4]


def test_consecutive_media_timeouts_require_clock_run(eng):
    # NEW 2026-27 administration (NCAA 2026-05-08)
    assert not eng.media_timeout_allowed(previous_stoppage_was_media_timeout=True, clock_ran_since_previous=False)
    assert eng.media_timeout_allowed(previous_stoppage_was_media_timeout=True, clock_ran_since_previous=True)
    assert eng.media_timeout_allowed(previous_stoppage_was_media_timeout=False, clock_ran_since_previous=False)


# ---- challenges (Rule 11-4) -------------------------------------------------------------------------

def test_one_challenge_plus_one_on_success(eng):
    assert eng.challenges_remaining(used=0, overturned=0) == 1
    assert eng.challenges_remaining(used=1, overturned=0) == 0
    assert eng.challenges_remaining(used=1, overturned=1) == 1    # overturn earns the second (final) one
    assert eng.challenges_remaining(used=2, overturned=2) == 0    # never more than two total


def test_challenge_requires_timeout(eng):
    assert not eng.can_challenge(used=0, overturned=0, timeouts_remaining=0,
                                 call="out_of_bounds", period=1, game_clock_seconds=600)
    assert eng.can_challenge(used=0, overturned=0, timeouts_remaining=1,
                             call="out_of_bounds", period=1, game_clock_seconds=600)


def test_challenge_windows(eng):
    # OOB: whole game, including the last 2:00 and OT (Rule 11-4.1.a)
    assert eng.can_challenge(used=0, overturned=0, timeouts_remaining=1,
                             call="out_of_bounds", period=3, game_clock_seconds=30)
    # goaltending / restricted area: only until the last 2:00 of regulation (Rule 11-4.1.b/c)
    assert eng.can_challenge(used=0, overturned=0, timeouts_remaining=1,
                             call="basket_interference_goaltending", period=2, game_clock_seconds=121)
    assert not eng.can_challenge(used=0, overturned=0, timeouts_remaining=1,
                                 call="basket_interference_goaltending", period=2, game_clock_seconds=120)
    assert not eng.can_challenge(used=0, overturned=0, timeouts_remaining=1,
                                 call="restricted_area_secondary_defender", period=3, game_clock_seconds=240)
    # non-reviewable calls are never challengeable
    assert not eng.can_challenge(used=0, overturned=0, timeouts_remaining=1,
                                 call="travel", period=1, game_clock_seconds=600)


# ---- substitutions (Rule 3-6) -----------------------------------------------------------------------

def test_substitution_rules_present(eng):
    s = eng.config["substitutions"]
    assert s["window"] == "dead_ball_clock_stopped"
    assert s["not_after_timeout_warning_horn"] is True
    assert s["made_fg_last_seconds_restriction"] == 59.9
    assert s["reentry_requires_clock_start"] is True
