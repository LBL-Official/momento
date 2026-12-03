"""Season-versioned NCAA men's basketball rules engine.

The engine interprets ``ncaab/rules/seasons/<season>.yaml`` (built from the official NCAA Men's Basketball
Rules Book for that season, citations inline). Rule *values* live in the YAML; this module holds only the
interpretation, so a new season is a new YAML file, not new code — unless the structure of a rule changes.

No NBA quarter/bonus/clock logic anywhere: periods are halves, the bonus is the college one-and-one/double
bonus per half, the shot clock is 30 s with the Rule 2-11.6 reset classes.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from .model import (
    BonusState,
    FoulKind,
    FreeThrowAward,
    PeriodKind,
    PeriodStart,
    ShotClockAction,
    ShotClockEvent,
    ShotClockReset,
)

SEASONS_DIR = Path(__file__).resolve().parent / "seasons"

_RESET_BY_CLASS = {
    "no_reset": ShotClockReset.NO_RESET,
    "reset_30": ShotClockReset.RESET_30,
    "reset_20_or_remaining": ShotClockReset.RESET_20_OR_REMAINING,
    "reset_20": ShotClockReset.RESET_20,
}

_TEAM_FOUL_KINDS_BY_NAME = {
    "personal_foul": {FoulKind.PERSONAL, FoulKind.SHOOTING, FoulKind.PLAYER_CONTROL, FoulKind.TEAM_CONTROL,
                      FoulKind.LOOSE_BALL, FoulKind.FLAGRANT_1, FoulKind.FLAGRANT_2},
    "class_a_technical": {FoulKind.CLASS_A_TECHNICAL},
}


def available_seasons() -> list[str]:
    return sorted(p.stem for p in SEASONS_DIR.glob("*.yaml"))


def load(season: str) -> "RulesEngine":
    path = SEASONS_DIR / f"{season}.yaml"
    if not path.exists():
        raise KeyError(f"no NCAA men's ruleset for season {season!r}; have {available_seasons()}")
    with open(path, "rb") as fh:
        return RulesEngine(yaml.safe_load(fh))


class RulesEngine:
    def __init__(self, config: dict):
        if config.get("ruleset") != "ncaa_mens":
            raise ValueError(f"not an NCAA men's ruleset: {config.get('ruleset')!r}")
        self.config = config
        self.season: str = config["season"]
        self._event_reset: dict[ShotClockEvent, ShotClockReset] = {}
        for cls, events in config["shot_clock"]["reset_classes"].items():
            for name in events:
                self._event_reset[ShotClockEvent(name)] = _RESET_BY_CLASS[cls]
        missing = [e for e in ShotClockEvent if e not in self._event_reset]
        if missing:
            raise ValueError(f"shot-clock events without a reset class in {self.season}: {missing}")
        self._team_foul_kinds: set[FoulKind] = set()
        for name in config["bonus"]["team_foul_components"]:
            self._team_foul_kinds |= _TEAM_FOUL_KINDS_BY_NAME[name]
        self._dq_kinds: set[FoulKind] = set()
        for name in config["fouls"]["dq_counts"]:
            self._dq_kinds |= _TEAM_FOUL_KINDS_BY_NAME[name]

    def _src(self, group: str) -> str:
        return f"{self.season} {'; '.join(self.config[group].get('sources', []))}"

    # ---- periods ------------------------------------------------------------------------------------

    def period_kind(self, period: int) -> PeriodKind:
        """1-based period number -> kind. Periods 1 and 2 are halves; 3+ are 5-minute extra periods."""
        n = int(self.config["periods"]["regulation_periods"])
        if period < 1:
            raise ValueError(f"period {period}")
        if period <= n:
            return PeriodKind.FIRST_HALF if period == 1 else PeriodKind.SECOND_HALF
        return PeriodKind.EXTRA

    def period_minutes(self, period: int) -> float:
        p = self.config["periods"]
        return float(p["period_minutes"] if self.period_kind(period) is not PeriodKind.EXTRA
                     else p["extra_period_minutes"])

    def period_start(self, period: int) -> PeriodStart:
        p = self.config["periods"]
        kind = self.period_kind(period)
        if kind is PeriodKind.FIRST_HALF:
            return PeriodStart(p["game_start"])
        if kind is PeriodKind.SECOND_HALF:
            return PeriodStart(p["second_half_start"])
        return PeriodStart(p["extra_period_start"])

    def intermission_minutes(self, before_period: int) -> float:
        p = self.config["periods"]
        if before_period <= 1:
            raise ValueError("no intermission before the first half")
        return float(p["halftime_minutes"] if before_period == 2 else p["extra_intermission_minutes"])

    def regulation_seconds(self) -> float:
        p = self.config["periods"]
        return p["regulation_periods"] * p["period_minutes"] * 60.0

    def clock_stops_after_made_fg(self, period: int, game_clock_seconds: float) -> bool:
        """Rule 5-11.9: the clock stops after a made FG in the last 59.9 s of the 2nd half / any extra period."""
        limit = float(self.config["periods"]["clock_stops_after_made_fg_last_seconds"])
        return self.period_kind(period) is not PeriodKind.FIRST_HALF and game_clock_seconds <= limit

    # ---- team fouls and the bonus -------------------------------------------------------------------

    def foul_count_bucket(self, period: int) -> int:
        """The team-foul accumulation bucket of a period (1 or 2): counts reset at halftime; extra periods
        extend the second half (Rule 5-9.4), so OT fouls accumulate in bucket 2."""
        return 1 if self.period_kind(period) is PeriodKind.FIRST_HALF else 2

    def counts_toward_team_fouls(self, kind: FoulKind) -> bool:
        return kind in self._team_foul_kinds

    def bonus_state(self, team_fouls_this_half: int) -> BonusState:
        b = self.config["bonus"]
        if team_fouls_this_half >= int(b["double_bonus_from_team_foul"]):
            return BonusState.DOUBLE
        if team_fouls_this_half >= int(b["one_and_one_from_team_foul"]):
            return BonusState.ONE_AND_ONE
        return BonusState.NONE

    def free_throws_for_foul(self, kind: FoulKind, *, team_fouls_this_half: int,
                             shot_made: bool = False, three_point_try: bool = False) -> FreeThrowAward:
        """Free throws for a single (non-technical, non-flagrant) foul given the fouling team's count
        AFTER this foul is charged. ``team_fouls_this_half`` includes this foul."""
        src = self._src("bonus")
        state = self.bonus_state(team_fouls_this_half)
        no_bonus = {FoulKind[k.upper()] for k in self.config["bonus"]["no_bonus_fts_for"]}
        if kind is FoulKind.SHOOTING:
            if shot_made:
                return FreeThrowAward(1, False, state, src)        # and-one
            return FreeThrowAward(3 if three_point_try else 2, False, state, src)
        if kind in (FoulKind.PERSONAL, FoulKind.LOOSE_BALL):
            if state is BonusState.DOUBLE:
                return FreeThrowAward(2, False, state, src)
            if state is BonusState.ONE_AND_ONE:
                return FreeThrowAward(1, True, state, src)          # front end; bonus FT only if made
            return FreeThrowAward(0, False, state, src)
        if kind in no_bonus:
            return FreeThrowAward(0, False, state, src)             # PC/TC foul: never bonus FTs (Rule 8-2)
        raise ValueError(f"free_throws_for_foul does not resolve {kind} (technicals/flagrants are fixed-FT)")

    # ---- disqualification ---------------------------------------------------------------------------

    def counts_toward_disqualification(self, kind: FoulKind) -> bool:
        return kind in self._dq_kinds

    def is_disqualified(self, *, personal_and_class_a: int, flagrant_1: int = 0) -> bool:
        f = self.config["fouls"]
        return (personal_and_class_a >= int(f["disqualification_at"])
                or flagrant_1 >= int(f["flagrant1_disqualification_at"]))

    # ---- shot clock ---------------------------------------------------------------------------------

    @property
    def shot_clock_seconds(self) -> float:
        return float(self.config["shot_clock"]["seconds"])

    def shot_clock_on(self, *, game_clock_seconds: float) -> bool:
        """Rule 2-11.2/2-11.8: the shot clock is off when the game clock shows less than a shot-clock period."""
        return game_clock_seconds >= self.shot_clock_seconds

    def shot_clock_for(self, event: ShotClockEvent, *, remaining: float | None = None,
                       game_clock_seconds: float | None = None) -> ShotClockAction:
        """Resolve a Rule 2-11.6 stoppage/transition class into the resulting shot-clock action."""
        src = self._src("shot_clock")
        reset = self._event_reset[event]
        if reset is ShotClockReset.NO_RESET:
            seconds = remaining
        elif reset is ShotClockReset.RESET_30:
            seconds = self.shot_clock_seconds
        elif reset is ShotClockReset.RESET_20_OR_REMAINING:
            if remaining is None:
                raise ValueError(f"{event} needs the remaining shot-clock time (Rule 2-11.6.c: 20 or remaining,"
                                 " whichever is greater)")
            seconds = max(20.0, float(remaining))
        else:
            seconds = 20.0
        # Rule 2-11.8: off under a shot-clock period of game clock, but d-class resets reactivate at 20.
        if game_clock_seconds is not None and not self.shot_clock_on(game_clock_seconds=game_clock_seconds):
            if reset is ShotClockReset.RESET_20 and self.config["shot_clock"]["reactivate_at_20_for_d_cases"] \
                    and game_clock_seconds > 20.0:
                return ShotClockAction(reset, 20.0, src + "; Rule 2-11.8")
            return ShotClockAction(reset, None, src + "; shot clock off (Rule 2-11.8)")
        return ShotClockAction(reset, seconds, src)

    # ---- backcourt ----------------------------------------------------------------------------------

    def backcourt_violation_at(self) -> float:
        """The shot-clock reading at which the 10-second backcourt violation is called when the count is
        administered by the shot clock. 2026-27: 19 (NCAA 2026-05-08), previously 20."""
        return float(self.config["backcourt"]["violation_shot_clock_reading"])

    def is_backcourt_violation(self, *, shot_clock_reading: float, ball_in_backcourt: bool) -> bool:
        return ball_in_backcourt and shot_clock_reading <= self.backcourt_violation_at()

    def backcourt_count_resets_on(self, stoppage: str, *, offense_charged_timeout: bool = False) -> bool:
        """Rule 9-10: the 10-second count resets on game-clock stoppages except the listed cases; a timeout
        charged to the offense always resets it."""
        b = self.config["backcourt"]
        if offense_charged_timeout:
            return bool(b["count_always_resets_on_offense_charged_timeout"])
        return stoppage not in set(b["count_resets_on_clock_stoppage_except"])

    # ---- timeouts and media timeouts ----------------------------------------------------------------

    def timeout_allocation(self, *, media_format: bool) -> dict:
        t = self.config["timeouts"]
        return dict(t["media" if media_format else "non_media"])

    def media_timeout_marks(self, fmt: str = "three_per_half") -> list[int]:
        return list(self.config["media_timeouts"]["mark_formats"][fmt])

    def media_timeout_allowed(self, *, previous_stoppage_was_media_timeout: bool,
                              clock_ran_since_previous: bool) -> bool:
        """2026-27 administration (NCAA 2026-05-08): when two media timeouts would otherwise occur
        consecutively, the game clock must run before the second is granted."""
        if not self.config["media_timeouts"]["consecutive_requires_clock_run"]:
            return True
        return (not previous_stoppage_was_media_timeout) or clock_ran_since_previous

    # ---- challenges ---------------------------------------------------------------------------------

    def challenges_remaining(self, *, used: int, overturned: int) -> int:
        c = self.config["challenges"]
        total = int(c["per_game"]) + min(int(overturned), int(c["additional_on_success"]))
        return max(0, total - int(used))

    def can_challenge(self, *, used: int, overturned: int, timeouts_remaining: int,
                      call: str, period: int, game_clock_seconds: float) -> bool:
        c = self.config["challenges"]
        if self.challenges_remaining(used=used, overturned=overturned) <= 0:
            return False
        if c["requires_timeout"] and timeouts_remaining <= 0:
            return False
        window = c["reviewable"].get(call)
        if window is None:
            return False
        if window == "whole_game":
            return True
        # until_last_2min_regulation: not reviewable by challenge inside the last 2:00 of the 2nd half or in OT
        if self.period_kind(period) is PeriodKind.EXTRA:
            return False
        if self.period_kind(period) is PeriodKind.SECOND_HALF and game_clock_seconds <= 120.0:
            return False
        return True
