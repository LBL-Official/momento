"""Arrow schemas for the shadow research tables (schemas/shadow_v1.md).

Registered into ``tables.TABLES`` at import so ``parquet_io.write_parquet(path, table, name)``,
``verify_parquet`` and ``tables.sort_table`` work for them exactly as for the replay tables. The
tables are Tier 2 (derived, regenerable) and are RESEARCH ONLY: a virtual maker intent is a record,
never an order. Integers only: prices are ``*_e4`` (USD x 10 000), quantities ``*_h`` (hundredths of
a contract), times integer nanoseconds (``*_wall_ns``) or milliseconds (``*_ms``), money centicents.
"""

from __future__ import annotations

from momento_archive import tables as TB

SHADOW_ALGO_VERSION = "shadow-v1.0.0"
SHADOW_SUBDIR = "derived/v1/shadow"

# One row per (threshold, definition) first-touch (``row_kind = FIRST_TOUCH``, the latch row) plus, when the
# ESPN state could not verify an earlier qualifying observation, the first such observation
# (``row_kind = UNVERIFIED_CANDIDATE``, never consumes the latch).
FIRST_TOUCH_EVENTS = TB.TableDef(
    "first_touch_events",
    TB._cols(
        "game_key:s ticker:s threshold:i4 definition:s row_kind:s consumed_latch:b state_verified:b obs_kind:s "
        "touch_rec_idx:i8 wall_ns:i8 book_wall_ns:i8 mono_ns:i8 incarnation:s conn_gen:i4 gen:i4 trust:s "
        "espn_status_state:s? espn_status_name:s? sports_state_age_ms:i8? sports_state_recv_wall_ns:i8? "
        "period:i4? clock_ms:i8? home_score:i4? away_score:i4? lane:s? in_lane:b? "
        "best_bid_e4:i4? bid_qty_h:i8? best_ask_e4:i4? ask_qty_h:i8? mid2_e4:i4? spread_e4:i4? "
        "depth_bid_3_qty_h:i8 depth_bid_5_qty_h:i8 depth_ask_3_qty_h:i8 depth_ask_5_qty_h:i8 "
        "touch_on_ask_side:b? last_trade_price_e4:i4? last_trade_age_ms:i8? "
        "first_touch_certainty:s cert_no_pregame_book:b cert_gap_before_touch:b cert_earlier_unverified:b "
        "ingame_start_wall_ns:i8?"),
    ("threshold", "definition", "touch_rec_idx", "ticker", "row_kind", "wall_ns"),
)

# One row per (first-touch row, latency): a VIRTUAL buy-YES limit at the threshold price. Never an order.
VIRTUAL_MAKER = TB.TableDef(
    "virtual_maker",
    TB._cols(
        "game_key:s ticker:s threshold:i4 definition:s lane:s? touch_rec_idx:i8 touch_wall_ns:i8 latency_ms:i4 "
        "order_price_e4:i4 order_size_h:i8 queue_position_exact:b "
        "placed_wall_ns:i8 placed_rec_idx:i8 state_trust:s? state_age_ms:i8? place_best_bid_e4:i4? "
        "place_best_ask_e4:i4? place_bid_qty_h:i8? queue_ahead_h:i8? "
        "fill_class:s undetermined_reason:s? class_before_gap:s? "
        "end_reason:s? end_wall_ns:i8? life_ms:i8? "
        "fill_qty_conservative_h:i8? fill_wall_ns_conservative:i8? fill_qty_central_h:i8? "
        "fill_wall_ns_central:i8? fill_qty_optimistic_h:i8? fill_wall_ns_optimistic:i8? "
        "certain_fill_wall_ns:i8? ms_to_possibly_fillable:i8? ms_to_definitely_fillable:i8? "
        "n_prints_below:i4 qty_prints_below_h:i8 n_prints_at:i4 qty_prints_at_h:i8 reductions_at_t_h:i8 "
        "unexplained_reductions_h:i8 n_unknown_trades:i4 n_block_trades_excluded:i4 ordering_ambiguous:b "
        "ran_away:b? min_bid_after_touch_e4:i4? max_bid_in_life_e4:i4? "
        "settle_result:s? fee_nominal_cc:i8? pnl_nominal_cc:i8? pnl_conservative_cc:i8? pnl_central_cc:i8? "
        "pnl_optimistic_cc:i8?"),
    ("threshold", "definition", "touch_rec_idx", "ticker", "latency_ms"),
)

LATENCY_COUNTERFACTUALS = TB.TableDef(
    "latency_counterfactuals",
    TB._cols(
        "game_key:s ticker:s threshold:i4 definition:s touch_rec_idx:i8 touch_wall_ns:i8 latency_ms:i4 "
        "state_label:s query_wall_ns:i8 state_rec_idx:i8? state_age_ms:i8? state_trust:s? state_gen:i4? "
        "best_bid_e4:i4? bid_qty_h:i8? best_ask_e4:i4? ask_qty_h:i8? mid2_e4:i4? spread_e4:i4? "
        "entry_ask_e4:i4? tick_e4:i4? maker_price_e4:i4? ask_delta_e4:i4? bid_delta_e4:i4? "
        "ask_le_threshold:b?"),
    ("threshold", "definition", "touch_rec_idx", "ticker", "latency_ms"),
)

WICK_SUPPORT = TB.TableDef(
    "wick_support",
    TB._cols(
        "game_key:s ticker:s period_end_ts:i8 open_bid_e4:i4? low_bid_e4:i4 low_wall_ns:i8 low_rec_idx:i8 "
        "low_bid_qty_h:i8 depth_bid_3_qty_h:i8 depth_bid_5_qty_h:i8 dwell_ms:i8 dwell_end_reason:s "
        "opp_ticker:s? opp_best_ask_e4:i4? opp_ask_qty_h:i8? opp_state_age_ms:i8? opp_trust:s? "
        "wick_depth_e4:i4? recovery_ms:i8? recovered:b n_events:i4 n_untrusted_events:i4 "
        "candle_yes_bid_low_e4:i4? low_matches_candle:b?"),
    ("ticker", "period_end_ts"),
)

SHADOW_TABLES = (FIRST_TOUCH_EVENTS, VIRTUAL_MAKER, LATENCY_COUNTERFACTUALS, WICK_SUPPORT)
SHADOW_TABLE_NAMES = tuple(t.name for t in SHADOW_TABLES)

for _t in SHADOW_TABLES:
    TB.TABLES[_t.name] = _t
