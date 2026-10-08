"""NBA RV Theory Bot (``nba-rv-theory-001``): same-game relative-value research bot.

SHADOW ONLY. ``LIVE_EXECUTION`` is a module constant, not a setting. Nothing in this package
imports an order-creation path; see ``roller.nba_rv_theory.safety`` for the enforced barriers.
"""

BOT_ID = "nba-rv-theory-001"
STRATEGY_FAMILY = "NBA_RV_THEORY"
MODE = "SHADOW"
LIVE_EXECUTION = False
ENGINE_VERSION = "nba-rv-theory-engine-0.2.0"
MODEL_VERSION_V1 = "NBA_RV_V1_NORMAL_LOO"
MODEL_VERSION_V2 = "NBA_RV_V2_CALIBRATED_SIGMA"
MODEL_VERSION = MODEL_VERSION_V1   # resolved at runtime by config.model.calibration_file (see model.active_model_version)
SERVICE_NAME = "momento-nba-rv-theory"
