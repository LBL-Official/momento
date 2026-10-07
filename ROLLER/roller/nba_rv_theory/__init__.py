"""NBA RV Theory Bot (``nba-rv-theory-001``): same-game relative-value research bot.

SHADOW ONLY. ``LIVE_EXECUTION`` is a module constant, not a setting. Nothing in this package
imports an order-creation path; see ``roller.nba_rv_theory.safety`` for the enforced barriers.
"""

BOT_ID = "nba-rv-theory-001"
STRATEGY_FAMILY = "NBA_RV_THEORY"
MODE = "SHADOW"
LIVE_EXECUTION = False
ENGINE_VERSION = "nba-rv-theory-engine-0.1.0"
MODEL_VERSION = "NBA_RV_V1_NORMAL_LOO"
SERVICE_NAME = "momento-nba-rv-theory"
