"""NCAA men's basketball rules engine, versioned by season.

Load with :func:`ncaab.rules.load` — e.g. ``engine = load("2026-27")``. Every season is a YAML file under
``ncaab/rules/seasons/`` built from the official NCAA Men's Basketball Rules Book for that season, with the
citation carried on every rule group. There is NO NBA quarter/bonus/clock logic anywhere in this package.
"""

from .engine import RulesEngine, load, available_seasons  # noqa: F401
from .model import (  # noqa: F401
    BonusState,
    FoulKind,
    FreeThrowAward,
    PeriodKind,
    PeriodStart,
    ShotClockEvent,
    ShotClockAction,
    ShotClockReset,
)
