"""BetOnline NBA board feed V2, built on the EXISTING scraper (roller.ontologic_x.betonline).

Source (verified 2026-10-08): the public offering API ``POST /api/offering/Sports/offering-by-league``
with ``Sport=Basketball`` and league keys ``NBA`` (regular-season board) and ``Preseason``
(preseason board). The league payload itself carries the full-game spread, moneyline and total
for every listed game, so one request per league key per poll gives the whole board; ``get-event``
is fetched only occasionally for ``EventStatus``. Games are removed from the board at tip
(pregame-only path); this is measured per game, not assumed.

Freshness states (per game board): BETONLINE_FRESH, BETONLINE_UNCHANGED, BETONLINE_STALE,
BETONLINE_SUSPENDED, BETONLINE_MISSING, BETONLINE_ERROR, BETONLINE_PRETIP, BETONLINE_POSTTIP_ACTIVE,
BETONLINE_POSTTIP_FROZEN. UNCHANGED is never promoted to STALE on elapsed time alone: STALE needs
elapsed time beyond ``stale_after_s`` AND evidence that the feed was alive (other boards changed).
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Optional

from roller.nba_rv_theory.devig import devig_pair
from roller.ontologic_x.betonline.client import Client, CollectionBlocked, CollectionFailed
from roller.ontologic_x.betonline.parse import iter_league_games, parse_bundle

LEAGUE_KEYS = ("NBA", "Preseason")
S_FRESH = "BETONLINE_FRESH"
S_UNCHANGED = "BETONLINE_UNCHANGED"
S_STALE = "BETONLINE_STALE"
S_SUSPENDED = "BETONLINE_SUSPENDED"
S_MISSING = "BETONLINE_MISSING"
S_ERROR = "BETONLINE_ERROR"
S_PRETIP = "BETONLINE_PRETIP"
S_POSTTIP_ACTIVE = "BETONLINE_POSTTIP_ACTIVE"
S_POSTTIP_FROZEN = "BETONLINE_POSTTIP_FROZEN"


def _f(x) -> Optional[float]:
    if x is None or x == "":
        return None
    try:
        return float(Decimal(str(x)))
    except Exception:
        return None


def _i(x) -> Optional[int]:
    f = _f(x)
    return None if f is None else int(round(f))


@dataclass(slots=True)
class Board:
    """Canonical full-game board for one BetOnline event (raw odds preserved)."""
    provider_event_id: str
    league_key: str
    home_team: str
    away_team: str
    wager_cutoff: Optional[str]
    status: str                       # open | MARKET_SUSPENDED | UNAVAILABLE | PARTIAL
    event_status: str
    spread_home_line: Optional[float] = None
    spread_home_american: Optional[int] = None
    spread_away_american: Optional[int] = None
    total_line: Optional[float] = None
    total_over_american: Optional[int] = None
    total_under_american: Optional[int] = None
    ml_home_american: Optional[int] = None
    ml_away_american: Optional[int] = None
    spread_devig: Optional[dict] = None     # implied_a (home) / implied_b (away) / overround / proportional_* / power_*
    total_devig: Optional[dict] = None      # a = over, b = under
    ml_devig: Optional[dict] = None         # a = home, b = away

    # compatibility fields used by the engine prior (proportional method, as V1)
    @property
    def spread_home_novig(self) -> Optional[float]:
        return None if not self.spread_devig else self.spread_devig["proportional_a"]

    @property
    def total_over_novig(self) -> Optional[float]:
        return None if not self.total_devig else self.total_devig["proportional_a"]

    @property
    def ml_home_novig(self) -> Optional[float]:
        return None if not self.ml_devig else self.ml_devig["proportional_a"]

    def canonical(self) -> dict:
        d = asdict(self)
        d["spread_home_novig"] = self.spread_home_novig
        d["total_over_novig"] = self.total_over_novig
        d["ml_home_novig"] = self.ml_home_novig
        d["overround_spread"] = None if not self.spread_devig else self.spread_devig["overround"]
        d["overround_total"] = None if not self.total_devig else self.total_devig["overround"]
        d["overround_ml"] = None if not self.ml_devig else self.ml_devig["overround"]
        return d

    def price_key(self) -> tuple:
        """What counts as a change: lines and prices (not timestamps)."""
        return (self.status, self.spread_home_line, self.spread_home_american, self.spread_away_american, self.total_line,
                self.total_over_american, self.total_under_american, self.ml_home_american, self.ml_away_american)


def board_from_game(game: dict, league_key: str, event_payload: Optional[dict] = None) -> tuple[Board, list[dict]]:
    rows, _cov = parse_bundle(game, event_payload, None, event_ok=True, linked_ok=False)
    fg = [r for r in rows if r.get("period") == "game" and r.get("market_family") in ("spread", "total", "moneyline")]
    by = {(r["market_family"], r["side"]): r for r in fg}
    sh, sa = by.get(("spread", "home")), by.get(("spread", "away"))
    to, tu = by.get(("total", "over")), by.get(("total", "under"))
    mh, ma = by.get(("moneyline", "home")), by.get(("moneyline", "away"))
    def open_(r):
        return r is not None and r.get("status") == "open"
    status = "open" if (open_(sh) or open_(to) or open_(mh)) else (fg[0]["status"] if fg else "UNAVAILABLE")
    if any(r.get("status") == "MARKET_SUSPENDED" for r in fg if r):
        status = "MARKET_SUSPENDED"
    b = Board(
        provider_event_id=str(game.get("GameId")), league_key=league_key, home_team=str(game.get("HomeTeam") or ""),
        away_team=str(game.get("AwayTeam") or ""), wager_cutoff=(sh or to or mh or {}).get("wager_cutoff") if fg else None,
        status=status, event_status=str((event_payload or {}).get("EventStatus") or "ACTIVE"),
        spread_home_line=_f(sh.get("line")) if open_(sh) else None,
        spread_home_american=_i(sh.get("american")) if open_(sh) else None,
        spread_away_american=_i(sa.get("american")) if open_(sa) else None,
        total_line=_f(to.get("line")) if open_(to) else None,
        total_over_american=_i(to.get("american")) if open_(to) else None,
        total_under_american=_i(tu.get("american")) if open_(tu) else None,
        ml_home_american=_i(mh.get("american")) if open_(mh) else None,
        ml_away_american=_i(ma.get("american")) if open_(ma) else None,
    )
    if open_(sh) and open_(sa):
        b.spread_devig = devig_pair(b.spread_home_american, b.spread_away_american)
    if open_(to) and open_(tu):
        b.total_devig = devig_pair(b.total_over_american, b.total_under_american)
    if open_(mh) and open_(ma):
        b.ml_devig = devig_pair(b.ml_home_american, b.ml_away_american)
    return b, fg


@dataclass
class BoardTrack:
    """Freshness bookkeeping for one BetOnline event (section 5 of the V2 brief)."""
    provider_event_id: str
    first_seen_wall_ns: int = 0
    last_seen_wall_ns: int = 0
    last_change_wall_ns: int = 0
    identical_since_wall_ns: int = 0
    change_count: int = 0
    poll_count: int = 0
    consecutive_failures: int = 0
    last_key: Optional[tuple] = None
    last_board: Optional[dict] = None
    missing_since_wall_ns: int = 0
    post_tip_changes: int = 0
    state: str = S_MISSING
    history: list = field(default_factory=list)     # (wall_ns, spread_home_line, total_line, ml_home_novig) on change only


@dataclass
class SourceHealth:
    polls: int = 0
    successes: int = 0
    blocked: int = 0
    failures: int = 0
    last_ok_wall_ns: int = 0
    last_error: Optional[str] = None
    last_latency_ms: Optional[float] = None
    games_listed: int = 0
    changes_detected: int = 0
    post_tip_changes: int = 0
    current_interval_s: Optional[float] = None
    league_keys: tuple = LEAGUE_KEYS

    def as_dict(self) -> dict:
        d = asdict(self)
        d["success_rate"] = None if not self.polls else round(self.successes / self.polls, 3)
        d["last_ok_age_ms"] = None if not self.last_ok_wall_ns else round((time.time_ns() - self.last_ok_wall_ns) / 1e6)
        return d


class BetOnlineFeed:
    """Blocking poller (run in a thread). ``poll()`` returns raw payloads + boards + per-event tracks."""

    def __init__(self, client: Optional[Client] = None, league_keys=LEAGUE_KEYS, stale_after_s: float = 900.0,
                 event_refresh_s: float = 120.0) -> None:
        self.client = client or Client(timeout=20, retries=1)
        self.league_keys = tuple(league_keys)
        self.stale_after_s = stale_after_s
        self.event_refresh_s = event_refresh_s
        self.health = SourceHealth(league_keys=self.league_keys)
        self.backoff_until = 0.0
        self.tracks: dict[str, BoardTrack] = {}
        self._payload_hashes: dict[str, str] = {}
        self._event_fetched_mono: dict[str, float] = {}

    def _league(self, key: str) -> dict:
        return self.client._post("/api/offering/Sports/offering-by-league",
                                 {"Sport": "Basketball", "League": key, "ScheduleText": None, "Period": 0, "filterTime": 0})

    def poll(self, tipped_ids: Optional[set] = None, event_ids: Optional[set] = None) -> dict:
        """One cycle over every league key. ``tipped_ids`` = provider ids of games already in play
        (for POSTTIP states); ``event_ids`` = ids whose get-event should be refreshed this cycle."""
        now_mono = time.monotonic()
        if now_mono < self.backoff_until:
            return {"skipped": True, "reason": "BACKOFF", "backoff_s": round(self.backoff_until - now_mono, 1)}
        self.health.polls += 1
        t0 = time.time_ns()
        leagues: dict[str, dict] = {}
        changed_payloads: dict[str, dict] = {}
        games: list[tuple[str, dict]] = []
        for key in self.league_keys:
            try:
                payload = self._league(key)
            except CollectionBlocked as exc:
                self.health.blocked += 1
                self.health.last_error = f"BLOCKED_{exc.status}"
                self.backoff_until = time.monotonic() + 600
                for tr in self.tracks.values():
                    tr.consecutive_failures += 1
                    tr.state = S_ERROR
                return {"skipped": True, "reason": self.health.last_error}
            except CollectionFailed as exc:
                self.health.failures += 1
                self.health.last_error = exc.detail
                self.backoff_until = time.monotonic() + min(300, 15 * (1 + self.health.failures % 10))
                for tr in self.tracks.values():
                    tr.consecutive_failures += 1
                    tr.state = S_ERROR
                return {"skipped": True, "reason": self.health.last_error}
            leagues[key] = payload
            h = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            if self._payload_hashes.get(key) != h:
                self._payload_hashes[key] = h
                changed_payloads[key] = {"sha256": h, "payload": payload}
            for g in iter_league_games(payload):
                games.append((key, g))
        t1 = time.time_ns()
        events: dict[str, dict] = {}
        boards: dict[str, Board] = {}
        rows: dict[str, list] = {}
        seen: set[str] = set()
        tipped = tipped_ids or set()
        for key, g in games:
            gid = str(g.get("GameId"))
            seen.add(gid)
            ev_payload = None
            if event_ids and gid in event_ids and now_mono - self._event_fetched_mono.get(gid, 0.0) >= self.event_refresh_s:
                try:
                    ev_payload = self.client.event(int(gid))
                    events[gid] = ev_payload
                    self._event_fetched_mono[gid] = time.monotonic()
                except CollectionBlocked as exc:
                    self.health.blocked += 1
                    self.health.last_error = f"BLOCKED_{exc.status}"
                    self.backoff_until = time.monotonic() + 600
                    break
                except CollectionFailed as exc:
                    self.health.last_error = exc.detail
            board, fg = board_from_game(g, key, ev_payload)
            boards[gid] = board
            rows[gid] = fg
        t2 = time.time_ns()
        # freshness bookkeeping
        any_change = False
        for gid, board in boards.items():
            tr = self.tracks.get(gid)
            if tr is None:
                tr = self.tracks[gid] = BoardTrack(gid, first_seen_wall_ns=t2, identical_since_wall_ns=t2)
            tr.poll_count += 1
            tr.consecutive_failures = 0
            tr.last_seen_wall_ns = t2
            tr.missing_since_wall_ns = 0
            key_now = board.price_key()
            changed = tr.last_key is not None and key_now != tr.last_key
            if tr.last_key is None or changed:
                tr.last_change_wall_ns = t2
                tr.identical_since_wall_ns = t2
                if changed:
                    tr.change_count += 1
                    any_change = True
                    self.health.changes_detected += 1
                    if gid in tipped:
                        tr.post_tip_changes += 1
                        self.health.post_tip_changes += 1
                tr.history.append((t2, board.spread_home_line, board.total_line, board.ml_home_novig))
                if len(tr.history) > 500:
                    del tr.history[:100]
            tr.last_key = key_now
            tr.last_board = board.canonical()
            if board.status == "MARKET_SUSPENDED":
                tr.state = S_SUSPENDED
            elif gid in tipped:
                tr.state = S_POSTTIP_ACTIVE if changed else S_POSTTIP_FROZEN
            elif tr.last_key is None or changed or tr.change_count == 0 and tr.poll_count == 1:
                tr.state = S_FRESH
            else:
                tr.state = S_UNCHANGED
        for gid, tr in self.tracks.items():
            if gid in seen:
                continue
            if not tr.missing_since_wall_ns:
                tr.missing_since_wall_ns = t2
            tr.poll_count += 1
            tr.state = S_POSTTIP_FROZEN if gid in tipped else S_MISSING
        if any_change:
            # a board unchanged for a long time while others moved is the stale pattern
            for gid, tr in self.tracks.items():
                if gid in seen and tr.state == S_UNCHANGED and (t2 - tr.identical_since_wall_ns) / 1e9 > self.stale_after_s:
                    tr.state = S_STALE
        self.health.successes += 1
        self.health.last_ok_wall_ns = t2
        self.health.last_latency_ms = (t1 - t0) / 1e6
        self.health.games_listed = len(boards)
        return {"skipped": False, "leagues": leagues, "changed_payloads": changed_payloads, "games": [g for _, g in games],
                "events": events, "boards": boards, "rows": rows, "request_start_ns": t0, "league_end_ns": t1, "response_end_ns": t2}

    def track(self, gid: str) -> Optional[BoardTrack]:
        return self.tracks.get(gid)


def cadence_for_seconds_to_tip(seconds_to_tip: Optional[float], cadence: dict) -> float:
    """Poll interval for one game from the configured table (seconds). ``cadence`` keys:
    far, near, close, imminent, posttip, posttip_late (see FeedConfig)."""
    if seconds_to_tip is None:
        return cadence["far"]
    if seconds_to_tip > 6 * 3600:
        return cadence["far"]
    if seconds_to_tip > 3600:
        return cadence["near"]
    if seconds_to_tip > 600:
        return cadence["close"]
    if seconds_to_tip > 0:
        return cadence["imminent"]
    if seconds_to_tip > -1800:
        return cadence["posttip"]
    return cadence["posttip_late"]
