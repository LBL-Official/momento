"""Discovery: ESPN scoreboards + Kalshi public events -> per-day registry files.

Idempotent and failure-tolerant. A failed ESPN or Kalshi fetch never removes or weakens a
registry entry (``registry.merge_game`` keeps a prior mapping unless the new one is strictly
better). Kalshi games are registered even when ESPN mapping fails (``espn_game_id`` null,
confidence UNMAPPED/AMBIGUOUS) so their books are archived regardless; ``summary['unmapped']``
is alert-able and a later pass that maps the game bumps the day's ``generation`` and appends
to ``registry/mappings.jsonl``.

Pair validation follows ``apps/nba-001/src/v1/discovery.rs`` (exactly two markets, equal
``exchange_index``, mutually exclusive). A pair that fails validation is still registered with
all its market tickers (an archive should not drop a game because of a routing flag) but is
reported in ``summary['pair_issues']`` and is never mapped to ESPN unless it has two markets.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable

from . import mapping as M
from .config import SERIES_BY_SPORT, ArchiveConfig
from .espn import S_FINAL, S_LIVE, S_SCHEDULED, EspnClient, StateRow, normalize_scoreboard
from .http_common import HttpUnavailable
from .kalshi_public import KalshiHttpError, KalshiPublic
from .registry import GameUpdate, RegistryStore
from .teams import is_p5
from .time_common import ET, UTC, daterange, et_date, fmt_utc, parse_utc, utc_now

KALSHI_FINAL_STATUSES = frozenset({"finalized", "settled", "closed", "determined"})
BOARD_PAD_DAYS = {"NBA": 1, "NCAAB": 0}   # extra scoreboard days around the window (for the +/-1 rule)
STATUSES = ("open", "closed", "settled")


@dataclass
class Fetchers:
    """Injectable I/O. Both callables return parsed JSON and raise on failure."""
    espn_scoreboard: Callable[[str, date], dict]
    kalshi_events: Callable[[str, str, str | None], dict]   # (series, status, cursor) -> one page


def default_fetchers(config: ArchiveConfig, espn: EspnClient, kalshi: KalshiPublic) -> Fetchers:
    def espn_scoreboard(sport: str, d: date) -> dict:
        res = espn.scoreboard(sport, d, dedupe=True, record=False)
        res.raise_for_status()
        obj = res.json()
        if not isinstance(obj, dict):
            raise HttpUnavailable(res.status, "NON_OBJECT_JSON", res.url)
        return obj

    def kalshi_events(series: str, status: str, cursor: str | None) -> dict:
        return kalshi.events(series, status=status, nested=True, limit=200, cursor=cursor)

    return Fetchers(espn_scoreboard, kalshi_events)


# ================================================================== pieces


def _today_et(now: datetime) -> date:
    return et_date(now)


def kalshi_state(markets: list[dict], now: datetime, start: datetime | None) -> str:
    statuses = {str(m.get("status", "")).lower() for m in markets}
    if statuses and statuses <= KALSHI_FINAL_STATUSES:
        return S_FINAL
    if start is not None and now >= start:
        return S_LIVE
    return S_SCHEDULED


def _estimate_or_default(markets: list[dict], parsed: M.ParsedTicker) -> tuple[datetime, str]:
    est = M.estimate_start(markets)
    if est is not None:
        return est, "KALSHI_OCCURRENCE_MINUS_3H"
    # last resort: 19:00 ET on the ticker date
    return datetime(parsed.date.year, parsed.date.month, parsed.date.day, 19, 0, tzinfo=ET).astimezone(UTC), \
        "TICKER_DATE_1900_ET"


def build_update(config: ArchiveConfig, event: dict, pair: M.DiscoveredPair, parsed: M.ParsedTicker,
                 mapping: M.Mapping, now: datetime) -> GameUpdate:
    markets = event.get("markets") or []
    tickers_raw = tuple(m.get("ticker") for m in markets if m.get("ticker"))
    two = tuple(tickers_raw) if len(tickers_raw) == 2 else None
    tickers = M.order_tickers(parsed, two) if two else sorted(tickers_raw)
    comp = (event.get("product_metadata") or {}).get("competition")

    est_basis = None
    start = parse_utc(mapping.scheduled_start_utc) if mapping.mapped else None
    if start is not None:
        sched = et_date(start)
    else:
        start, est_basis = _estimate_or_default(markets, parsed)
        sched = parsed.date
    frm, until = M.compute_window(start, config)

    k_state = kalshi_state(markets, now, start)
    state = mapping.espn_state if mapping.mapped and mapping.espn_state else k_state
    if k_state == S_FINAL and state in (S_SCHEDULED, S_LIVE):
        state = S_FINAL                                   # Kalshi settled: the market life is over
    phase = M.season_phase(parsed.sport, sched, espn_season_type=mapping.espn_season_type, competition=comp,
                           calendar=config.phase_calendar)
    exch = pair.exchange_index
    if exch is None:
        idxs = {m.get("exchange_index") for m in markets}
        exch = idxs.pop() if len(idxs) == 1 and isinstance(next(iter(idxs), None), int) else event.get("exchange_index")
    game = {
        "game_key": parsed.event_ticker, "sport": parsed.sport, "season": config.season, "season_phase": phase,
        "kalshi_event": parsed.event_ticker, "kalshi_series": parsed.series, "tickers": list(tickers),
        "exchange_index": exch if isinstance(exch, int) else None,
        "away_code": mapping.away_code, "home_code": mapping.home_code,
        "espn_game_id": mapping.espn_game_id, "espn_status": mapping.espn_status,
        "scheduled_start_utc": fmt_utc(start), "subscribe_from_utc": fmt_utc(frm),
        "subscribe_until_utc": fmt_utc(until), "state": state,
        "mapping_authority": mapping.authority, "mapping_confidence": mapping.confidence,
        "p5_vs_p5": mapping.p5_vs_p5,
    }
    evidence = {**mapping.evidence, "candidate_espn_game_id": mapping.espn_game_id,
                "candidate_confidence": mapping.confidence, "start_estimated": est_basis,
                "pair_reason": pair.reason, "split_method": parsed.split_method,
                "kalshi_competition": comp, "exchange_index": game["exchange_index"]}
    return GameUpdate(sched, game, evidence)


def _collect_kalshi_events(config: ArchiveConfig, fetchers: Fetchers, series: str, win_lo: date,
                           errors: list[str], counts: dict) -> list[dict]:
    """Open + closed + recently settled events for a series (deduped, newest status wins)."""
    events: dict[str, dict] = {}
    for status in STATUSES:
        max_pages = {"open": config.kalshi_open_max_pages, "closed": 1,
                     "settled": config.kalshi_settled_max_pages}[status]
        cursor = None
        n = 0
        for _ in range(max_pages):
            try:
                page = fetchers.kalshi_events(series, status, cursor)
            except Exception as exc:   # noqa: BLE001 - any fetch failure is reported, never raised
                errors.append(f"kalshi {series}/{status}: {type(exc).__name__}: {exc}"[:300])
                break
            page_events = [e for e in (page.get("events") or []) if isinstance(e, dict)]
            n += len(page_events)
            for e in page_events:
                et = e.get("event_ticker")
                if et and (et not in events or (not events[et].get("markets") and e.get("markets"))):
                    events[et] = e
            cursor = page.get("cursor") or None
            if not cursor:
                break
            if status == "settled" and page_events:
                dates = []
                for e in page_events:
                    try:
                        dates.append(M.parse_event_ticker(e["event_ticker"]).date)
                    except (M.TickerError, KeyError):
                        pass
                if dates and max(dates) < win_lo - timedelta(days=1):
                    break              # settled pages are newest-first: everything further is older
        counts[status] = n
    return list(events.values())


# ================================================================== discover


def discover(config: ArchiveConfig, today: date | None, fetchers: Fetchers, *, store: RegistryStore | None = None,
             now: datetime | None = None) -> dict:
    """Run one discovery pass and return an alert-able summary dict.

    ``today`` is the ET calendar date (``None`` = derive from ``now``). ``store`` defaults to
    the registry under ``config.archive_root``.
    """
    now = now or utc_now()
    today = today or _today_et(now)
    store = store or RegistryStore(config.archive_root)
    win_lo, win_hi = today - timedelta(days=config.discovery_days_back), today + timedelta(days=config.discovery_days_ahead)
    summary: dict = {
        "ok": True, "now": fmt_utc(now), "today": today.isoformat(),
        "window": [win_lo.isoformat(), win_hi.isoformat()], "errors": [], "espn": {}, "kalshi": {},
        "events_in_window": 0, "registered": 0, "mapped": {}, "unmapped": [], "ambiguous": [],
        "postponed": [], "cancelled": [], "pair_issues": [], "skipped": {}, "new_games": [], "upgraded": [],
        "changed_id": [], "conflicts": [], "kept_prior": [], "moved": [], "window_moved": [], "days_written": {},
        "unreadable_files": {},
    }
    errors: list[str] = summary["errors"]

    # ---- ESPN boards
    boards: dict[str, list[StateRow]] = {}
    failed_dates: dict[str, set[date]] = {}
    for sport in config.sports:
        pad = BOARD_PAD_DAYS.get(sport, 0)
        seen: dict[str, StateRow] = {}
        ok_dates, bad = [], {}
        for d in daterange(win_lo - timedelta(days=pad), win_hi + timedelta(days=pad)):
            try:
                obj = fetchers.espn_scoreboard(sport, d)
            except Exception as exc:   # noqa: BLE001
                bad[d.isoformat()] = f"{type(exc).__name__}: {exc}"[:200]
                failed_dates.setdefault(sport, set()).add(d)
                continue
            ok_dates.append(d.isoformat())
            for row in normalize_scoreboard(obj, sport=sport):
                seen[row.espn_game_id] = row
        boards[sport] = list(seen.values())
        summary["espn"][sport] = {"games": len(seen), "dates_ok": ok_dates, "dates_failed": bad}
        if bad:
            errors.append(f"espn {sport}: scoreboard failed for {sorted(bad)}")

    # ESPN ids already in the registry: a postponed game that ESPN moves to a new date keeps its id
    prior_ids: dict[str, str] = {}
    try:
        for _, g in store.all_games(center=today, days=7):
            if g.get("espn_game_id"):
                prior_ids[g["game_key"]] = g["espn_game_id"]
    except Exception as exc:   # noqa: BLE001
        errors.append(f"registry read: {type(exc).__name__}: {exc}"[:200])

    # ---- Kalshi events
    updates: list[GameUpdate] = []
    mapped_counts: dict[str, int] = {}
    for sport in config.sports:
        series = SERIES_BY_SPORT[sport]
        counts: dict = {}
        events = _collect_kalshi_events(config, fetchers, series, win_lo, errors, counts)
        summary["kalshi"][series] = {"fetched": counts, "events": len(events)}
        n_in = 0
        for ev in events:
            et = ev.get("event_ticker", "")
            markets = ev.get("markets") or []
            tickers = [m.get("ticker") for m in markets if m.get("ticker")]
            try:
                parsed = M.parse_event_ticker(et, tickers if len(tickers) == 2 else None)
            except M.TickerError as exc:
                summary["skipped"].setdefault("unparseable_ticker", []).append(f"{et}:{exc}")
                continue
            if not (win_lo <= parsed.date <= win_hi):
                continue
            n_in += 1
            if not markets:
                summary["skipped"].setdefault("no_markets", []).append(et)
                continue
            pair = M.pair_from_event(ev)
            if not pair.complement_ok:
                summary["pair_issues"].append({"game_key": et, "reason": pair.reason})
            if sport == "NCAAB" and config.ncaab_scope == "p5_only" and not (
                    parsed.resolved and is_p5(parsed.away_code) and is_p5(parsed.home_code)):
                summary["skipped"].setdefault("ncaab_scope_p5_only", []).append(et)
                continue
            if len(tickers) == 2:
                mp = M.propose_mapping(parsed, boards.get(sport, []), start_hint=M.estimate_start(markets),
                                       names=M.event_names(ev, parsed) if sport == "NCAAB" else (None, None),
                                       follow_id=prior_ids.get(et))
            else:
                mp = M._unmapped(parsed, pair.reason or "NOT_EXACTLY_TWO_MARKETS")
            if not mp.mapped and failed_dates.get(sport):
                near = {parsed.date + timedelta(days=i) for i in (-1, 0, 1)}
                if near & failed_dates[sport]:
                    mp.evidence["reason"] = "ESPN_FETCH_FAILED"
                    mp.evidence["espn_dates_failed"] = sorted(d.isoformat() for d in near & failed_dates[sport])
            upd = build_update(config, ev, pair, parsed, mp, now)
            updates.append(upd)
            g = upd.game
            mapped_counts[g["mapping_confidence"]] = mapped_counts.get(g["mapping_confidence"], 0) + 1
            if g["mapping_confidence"] == M.UNMAPPED:
                summary["unmapped"].append({"game_key": et, "reason": mp.evidence.get("reason")})
            elif g["mapping_confidence"] == M.AMBIGUOUS:
                summary["ambiguous"].append({"game_key": et, "reason": mp.evidence.get("reason"),
                                             "candidates": mp.evidence.get("candidates")})
            if g["state"] == "postponed":
                summary["postponed"].append(et)
            elif g["state"] == "cancelled":
                summary["cancelled"].append(et)
        summary["kalshi"][series]["in_window"] = n_in
    summary["events_in_window"] = len(updates)
    summary["mapped"] = mapped_counts

    # ---- registry
    res = store.reconcile(updates, now=now.timestamp())
    summary["registered"] = len(updates)
    summary["new_games"], summary["upgraded"] = res.new_games, res.upgraded
    summary["changed_id"], summary["conflicts"] = res.changed_id, res.conflicts
    summary["kept_prior"] = res.kept_prior
    summary["moved"], summary["window_moved"] = res.moved, res.window_moved
    summary["days_written"] = {w.schedule_date: w.generation for w in res.written if w.changed}
    summary["unreadable_files"] = dict(store.unreadable)
    # games already in the registry that this pass could not see: report their mapping health too
    summary["ok"] = not errors and not store.unreadable
    return summary
