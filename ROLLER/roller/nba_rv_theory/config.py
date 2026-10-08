"""Configuration with conservative research defaults. Every value exists for a stated reason
(documented inline). Values are NOT optimized; they are starting points for prospective study."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Optional


@dataclass
class ModelConfig:
    # Pregame-distribution shape priors (UNDER-CALIBRATED defaults, see docs). Historical NBA margin
    # sd around the closing spread is ~12-13.5 points; totals sd ~18-21 points.
    sigma_margin_full: float = 13.0
    sigma_total_full: float = 20.0
    # V2 calibrated form: sigma = sigma_full * f ** time_exponent, late-game |margin| multipliers (f <= q4_late_f_max).
    # Loaded from calibration_file (research/nba_rv_theory/calibration/CALIBRATION_V2.json) when set; V1 defaults otherwise.
    calibration_file: str = ""
    calibration_version: str = "UNCALIBRATED_PRIOR_DEFAULTS"
    calibration_hash: str = ""
    margin_time_exponent: float = 0.5
    total_time_exponent: float = 0.5
    q4_late_f_max: float = 0.0833
    q4_late_margin_multipliers: dict = field(default_factory=dict)   # {"0-3": 1.47, "4-7": 1.07, ...}
    log_ablations: bool = True
    sigma_margin_floor: float = 1.5          # late-game discreteness floor (points)
    sigma_total_floor: float = 2.0
    prior_mu_margin_sd: float = 1.5          # uncertainty of a sportsbook closing spread (points)
    prior_mu_total_sd: float = 2.5
    default_total: float = 226.0             # used only when NO total information exists (flagged)
    regulation_seconds: int = 2880
    overtime_period_seconds: int = 300
    # Market-ladder fit
    ladder_min_points: int = 3               # below this, sigma comes from the state prior only
    ladder_p_min: float = 0.03               # ignore quotes implying p outside [p_min, 1-p_min]
    ladder_max_spread_cents: int = 12        # ignore quotes wider than this (uninformative)
    ladder_half_spread_floor: float = 0.01   # weight floor so a 1c-wide quote is not infinitely trusted
    sigma_market_weight: float = 0.5         # blend of ladder-implied sigma vs state-prior sigma
    sigma_rel_uncertainty: float = 0.15      # relative sd of sigma used in the logit variance
    model_logit_noise: float = 0.10          # irreducible misspecification sd in logit units
    confidence_z: float = 2.326              # one-sided 99% bound (the original "99% bounds" idea)
    refresh_ms: int = 250                    # slow-path recompute throttle on non-target book changes
    stale_fair_ms: int = 2000                # fair values older than this block entries (MODEL_UNCERTAIN)
    max_fair_sd_logit: float = 1.2           # entries blocked when the fair logit sd exceeds this
    exclude_same_abs_strike: bool = True     # spread targets: also drop the other team's same |K| strike
    min_nontarget_points: int = 3            # an RV claim needs cross-contract information, not just the prior
    warm_snapshot_fraction: float = 0.9      # warm when >= this fraction of a game's books have a snapshot ...
    warm_seconds: float = 10.0               # ... OR the subscription has been live this long (empty books never get a snapshot)
    fair_log_interval_ms: int = 1000         # fair snapshots are logged at most this often per game
    structural_excludes_external_same_family: bool = True


@dataclass
class SignalConfig:
    z_entry: float = 2.0            # |z| to open an episode (conservative; hysteresis below)
    z_exit: float = 0.75            # |z| at which a dislocation is considered converged
    z_reset: float = 1.0            # a new episode needs |z| to have dropped below this first
    min_episode_gap_ms: int = 2000  # and at least this much time since the last episode ended
    taker_slippage_cents: float = 1.0
    adverse_selection_cents: float = 1.0
    min_safe_edge_cents: float = 0.5
    max_market_spread_cents: int = 10  # a target quote wider than this is not executable enough


@dataclass
class ExecutionConfig:
    latencies_ms: tuple = (0, 50, 100, 150, 250, 500, 1000)
    position_scenarios_ms: tuple = (0, 100)    # scenarios that carry positions/exits/P&L
    primary_latency_ms: int = 100
    order_qty: int = 10                        # fixed research notional (contracts)
    max_slippage_cents: int = 2                # taker limit = decision ask + this
    maker_enabled: bool = True
    max_hold_seconds: int = 600
    invalidation_fair_move_cents: float = 3.0  # fair moved against by this much and residual gone
    book_history_ms: int = 2000                # ring buffer horizon for arrival-time book lookups


@dataclass
class RiskConfig:
    max_open_positions_per_game: int = 2
    max_open_positions_total: int = 8
    max_active_episodes_total: int = 24
    max_direction_contracts_per_game: int = 20   # |net contracts| per (game, variable, direction)
    max_notional_cents_total: int = 50_000       # 500 USD of premium in shadow
    one_position_per_market_side: bool = True


@dataclass
class FreshnessConfig:
    external_max_age_ms: int = 180_000      # BetOnline poll cadence is 60 s; 3 misses = stale
    external_required_for_entry: bool = False  # BetOnline is a prior source; absence degrades, not blocks
    kalshi_max_age_ms: int = 15_000         # no WS traffic for the game's markets (pings are ~10 s)
    game_state_max_age_ms: int = 20_000     # ESPN scoreboard cadence 5 s live
    game_state_required_live: bool = True
    counterfactual_horizons_ms: tuple = (10, 50, 100, 250, 500, 1000, 2000, 5000, 10_000, 30_000, 60_000, 300_000)


@dataclass
class FeedConfig:
    kalshi_ws_url: str = "wss://external-api-ws.kalshi.com/trade-api/ws/v2"
    kalshi_rest_url: str = "https://external-api.kalshi.com/trade-api/v2"
    kalshi_series: tuple = ("KXNBAGAME", "KXNBASPREAD", "KXNBATOTAL")
    kalshi_discovery_interval_s: int = 120
    kalshi_rest_min_interval_s: float = 0.6   # <= 2 req/s, the public cap shared with other collectors
    espn_live_interval_s: float = 5.0
    espn_pregame_interval_s: float = 60.0
    betonline_enabled: bool = True
    betonline_league_keys: tuple = ("NBA", "Preseason")   # public offering API league keys (verified 2026-10-08)
    # poll interval (seconds) by time to tip; the floor is a courtesy to the public source
    betonline_cadence: dict = field(default_factory=lambda: {"far": 60.0, "near": 30.0, "close": 10.0, "imminent": 5.0,
                                                             "posttip": 10.0, "posttip_late": 60.0})
    betonline_min_interval_s: float = 5.0
    betonline_stale_after_s: float = 900.0
    betonline_event_refresh_s: float = 120.0
    game_lookahead_hours: float = 30.0
    game_retention_hours_after_final: float = 2.0


@dataclass
class Config:
    bot_id: str = "nba-rv-theory-001"
    mode: str = "SHADOW"
    live_execution: bool = False
    state_dir: str = "/var/lib/momento/nba-rv-theory"
    store_root: str = "/var/lib/momento/nba-rv-theory/store"
    secret_file: str = ""
    status_interval_s: float = 5.0
    tick_interval_ms: int = 250
    model: ModelConfig = field(default_factory=ModelConfig)
    signal: SignalConfig = field(default_factory=SignalConfig)
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    freshness: FreshnessConfig = field(default_factory=FreshnessConfig)
    feeds: FeedConfig = field(default_factory=FeedConfig)

    def to_dict(self) -> dict:
        return asdict(self)

    def engine_fingerprint(self) -> str:
        import hashlib
        payload = json.dumps({k: v for k, v in self.to_dict().items() if k in ("model", "signal", "execution", "risk", "freshness")}, sort_keys=True, default=list)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _apply(obj, data: dict) -> None:
    for f in fields(obj):
        if f.name not in data:
            continue
        v = data[f.name]
        cur = getattr(obj, f.name)
        if hasattr(cur, "__dataclass_fields__") and isinstance(v, dict):
            _apply(cur, v)
        elif isinstance(cur, tuple):
            setattr(obj, f.name, tuple(v))
        else:
            setattr(obj, f.name, type(cur)(v) if cur is not None and not isinstance(cur, bool) else v)


def apply_calibration(cfg: Config, path: str) -> dict:
    """Load a CALIBRATION_V2.json produced by research/nba_rv_theory/calibration/calibrate_sigma.py."""
    cal = json.loads(Path(path).read_text())
    m = cfg.model
    m.calibration_file = path
    m.calibration_version = str(cal.get("calibration_version") or "UNKNOWN")
    m.calibration_hash = str(cal.get("calibration_hash") or "")
    m.sigma_margin_full = float(cal["sigma_margin_full"])
    m.margin_time_exponent = float(cal["margin_time_exponent"])
    m.sigma_total_full = float(cal["sigma_total_full"])
    m.total_time_exponent = float(cal["total_time_exponent"])
    m.q4_late_f_max = float(cal.get("q4_late_f_max", 0.0833))
    m.q4_late_margin_multipliers = {str(k): float(v) for k, v in (cal.get("q4_late_margin_multipliers") or {}).items()}
    return cal


def load_config(path: Optional[str] = None) -> Config:
    cfg = Config()
    p = path or os.environ.get("NBA_RV_CONFIG")
    if p and Path(p).is_file():
        _apply(cfg, json.loads(Path(p).read_text()))
    if cfg.model.calibration_file and Path(cfg.model.calibration_file).is_file():
        apply_calibration(cfg, cfg.model.calibration_file)
    elif cfg.model.calibration_file:
        raise FileNotFoundError(f"calibration file missing: {cfg.model.calibration_file}")
    if os.environ.get("NBA_RV_STATE_DIR"):
        cfg.state_dir = os.environ["NBA_RV_STATE_DIR"]
        if not (p and "store_root" in (json.loads(Path(p).read_text()) if Path(p).is_file() else {})):
            cfg.store_root = str(Path(cfg.state_dir) / "store")
    if os.environ.get("MOMENTO_KALSHI_SECRET_FILE"):
        cfg.secret_file = os.environ["MOMENTO_KALSHI_SECRET_FILE"]
    # The mode is not configurable upward: anything other than SHADOW is refused at import of safety.
    cfg.mode = "SHADOW"
    cfg.live_execution = False
    return cfg
