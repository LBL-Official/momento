"""Frozen parameters for ``TENNIS_FIRST80_85_65_V1``.

Every constant in ``FROZEN_BLOCK`` is part of ``PREREGISTRATION.md`` and is hashed into ``FREEZE.sha256``.
A change to any of them is a NEW strategy version with a NEW prospective sample (never an edit).

Units
-----
* prices are integer ``e4`` (USD x 10 000; one cent = 100) exactly as the archive replay emits them;
* quantities are integer ``h`` (hundredths of a contract; 1 contract = 100);
* time is integer nanoseconds of the collector's wall clock (``wall_ns``) unless a name says ``_ms`` / ``_s``;
* ``mid2`` is TWICE the midpoint in e4 (``best_bid + best_ask``) so no midpoint is ever rounded.
"""
from __future__ import annotations

import hashlib
import json

STUDY_VERSION = "TENNIS_FIRST80_85_65_V1"

# --------------------------------------------------------------------------------------------------
# units
# --------------------------------------------------------------------------------------------------
E4_PER_CENT = 100
H_PER_CONTRACT = 100
NS_PER_S = 1_000_000_000
NS_PER_MS = 1_000_000


def c2e4(cents: int | float) -> int:
    return int(round(cents * E4_PER_CENT))


# --------------------------------------------------------------------------------------------------
# FROZEN STRATEGY (cents; midpoint space for the barriers)
# --------------------------------------------------------------------------------------------------
ENTRY_REGION_C = 79          # first resting bid / region trigger (mid >= 79)
ENTRY_MAX_C = 80             # maximum price the strategy ever pays
TARGET_C = 85                # resting maker sell + structural target (mid >= 85)
STOP_C = 65                  # structural stop (mid <= 65); execution is a taker walk of the bid book
WIN_C = TARGET_C - ENTRY_MAX_C            # +5
LOSS_C = ENTRY_MAX_C - STOP_C             # 15
P_BE_GROSS = LOSS_C / (LOSS_C + WIN_C)    # 0.75
P0 = P_BE_GROSS

MID2_ARM = 2 * c2e4(ENTRY_REGION_C)       # 15 800  (mid >= 79.0)
MID2_80 = 2 * c2e4(ENTRY_MAX_C)           # 16 000  (mid >= 80.0)
MID2_TARGET = 2 * c2e4(TARGET_C)          # 17 000  (mid >= 85.0)
MID2_STOP = 2 * c2e4(STOP_C)              # 13 000  (mid <= 65.0)
ENTRY_E4_LOW = c2e4(ENTRY_REGION_C)       # 7 900
ENTRY_E4_MAX = c2e4(ENTRY_MAX_C)          # 8 000
TARGET_E4 = c2e4(TARGET_C)                # 8 500

# --------------------------------------------------------------------------------------------------
# CAPACITY (shadow orders are independent per size; sizes are contracts)
# --------------------------------------------------------------------------------------------------
PRIMARY_CONTRACTS = 1250                  # ~ $1,000 at 80c
CAPACITY_CONTRACTS = (250, 500, 750, 1000, 1250, 1500, 2000)

# --------------------------------------------------------------------------------------------------
# SHADOW EXECUTION MODEL (SHADOW_QUEUE_V1) -- operational assumptions, not strategy parameters
# --------------------------------------------------------------------------------------------------
SUBMIT_LATENCY_MS = 250                   # decision -> order live in the book
CANCEL_LATENCY_MS = 250                   # decision -> cancel effective (fills inside the window still count)
LATENCY_SENSITIVITY_MS = (0, 250, 1000, 2000)   # reported beside the primary (primary size / variant only)
ENTRY_TTL_S = 600                         # unfilled entry orders are cancelled this long after the trigger
RETRY_MIN_S = 1.0                         # minimum spacing of re-submits after a post-only rejection
STOP_RETRY_TIMEOUT_S = 300                # an unfilled stop remainder retries on each book change this long
QUEUE_VARIANTS = ("PESSIMISTIC", "PRO_RATA", "OPTIMISTIC")
PRIMARY_QUEUE_VARIANT = "PESSIMISTIC"     # queue ahead shrinks ONLY by prints at our price
TRADE_CREDIT_WINDOW_S = 2.0               # trade <-> book-delta explanation window (PRO_RATA / OPTIMISTIC)

