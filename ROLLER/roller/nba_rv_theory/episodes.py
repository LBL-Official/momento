"""Dislocation episodes with hysteresis. One persistent dislocation = one episode.

States: NORMAL -> CANDIDATE (|z| >= z_entry and safe edge > 0) -> ACTIVE (shadow entry taken) or
SUPPRESSED (gates/risk rejected; still tracked for research) -> CONVERGED | INVALIDATED | TIMEOUT |
SETTLED | LOCKED -> TERMINATED. A new episode for the same (ticker, side) requires |z| to have fallen
below ``z_reset`` since the last one ended and ``min_episode_gap_ms`` to have elapsed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from roller.nba_rv_theory.config import SignalConfig

NORMAL = "NORMAL"
CANDIDATE = "CANDIDATE"
ACTIVE = "ACTIVE"
SUPPRESSED = "SUPPRESSED"
CONVERGED = "CONVERGED"
INVALIDATED = "INVALIDATED"
TIMEOUT = "TIMEOUT"
SETTLED = "SETTLED"
LOCKED = "LOCKED"
TERMINAL = frozenset({CONVERGED, INVALIDATED, TIMEOUT, SETTLED, LOCKED})


@dataclass(slots=True)
class Episode:
    episode_id: str
    game_key: str
    ticker: str
    side: str
    signal_type: str
    state: str
    opened_wall_ns: int
    entry_z: float
    entry_rv_score: float
    entry_safe_edge_c: float
    entry_fair: float
    entry_market_mid: float
    max_abs_z: float
    ticks: int = 0
    last_z: float = 0.0
    closed_wall_ns: Optional[int] = None
    close_reason: Optional[str] = None
    entered: bool = False
    reject_reasons: tuple = ()


@dataclass(slots=True)
class Lane:
    """Per (ticker, side) episode lane."""
    armed: bool = True            # |z| has been below z_reset since the last episode
    last_closed_wall_ns: int = 0
    counter: int = 0
    current: Optional[Episode] = None


class EpisodeDetector:
    def __init__(self, cfg: SignalConfig) -> None:
        self.cfg = cfg
        self.lanes: dict[tuple[str, str], Lane] = {}

    def lane(self, ticker: str, side: str) -> Lane:
        key = (ticker, side)
        ln = self.lanes.get(key)
        if ln is None:
            ln = Lane()
            self.lanes[key] = ln
        return ln

    def observe(self, game_key: str, ticker: str, side: str, signal_type: str, z: float, rv_score: float,
                safe_edge_c: float, p_fair: float, mid: float, wall_ns: int) -> tuple[Optional[Episode], Optional[str]]:
        """Feed one evaluation. Returns (episode, transition) where transition is OPEN | CLOSE | None.
        ``z`` is signed; the lane's side is implied by the caller (YES for cheap, NO for rich)."""
        ln = self.lane(ticker, side)
        az = abs(z)
        ep = ln.current
        if ep is not None:
            ep.ticks += 1
            ep.last_z = z
            ep.max_abs_z = max(ep.max_abs_z, az)
            if az <= self.cfg.z_exit or z * ep.entry_z < 0:
                ep.state = CONVERGED
                ep.close_reason = "RESIDUAL_CONVERGED"
                ep.closed_wall_ns = wall_ns
                ln.current = None
                ln.last_closed_wall_ns = wall_ns
                ln.armed = az < self.cfg.z_reset
                return ep, "CLOSE"
            return ep, None
        if not ln.armed:
            if az < self.cfg.z_reset:
                ln.armed = True
            return None, None
        right_sign = (z < 0) if side == "YES" else (z > 0)   # YES lane opens on CHEAP, NO lane on RICH
        if right_sign and az >= self.cfg.z_entry and safe_edge_c > self.cfg.min_safe_edge_cents and \
                (wall_ns - ln.last_closed_wall_ns) >= self.cfg.min_episode_gap_ms * 1_000_000:
            ln.counter += 1
            ep = Episode(f"{game_key}|{ticker}|{side}|{signal_type}|{ln.counter}", game_key, ticker, side, signal_type,
                         CANDIDATE, wall_ns, z, rv_score, safe_edge_c, p_fair, mid, az, 1, z)
            ln.current = ep
            ln.armed = False
            return ep, "OPEN"
        return None, None

    def rearm(self, ticker: str, az: float) -> None:
        """Both lanes of a market re-arm once |z| has been observed below z_reset (hysteresis)."""
        if az < self.cfg.z_reset:
            for side in ("YES", "NO"):
                ln = self.lanes.get((ticker, side))
                if ln is not None and ln.current is None:
                    ln.armed = True

    def close(self, ep: Episode, state: str, reason: str, wall_ns: int) -> None:
        ep.state = state
        ep.close_reason = reason
        ep.closed_wall_ns = wall_ns
        ln = self.lane(ep.ticker, ep.side)
        if ln.current is ep:
            ln.current = None
        ln.last_closed_wall_ns = wall_ns
        ln.armed = False

    def active_count(self) -> int:
        return sum(1 for ln in self.lanes.values() if ln.current is not None and ln.current.state in (ACTIVE, CANDIDATE, SUPPRESSED))
