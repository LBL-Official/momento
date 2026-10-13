"""Source plugins. Importing a module registers its classes in base.REGISTRY by TYPE."""
from . import espn, feeds, nba, social  # noqa: F401
from .base import REGISTRY, Ctx, Source  # noqa: F401