# --------------------------------------------------------------------------------------------------
# LIVE STATE (Kalshi `/live_data/batch`) -- the in-play gate
# --------------------------------------------------------------------------------------------------
LIVE_POLL_S = 10.0                        # poll cadence for every registered, not-yet-final match
LIVE_BATCH_SIZE = 100
LIVE_STATE_MAX_AGE_S = 45.0               # a poll older than this at signal time = LIVE_STATE_STALE
STALE_FEED_S = 60.0                       # no WS_FRAME of any market for this long = feed gap (STALE_BOOK)

# --------------------------------------------------------------------------------------------------
# PERIODIC REST ORDER-BOOK SNAPSHOTS (recorded by the agent on its own tape; the collector snapshots only on (re)subscribe)
# They are independent recovery points and a RECONCILIATION check on the replayed book (never an input to a fill).
# --------------------------------------------------------------------------------------------------
REST_SNAPSHOT_LIVE_S = 600.0              # per ticker while the live feed says LIVE / INTERRUPT
REST_SNAPSHOT_PRE_S = 3600.0              # per ticker before play
REST_SNAPSHOT_MAX_PER_STEP = 20           # request cap per agent step (rate-limit friendly)
RECONCILE_QUIET_S = 0.5                   # a mismatch is declared only if the book did not change within +/- this of the request

# --------------------------------------------------------------------------------------------------
# DISCOVERY / COLLECTION WINDOWS
# --------------------------------------------------------------------------------------------------
DISCOVERY_INTERVAL_S = 120.0
SUBSCRIBE_AFTER_FINISH_MIN = 20.0         # keep recording this long after the live feed says finished
SUBSCRIBE_MAX_H = 46.0                    # hard cap on one match's window (the collector ignores registry files older than 2 days)
SUBSCRIBE_EXTEND_H = 2.0

# --------------------------------------------------------------------------------------------------
# UNIVERSE: singles match-winner series. Two YES markets per event, mutually exclusive.
# value = (tour_group, gender)
# --------------------------------------------------------------------------------------------------
SERIES = {
    "KXATPMATCH": ("ATP_TOUR", "M"),
    "KXWTAMATCH": ("WTA_TOUR", "W"),
    "KXATPCHALLENGERMATCH": ("ATP_CHALLENGER", "M"),
    "KXWTACHALLENGERMATCH": ("WTA_CHALLENGER", "W"),
    "KXCHALLENGERMATCH": ("ATP_CHALLENGER", "M"),
    "KXITFMATCH": ("ITF_M", "M"),
    "KXITFWMATCH": ("ITF_W", "W"),
    "KXDAVISCUPMATCH": ("TEAM_EVENT", "?"),
    "KXUNITEDCUPMATCH": ("TEAM_EVENT", "?"),
    "KXLAVERCUPMATCH": ("TEAM_EVENT", "?"),
    "KXSIXKINGSMATCH": ("EXHIBITION", "M"),
    "KXSIXKINGSSLAMMATCH": ("EXHIBITION", "M"),
}

# --------------------------------------------------------------------------------------------------
# FEES (Kalshi sports fee schedule; fee_type and multiplier are READ per series at discovery time)
#   quadratic                    taker 0.07 * M * C * P * (1-P)   maker 0
#   quadratic_with_maker_fees    taker 0.07 * M * C * P * (1-P)   maker 0.0175 * M * C * P * (1-P)
# anything else -> FEE_UNVERIFIED (no net P&L is produced for that row)
# --------------------------------------------------------------------------------------------------
TAKER_COEF = (7, 100)
MAKER_COEF_WITH_MAKER_FEES = (7, 400)
FEE_ROUND_MICRO_USD = 1                   # trade fee rounded UP to $0.000001 per fill (fees.rs semantics)

