"""BetOnline full-game feed built on the EXISTING scraper (roller.ontologic_x.betonline). Nothing is
rewritten: ``Client`` fetches the public offering API, ``parse_bundle`` normalizes it. This module
adds polling, raw retention, full-game extraction and source-health statistics.

Audit (2026-10-07, see docs/operations/NBA_RV_THEORY.md): the offering API lists only the
regular-season board (no preseason games), prices spread + total early and the moneyline later;
``LiveBettingID`` is null and the live-betting endpoints answer 403, so in-play lines are NOT
exposed by this scraper. The feed is therefore a PREGAME prior source; whether lines move in-play
is measured, not assumed (``identical_since`` / ``change_count``).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from roller.ontologic_x.betonline.client import Client, CollectionBlocked, CollectionFailed
from roller.ontologic_x.betonline.parse import iter_league_games, parse_bundle


@dataclass(slots=True)
class BoardRow:
    provider_event_id: str
    home_team: str
    away_team: str
    wager_cutoff: Optional[str]
    spread_home_line: Optional[float]
    spread_home_novig: Optional[float]
    spread_home_american: Optional[int]
    spread_away_american: Optional[int]
    total_line: Optional[float]
    total_over_novig: Optional[float]
    total_over_american: Optional[int]
    total_under_american: Optional[int]
    ml_home_novig: Optional[float]
    ml_home_american: Optional[int]
    ml_away_american: Optional[int]
    overround_spread: Optional[float]
    overround_total: Optional[float]
    overround_ml: Optional[float]
    status: str
    event_status: str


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


def _overround(a: Optional[str], b: Optional[str]) -> Optional[float]:
    fa, fb = _f(a), _f(b)
    return None if fa is None or fb is None else fa + fb - 1.0


def full_game_board(game: dict, event_payload: Optional[dict], event_ok: bool) -> tuple[BoardRow, list[dict]]:
    """Extract the full-game spread/total/moneyline rows. Returns (board, parsed_rows_full_game)."""
    rows, _cov = parse_bundle(game, event_payload, None, event_ok=event_ok, linked_ok=False)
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
    board = BoardRow(
        provider_event_id=str(game.get("GameId")), home_team=str(game.get("HomeTeam") or ""), away_team=str(game.get("AwayTeam") or ""),
        wager_cutoff=(sh or to or mh or {}).get("wager_cutoff") if fg else None,
        spread_home_line=_f(sh.get("line")) if open_(sh) else None,
        spread_home_novig=_f(sh.get("no_vig_probability")) if open_(sh) else None,
        spread_home_american=_i(sh.get("american")) if open_(sh) else None,
        spread_away_american=_i(sa.get("american")) if open_(sa) else None,
        total_line=_f(to.get("line")) if open_(to) else None,
        total_over_novig=_f(to.get("no_vig_probability")) if open_(to) else None,
        total_over_american=_i(to.get("american")) if open_(to) else None,
        total_under_american=_i(tu.get("american")) if open_(tu) else None,
        ml_home_novig=_f(mh.get("no_vig_probability")) if open_(mh) else None,
        ml_home_american=_i(mh.get("american")) if open_(mh) else None,
        ml_away_american=_i(ma.get("american")) if open_(ma) else None,
        overround_spread=_overround(sh.get("implied"), sa.get("implied")) if open_(sh) and open_(sa) else None,
        overround_total=_overround(to.get("implied"), tu.get("implied")) if open_(to) and open_(tu) else None,
        overround_ml=_overround(mh.get("implied"), ma.get("implied")) if open_(mh) and open_(ma) else None,
        status=status, event_status=str((event_payload or {}).get("EventStatus") or "ACTIVE"),
    )
    return board, fg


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

    def as_dict(self) -> dict:
        return {"polls": self.polls, "successes": self.successes, "blocked": self.blocked, "failures": self.failures,
                "success_rate": None if not self.polls else round(self.successes / self.polls, 3),
                "last_ok_age_ms": None if not self.last_ok_wall_ns else round((time.time_ns() - self.last_ok_wall_ns) / 1e6),
                "last_error": self.last_error, "last_latency_ms": self.last_latency_ms, "games_listed": self.games_listed}


class BetOnlineFeed:
    """Blocking poller (run it in a thread). ``poll(wanted_ids)`` returns raw payloads + boards."""

    def __init__(self, client: Optional[Client] = None) -> None:
        self.client = client or Client(timeout=20, retries=1)
        self.health = SourceHealth()
        self.backoff_until = 0.0

    def poll(self, fetch_event_for: Optional[set] = None, max_events: int = 20) -> dict:
        """One cycle. Returns {"league": raw, "games": [game rows], "events": {id: raw}, "boards": {id: BoardRow}, ...}.
        A blocked read backs off (never hammers the host); one event failure does not fail the cycle."""
        now = time.monotonic()
        if now < self.backoff_until:
            return {"skipped": True, "reason": "BACKOFF"}
        self.health.polls += 1
        t0 = time.time_ns()
        try:
            league = self.client.league(0)
        except CollectionBlocked as exc:
            self.health.blocked += 1
            self.health.last_error = f"BLOCKED_{exc.status}"
            self.backoff_until = now + 600
            return {"skipped": True, "reason": self.health.last_error}
        except CollectionFailed as exc:
            self.health.failures += 1
            self.health.last_error = exc.detail
            self.backoff_until = now + 60
            return {"skipped": True, "reason": self.health.last_error}
        t1 = time.time_ns()
        games = iter_league_games(league)
        self.health.games_listed = len(games)
        events: dict = {}
        boards: dict = {}
        fg_rows: dict = {}
        n = 0
        for g in games:
            gid = str(g.get("GameId"))
            ev_payload = None
            ok = True
            if fetch_event_for is not None and gid in fetch_event_for and n < max_events:
                n += 1
                try:
                    ev_payload = self.client.event(int(gid))
                    events[gid] = ev_payload
                except CollectionBlocked as exc:
                    self.health.blocked += 1
                    self.health.last_error = f"BLOCKED_{exc.status}"
                    self.backoff_until = time.monotonic() + 600
                    break
                except CollectionFailed as exc:
                    ok = False
                    self.health.last_error = exc.detail
            board, rows = full_game_board(g, ev_payload, event_ok=ok)
            boards[gid] = board
            fg_rows[gid] = rows
        t2 = time.time_ns()
        self.health.successes += 1
        self.health.last_ok_wall_ns = t2
        self.health.last_latency_ms = (t1 - t0) / 1e6
        return {"skipped": False, "league": league, "games": games, "events": events, "boards": boards, "rows": fg_rows,
                "request_start_ns": t0, "league_end_ns": t1, "response_end_ns": t2}
