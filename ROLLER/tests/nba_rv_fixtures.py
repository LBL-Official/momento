"""Synthetic game fixtures for the NBA RV Theory engine tests. No network."""

from __future__ import annotations

import tempfile

from roller.nba_rv_theory.config import Config
from roller.nba_rv_theory.contracts import parse_event_ticker
from roller.nba_rv_theory.engine import Engine
from roller.nba_rv_theory.mathx import Phi
from roller.nba_rv_theory.schemas import (EV_BETONLINE, EV_GAME_STATE, EV_KALSHI_DELTA, EV_KALSHI_SNAPSHOT, EV_MARKETS, EV_TICK, Event)
from roller.nba_rv_theory.store import EventStore

GAME = "26OCT07-MIN@IND"
WINNER_EV = "KXNBAGAME-26OCT07MININD"
SPREAD_EV = "KXNBASPREAD-26OCT07MININD"
TOTAL_EV = "KXNBATOTAL-26OCT07MININD"
T0 = 1_791_500_000_000_000_000  # 2026-10-08T22:13Z-ish, arbitrary fixed epoch ns


def market_rows():
    rows = {WINNER_EV: [], SPREAD_EV: [], TOTAL_EV: []}
    for team in ("MIN", "IND"):
        rows[WINNER_EV].append({"ticker": f"{WINNER_EV}-{team}", "status": "active"})
        for k in range(1, 13):
            K = k * 3 - 1.5
            rows[SPREAD_EV].append({"ticker": f"{SPREAD_EV}-{team}{int(K + 0.5)}", "floor_strike": K, "strike_type": "greater", "status": "active"})
    for U in range(200, 244, 4):
        rows[TOTAL_EV].append({"ticker": f"{TOTAL_EV}-{U + 1}", "floor_strike": U + 0.5, "strike_type": "greater", "status": "active"})
    return rows


def true_prob(spec, mu_m=4.0, sig_m=12.0, mu_t=224.0, sig_t=19.0):
    if spec.variable == "M":
        kh = spec.home_threshold if spec.orientation > 0 else -spec.home_threshold
        return Phi(spec.orientation * (mu_m - kh) / sig_m)
    return Phi((mu_t - spec.strike) / sig_t)


def fresh_engine(cfg: Config | None = None, store_root: str | None = None):
    cfg = cfg or Config()
    root = store_root or tempfile.mkdtemp(prefix="nbarv-")
    cfg.store_root = root
    store = EventStore(root)
    return Engine(cfg, store), store, root


class Scenario:
    """Builds an ordered event stream: markets, snapshots (fair ladder), optional game state."""

    def __init__(self, engine: Engine, t0: int = T0):
        self.engine = engine
        self.t = t0
        self.seq = 0
        self.events: list[Event] = []

    def emit(self, kind, payload, game_key=GAME, dt_ms=1):
        self.t += dt_ms * 1_000_000
        self.seq += 1
        ev = Event(kind, self.t, self.t, game_key, payload, self.seq)
        self.events.append(ev)
        self.engine.on_event(ev)
        return ev

    def markets(self):
        self.emit("kalshi_conn", {"state": "connected", "conn_gen": 1}, game_key=None)
        for ev_ticker, ms in market_rows().items():
            self.emit(EV_MARKETS, {"event_ticker": ev_ticker, "markets": ms, "espn_id": "401914123"})

    def specs(self):
        return self.engine.actors[GAME].specs

    def snapshots(self, width_c=2, skew=None, qty_h=50_00):
        """Quote every market at its true probability (cents), bid = c-1, ask = c+1."""
        for tk, spec in self.specs().items():
            p = true_prob(spec)
            c = int(round(p * 100))
            if skew and tk in skew:
                c = skew[tk]
            if not 2 <= c <= 98:
                # Kalshi sends an (empty) snapshot for every subscribed market
                self.emit(EV_KALSHI_SNAPSHOT, {"ticker": tk, "yes": [], "no": [], "sid": 1, "seq": self.seq}, dt_ms=0)
                continue
            bid = (c - width_c // 2) * 100
            ask = (c + width_c // 2) * 100
            self.emit(EV_KALSHI_SNAPSHOT, {"ticker": tk, "yes": [[bid, qty_h], [bid - 100, qty_h]],
                                           "no": [[10_000 - ask, qty_h], [10_000 - ask - 100, qty_h]], "sid": 1, "seq": self.seq}, dt_ms=0)

    def requote(self, tk, bid_c, ask_c, qty_h=50_00):
        self.emit(EV_KALSHI_SNAPSHOT, {"ticker": tk, "yes": [[bid_c * 100, qty_h]], "no": [[10_000 - ask_c * 100, qty_h]], "sid": 1, "seq": self.seq}, dt_ms=1)

    def delta(self, tk, side, price_c, delta_h, dt_ms=1):
        self.emit(EV_KALSHI_DELTA, {"ticker": tk, "side": side, "price_e4": price_c * 100, "delta_h": delta_h, "sid": 1, "seq": self.seq}, dt_ms=dt_ms)

    def state(self, status="in", period=2, clock_s=300.0, home=55, away=50, final=False, dt_ms=1):
        self.emit(EV_GAME_STATE, {"status": status, "period": period, "clock_s": clock_s, "home_score": home, "away_score": away, "final": final}, dt_ms=dt_ms)

    def betonline(self, spread_home=-4.0, total=224.0, status="open", dt_ms=1):
        self.emit(EV_BETONLINE, {"provider_event_id": "491101337", "spread_home_line": spread_home, "spread_home_novig": 0.5,
                                 "total_line": total, "total_over_novig": 0.5, "ml_home_novig": None, "status": status}, dt_ms=dt_ms)

    def tick(self, dt_ms=250):
        self.emit(EV_TICK, {}, game_key=None, dt_ms=dt_ms)