# --------------------------------------------------------------------------------------------------
# STATISTICS
# --------------------------------------------------------------------------------------------------
CHECKPOINTS = (25, 50, 100, 200)          # filled-trade counts at which a descriptive report is frozen
CI_LEVELS = (0.90, 0.95)
BOOTSTRAP_SEED = 20261006
BOOTSTRAP_DRAWS = 5000

# diagnostic ladders (descriptive; never select anything)
MAE_LEVELS_C = (79, 78, 77, 75, 70, 67, 65)
STOP_SENSITIVITY_C = (65, 64, 63, 62, 61, 60)
SPEED_BUCKETS_S = (1, 5, 15, 30, 60, 120, 300, 600, 1200, 1800)
FILL_FRACTIONS = (0.25, 0.50, 0.75, 1.00)
MICRO_PRE_S = 60
MICRO_POST_S = 120
MICRO_LEVELS_C = (79, 80, 81, 82, 83, 84, 85)

TIERS = (
    "GRAND_SLAM", "ATP_1000", "ATP_500", "ATP_250", "ATP_CHALLENGER", "ATP_OTHER",
    "WTA_1000", "WTA_500", "WTA_250", "WTA_125", "WTA_OTHER", "ITF", "OTHER_UNKNOWN",
)

FROZEN_BLOCK = {
    "STUDY_VERSION": STUDY_VERSION,
    "ENTRY_REGION_C": ENTRY_REGION_C, "ENTRY_MAX_C": ENTRY_MAX_C, "TARGET_C": TARGET_C, "STOP_C": STOP_C,
    "PRIMARY_CONTRACTS": PRIMARY_CONTRACTS, "CAPACITY_CONTRACTS": list(CAPACITY_CONTRACTS),
    "SUBMIT_LATENCY_MS": SUBMIT_LATENCY_MS, "CANCEL_LATENCY_MS": CANCEL_LATENCY_MS,
    "LATENCY_SENSITIVITY_MS": list(LATENCY_SENSITIVITY_MS),
    "ENTRY_TTL_S": ENTRY_TTL_S, "RETRY_MIN_S": RETRY_MIN_S, "STOP_RETRY_TIMEOUT_S": STOP_RETRY_TIMEOUT_S,
    "QUEUE_VARIANTS": list(QUEUE_VARIANTS), "PRIMARY_QUEUE_VARIANT": PRIMARY_QUEUE_VARIANT,
    "TRADE_CREDIT_WINDOW_S": TRADE_CREDIT_WINDOW_S,
    "LIVE_POLL_S": LIVE_POLL_S, "LIVE_STATE_MAX_AGE_S": LIVE_STATE_MAX_AGE_S, "STALE_FEED_S": STALE_FEED_S,
    "SERIES": {k: list(v) for k, v in sorted(SERIES.items())},
    "TAKER_COEF": list(TAKER_COEF), "MAKER_COEF_WITH_MAKER_FEES": list(MAKER_COEF_WITH_MAKER_FEES),
    "CHECKPOINTS": list(CHECKPOINTS), "BOOTSTRAP_SEED": BOOTSTRAP_SEED, "BOOTSTRAP_DRAWS": BOOTSTRAP_DRAWS,
    "MICRO_PRE_S": MICRO_PRE_S, "MICRO_POST_S": MICRO_POST_S,
    "REST_SNAPSHOT_LIVE_S": REST_SNAPSHOT_LIVE_S, "REST_SNAPSHOT_PRE_S": REST_SNAPSHOT_PRE_S,
    "RECONCILE_QUIET_S": RECONCILE_QUIET_S,
}


def frozen_hash() -> str:
    return hashlib.sha256(json.dumps(FROZEN_BLOCK, sort_keys=True).encode()).hexdigest()
