"""The strategy engine: one deterministic state machine fed only by ``Event`` objects.

Live service and replay both call ``Engine.on_event``. The engine never reads a clock, a file or
the network; every timestamp comes from the event. Records go to the ``EventStore`` (which replay
can point at a scratch directory and compare).

Per game there is one ``GameActor`` (no shared mutable state between games). Two-speed design:

* slow path ``_refit``: ``model.fit_game`` on BetOnline / game-state changes and on non-target book
  changes throttled to ``model.refresh_ms``; result cached in ``actor.fit``.
* fast path ``_evaluate``: on every book update of a ticker, read the cached ``FairValue``,
  compute residual / edges / gates / risk and the episode transition, and hand any hypothetical
  order to the ``ShadowExecutionRouter``.

Ordering invariant: before applying an event at time ``t`` the engine resolves everything that
was due at or before ``t`` (simulated arrivals, counterfactual snapshots, timeouts) against the
books as they stood BEFORE the event. That is what makes "book at simulated arrival" exact.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from roller.nba_rv_theory import BOT_ID, ENGINE_VERSION, LIVE_EXECUTION, MODE
from roller.nba_rv_theory.model import active_model_version
from roller.nba_rv_theory.book import Book
from roller.nba_rv_theory.config import Config
from roller.nba_rv_theory.contracts import FAMILY_WINNER, EventKey, MarketSpec, market_from_api, parse_event_ticker
from roller.nba_rv_theory.episodes import ACTIVE, CANDIDATE, CONVERGED, INVALIDATED, LOCKED, SETTLED, SUPPRESSED, TIMEOUT, Episode, EpisodeDetector
from roller.nba_rv_theory.fees import NBA_LADDER_FEES, NBA_WINNER_FEES, FeeModel
from roller.nba_rv_theory import gates, risk
from roller.nba_rv_theory.model import FairValue, GameFit, build_prior, fit_game
from roller.nba_rv_theory.rv import SIDE_NO, SIDE_YES, Edge, Residual, edges, residual, residual_at
from roller.nba_rv_theory.schemas import (EV_BETONLINE, EV_GAME_STATE, EV_KALSHI_CONN, EV_KALSHI_DELTA, EV_KALSHI_LIFECYCLE,
                                          EV_KALSHI_SNAPSHOT, EV_KALSHI_TICKER, EV_KALSHI_TRADE, EV_MARKETS, EV_PRIOR_RESTORE,
                                          EV_SETTLEMENT, EV_TICK, Event, ExternalState, GameState, Prior, rec)
from roller.nba_rv_theory.shadow_exec import Position, ShadowExecutionRouter, ShadowFill, ShadowOrder
from roller.nba_rv_theory.superhedge import basket_lock, winner_complement_lock

assert MODE == "SHADOW" and LIVE_EXECUTION is False

SIGNAL_STRUCTURAL = "STRUCTURAL_RV"
SIGNAL_CROSS_VENUE = "CROSS_VENUE_DIAGNOSTIC"


def fees_for_ticker(ticker: str) -> FeeModel:
    return NBA_WINNER_FEES if ticker.startswith("KXNBAGAME") else NBA_LADDER_FEES


@dataclass(slots=True)
class Counterfactual:
    due_wall_ns: int
    horizon_ms: int
    signal_id: str
    episode_id: str
    ticker: str
    side: str
    entry_wall_ns: int
    entry_exec_price_c: float
    entry_fee_c: float
    entry_fair: float
    entry_mid: float
    entry_z: float
    entry_safe_edge_c: float


@dataclass
class GameActor:
    game_key: str
    home: str
    away: str
    specs: dict = field(default_factory=dict)
    books: dict = field(default_factory=dict)
    tops: dict = field(default_factory=dict)
    suspended: set = field(default_factory=set)
    market_status: dict = field(default_factory=dict)
    state: GameState = field(default_factory=GameState)
    external: ExternalState = field(default_factory=ExternalState)
    prior: Prior = field(default_factory=Prior)
    fit: Optional[GameFit] = None
    fit_dirty: bool = True
    dirty_since_wall_ns: int = 0
    fit_force: bool = True
    fit_counter: int = 0
    last_fit_wall_ns: int = 0
    mapping_error: bool = False
    resyncing: bool = False
    seq_gap: bool = False
    ledger_inconsistent: bool = False
    last_kalshi_wall_ns: int = 0
    needs_resync: set = field(default_factory=set)
    snapshotted: set = field(default_factory=set)
    warm: bool = False
    markets_wall_ns: int = 0          # last markets (subscription set) change
    last_fair_log_wall_ns: int = 0
    espn_id: Optional[str] = None
    betonline_id: Optional[str] = None
    tip_wall_ns: Optional[int] = None
    detector: Optional[EpisodeDetector] = None
    positions: list = field(default_factory=list)
    counterfactuals: list = field(default_factory=list)
    settled: bool = False
    final_m: Optional[int] = None
    final_t: Optional[int] = None
    signal_counter: int = 0
    stats: dict = field(default_factory=lambda: {"signals": 0, "episodes": 0, "entries": 0, "exits": 0, "convergence": 0,
                                                 "invalidation": 0, "timeout": 0, "locks": 0, "rejects": 0, "cf": 0,
                                                 "book_updates": 0, "refits": 0, "maker_fills": 0})
    last_gate_reasons: list = field(default_factory=list)

    def open_positions(self, scenario_ms: Optional[int] = None) -> list:
        return [p for p in self.positions if p.open and (scenario_ms is None or p.scenario_ms == scenario_ms)]


class Engine:
    def __init__(self, cfg: Config, store, resync_request=None) -> None:
        self.cfg = cfg
        self.store = store
        self.actors: dict[str, GameActor] = {}
        self.router = ShadowExecutionRouter(cfg.execution, fees_for_ticker)
        self._resync_request = resync_request
        self.events_seen = 0
        self.last_wall_ns = 0
        self.kalshi_alive_wall_ns = 0
        self.kalshi_connected_wall_ns = 0
        self.last_event_refit = False
        self.fee_mismatch_series: set = set()   # series whose published fee metadata differs from the model (blocks entries)
        self.code_commit = _code_commit()
        self.global_stats = {"signals": 0, "episodes": 0, "entries": 0, "exits": 0, "convergence": 0, "invalidation": 0,
                             "timeout": 0, "locks": 0, "rejects": 0, "stale_rejects": 0, "dq_rejects": 0,
                             "realized_c_primary": 0.0, "fills_by_latency": {}, "nofill_by_latency": {}}
        self._pending_entry_meta: dict = {}
        self._pending_exit_meta: dict = {}
        self._exit_pending: set = set()
        self._order_sides: dict = {}
        self._order_tickers: dict = {}

    # ------------------------------------------------------------------------------ public API
    def on_event(self, ev: Event) -> None:
        self.events_seen += 1
        self.last_wall_ns = ev.wall_ns
        self.last_event_refit = False
        self._resolve_due(ev.wall_ns)
        kind = ev.kind
        if kind == EV_KALSHI_DELTA:
            self._on_delta(ev)
        elif kind == EV_KALSHI_SNAPSHOT:
            self._on_snapshot(ev)
        elif kind == EV_KALSHI_TRADE:
            self._on_trade(ev)
        elif kind == EV_KALSHI_TICKER:
            self._touch(ev)
        elif kind == EV_KALSHI_LIFECYCLE:
            self._on_lifecycle(ev)
        elif kind == EV_TICK:
            self._on_tick(ev)
        elif kind == EV_GAME_STATE:
            self._on_game_state(ev)
        elif kind == EV_BETONLINE:
            self._on_betonline(ev)
        elif kind == EV_MARKETS:
            self._on_markets(ev)
        elif kind == EV_KALSHI_CONN:
            self._on_conn(ev)
        elif kind == EV_SETTLEMENT:
            self._on_settlement(ev)
        elif kind == EV_PRIOR_RESTORE:
            self._on_prior_restore(ev)
        elif kind == "fee_metadata":
            self.store.append("health", {"fee_metadata": ev.payload}, ev.wall_ns, None)
            for series, chk in (ev.payload.get("series") or {}).items():
                if chk.get("ok"):
                    self.fee_mismatch_series.discard(series)
                else:
                    self.fee_mismatch_series.add(series)
            return
        else:
            return
        actor = self.actors.get(ev.game_key) if ev.game_key else None
        if actor is not None:
            self._maybe_refit(actor, ev.wall_ns)

    # --------------------------------------------------------------------------------- actors
    def actor(self, game_key: str) -> Optional[GameActor]:
        return self.actors.get(game_key)

    def _ensure_actor(self, ev_key: EventKey) -> GameActor:
        a = self.actors.get(ev_key.game_key)
        if a is None:
            a = GameActor(ev_key.game_key, ev_key.home, ev_key.away, detector=EpisodeDetector(self.cfg.signal))
            self.actors[ev_key.game_key] = a
        return a

    def _on_markets(self, ev: Event) -> None:
        p = ev.payload
        ek = parse_event_ticker(p["event_ticker"])
        if ek is None:
            return
        a = self._ensure_actor(ek)
        if p.get("espn_id"):
            a.espn_id = str(p["espn_id"])
        if p.get("betonline_id"):
            a.betonline_id = str(p["betonline_id"])
        if p.get("mapping_error") is not None:
            a.mapping_error = bool(p["mapping_error"])
        for m in p.get("markets") or []:
            spec = market_from_api(m, ek)
            if spec is None:
                continue
            if spec.ticker not in a.specs:
                a.specs[spec.ticker] = spec
                a.books[spec.ticker] = Book()
                a.tops[spec.ticker] = a.books[spec.ticker].top()
            st = m.get("status")
            if st:
                a.market_status[spec.ticker] = st
                if st in ("paused", "closed", "settled", "determined", "finalized"):
                    a.suspended.add(spec.ticker)
                else:
                    a.suspended.discard(spec.ticker)
        if any(m.get("ticker") and str(m.get("ticker")) not in a.snapshotted for m in p.get("markets") or []) and not a.markets_wall_ns:
            a.markets_wall_ns = ev.wall_ns
        self._update_warm(a, ev.wall_ns)
        a.fit_dirty = True
        a.fit_force = True
        self.store.append("raw_markets", ev.to_record(), ev.wall_ns, a.game_key)

    def _update_warm(self, a: GameActor, wall_ns: int) -> None:
        """Warm == enough of the subscription has been observed: >= warm_snapshot_fraction of books snapshotted, or
        the subscription (connection + market set) has been live for warm_seconds with at least one snapshot.
        Kalshi sends no snapshot for an empty book, so the fraction alone cannot be required in play."""
        if not a.specs:
            a.warm = False
            return
        frac = len(a.snapshotted) >= self.cfg.model.warm_snapshot_fraction * len(a.specs)
        since = max(self.kalshi_connected_wall_ns, a.markets_wall_ns)
        aged = bool(a.snapshotted) and since > 0 and (wall_ns - since) >= self.cfg.model.warm_seconds * 1_000_000_000
        a.warm = frac or aged

    def _on_conn(self, ev: Event) -> None:
        state = ev.payload.get("state")
        self.store.append("raw_conn", ev.to_record(), ev.wall_ns, None)
        if state == "connected":
            self.kalshi_connected_wall_ns = ev.wall_ns
            for a in self.actors.values():
                a.snapshotted = set()
                a.warm = False
        for a in self.actors.values():
            if state in ("disconnected", "resync_start", "gap"):
                a.resyncing = True
                for t, b in a.books.items():
                    if b.synced:
                        a.needs_resync.add(t)
                    b.mark_unsynced()
                    a.tops[t] = b.top()
                self.router.cancel_all_makers()
            elif state == "resync_done":
                if not a.needs_resync:
                    a.resyncing = False
                    a.seq_gap = False

    # ------------------------------------------------------------------------------ Kalshi book
    def _ticker_actor(self, ticker: str) -> Optional[tuple[GameActor, MarketSpec]]:
        gk = _game_key_of(ticker)
        a = self.actors.get(gk) if gk else None
        if a is None:
            return None
        spec = a.specs.get(ticker)
        if spec is None:
            return None
        return a, spec

    def _touch(self, ev: Event) -> None:
        pair = self._ticker_actor(ev.payload.get("ticker", ""))
        if pair is None:
            return
        a, _ = pair
        a.last_kalshi_wall_ns = ev.wall_ns
        self.store.append("raw_kalshi", ev.to_record(), ev.wall_ns, a.game_key)

    def _on_snapshot(self, ev: Event) -> None:
        p = ev.payload
        pair = self._ticker_actor(p.get("ticker", ""))
        if pair is None:
            return
        a, spec = pair
        self.store.append("raw_kalshi", ev.to_record(), ev.wall_ns, a.game_key)
        b = a.books[spec.ticker]
        b.load_snapshot([(int(x), int(y)) for x, y in p.get("yes", [])], [(int(x), int(y)) for x, y in p.get("no", [])], ev.wall_ns)
        b.last_seq = p.get("seq")
        a.last_kalshi_wall_ns = ev.wall_ns
        self.kalshi_alive_wall_ns = ev.wall_ns
        a.snapshotted.add(spec.ticker)
        self._update_warm(a, ev.wall_ns)
        a.needs_resync.discard(spec.ticker)
        if a.resyncing and not a.needs_resync:
            a.resyncing = False
            a.seq_gap = False
        self._book_changed(a, spec, ev.wall_ns)

    def _on_delta(self, ev: Event) -> None:
        p = ev.payload
        pair = self._ticker_actor(p.get("ticker", ""))
        if pair is None:
            return
        a, spec = pair
        self.store.append("raw_kalshi", ev.to_record(), ev.wall_ns, a.game_key)
        b = a.books[spec.ticker]
        a.last_kalshi_wall_ns = ev.wall_ns
        self.kalshi_alive_wall_ns = ev.wall_ns
        if not b.synced:
            return
        ok = b.apply_delta(p.get("side") == "yes", int(p["price_e4"]), int(p["delta_h"]), ev.wall_ns)
        b.last_seq = p.get("seq")
        if not ok:
            b.mark_unsynced()
            a.seq_gap = True
            a.resyncing = True
            a.needs_resync.add(spec.ticker)
            a.tops[spec.ticker] = b.top()
            self.store.append("rejects", {"ticker": spec.ticker, "reason": "NEGATIVE_QTY", "payload": p}, ev.wall_ns, a.game_key)
            if self._resync_request:
                self._resync_request(spec.ticker)
            return
        self._book_changed(a, spec, ev.wall_ns)

    def _book_changed(self, a: GameActor, spec: MarketSpec, wall_ns: int) -> None:
        b = a.books[spec.ticker]
        old = a.tops.get(spec.ticker) or {}
        top = b.top()
        a.tops[spec.ticker] = top
        a.stats["book_updates"] += 1
        if old.get("bid_e4") != top["bid_e4"] or old.get("ask_e4") != top["ask_e4"] or old.get("synced") != top["synced"]:
            if not a.fit_dirty:
                a.dirty_since_wall_ns = wall_ns
            a.fit_dirty = True
            self.store.append("norm_market", {"ticker": spec.ticker, **top, "bid_qty_h": top["bid_qty_h"], "ask_qty_h": top["ask_qty_h"]},
                              wall_ns, a.game_key)
        self._evaluate(a, spec, wall_ns)

    def _on_trade(self, ev: Event) -> None:
        p = ev.payload
        pair = self._ticker_actor(p.get("ticker", ""))
        if pair is None:
            return
        a, spec = pair
        a.last_kalshi_wall_ns = ev.wall_ns
        self.store.append("raw_kalshi", ev.to_record(), ev.wall_ns, a.game_key)
        if p.get("yes_price_e4") is None or p.get("count_h") is None:
            return
        fills = self.router.on_trade(spec.ticker, int(p["yes_price_e4"]), int(p["count_h"]), p.get("taker_side"), ev.wall_ns, fees_for_ticker)
        for f in fills:
            a.stats["maker_fills"] += 1
            self.store.append("shadow_fills", {**rec(f), "liquidity": "MAKER"}, ev.wall_ns, a.game_key)

    def _on_lifecycle(self, ev: Event) -> None:
        p = ev.payload
        pair = self._ticker_actor(p.get("ticker", ""))
        if pair is None:
            return
        a, spec = pair
        self.store.append("raw_kalshi", ev.to_record(), ev.wall_ns, a.game_key)
        et = str(p.get("event_type") or "")
        a.market_status[spec.ticker] = et
        if et in ("paused", "deactivated", "closed", "determined", "settled"):
            a.suspended.add(spec.ticker)
        elif et in ("unpaused", "activated", "created", "reopened"):
            a.suspended.discard(spec.ticker)

    # ------------------------------------------------------------------------------ state feeds
    def _on_game_state(self, ev: Event) -> None:
        a = self.actors.get(ev.game_key or "")
        if a is None:
            return
        self.store.append("raw_espn", ev.to_record(), ev.wall_ns, a.game_key)
        p = ev.payload
        old = a.state
        new = GameState(status=str(p.get("status") or "unknown"), period=int(p.get("period") or 0),
                        clock_s=None if p.get("clock_s") is None else float(p["clock_s"]),
                        home_score=int(p.get("home_score") or 0), away_score=int(p.get("away_score") or 0),
                        source_ts=p.get("source_ts"), wall_ns=ev.wall_ns, version=old.version + 1,
                        final=bool(p.get("final")))
        anomaly = None
        if old.status == "in" and new.status == "in":
            if new.period == old.period and old.clock_s is not None and new.clock_s is not None and new.clock_s > old.clock_s + 1.0:
                anomaly = "CLOCK_BACKWARD"
            if new.home_score < old.home_score or new.away_score < old.away_score:
                anomaly = "SCORE_BACKWARD"
            if new.period < old.period:
                anomaly = "PERIOD_BACKWARD"
        new.anomaly = anomaly
        changed = (new.status, new.period, new.clock_s, new.home_score, new.away_score) != (old.status, old.period, old.clock_s, old.home_score, old.away_score)
        a.state = new
        if old.status == "pre" and new.status == "in" and not a.prior.frozen:
            if a.prior.version == 0 or (a.prior.source_margin == "NONE" and a.prior.source_total == "NONE"):
                # first observation of this game is already in play (service started mid-game) and nothing was restored:
                # there is no pregame information; use an explicit wide no-prior so the ladder dominates the fair value
                a.prior = _midgame_no_prior(self.cfg.model, a.prior.version + 1)
                a.prior.frozen = True
                a.prior.prior_id = _prior_id(a.game_key, a.prior)
                self.store.append("prior", {**rec(a.prior), "event": "MIDGAME_START_NO_PRIOR"}, ev.wall_ns, a.game_key)
            else:
                a.prior.frozen = True
                a.prior.prior_id = _prior_id(a.game_key, a.prior)
                self.store.append("prior", {**rec(a.prior), "event": "FROZEN_AT_TIP"}, ev.wall_ns, a.game_key)
            a.tip_wall_ns = ev.wall_ns
        self.store.append("norm_state", rec(new), ev.wall_ns, a.game_key)
        if changed:
            if not a.fit_dirty:
                a.dirty_since_wall_ns = ev.wall_ns
            a.fit_dirty = True
            a.fit_force = True
        if (new.status == "post" or new.final) and not a.settled:
            self._settle(a, new.home_score - new.away_score, new.home_score + new.away_score, ev.wall_ns, "ESPN_FINAL")

    def _on_betonline(self, ev: Event) -> None:
        a = self.actors.get(ev.game_key or "")
        if a is None:
            return
        self.store.append("raw_betonline", ev.to_record(), ev.wall_ns, a.game_key)
        p = ev.payload
        old = a.external
        post_tip = a.state.status != "pre" or a.prior.frozen
        new = ExternalState(provider_event_id=p.get("provider_event_id"), spread_home_line=p.get("spread_home_line"),
                            spread_home_novig=p.get("spread_home_novig"), total_line=p.get("total_line"),
                            total_over_novig=p.get("total_over_novig"), ml_home_novig=p.get("ml_home_novig"),
                            overround_spread=p.get("overround_spread"), overround_total=p.get("overround_total"),
                            overround_ml=p.get("overround_ml"), status=str(p.get("status") or "UNAVAILABLE"),
                            observed_wall_ns=ev.wall_ns, version=old.version + 1, poll_count=old.poll_count + 1,
                            change_count=old.change_count,
                            state=str(p.get("state") or ("BETONLINE_MISSING" if p.get("status") in (None, "UNAVAILABLE") else "BETONLINE_FRESH")),
                            first_seen_wall_ns=old.first_seen_wall_ns or (ev.wall_ns if p.get("status") not in (None, "UNAVAILABLE") else 0),
                            last_change_wall_ns=old.last_change_wall_ns, consecutive_failures=int(p.get("consecutive_failures") or 0),
                            request_start_ns=int(p.get("request_start_ns") or 0), response_end_ns=int(p.get("response_end_ns") or 0),
                            league_key=p.get("league_key"), post_tip=post_tip,
                            spread_home_american=p.get("spread_home_american"), spread_away_american=p.get("spread_away_american"),
                            total_over_american=p.get("total_over_american"), total_under_american=p.get("total_under_american"),
                            ml_home_american=p.get("ml_home_american"), ml_away_american=p.get("ml_away_american"))
        same = (new.spread_home_line, new.spread_home_novig, new.total_line, new.total_over_novig, new.ml_home_novig, new.status) == \
               (old.spread_home_line, old.spread_home_novig, old.total_line, old.total_over_novig, old.ml_home_novig, old.status)
        new.identical_since_wall_ns = old.identical_since_wall_ns if same and old.identical_since_wall_ns else ev.wall_ns
        if not same:
            new.change_count += 1
            new.last_change_wall_ns = ev.wall_ns
        a.external = new
        self.store.append("norm_external", rec(new), ev.wall_ns, a.game_key)
        if post_tip:
            # LIVE_EXTERNAL_INFORMATION: never an edit to the frozen prior; logged for the live-external ablation
            if not same or new.state in ("BETONLINE_POSTTIP_ACTIVE",):
                self.store.append("live_external", {**rec(new), "frozen_prior_id": a.prior.prior_id}, ev.wall_ns, a.game_key)
        elif new.status == "open":
            prev = a.prior
            a.prior = build_prior(new, a.specs, a.tops, self.cfg.model, prev.version + 1)
            a.prior.external_observations = prev.external_observations + 1
            a.prior.earliest_spread_home_line = prev.earliest_spread_home_line if prev.earliest_spread_home_line is not None else new.spread_home_line
            a.prior.earliest_total_line = prev.earliest_total_line if prev.earliest_total_line is not None else new.total_line
            a.prior.latest_spread_home_line = new.spread_home_line
            a.prior.latest_total_line = new.total_line
            if not same or prev.version == 0:
                self.store.append("prior", {**rec(a.prior), "event": "REBUILT_FROM_EXTERNAL"}, ev.wall_ns, a.game_key)
        if not same:
            if not a.fit_dirty:
                a.dirty_since_wall_ns = ev.wall_ns
            a.fit_dirty = True
            a.fit_force = True
        self._cross_venue_diagnostic(a, ev.wall_ns)

    def _on_prior_restore(self, ev: Event) -> None:
        """A frozen pregame prior recorded by an earlier process of this service, re-adopted unchanged."""
        a = self.actors.get(ev.game_key or "")
        if a is None:
            return
        uninformative = a.prior.source_margin in ("NONE", "MIDGAME_START_NO_PRIOR") and a.prior.source_total in ("NONE", "MIDGAME_START_NO_PRIOR")
        if a.prior.frozen and not uninformative:
            return   # never overwrite an informative frozen prior
        p = ev.payload
        self.store.append("raw_markets", ev.to_record(), ev.wall_ns, a.game_key)
        fields = {f_.name for f_ in Prior.__dataclass_fields__.values()}
        a.prior = Prior(**{k: v for k, v in p.items() if k in fields})
        a.prior.frozen = True
        if not a.prior.prior_id:
            a.prior.prior_id = _prior_id(a.game_key, a.prior)
        a.fit_dirty = True
        a.fit_force = True
        self.store.append("prior", {**rec(a.prior), "event": "RESTORED_FROZEN"}, ev.wall_ns, a.game_key)

    def _on_settlement(self, ev: Event) -> None:
        a = self.actors.get(ev.game_key or "")
        if a is None or a.settled:
            return
        p = ev.payload
        self._settle(a, int(p["home"]) - int(p["away"]), int(p["home"]) + int(p["away"]), ev.wall_ns, str(p.get("source") or "SETTLEMENT"))

    def _on_tick(self, ev: Event) -> None:
        self.store.append("ticks", ev.to_record(), ev.wall_ns, None)
        for a in self.actors.values():
            if not a.warm:
                self._update_warm(a, ev.wall_ns)
        age = ev.payload.get("ws_rx_age_ms")
        if age is not None:
            self.kalshi_alive_wall_ns = max(self.kalshi_alive_wall_ns, ev.wall_ns - int(age * 1_000_000))
        for a in self.actors.values():
            self._maybe_refit(a, ev.wall_ns)
            self._timeouts(a, ev.wall_ns)
            if a.fit is not None and a.open_positions():
                for pos in a.open_positions():
                    self._check_locks(a, pos, ev.wall_ns, allow_basket=True)

    # ---------------------------------------------------------------------------------- refit
    def _maybe_refit(self, a: GameActor, wall_ns: int) -> None:
        if not a.fit_dirty or not a.specs:
            return
        if not a.fit_force and a.fit is not None and wall_ns - a.last_fit_wall_ns < self.cfg.model.refresh_ms * 1_000_000:
            return
        self._refit(a, wall_ns)

    def _refit(self, a: GameActor, wall_ns: int) -> None:
        self.last_event_refit = True
        if not a.prior.frozen and a.state.status == "pre":
            # pregame: the prior follows the latest pregame information (sportsbook first, ladders as fallback)
            new = build_prior(a.external if a.external.status == "open" else None, a.specs, a.tops, self.cfg.model, a.prior.version + 1)
            changed = (round(new.mu_margin, 2), round(new.mu_total, 2), new.source_margin, new.source_total) != \
                      (round(a.prior.mu_margin, 2), round(a.prior.mu_total, 2), a.prior.source_margin, a.prior.source_total)
            if a.prior.version == 0 or changed:
                for f_ in ("earliest_spread_home_line", "earliest_total_line", "latest_spread_home_line", "latest_total_line", "external_observations"):
                    setattr(new, f_, getattr(a.prior, f_))
                a.prior = new
                self.store.append("prior", {**rec(a.prior), "event": "BUILT" if a.prior.version == 1 else "PREGAME_UPDATE"}, wall_ns, a.game_key)
        elif a.prior.version == 0:
            # in play with no prior (restore pending or absent): explicit wide no-prior, never an in-game ladder fit
            a.prior = _midgame_no_prior(self.cfg.model, 1)
            a.prior.frozen = a.state.status != "pre"
            if a.prior.frozen:
                a.prior.prior_id = _prior_id(a.game_key, a.prior)
            self.store.append("prior", {**rec(a.prior), "event": "MIDGAME_START_NO_PRIOR"}, wall_ns, a.game_key)
        a.fit_counter += 1
        a.fit = fit_game(a.specs, a.tops, a.state, a.prior, self.cfg.model, wall_ns, a.fit_counter, a.external.version or None)
        a.fit_dirty = False
        a.fit_force = False
        a.last_fit_wall_ns = wall_ns
        a.stats["refits"] += 1
        fits = {v: {"mu": f.mu, "sigma": f.sigma, "var_mu": f.var_mu, "n": f.n_points, "ladder_sigma": f.ladder_sigma_used,
                    "mu_state": f.mu_state, "sigma_state": f.sigma_state, "mu_mkt": f.mu_mkt, "sigma_mkt": f.sigma_mkt}
                for v, f in a.fit.fits_full.items()}
        self.store.append("model", {"fit_id": a.fit_counter, "model_version": active_model_version(self.cfg.model), "phase": a.fit.phase,
                                    "calibration_version": self.cfg.model.calibration_version, "calibration_hash": self.cfg.model.calibration_hash,
                                    "config_fingerprint": self.cfg.engine_fingerprint(), "code_commit": self.code_commit,
                                    "f_remaining": a.fit.f_remaining, "points": a.fit.points_used, "fits_full": fits,
                                    "prior_version": a.prior.version, "external_version": a.external.version,
                                    "game_state_version": a.state.version}, wall_ns, a.game_key)
        if wall_ns - a.last_fair_log_wall_ns >= self.cfg.model.fair_log_interval_ms * 1_000_000:
            a.last_fair_log_wall_ns = wall_ns
            for fv in a.fit.fairs.values():
                self.store.append("fair", rec(fv), wall_ns, a.game_key)
            for model_id, fairs in a.fit.ablations.items():
                for fv in fairs.values():
                    self.store.append("fair_ablation", rec(fv), wall_ns, a.game_key)
        # fair values moved: re-evaluate every market (exits, convergence by fair move, new episodes)
        for spec in a.specs.values():
            self._evaluate(a, spec, wall_ns)

    # ------------------------------------------------------------------------------- fast path
    def _evaluate(self, a: GameActor, spec: MarketSpec, wall_ns: int) -> None:
        fit = a.fit
        if fit is None:
            return
        fv = fit.fairs.get(spec.ticker)
        if fv is None:
            return
        top = a.tops.get(spec.ticker) or {}
        bid, ask = top.get("bid_e4"), top.get("ask_e4")
        if not top.get("synced") or bid is None or ask is None or ask <= bid:
            return
        spread_c = (ask - bid) / 100.0
        res_mid = residual(fv, bid, ask)
        z_ask = residual_at(fv, ask, spread_c)     # executable for a YES buy / NO exit
        z_bid = residual_at(fv, bid, spread_c)     # executable for a NO buy / YES exit
        # positions on this market first (exits use the executable-side residual)
        for pos in [p for p in a.positions if p.open and p.ticker == spec.ticker]:
            self._evaluate_exit(a, pos, fv, z_bid if pos.side == SIDE_YES else z_ask, top, wall_ns)
        if not a.warm or fv.n_points < self.cfg.model.min_nontarget_points:
            return
        a.detector.rearm(spec.ticker, min(abs(z_ask.z), abs(z_bid.z)))
        eds = edges(fv, bid, ask, top.get("bid_qty_h", 0), top.get("ask_qty_h", 0), self.cfg.signal, fees_for_ticker(spec.ticker))
        for side in (SIDE_YES, SIDE_NO):
            lane = a.detector.lane(spec.ticker, side)
            if lane.current is not None:
                rz = z_bid if side == SIDE_YES else z_ask          # exit residual
            else:
                rz = z_ask if side == SIDE_YES else z_bid          # entry residual
            edge = eds.get(side)
            safe = edge.safe_edge_c if edge is not None else -1.0
            ep, transition = a.detector.observe(a.game_key, spec.ticker, side, SIGNAL_STRUCTURAL, rz.z, res_mid.rv_score,
                                                safe, fv.p_fair, res_mid.p_market_mid, wall_ns)
            if ep is None:
                continue
            if transition == "OPEN" and edge is not None:
                a.stats["episodes"] += 1
                self.global_stats["episodes"] += 1
                self._attempt_entry(a, spec, fv, res_mid, rz, edge, top, ep, wall_ns)
                self.store.append("episodes", {**rec(ep), "transition": "OPEN"}, wall_ns, a.game_key)
            elif transition == "CLOSE":
                self._close_episode_positions(a, ep, wall_ns, "RESIDUAL_CONVERGED", rz, top)
                self.store.append("episodes", {**rec(ep), "transition": "CLOSE"}, wall_ns, a.game_key)

    def _signal_record(self, a: GameActor, spec: MarketSpec, fv: FairValue, res: Residual, rz: Residual, edge: Edge, top: dict, ep: Episode,
                       wall_ns: int, signal_type: str, trade_candidate: bool, order_generated: bool, reject: list) -> dict:
        a.signal_counter += 1
        sid = f"{ep.episode_id}#{a.signal_counter}"
        return {
            "signal_id": sid, "episode_id": ep.episode_id, "game_key": a.game_key, "market_ticker": spec.ticker,
            "market_family": spec.family, "side": edge.side, "signal_type": signal_type, "timestamp_ns": wall_ns,
            "surface_version": fv.fit_id, "model_version": fv.model_version, "model_id": fv.model_id, "engine_version": ENGINE_VERSION,
            "calibration_version": fv.calibration_version, "calibration_hash": fv.calibration_hash,
            "config_fingerprint": self.cfg.engine_fingerprint(), "code_commit": self.code_commit,
            "pregame_prior_version": fv.prior_version, "prior_id": a.prior.prior_id, "prior_source": fv.prior_source,
            "external_state": a.external.state,
            "betonline_version": fv.external_version, "kalshi_book_version": top.get("generation"),
            "game_state_version": fv.game_state_version, "target_price_excluded": fv.target_price_excluded,
            "excluded_tickers": list(fv.excluded), "best_bid": top.get("bid_e4"), "best_ask": top.get("ask_e4"),
            "depth_bid_h": top.get("bid_qty_h"), "depth_ask_h": top.get("ask_qty_h"),
            "fair_probability": fv.p_fair, "fair_lcb": fv.p_lcb, "fair_ucb": fv.p_ucb, "fair_sd_logit": fv.sd_logit,
            "raw_edge": edge.raw_edge_c, "safe_edge": edge.safe_edge_c, "logit_residual": res.logit_residual,
            "z_score": rz.z, "z_mid": res.z, "rv_score": res.rv_score, "rv_score_exec": rz.rv_score, "p_market_mid": res.p_market_mid,
            "p_exec": rz.p_market_mid, "sigma_residual": rz.sigma_residual, "n_nontarget_points": fv.n_points, "warm": a.warm,
            "external_age_ms": None if not a.external.observed_wall_ns else (wall_ns - a.external.observed_wall_ns) / 1e6,
            "kalshi_age_ms": None if not a.last_kalshi_wall_ns else (wall_ns - a.last_kalshi_wall_ns) / 1e6,
            "game_state_age_ms": None if not a.state.wall_ns else (wall_ns - a.state.wall_ns) / 1e6,
            "fair_age_ms": (wall_ns - fv.computed_wall_ns) / 1e6,
            "fee_estimate": edge.fee_c, "slippage_buffer": edge.slippage_c, "adverse_selection_buffer": edge.adverse_c,
            "phase": a.state.status, "period": a.state.period, "clock_s": a.state.clock_s,
            "home_score": a.state.home_score, "away_score": a.state.away_score, "f_remaining": fv.f_remaining,
            "trade_candidate": trade_candidate, "shadow_order_generated": order_generated,
            "reject_reason": reject, "mode": MODE, "live_execution": LIVE_EXECUTION,
        }

    def _attempt_entry(self, a: GameActor, spec: MarketSpec, fv: FairValue, res: Residual, rz: Residual, edge: Edge, top: dict, ep: Episode,
                       wall_ns: int) -> None:
        reasons = gates.game_gate_reasons(wall_ns, a, self.cfg.freshness, self.cfg.model, self.kalshi_alive_wall_ns)
        reasons += gates.market_gate_reasons(fv, top, self.cfg.signal, self.cfg.model, spec.ticker in a.suspended,
                                             spec.ticker.split("-", 1)[0] in self.fee_mismatch_series)
        reasons += self._stale_external_filter(a, spec)
        qty = self.cfg.execution.order_qty
        all_open = [p for act in self.actors.values() for p in act.open_positions(self.cfg.execution.primary_latency_ms)]
        reasons += risk.check(self.cfg.risk, a.open_positions(self.cfg.execution.primary_latency_ms), all_open,
                              sum(act.detector.active_count() for act in self.actors.values()), spec, edge.side, qty, edge.exec_price_c)
        a.last_gate_reasons = reasons
        generated = not reasons
        sig = self._signal_record(a, spec, fv, res, rz, edge, top, ep, wall_ns, SIGNAL_STRUCTURAL, True, generated, reasons)
        a.stats["signals"] += 1
        self.global_stats["signals"] += 1
        self.store.append("signals", sig, wall_ns, a.game_key)
        self._schedule_counterfactuals(a, sig, edge, wall_ns)
        if reasons:
            ep.state = SUPPRESSED
            ep.reject_reasons = tuple(reasons)
            a.stats["rejects"] += 1
            self.global_stats["rejects"] += 1
            if any(r in (gates.STALE_EXTERNAL, gates.STALE_KALSHI, gates.GAME_STATE_UNCERTAIN) for r in reasons):
                self.global_stats["stale_rejects"] += 1
            if any(r in (gates.LIKELY_STALE_EXTERNAL_QUOTE, gates.BOOK_SEQUENCE_GAP, gates.RESYNCING, gates.QUOTE_TOO_WIDE, gates.NO_DEPTH) for r in reasons):
                self.global_stats["dq_rejects"] += 1
            self.store.append("rejects", {"signal_id": sig["signal_id"], "episode_id": ep.episode_id, "ticker": spec.ticker,
                                          "reasons": reasons}, wall_ns, a.game_key)
            return
        ep.state = ACTIVE
        ep.entered = True
        book = a.books[spec.ticker]
        limit_c = edge.exec_price_c + self.cfg.execution.max_slippage_cents
        order = ShadowOrder(self.router.new_order_id("SO"), ep.episode_id, sig["signal_id"], a.game_key, spec.ticker, edge.side,
                            "TAKER", qty, wall_ns, edge.exec_price_c, limit_c, dict(top), "ENTRY")
        self.router.place_taker(order, self.cfg.execution.latencies_ms)
        self._order_tickers[order.order_id] = spec.ticker
        self.store.append("shadow_orders", rec(order), wall_ns, a.game_key)
        if self.cfg.execution.maker_enabled:
            # maker alternative: rest at the near side (YES bid for a YES buy; YES ask for a NO buy)
            if edge.side == SIDE_YES:
                mk_price = top["bid_e4"] / 100.0
            else:
                mk_price = 100.0 - top["ask_e4"] / 100.0
            morder = ShadowOrder(self.router.new_order_id("SM"), ep.episode_id, sig["signal_id"], a.game_key, spec.ticker, edge.side,
                                 "MAKER", qty, wall_ns, mk_price, mk_price, dict(top), "ENTRY")
            self.router.place_maker(morder, book)
            self.store.append("shadow_orders", rec(morder), wall_ns, a.game_key)
        self._pending_entry_meta[order.order_id] = (a.game_key, ep.episode_id, fv.p_fair, res.p_market_mid, rz.z, spec)
        self._order_sides[order.order_id] = order.side
        a.stats["entries"] += 1
        self.global_stats["entries"] += 1
        self._resolve_due(wall_ns)  # latency-0 scenario fills immediately against the current book

    def _stale_external_filter(self, a: GameActor, spec: MarketSpec) -> list[str]:
        """A large apparent edge coinciding with a frozen sportsbook board is not alpha. Flag when the
        external board is open, unchanged for > 3 polls while the game is live, AND the prior is external."""
        ext = a.external
        if ext.status != "open" or a.state.status != "in" or a.prior.source_margin != "BETONLINE_SPREAD":
            return []
        if ext.poll_count >= 3 and ext.change_count == 0:
            return [gates.LIKELY_STALE_EXTERNAL_QUOTE]
        return []

    # ------------------------------------------------------------------------------ resolution
    def _resolve_due(self, now_ns: int) -> None:
        if self.router.pending:
            books = {}
            for a in self.actors.values():
                books.update(a.books)
            for f in self.router.resolve_due(now_ns, books, fees_for_ticker):
                self._on_fill(f, now_ns)
        for a in self.actors.values():
            if a.counterfactuals:
                self._resolve_counterfactuals(a, now_ns)

    def _on_fill(self, f: ShadowFill, now_ns: int) -> None:
        meta = self._pending_entry_meta.get(f.order_id)
        exit_meta = self._pending_exit_meta.get(f.order_id)
        gk = meta[0] if meta else (exit_meta[0] if exit_meta else None)
        if gk is None:
            return
        a = self.actors[gk]
        purpose = "ENTRY" if meta else ("LOCK" if exit_meta and exit_meta[2].startswith("LOCK:") else "EXIT")
        self.store.append("shadow_fills", {**rec(f), "liquidity": "TAKER", "purpose": purpose, "ticker": self._order_tickers.get(f.order_id)}, now_ns, gk)
        key = str(f.scenario_ms)
        if f.status == "NO_FILL":
            self.global_stats["nofill_by_latency"][key] = self.global_stats["nofill_by_latency"].get(key, 0) + 1
        else:
            self.global_stats["fills_by_latency"][key] = self.global_stats["fills_by_latency"].get(key, 0) + 1
        if meta:
            _, episode_id, p_fair, mid, z, spec = meta
            if f.status == "NO_FILL" or f.scenario_ms not in self.cfg.execution.position_scenarios_ms:
                return
            if a.settled:
                return
            pos = Position(f"{f.order_id}@{f.scenario_ms}", f.scenario_ms, episode_id, gk, spec.ticker, spec, self._order_sides[f.order_id],
                           f.filled_qty, f.avg_price_c, f.fee_c, f.arrival_wall_ns, p_fair, mid, z, "TAKER")
            a.positions.append(pos)
            self.store.append("positions", {**_pos_rec(pos), "event": "OPEN"}, now_ns, gk)
        elif exit_meta:
            _, pos, reason = exit_meta
            if f.status == "NO_FILL":
                # keep the position open; it will be re-evaluated on the next tick
                self.store.append("exits", {"position_id": pos.position_id, "reason": reason, "result": "NO_FILL",
                                            "scenario_ms": f.scenario_ms}, now_ns, gk)
                self._exit_pending.discard(pos.position_id)
                return
            if reason.startswith("LOCK:"):
                hedge_ticker = reason.split(":", 1)[1]
                pos.locked_with = hedge_ticker
                pos.lock_profit_c = 100.0 - pos.entry_price_c - pos.entry_fee_c / max(1, pos.qty) - f.avg_price_c - f.fee_c / max(1, f.filled_qty)
                self._close_position(a, pos, f.avg_price_c, f.fee_c, now_ns, "LOCKED", realized_c=pos.lock_profit_c * pos.qty)
                a.stats["locks"] += 1
                self.global_stats["locks"] += 1
            else:
                self._close_position(a, pos, f.avg_price_c, f.fee_c, now_ns, reason)

    # ----------------------------------------------------------------------------------- exits
    def _evaluate_exit(self, a: GameActor, pos: Position, fv: FairValue, res: Residual, top: dict, wall_ns: int) -> None:
        if pos.position_id in self._exit_pending:
            return
        p_fair = fv.p_fair
        if pos.side == SIDE_YES:
            fair_move_toward_market = (pos.entry_fair - p_fair) * 100.0
            raw_edge_now = 100.0 * p_fair - (top["ask_e4"] / 100.0)
        else:
            fair_move_toward_market = (p_fair - pos.entry_fair) * 100.0
            raw_edge_now = 100.0 * (1.0 - p_fair) - (100.0 - top["bid_e4"] / 100.0)
        if fair_move_toward_market >= self.cfg.execution.invalidation_fair_move_cents and raw_edge_now <= 0:
            self._exit_position(a, pos, top, wall_ns, "THESIS_INVALIDATED")
            return
        self._check_locks(a, pos, wall_ns, allow_basket=False)

    def _timeouts(self, a: GameActor, now_ns: int) -> None:
        for pos in a.open_positions():
            if pos.position_id in self._exit_pending:
                continue
            if now_ns - pos.entry_wall_ns >= self.cfg.execution.max_hold_seconds * 1_000_000_000:
                top = a.tops.get(pos.ticker) or {}
                if top.get("bid_e4") is not None and top.get("ask_e4") is not None:
                    self._exit_position(a, pos, top, now_ns, "TIMEOUT")

    def _close_episode_positions(self, a: GameActor, ep: Episode, wall_ns: int, reason: str, res: Residual, top: dict) -> None:
        for pos in [p for p in a.positions if p.open and p.episode_id == ep.episode_id]:
            self._exit_position(a, pos, top, wall_ns, "RESIDUAL_CONVERGED")

    def _exit_position(self, a: GameActor, pos: Position, top: dict, wall_ns: int, reason: str) -> None:
        if top.get("bid_e4") is None or top.get("ask_e4") is None:
            return
        if pos.position_id in self._exit_pending:
            return
        if pos.side == SIDE_YES:
            exec_c = top["bid_e4"] / 100.0           # sell YES at the bid == buy NO at (100 - bid)
            side = SIDE_NO
            limit_c = 100.0 - exec_c + self.cfg.execution.max_slippage_cents  # NO limit
        else:
            exec_c = 100.0 - top["ask_e4"] / 100.0   # sell NO at the NO bid == buy YES at the ask
            side = SIDE_YES
            limit_c = top["ask_e4"] / 100.0 + self.cfg.execution.max_slippage_cents
        order = ShadowOrder(self.router.new_order_id("SX"), pos.episode_id, "", a.game_key, pos.ticker, side, "TAKER", pos.qty, wall_ns,
                            (100.0 - exec_c) if side == SIDE_NO else exec_c, limit_c, dict(top), "EXIT", pos.scenario_ms)
        self.router.place_taker(order, (pos.scenario_ms,))
        self._order_tickers[order.order_id] = pos.ticker
        self._pending_exit_meta[order.order_id] = (a.game_key, pos, reason)
        self._exit_pending.add(pos.position_id)
        self.store.append("shadow_orders", {**rec(order), "reason": reason}, wall_ns, a.game_key)
        self._resolve_due(wall_ns)

    def _close_position(self, a: GameActor, pos: Position, exit_side_price_c: float, exit_fee_c: float, now_ns: int, reason: str,
                        realized_c: Optional[float] = None) -> None:
        pos.open = False
        pos.exit_wall_ns = now_ns
        pos.exit_reason = reason
        pos.exit_fee_c = exit_fee_c
        if realized_c is None:
            # exit order bought the opposite side at exit_side_price_c: proceeds per contract = 100 - that
            proceeds_c = 100.0 - exit_side_price_c
            pos.exit_price_c = proceeds_c
            realized_c = (proceeds_c - pos.entry_price_c) * pos.qty - pos.entry_fee_c - exit_fee_c
        else:
            pos.exit_price_c = exit_side_price_c
        pos.realized_c = realized_c
        self._exit_pending.discard(pos.position_id)
        a.stats["exits"] += 1
        self.global_stats["exits"] += 1
        key = {"RESIDUAL_CONVERGED": "convergence", "THESIS_INVALIDATED": "invalidation", "TIMEOUT": "timeout"}.get(reason)
        if key:
            a.stats[key] += 1
            self.global_stats[key] += 1
        if pos.scenario_ms == self.cfg.execution.primary_latency_ms:
            self.global_stats["realized_c_primary"] += realized_c
        self.store.append("positions", {**_pos_rec(pos), "event": "CLOSE"}, now_ns, a.game_key)
        self.store.append("exits", {"position_id": pos.position_id, "episode_id": pos.episode_id, "ticker": pos.ticker,
                                    "scenario_ms": pos.scenario_ms, "reason": reason, "realized_c": realized_c,
                                    "hold_ms": (now_ns - pos.entry_wall_ns) / 1e6}, now_ns, a.game_key)
        ep = a.detector.lane(pos.ticker, pos.side).current
        if ep is not None and ep.episode_id == pos.episode_id and reason != "RESIDUAL_CONVERGED":
            st = {"THESIS_INVALIDATED": INVALIDATED, "TIMEOUT": TIMEOUT, "LOCKED": LOCKED, "SETTLED": SETTLED}.get(reason, INVALIDATED)
            a.detector.close(ep, st, reason, now_ns)
            self.store.append("episodes", {**rec(ep), "transition": "CLOSE"}, now_ns, a.game_key)

    def _check_locks(self, a: GameActor, pos: Position, wall_ns: int, allow_basket: bool) -> None:
        if pos.position_id in self._exit_pending:
            return
        fee_per = pos.entry_fee_c / max(1, pos.qty)
        opp = winner_complement_lock(pos.spec, pos.side, pos.entry_price_c, fee_per, a.tops, fees_for_ticker(pos.ticker))
        if (opp is None or opp.profit_c <= 0) and allow_basket:
            opp = basket_lock(pos.spec, pos.side, pos.entry_price_c, fee_per, a.specs, a.tops, fees_for_ticker(pos.ticker))
        if opp is None or opp.profit_c <= 0:
            return
        self.store.append("locks", {**rec(opp), "position_id": pos.position_id, "episode_id": pos.episode_id,
                                    "scenario_ms": pos.scenario_ms}, wall_ns, a.game_key)
        top = a.tops.get(opp.hedge_ticker) or {}
        limit_c = opp.hedge_price_c + self.cfg.execution.max_slippage_cents
        order = ShadowOrder(self.router.new_order_id("SL"), pos.episode_id, "", a.game_key, opp.hedge_ticker, opp.hedge_side, "TAKER",
                            pos.qty, wall_ns, opp.hedge_price_c, limit_c, dict(top), "LOCK", pos.scenario_ms)
        self.router.place_taker(order, (pos.scenario_ms,))
        self._order_tickers[order.order_id] = opp.hedge_ticker
        self._pending_exit_meta[order.order_id] = (a.game_key, pos, f"LOCK:{opp.hedge_ticker}")
        self._exit_pending.add(pos.position_id)
        self.store.append("shadow_orders", {**rec(order), "reason": "LOCK"}, wall_ns, a.game_key)
        self._resolve_due(wall_ns)

    def _settle(self, a: GameActor, m: int, t: int, wall_ns: int, source: str) -> None:
        a.settled = True
        a.final_m, a.final_t = m, t
        labels = {tk: sp.settles_yes(m, t) for tk, sp in a.specs.items()}
        self.store.append("settlement", {"final_margin": m, "final_total": t, "source": source, "labels": labels}, wall_ns, a.game_key)
        for pos in a.open_positions():
            payoff = 100.0 if (pos.spec.settles_yes(m, t) == (pos.side == SIDE_YES)) else 0.0
            realized = (payoff - pos.entry_price_c) * pos.qty - pos.entry_fee_c
            self._exit_pending.discard(pos.position_id)
            self._close_position(a, pos, payoff, 0.0, wall_ns, "SETTLED", realized_c=realized)
        for ln in a.detector.lanes.values():
            if ln.current is not None:
                ep = ln.current
                a.detector.close(ep, SETTLED, "GAME_SETTLED", wall_ns)
                self.store.append("episodes", {**rec(ep), "transition": "CLOSE"}, wall_ns, a.game_key)
        self.router.pending = [p for p in self.router.pending if p.order.game_key != a.game_key]
        self.router.makers = [w for w in self.router.makers if w.order.game_key != a.game_key]

    # ---------------------------------------------------------------------------- counterfactual
    def _schedule_counterfactuals(self, a: GameActor, sig: dict, edge: Edge, wall_ns: int) -> None:
        for h in self.cfg.freshness.counterfactual_horizons_ms:
            a.counterfactuals.append(Counterfactual(wall_ns + int(h) * 1_000_000, int(h), sig["signal_id"], sig["episode_id"],
                                                    sig["market_ticker"], sig["side"], wall_ns, edge.exec_price_c, edge.fee_c,
                                                    sig["fair_probability"], sig["p_market_mid"], sig["z_score"], edge.safe_edge_c))

    def _resolve_counterfactuals(self, a: GameActor, now_ns: int) -> None:
        keep = []
        for cf in a.counterfactuals:
            if cf.due_wall_ns > now_ns:
                keep.append(cf)
                continue
            top = a.tops.get(cf.ticker) or {}
            fv = a.fit.fairs.get(cf.ticker) if a.fit else None
            row = {"signal_id": cf.signal_id, "episode_id": cf.episode_id, "ticker": cf.ticker, "side": cf.side,
                   "horizon_ms": cf.horizon_ms, "due_wall_ns": cf.due_wall_ns, "resolved_wall_ns": now_ns,
                   "lag_ms": (now_ns - cf.due_wall_ns) / 1e6, "bid_e4": top.get("bid_e4"), "ask_e4": top.get("ask_e4"),
                   "bid_qty_h": top.get("bid_qty_h"), "ask_qty_h": top.get("ask_qty_h"), "synced": top.get("synced"),
                   "order_qty": self.cfg.execution.order_qty}
            if fv is not None and top.get("bid_e4") is not None and top.get("ask_e4") is not None and top["ask_e4"] > top["bid_e4"]:
                res = residual(fv, top["bid_e4"], top["ask_e4"])
                eds = edges(fv, top["bid_e4"], top["ask_e4"], top.get("bid_qty_h", 0), top.get("ask_qty_h", 0), self.cfg.signal, fees_for_ticker(cf.ticker))
                e = eds.get(cf.side)
                if cf.side == SIDE_YES:
                    mark_c = top["bid_e4"] / 100.0
                    pnl = mark_c - cf.entry_exec_price_c - cf.entry_fee_c
                else:
                    mark_c = 100.0 - top["ask_e4"] / 100.0
                    pnl = mark_c - cf.entry_exec_price_c - cf.entry_fee_c
                still = abs(res.z) >= self.cfg.signal.z_entry and e is not None and e.safe_edge_c > self.cfg.signal.min_safe_edge_cents
                depth_h = top.get("ask_qty_h", 0) if cf.side == SIDE_YES else top.get("bid_qty_h", 0)
                accessible = bool(e is not None and e.safe_edge_c > 0 and (depth_h or 0) >= self.cfg.execution.order_qty * 100)
                row.update({"accessible": accessible, "depth_h": depth_h,
                            "fair": fv.p_fair, "fair_lcb": fv.p_lcb, "fair_ucb": fv.p_ucb, "logit_residual": res.logit_residual,
                            "z": res.z, "rv_score": res.rv_score, "safe_edge": None if e is None else e.safe_edge_c,
                            "signal_still_exists": still, "hypothetical_pnl_c": pnl, "mark_c": mark_c,
                            "converged": abs(res.z) <= self.cfg.signal.z_exit,
                            "fair_moved_more_than_market": abs(fv.p_fair - cf.entry_fair) >= abs(res.p_market_mid - cf.entry_mid),
                            "fair_delta": fv.p_fair - cf.entry_fair, "market_delta": res.p_market_mid - cf.entry_mid})
            else:
                row.update({"unavailable": True})
            a.stats["cf"] += 1
            self.store.append("counterfactual", row, now_ns, a.game_key)
        a.counterfactuals = keep

    # ---------------------------------------------------------------------- cross-venue diag
    def _cross_venue_diagnostic(self, a: GameActor, wall_ns: int) -> None:
        """BetOnline same-family line vs the Kalshi contract at the same strike. Logged only; never
        mixed with STRUCTURAL_RV statistics and never traded."""
        ext = a.external
        if ext.status != "open":
            return
        rows = []
        if ext.spread_home_line is not None and ext.spread_home_novig is not None:
            k = -float(ext.spread_home_line)
            for tk, sp in a.specs.items():
                if sp.family == "spread" and sp.is_home and abs(float(sp.strike) - k) < 1e-9:
                    rows.append((tk, ext.spread_home_novig))
                elif sp.family == "spread" and not sp.is_home and abs(float(sp.strike) + k) < 1e-9:
                    rows.append((tk, 1.0 - ext.spread_home_novig))
        if ext.total_line is not None and ext.total_over_novig is not None:
            for tk, sp in a.specs.items():
                if sp.family == "total" and abs(float(sp.strike) - float(ext.total_line)) < 1e-9:
                    rows.append((tk, ext.total_over_novig))
        if ext.ml_home_novig is not None:
            for tk, sp in a.specs.items():
                if sp.family == FAMILY_WINNER:
                    rows.append((tk, ext.ml_home_novig if sp.is_home else 1.0 - ext.ml_home_novig))
        for tk, p_ext in rows:
            top = a.tops.get(tk) or {}
            if top.get("bid_e4") is None or top.get("ask_e4") is None:
                continue
            mid = (top["bid_e4"] + top["ask_e4"]) / 2.0 / 10_000.0
            self.store.append("signals", {"signal_type": SIGNAL_CROSS_VENUE, "game_key": a.game_key, "market_ticker": tk,
                                          "timestamp_ns": wall_ns, "external_version": ext.version, "p_external_novig": p_ext,
                                          "p_kalshi_mid": mid, "bid_e4": top["bid_e4"], "ask_e4": top["ask_e4"],
                                          "diff_c": (mid - p_ext) * 100.0, "external_age_ms": (wall_ns - ext.observed_wall_ns) / 1e6,
                                          "trade_candidate": False, "shadow_order_generated": False, "mode": MODE},
                              wall_ns, a.game_key)

    # ---------------------------------------------------------------------------------- status
    def summary(self, now_ns: int) -> dict:
        games = {}
        for gk, a in self.actors.items():
            fits = {} if a.fit is None else {v: {"mu": round(f.mu, 2), "sigma": round(f.sigma, 2), "n": f.n_points} for v, f in a.fit.fits_full.items()}
            fair_ml = None
            exec_prices = {}
            z_summary = {}
            if a.fit is not None:
                for tk, sp in a.specs.items():
                    if sp.family == FAMILY_WINNER and sp.is_home:
                        fv = a.fit.fairs.get(tk)
                        fair_ml = None if fv is None else round(fv.p_fair, 4)
                for tk, fv in a.fit.fairs.items():
                    top = a.tops.get(tk) or {}
                    if top.get("bid_e4") is not None and top.get("ask_e4") is not None and top["ask_e4"] > top["bid_e4"]:
                        r = residual(fv, top["bid_e4"], top["ask_e4"])
                        z_summary[tk] = round(r.z, 2)
                        exec_prices[tk] = [top["bid_e4"] // 100, top["ask_e4"] // 100]
            zs = sorted(z_summary.items(), key=lambda kv: -abs(kv[1]))[:5]
            open_pos = a.open_positions(self.cfg.execution.primary_latency_ms)
            unreal = 0.0
            for pos in open_pos:
                top = a.tops.get(pos.ticker) or {}
                if pos.side == SIDE_YES and top.get("bid_e4") is not None:
                    unreal += (top["bid_e4"] / 100.0 - pos.entry_price_c) * pos.qty
                elif pos.side == SIDE_NO and top.get("ask_e4") is not None:
                    unreal += ((100.0 - top["ask_e4"] / 100.0) - pos.entry_price_c) * pos.qty
            games[gk] = {
                "matchup": f"{a.away} @ {a.home}", "status": a.state.status, "period": a.state.period, "clock_s": a.state.clock_s,
                "score": [a.state.away_score, a.state.home_score],
                "markets_mapped": len(a.specs), "books_synced": sum(1 for b in a.books.values() if b.synced),
                "betonline": {"status": a.external.status, "age_ms": None if not a.external.observed_wall_ns else round((now_ns - a.external.observed_wall_ns) / 1e6),
                              "spread_home": a.external.spread_home_line, "total": a.external.total_line, "changes": a.external.change_count},
                "model_version": active_model_version(self.cfg.model), "prior": {"mu_margin": round(a.prior.mu_margin, 2), "mu_total": round(a.prior.mu_total, 2),
                                                           "source": f"{a.prior.source_margin}/{a.prior.source_total}", "frozen": a.prior.frozen},
                "fits": fits, "fair_home_ml": fair_ml, "fit_id": a.fit_counter,
                "fair_age_ms": None if a.fit is None else round((now_ns - a.fit.computed_wall_ns) / 1e6),
                "top_abs_z": zs, "exec_prices_top": {tk: exec_prices.get(tk) for tk, _ in zs},
                "episodes_active": a.detector.active_count(), "open_positions_primary": len(open_pos), "unrealized_c_primary": round(unreal, 2),
                "gate": gates.game_gate_reasons(now_ns, a, self.cfg.freshness, self.cfg.model, self.kalshi_alive_wall_ns) or ["READY"],
                "warm": a.warm, "snapshotted": len(a.snapshotted),
                "kalshi_age_ms": None if not a.last_kalshi_wall_ns else round((now_ns - a.last_kalshi_wall_ns) / 1e6),
                "game_state_age_ms": None if not a.state.wall_ns else round((now_ns - a.state.wall_ns) / 1e6),
                "stats": dict(a.stats), "settled": a.settled,
            }
        return {"bot_id": BOT_ID, "mode": MODE, "live_execution": LIVE_EXECUTION, "engine_version": ENGINE_VERSION,
                "model_version": active_model_version(self.cfg.model), "calibration_version": self.cfg.model.calibration_version,
                "calibration_hash": self.cfg.model.calibration_hash, "code_commit": self.code_commit, "games_monitored": len(self.actors), "events_seen": self.events_seen,
                "global": dict(self.global_stats), "pending_fills": len(self.router.pending), "resting_makers": len(self.router.makers),
                "live_submission_calls": self.router.live_submission_calls, "games": games}


# ----------------------------------------------------------------------------------- helpers
def _game_key_of(ticker: str) -> Optional[str]:
    ev = ticker.rsplit("-", 1)[0] if "-" in ticker else ticker
    ek = parse_event_ticker(ev)
    return None if ek is None else ek.game_key



def _code_commit() -> str:
    """GIT_SHA shipped in the bundle (host) or the repo HEAD (research host); never empty."""
    import os
    from pathlib import Path
    for cand in (Path(__file__).resolve().parents[2] / "GIT_SHA", Path(__file__).resolve().parents[3] / "GIT_SHA"):
        if cand.is_file():
            return cand.read_text().strip()[:12]
    try:
        import subprocess
        return subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True, timeout=5,
                              cwd=str(Path(__file__).resolve().parent)).stdout.strip() or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def _midgame_no_prior(cfg, version: int) -> Prior:
    """No pregame information available: zero drift with a wide mean uncertainty (the ladder dominates)."""
    return Prior(mu_margin=0.0, mu_total=cfg.default_total, sigma_margin=cfg.sigma_margin_full, sigma_total=cfg.sigma_total_full,
                 mu_margin_sd=10.0, mu_total_sd=15.0, source_margin="MIDGAME_START_NO_PRIOR", source_total="MIDGAME_START_NO_PRIOR",
                 version=version, calibration=cfg.calibration_version)


def _prior_id(game_key: str, prior: Prior) -> str:
    import hashlib
    payload = f"{prior.mu_margin:.4f}|{prior.mu_total:.4f}|{prior.sigma_margin:.4f}|{prior.sigma_total:.4f}|{prior.source_margin}|{prior.source_total}"
    return f"{game_key}|v{prior.version}|{hashlib.sha256(payload.encode()).hexdigest()[:12]}"


def _pos_rec(pos: Position) -> dict:
    d = rec(pos)
    d["spec"] = pos.spec.ticker
    return d
