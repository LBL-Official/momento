"""Shadow risk engine. Correlated claims in one game are NOT independent bets: exposure is tracked
per (game, variable, direction) where direction is the sign of the position's payoff in M or T."""

from __future__ import annotations

from roller.nba_rv_theory.config import RiskConfig

R_GAME_POSITIONS = "RISK_MAX_POSITIONS_PER_GAME"
R_TOTAL_POSITIONS = "RISK_MAX_POSITIONS_TOTAL"
R_EPISODES = "RISK_MAX_ACTIVE_EPISODES"
R_DIRECTION = "RISK_DIRECTION_EXPOSURE"
R_NOTIONAL = "RISK_NOTIONAL"
R_DUPLICATE = "RISK_DUPLICATE_SIGNAL"


def direction_of(spec, side: str) -> int:
    """+1 when the position's payoff increases with the variable (home margin / total)."""
    o = spec.orientation
    return o if side == "YES" else -o


def check(cfg: RiskConfig, game_positions: list, all_positions: list, active_episodes: int, spec, side: str,
          qty: int, price_c: float) -> list[str]:
    reasons = []
    if len(game_positions) >= cfg.max_open_positions_per_game:
        reasons.append(R_GAME_POSITIONS)
    if len(all_positions) >= cfg.max_open_positions_total:
        reasons.append(R_TOTAL_POSITIONS)
    if active_episodes > cfg.max_active_episodes_total:
        reasons.append(R_EPISODES)
    if cfg.one_position_per_market_side and any(p.ticker == spec.ticker and p.side == side for p in game_positions):
        reasons.append(R_DUPLICATE)
    net = sum(direction_of(p.spec, p.side) * p.qty for p in game_positions if p.spec.variable == spec.variable)
    if abs(net + direction_of(spec, side) * qty) > cfg.max_direction_contracts_per_game:
        reasons.append(R_DIRECTION)
    notional = sum(p.qty * p.entry_price_c for p in all_positions) + qty * price_c
    if notional > cfg.max_notional_cents_total:
        reasons.append(R_NOTIONAL)
    return reasons
