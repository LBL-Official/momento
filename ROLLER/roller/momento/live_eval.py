"""Read-only live evaluation of the registered 2026-27 season strategy (FIRST78_67) on one day's NBA games.

``GET /momento/live-evaluation?date=YYYY-MM-DD`` on the ROLLER research API (:8791).

Inputs are public market state only:

* games and live quotes: the Momento Desk read-only ``GET /api/slate`` (127.0.0.1:8787); Kalshi public
  ``GET /events`` is the fallback when the desk is down;
* 1-minute candles: Kalshi public candlesticks (YES bid close, the series the research book is built on);
* game clock: Kalshi public ``live_data`` (basketball_game), the clock NBA-001 reads.

The rule is the registered artifact's rule (``research/season_strategy/2026_27/FIRST78_67_OFFICIAL_V1.json``:
78 up-cross, 67 stop, NBA Q2/Q3, contract-wise first) evaluated by the research code itself:
``roller.choosin_texas.first78.eligibility.find_entry`` / ``stop_after``. Parameters come from the artifact.

History is read sparsely. Kalshi's hourly YES-bid high / low bound every minute close inside the hour and the
hourly volume is the sum of the minute volumes, so an hour whose bounds cannot change the rule state (no volume
before the first quality close, high below 78 while armed, low above 67 after the entry) contains no bar that
changes ``find_entry`` / ``stop_after``. Only the other hours are read at one-minute resolution, plus the last
two hours. ``tests/test_momento_live_eval.py`` checks this against a full scan.

Nothing here submits, signs a request, or writes a file. Candles and clock observations live in process memory
only and are lost on restart. RESEARCH_ONLY · SHADOW · CANDLE_PATH_NOT_FILL · live_execution false.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass
from datetime import date as Date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable
from zoneinfo import ZoneInfo

from roller.choosin_texas.first78.eligibility import find_entry, stop_after

SCHEMA_VERSION = "momento_live_evaluation_v1"
ROUTE = "/momento/live-evaluation"
PUBLIC_ORIGIN = "https://external-api.kalshi.com"  # unsigned, as choosin_texas/execution_validation/feed.py
DESK_ORIGIN = os.environ.get("MOMENTO_DESK_URL", "http://127.0.0.1:8787")
SERIES = "KXNBAGAME"
LOCAL_ZONE = ZoneInfo("America/Los_Angeles")  # the artifact's window zone and the desk's "today"

# NBA-001 values: apps/nba-001/src/engine.rs (BAR_SETTLE_S), config/nba-001.toml (clock_max_age_seconds),
# strategies/nba/src/slice.rs (SOURCE_MAX_LAG_S), strategies/nba/src/lib.rs (TOP_OUT_CENTS).
BAR_SETTLE_S = 5
CLOCK_MAX_AGE_S = 90
SOURCE_MAX_LAG_S = 300
TOP_OUT_CENTS = 85  # NBA-001 execution ceiling. Not in the registered artifact: reported, never applied.

BUDGET_S = 1.5  # the route answers by then; an unfinished refresh keeps filling the in-memory cache
RESPONSE_TTL_S = 10.0
TAIL_S = 2 * 3600  # minutes re-read on every refresh: the current and the previous hour
LOOKAHEAD_S = 3 * 3600  # a needed hour is read together with the two hours after it
HOUR_SETTLE_S = 120  # an hourly candle is used only once its hour ended this long ago
EVIDENCE_TTL_S = 300.0
MILESTONE_RETRY_S = 300.0
EVENTS_TTL_S = 600.0
IDLE_EVICT_S = 36 * 3600  # contracts and games no refresh asked for in this long leave memory
HTTP_TIMEOUT_S = 4.0
DESK_TIMEOUT_S = 1.0
MAX_PERIODS = 5000  # Kalshi: periods per market per request
MAX_BATCH_PERIODS = 10000  # Kalshi: periods across all markets of GET /markets/candlesticks
MIN_REQUEST_GAP_S = 0.06  # ~16 Kalshi requests per second across the pool
IO_WORKERS = 6

LABELS = (
    "RESEARCH_ONLY",
    "SHADOW",
    "CANDLE_PATH_NOT_FILL",
    "SIGNAL_THRESHOLDS_ARE_NOT_FILL_PRICES",
    "FEE_APPLICABILITY_UNVERIFIED",
    "VALIDATION_NOT_YET_IDENTIFIABLE",
)

DIFFERENCES = (
    {
        "topic": "trigger",
        "research": "First quality 1-minute YES-bid close at or above 78 after a quality close below 78.",
        "live": "The same rule on Kalshi public 1-minute candles, settled bars only (end at least 5 s ago). "
        "A live quote at or above 78 inside the minute is not a signal; live_quote is context only. "
        "A live-quote trigger is a separate specification (AGENTS.md).",
    },
    {
        "topic": "clock",
        "research": "Modeled PBP snap at the signal minute (PERIOD_BOUNDED_LINEAR_GAME_CLOCK).",
        "live": "Kalshi live_data observations taken when this route is called. The slice at the signal is the "
        "nearest observation within 90 s (NBA-001's rule), else a bound: before the Kalshi milestone start, "
        "or an observation that brackets the signal. Otherwise CLOCK_UNAVAILABLE_AT_SIGNAL. Observations are "
        "in process memory, so a cross that happened while nobody called the route can stay unresolved.",
    },
    {
        "topic": "history",
        "research": "Every 1-minute candle of the contract from the warehouse.",
        "live": "Kalshi public candles from the market's open; hours whose hourly bid high / low / volume cannot "
        "change the rule state are skipped (proved equal to a full scan in tests).",
    },
    {
        "topic": "evidence",
        "research": "S and EV come from /choosin-texas/first78?variant=67: derived-four population "
        "(FIRST80-conditioned 2025-26 membership N=936, 854 qualified 78 up-crosses). Not a prospective "
        "FIRST78 universe.",
        "live": "Attached by slice (Q2 / Q3). It describes the historical book, not this game.",
    },
    {
        "topic": "execution",
        "research": "Candle path, not fills. Order type, latency and partial fills unresolved.",
        "live": "No order is placed or proposed. NBA-001's 85 top-out ceiling is an execution-contract field, "
        "not part of the registered strategy: shown as nba001_top_out_85, never applied.",
    },
    {
        "topic": "scope",
        "research": "NBA Q2/Q3 and NCAAB H1_2/H2_1.",
        "live": "NBA only (KXNBAGAME). NCAAB is not evaluated by this route.",
    },
)


class LiveEvaluationError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


# --------------------------------------------------------------------------------------------- transport

def _http_get(url: str, timeout: float) -> Any:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


_GET: Callable[[str, float], Any] = _http_get  # tests replace this
_NOW: Callable[[], float] = time.time  # tests replace this


class _Spacing:
    """Spaces request starts so the pool stays polite to the shared public rate limit."""

    def __init__(self, gap_s: float) -> None:
        self.gap_s = gap_s
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + self.gap_s
        if start > now:
            time.sleep(start - now)


_SPACING = _Spacing(MIN_REQUEST_GAP_S)
_COUNTS = {"kalshi_requests": 0, "desk_requests": 0}
_COUNTS_LOCK = threading.Lock()


def _count(key: str) -> None:
    with _COUNTS_LOCK:
        _COUNTS[key] += 1


def _kalshi(path: str, params: dict[str, Any] | None = None) -> Any:
    _SPACING.wait()
    _count("kalshi_requests")
    query = "?" + urllib.parse.urlencode(params, safe=",") if params else ""
    return _GET(f"{PUBLIC_ORIGIN}/trade-api/v2{path}{query}", HTTP_TIMEOUT_S)


def _e4(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int((Decimal(str(value)) * 10000).to_integral_value())
    except InvalidOperation:
        return None


def _hundredths(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int((Decimal(str(value)) * 100).to_integral_value())
    except InvalidOperation:
        return None


def _cents(value: Any) -> int | None:
    e4 = _e4(value)
    return None if e4 is None else e4 // 100


def _iso(ts: float | int | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).replace(microsecond=0).isoformat()


def _parse_ts(value: Any) -> int | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def _hour_end(ts: int) -> int:
    return -(-int(ts) // 3600) * 3600


def bar_from_candle(candle: dict[str, Any]) -> dict[str, Any]:
    """Kalshi candle → the bar shape research/first78_67_portfolio_v1 ``_read_bars`` produces."""
    bid = candle.get("yes_bid") or {}
    ask = candle.get("yes_ask") or {}
    return {
        "ts": int(candle["end_period_ts"]),
        "bid": _e4(bid.get("close_dollars")),
        "low": _e4(bid.get("low_dollars")),
        "ask": _e4(ask.get("close_dollars")),
        "vol": _hundredths(candle.get("volume_fp")),
    }


def hour_from_candle(candle: dict[str, Any]) -> tuple[int | None, int | None, int | None]:
    """(YES-bid high e4, YES-bid low e4, volume hundredths) of one hourly candle."""
    bid = candle.get("yes_bid") or {}
    return _e4(bid.get("high_dollars")), _e4(bid.get("low_dollars")), _hundredths(candle.get("volume_fp"))


def _market_candles(ticker: str, start: int, end: int, interval: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    step = interval * 60 * MAX_PERIODS
    lo = start
    while lo < end:
        hi = min(end, lo + step)
        body = _kalshi(
            f"/series/{SERIES}/markets/{ticker}/candlesticks",
            {"start_ts": lo, "end_ts": hi, "period_interval": interval},
        )
        out.extend(body.get("candlesticks") or [])
        lo = hi
    return out


def _batch_candles(tickers: list[str], start: int, end: int, interval: int) -> dict[str, list[dict[str, Any]]]:
    """GET /markets/candlesticks for several markets; chunked to Kalshi's 10 000-period cap."""
    periods = max(1, -(-(end - start) // (interval * 60)))
    if periods > MAX_PERIODS:
        return {t: _market_candles(t, start, end, interval) for t in tickers}
    per = max(1, MAX_BATCH_PERIODS // periods)
    out: dict[str, list[dict[str, Any]]] = {t: [] for t in tickers}
    for i in range(0, len(tickers), per):
        chunk = tickers[i : i + per]
        body = _kalshi(
            "/markets/candlesticks",
            {"market_tickers": ",".join(chunk), "start_ts": start, "end_ts": end, "period_interval": interval},
        )
        for row in body.get("markets") or []:
            ticker = row.get("market_ticker") or row.get("ticker")
            if ticker in out:
                out[ticker].extend(row.get("candlesticks") or [])
    return out


# ------------------------------------------------------------------------------------------------- rule

@dataclass(frozen=True)
class Rule:
    strategy_id: str
    display_name: str
    artifact: str
    sha256: str
    entry_cents: int
    stop_cents: int
    slices: tuple[str, ...]
    selection: str
    window_start: str
    window_end: str
    window_zone: str
    validation: str
    text: dict[str, Any]


def load_rule() -> tuple[Rule, dict[str, Any]]:
    """The registered artifact (through the season selector) and the selector summary."""
    from roller.momento.season_strategy import resolve_season_strategy
    from roller.paths import find_root, momento_root

    summary = resolve_season_strategy()
    path = momento_root(find_root()) / summary["official_artifact"]
    raw = path.read_bytes()
    artifact = json.loads(raw)
    if artifact.get("live_execution") is not False or artifact.get("submits") is not False:
        raise LiveEvaluationError("LIVE_EXECUTION_FORBIDDEN", "artifact must keep live execution off", 409)
    entry = artifact.get("entry") or {}
    stop = artifact.get("stop") or {}
    window = artifact.get("window") or {}
    rule = Rule(
        strategy_id=str(artifact["strategy_id"]),
        display_name=str(artifact.get("display_name") or artifact["strategy_id"]),
        artifact=summary["official_artifact"],
        sha256=hashlib.sha256(raw).hexdigest(),
        entry_cents=int(entry["trigger_cents"]),
        stop_cents=int(stop["trigger_cents"]),
        slices=tuple((artifact.get("slices") or {}).get("NBA") or ()),
        selection=str((artifact.get("allocation") or {}).get("selection") or ""),
        window_start=str(window.get("start_local_inclusive")),
        window_end=str(window.get("end_local_inclusive")),
        window_zone=str(window.get("zone")),
        validation=str((artifact.get("states") or {}).get("validation")),
        text={
            "entry": entry.get("rule"),
            "unproven_first": entry.get("unproven_first"),
            "stop": stop.get("rule"),
            "intrabar_low": stop.get("intrabar_low"),
            "otherwise": artifact.get("otherwise"),
        },
    )
    return rule, summary


FRESH, ARMED, ENTERED, DONE = "FRESH", "ARMED", "ENTERED", "DONE"


def rule_state(bars: list[dict[str, Any]], rule: Rule) -> tuple[str, dict[str, Any], dict[str, Any] | None]:
    """Walk state of ``bars`` under the research rule: FRESH (no quality close), ARMED (a quality close below the
    trigger, no cross), ENTERED (crossed, no stop), DONE (stopped, UNPROVEN_FIRST or CHRONOLOGY_UNRESOLVED)."""
    entry = find_entry(bars, rule.entry_cents)
    if entry.get("cross_found"):
        stop = stop_after(entry, rule.stop_cents)
        return (DONE if stop["stop_ts"] is not None else ENTERED), entry, stop
    reason = entry.get("reason")
    if reason == "NO_QUALITY_BARS":
        return FRESH, entry, None
    if reason == "NO_CROSS":
        return ARMED, entry, None
    return DONE, entry, None


def hour_needed(state: str, hour: tuple[int | None, int | None, int | None], rule: Rule) -> bool:
    """Whether an hour's minute bars can change the walk state. Unknown bounds are read."""
    high, low, vol = hour
    if state == FRESH:  # the first quality close needs volume (find_entry: no volume and no earlier quality)
        return vol is None or vol > 0
    if state == ARMED:  # a close at or above the trigger needs a bid high at or above it
        return high is None or high >= rule.entry_cents * 100
    if state == ENTERED:  # a close at or below the stop needs a bid low at or below it
        return low is None or low <= rule.stop_cents * 100
    return False


# ------------------------------------------------------------------------------------------------ clock

@dataclass(frozen=True)
class ClockObs:
    received_at: int
    source_updated_at: int | None
    status: str
    period: int | None
    period_type: str | None
    period_remaining: str | None
    away_points: int | None = None
    home_points: int | None = None


def parse_live_data(body: dict[str, Any], received_at: int) -> ClockObs | None:
    """Same fields as apps/nba-001/src/public.rs::parse_live_data."""
    details = (body.get("live_data") or {}).get("details")
    if not isinstance(details, dict):
        return None
    period = details.get("period")
    return ClockObs(
        received_at=int(received_at),
        source_updated_at=details.get("last_updated_ts") if isinstance(details.get("last_updated_ts"), int) else None,
        status=str(details.get("status") or "unknown"),
        period=period if isinstance(period, int) and period >= 0 else None,
        period_type=details.get("period_type"),
        period_remaining=details.get("period_remaining_time"),
        away_points=details.get("away_points") if isinstance(details.get("away_points"), int) else None,
        home_points=details.get("home_points") if isinstance(details.get("home_points"), int) else None,
    )


def classify(obs: ClockObs) -> str:
    """strategies/nba/src/slice.rs::classify, line for line."""
    if obs.status in ("scheduled", "created", "not_started"):
        return "PREGAME"
    if obs.status in ("closed", "complete", "completed"):
        return "FINAL"
    if obs.status == "halftime":
        return "PERIOD_BREAK"
    if obs.status != "inprogress":
        return f"UNAVAILABLE:STATUS_{obs.status}"
    if obs.source_updated_at is not None and obs.received_at - obs.source_updated_at > SOURCE_MAX_LAG_S:
        return "UNAVAILABLE:SOURCE_STALE"
    if obs.period_type != "quarter":
        return "UNAVAILABLE:NOT_QUARTERS"
    if obs.period is None:
        return "UNAVAILABLE:PERIOD_MISSING"
    if obs.period_remaining == "00:00":
        return "PERIOD_BREAK"
    if obs.period == 0:
        return "UNAVAILABLE:PERIOD_ZERO"
    if obs.period <= 4:
        return f"Q{obs.period}"
    return "OVERTIME"


_ORDER = {"PREGAME": 0.0, "Q1": 1.0, "Q2": 2.0, "Q3": 3.0, "Q4": 4.0, "OVERTIME": 5.0, "FINAL": 6.0}


def _order(obs: ClockObs) -> float | None:
    """Position on the game's monotone timeline. A break sits half a step after its period."""
    label = classify(obs)
    if label == "PERIOD_BREAK":
        if obs.status == "halftime":
            return 2.5
        return None if obs.period is None else obs.period + 0.5
    return _ORDER.get(label)


def slice_at(history: list[ClockObs], signal_ts: int, start_ts: int | None) -> tuple[str, str]:
    """(slice at the signal minute, basis). NBA-001's nearest-observation rule first, then sound bounds."""
    nearest = min(history, key=lambda o: (abs(o.received_at - signal_ts), -o.received_at), default=None)
    if nearest is not None and abs(nearest.received_at - signal_ts) <= CLOCK_MAX_AGE_S:
        label = classify(nearest)
        if not label.startswith("UNAVAILABLE"):
            return label, "NEAREST_OBSERVATION_90S"
    if start_ts is not None and signal_ts < start_ts:
        return "PREGAME", "BEFORE_SCHEDULED_START"
    lower = upper = None
    for obs in history:
        at, order = obs.source_updated_at, _order(obs)
        if at is None or order is None:
            continue
        if at <= signal_ts:
            lower = order if lower is None else max(lower, order)
        if at >= signal_ts:
            upper = order if upper is None else min(upper, order)
    if upper is not None and upper < 2:
        return "PREGAME_OR_Q1", "LATER_OBSERVATION_BOUND"
    if lower is not None and lower > 3:
        return "AFTER_Q3", "EARLIER_OBSERVATION_BOUND"
    if lower is not None and lower == upper and lower in (2.0, 3.0):
        return f"Q{int(lower)}", "BRACKETED_BY_OBSERVATIONS"
    return "UNAVAILABLE:NO_OBSERVATION_NEAR_SIGNAL", "UNAVAILABLE"


# ---------------------------------------------------------------------------------------- in-memory state

class _Contract:
    def __init__(self, ticker: str) -> None:
        self.ticker = ticker
        self.lock = threading.Lock()
        self.open_ts: int | None = None
        self.hours: dict[int, tuple[int | None, int | None, int | None]] = {}
        self.hours_until: int | None = None  # latest hour end with an hourly candle read
        self.minutes: dict[int, dict[str, Any]] = {}
        self.covered: set[int] = set()  # complete hours whose minute bars were all read
        self.walked: int | None = None  # every hour end at or before this is decided
        self.walk_done = False
        self.tail_from: int | None = None
        self.tail_to: int | None = None
        self.error: str | None = None
        self.result: dict[str, Any] | None = None
        self.signal_slices: dict[int, tuple[str, str]] = {}  # signal ts -> resolved (slice, basis)
        self.used = time.monotonic()

    def add_minutes(self, candles: list[dict[str, Any]], start: int, end: int) -> None:
        for candle in candles:
            ts = int(candle.get("end_period_ts") or 0)
            if start < ts <= end:
                self.minutes[ts] = bar_from_candle(candle)
        hour = _hour_end(start + 1)
        while hour <= end:
            if hour - 3600 >= start:
                self.covered.add(hour)
            hour += 3600


class _Game:
    def __init__(self, event: str) -> None:
        self.event = event
        self.milestone_id: str | None = None
        self.milestone_checked = 0.0
        self.start_ts: int | None = None
        self.clock: deque[ClockObs] = deque(maxlen=512)
        self.clock_error: str | None = None
        self.markets: dict[str, dict[str, Any]] = {}
        self.markets_at = 0.0
        self.used = time.monotonic()


_STATE_LOCK = threading.Lock()
_CONTRACTS: dict[str, _Contract] = {}
_GAMES: dict[str, _Game] = {}
_EVIDENCE: dict[str, Any] = {"at": 0.0, "body": None}
_EVENTS_CACHE: dict[str, Any] = {"at": 0.0, "events": None}
_RESPONSES: dict[str, tuple[float, dict[str, Any]]] = {}
_RUNNING: dict[str, Future] = {}
_POOLS: dict[str, ThreadPoolExecutor] = {}


_POOLS_LOCK = threading.Lock()


def _pool(name: str, workers: int) -> ThreadPoolExecutor:
    with _POOLS_LOCK:
        if name not in _POOLS:
            _POOLS[name] = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"live-eval-{name}")
        return _POOLS[name]


def _contract(ticker: str) -> _Contract:
    with _STATE_LOCK:
        c = _CONTRACTS.get(ticker) or _CONTRACTS.setdefault(ticker, _Contract(ticker))
        c.used = time.monotonic()
        return c


def _game(event: str) -> _Game:
    with _STATE_LOCK:
        g = _GAMES.get(event) or _GAMES.setdefault(event, _Game(event))
        g.used = time.monotonic()
        return g


def _evict_idle() -> None:
    cutoff = time.monotonic() - IDLE_EVICT_S
    with _STATE_LOCK:
        for table in (_CONTRACTS, _GAMES):
            for key in [k for k, v in table.items() if v.used < cutoff]:
                del table[key]


def reset_state() -> None:
    """Forget every cached candle, observation and response (tests)."""
    with _STATE_LOCK:
        _CONTRACTS.clear()
        _GAMES.clear()
        _RESPONSES.clear()
        _RUNNING.clear()
        _last_games.clear()
        _EVIDENCE.update({"at": 0.0, "body": None})
        _EVENTS_CACHE.update({"at": 0.0, "events": None})
    with _COUNTS_LOCK:
        for key in _COUNTS:
            _COUNTS[key] = 0


# ------------------------------------------------------------------------------------------------- games

def _date_code(day: Date) -> str:
    return day.strftime("%y%b%d").upper()


def _desk_games(day: Date) -> list[dict[str, Any]]:
    _count("desk_requests")
    body = _GET(f"{DESK_ORIGIN}/api/slate", DESK_TIMEOUT_S)
    out = []
    for g in body.get("games") or []:
        event = str(g.get("event") or "")
        if g.get("league") != "NBA" or g.get("date") != day.isoformat() or not event.startswith(SERIES + "-"):
            continue
        out.append(
            {
                "event": event,
                "title": g.get("title"),
                "away": g.get("away"),
                "home": g.get("home"),
                "tip_ms": g.get("tip"),
                "desk_phase": g.get("phase"),
                "closed": bool(g.get("closed")),
                "nba_gid": g.get("nba_gid"),
                "desk_score": g.get("score"),
                "teams": [
                    {
                        "ticker": t.get("ticker"),
                        "code": t.get("code"),
                        "label": t.get("label"),
                        "bid_cents": t.get("bid"),
                        "ask_cents": t.get("ask"),
                        "quote_source": "momento_desk:/api/slate",
                    }
                    for t in g.get("teams") or []
                    if t.get("ticker")
                ],
            }
        )
    return out


def _kalshi_event_list() -> list[str]:
    now = time.monotonic()
    if _EVENTS_CACHE["events"] is not None and now - _EVENTS_CACHE["at"] < EVENTS_TTL_S:
        return _EVENTS_CACHE["events"]
    events: list[str] = []
    cursor = None
    for _ in range(20):
        params: dict[str, Any] = {"series_ticker": SERIES, "status": "open", "limit": 200}
        if cursor:
            params["cursor"] = cursor
        body = _kalshi("/events", params)
        events.extend(str(e.get("event_ticker")) for e in body.get("events") or [] if e.get("event_ticker"))
        cursor = body.get("cursor")
        if not cursor:
            break
    _EVENTS_CACHE.update({"at": now, "events": events})
    return events


def _kalshi_games(day: Date) -> list[dict[str, Any]]:
    code = _date_code(day)
    out = []
    for event in _kalshi_event_list():
        parts = event.split("-")
        if len(parts) < 2 or not parts[1].startswith(code):
            continue
        out.append({"event": event, "title": None, "away": None, "home": None, "tip_ms": None, "desk_phase": None,
                    "closed": False, "nba_gid": None, "desk_score": None, "teams": []})
    return out


def _event_markets(game: _Game, fresh: bool) -> dict[str, dict[str, Any]]:
    """Per-market open time, subtitle and quote from GET /events/{event} (cold, or every refresh without the desk)."""
    if game.markets and not fresh:
        return game.markets
    body = _kalshi(f"/events/{game.event}", {"with_nested_markets": "true"})
    event = body.get("event") or {}
    markets = event.get("markets") or body.get("markets") or []
    game.markets = {
        str(m["ticker"]): {
            "open_ts": _parse_ts(m.get("open_time")),
            "yes_sub_title": m.get("yes_sub_title"),
            "status": m.get("status"),
            "result": m.get("result") or None,
            "bid_cents": _cents(m.get("yes_bid_dollars")),
            "ask_cents": _cents(m.get("yes_ask_dollars")),
        }
        for m in markets
        if m.get("ticker")
    }
    game.markets_at = time.monotonic()
    return game.markets


def _poll_clock(game: _Game, now: int) -> None:
    try:
        if game.milestone_id is None and time.monotonic() - game.milestone_checked > MILESTONE_RETRY_S:
            game.milestone_checked = time.monotonic()
            body = _kalshi("/milestones", {"limit": 5, "related_event_ticker": game.event})
            found = next((m for m in body.get("milestones") or [] if m.get("type") == "basketball_game"), None)
            if found:
                game.milestone_id = found.get("id")
                game.start_ts = _parse_ts(found.get("start_date"))
        if game.milestone_id is None:
            game.clock_error = "NO_BASKETBALL_GAME_MILESTONE"
            return
        body = _kalshi(f"/live_data/basketball_game/milestone/{game.milestone_id}")
        obs = parse_live_data(body, now)
        if obs is None:
            game.clock_error = "LIVE_DATA_PARSE"
            return
        game.clock.append(obs)
        game.clock_error = None
    except Exception as exc:  # noqa: BLE001 — a clock failure is reported per game, never raised
        game.clock_error = f"{type(exc).__name__}: {exc}"[:200]


# --------------------------------------------------------------------------------------------- history

def _refresh_hours(contracts: list[_Contract], now: int) -> None:
    """Hourly candles for hours that ended at least HOUR_SETTLE_S ago, batched by start."""
    last_complete = ((now - HOUR_SETTLE_S) // 3600) * 3600
    groups: dict[int, list[_Contract]] = {}
    for c in contracts:
        if c.open_ts is None:
            continue
        start = c.open_ts if c.hours_until is None else c.hours_until
        if start < last_complete:
            groups.setdefault(start, []).append(c)
    for start, members in groups.items():
        try:
            got = _batch_candles([c.ticker for c in members], start, last_complete, 60)
        except Exception as exc:  # noqa: BLE001
            for c in members:
                c.error = f"hourly: {type(exc).__name__}: {exc}"[:200]
            continue
        for c in members:
            for candle in got.get(c.ticker) or []:
                end = int(candle.get("end_period_ts") or 0)
                if start < end <= last_complete:
                    c.hours[end] = hour_from_candle(candle)
            if c.hours:
                c.hours_until = max(c.hours)


def _walk(c: _Contract, rule: Rule, deadline: float) -> None:
    """Advance the decided frontier over complete hours, reading minute bars only where the state can change."""
    with c.lock:
        if c.open_ts is None or c.error is not None:
            return
        try:
            ends = sorted(c.hours)
            while True:
                prefix = [c.minutes[t] for t in sorted(c.minutes) if c.walked is not None and t <= c.walked]
                state = rule_state(prefix, rule)[0]
                nxt = next(
                    (h for h in ends if (c.walked is None or h > c.walked) and hour_needed(state, c.hours[h], rule)),
                    None,
                )
                if nxt is None:
                    if ends:
                        c.walked = max(c.walked or ends[-1], ends[-1])
                    c.walk_done = True
                    return
                c.walk_done = False
                if nxt not in c.covered:
                    if time.monotonic() > deadline:
                        return
                    start = nxt - 3600
                    end = min(start + LOOKAHEAD_S, c.hours_until or nxt)
                    c.add_minutes(_market_candles(c.ticker, start - 60, end, 1), start, end)
                c.walked = nxt
        except Exception as exc:  # noqa: BLE001
            c.error = f"minutes: {type(exc).__name__}: {exc}"[:200]


def _refresh_tail(contracts: list[_Contract], now: int) -> None:
    end = now - BAR_SETTLE_S
    start = end - TAIL_S
    try:
        got = _batch_candles([c.ticker for c in contracts], start - 60, end, 1)
    except Exception as exc:  # noqa: BLE001
        for c in contracts:
            c.error = f"tail: {type(exc).__name__}: {exc}"[:200]
        return
    for c in contracts:
        with c.lock:
            c.add_minutes(got.get(c.ticker) or [], start, end)
            c.tail_from, c.tail_to = start, end


def refresh_contracts(contracts: list[_Contract], rule: Rule, now: int, deadline: float, io: ThreadPoolExecutor) -> None:
    """Hourly bounds, the sparse walk and the minute tail for every contract (``open_ts`` already set)."""
    _refresh_hours(contracts, now)
    walks = [io.submit(_walk, c, rule, deadline) for c in contracts]
    tail = io.submit(_refresh_tail, contracts, now) if contracts else None
    for f in walks + ([tail] if tail else []):
        f.result()
    for c in contracts:  # a tail read may have covered hours the walk then needs
        if not c.walk_done:
            _walk(c, rule, deadline)


# ------------------------------------------------------------------------------------------- evaluation

def evaluate_contract(c: _Contract, rule: Rule, clock: list[ClockObs], start_ts: int | None, now: int) -> dict[str, Any]:
    """Rule state of one contract on its read bars. Stored as ``c.result``."""
    with c.lock:
        decided_to = c.walked if c.walked is not None else c.open_ts
        complete = bool(
            c.error is None
            and c.walk_done
            and c.tail_from is not None
            and decided_to is not None
            and c.tail_from <= decided_to
        )
        horizon = (c.tail_to if complete else c.walked) or 0
        bars = [c.minutes[t] for t in sorted(c.minutes) if t <= horizon]
        history = {
            "complete": complete,
            "open_time": _iso(c.open_ts),
            "hours_with_candles": len(c.hours),
            "hours_read_at_1m": len(c.covered),
            "minute_bars_read": len(c.minutes),
            "decided_through": _iso(c.walked),
            "tail_through": _iso(c.tail_to),
            "error": c.error,
        }
    entry = find_entry(bars, rule.entry_cents)
    quality = entry.get("quality_bars") or []
    latest = bars[-1] if bars else None
    last_q = quality[-1] if quality else None
    view: dict[str, Any] = {
        "ticker": c.ticker,
        "history": history,
        "last_close": None
        if last_q is None
        else {
            "ts": last_q["ts"],
            "at": _iso(last_q["ts"]),
            "bid_cents": None if last_q.get("bid") is None else last_q["bid"] // 100,
            "ask_cents": None if last_q.get("ask") is None else last_q["ask"] // 100,
            "age_s": now - last_q["ts"],
            "basis": "LAST_QUALITY_MINUTE_YES_BID_CLOSE",
        },
        "latest_bar_ts": None if latest is None else latest["ts"],
        "signal": None,
        "stop": None,
        "distance": None,
    }
    if entry.get("cross_found"):
        stop = stop_after(entry, rule.stop_cents)
        bar = quality[int(entry["entry_i"])]
        signal_ts = int(entry["signal_ts"])
        label, basis = c.signal_slices.get(signal_ts) or slice_at(clock, signal_ts, start_ts)
        if basis != "UNAVAILABLE":  # observations age out of memory; a resolved slice does not change
            c.signal_slices[signal_ts] = (label, basis)
        ask = None if bar.get("ask") is None else bar["ask"] // 100
        close = int(entry["observed_close_cents"])
        view["signal"] = {
            "ts": signal_ts,
            "at": _iso(signal_ts),
            "age_s": now - signal_ts,
            "close_cents": close,
            "ask_close_cents": ask,
            "slice": label,
            "clock_basis": basis,
            "in_slice": label in rule.slices,
            "intrabar_ambiguity": bool(stop["intrabar_ambiguity"]),
            "nba001_top_out_85": close >= TOP_OUT_CENTS or (ask is not None and ask >= TOP_OUT_CENTS),
        }
        view["stop"] = {
            "trigger_cents": rule.stop_cents,
            "hit": stop["stop_ts"] is not None,
            "ts": stop["stop_ts"],
            "at": _iso(stop["stop_ts"]),
            "close_cents": stop["stop_close_cents"],
        }
        if label in rule.slices:
            view["rule_state"] = "ENTRY_SIGNAL"
        elif label.startswith("UNAVAILABLE"):
            view["rule_state"] = "CROSSED_CLOCK_UNAVAILABLE"
        else:
            view["rule_state"] = "CROSSED_OUTSIDE_SLICE"
    else:
        reason = str(entry.get("reason"))
        view["rule_state"] = {
            "NO_QUALITY_BARS": "NO_QUALITY_CLOSE_YET",
            "NO_CROSS": "ARMED_BELOW_TRIGGER",
        }.get(reason, reason)
        if reason == "NO_CROSS" and view["last_close"] and view["last_close"]["bid_cents"] is not None:
            view["distance"] = {
                "trigger_cents": rule.entry_cents,
                "last_close_cents": view["last_close"]["bid_cents"],
                "cents_to_trigger": rule.entry_cents - view["last_close"]["bid_cents"],
                "basis": "LAST_QUALITY_MINUTE_YES_BID_CLOSE",
            }
    return view


def _refresh(day: Date, rule: Rule) -> dict[str, Any]:
    """One refresh of games, clocks, evidence and contract history. Runs on the single runner thread."""
    started = time.monotonic()
    deadline = started + 20.0
    now = int(_NOW())
    io = _pool("io", IO_WORKERS)
    _evict_idle()
    errors: list[dict[str, str]] = []
    source = "momento_desk:/api/slate"
    try:
        games = _desk_games(day)
    except Exception as exc:  # noqa: BLE001
        errors.append({"source": "momento_desk:/api/slate", "error": f"{type(exc).__name__}: {exc}"[:200]})
        source = "kalshi_public:/events"
        try:
            games = _kalshi_games(day)
        except Exception as exc2:  # noqa: BLE001
            errors.append({"source": "kalshi_public:/events", "error": f"{type(exc2).__name__}: {exc2}"[:200]})
            return {"games": None, "games_source": None, "errors": errors, "now": now}
    _last_games[day.isoformat()] = (games, source)

    evidence = io.submit(_evidence) if time.monotonic() - _EVIDENCE["at"] > EVIDENCE_TTL_S else None
    tracked = [(_game(g["event"]), g) for g in games]
    clocks = [io.submit(_poll_clock, gm, now) for gm, _ in tracked]

    def markets(gm: _Game) -> None:
        try:
            _event_markets(gm, fresh=source != "momento_desk:/api/slate")
        except Exception as exc:  # noqa: BLE001
            errors.append({"source": f"kalshi_public:/events/{gm.event}", "error": f"{type(exc).__name__}: {exc}"[:200]})

    for f in [io.submit(markets, gm) for gm, _ in tracked]:
        f.result()
    contracts: list[_Contract] = []
    for gm, g in tracked:
        tickers = [t["ticker"] for t in g["teams"]] or sorted(gm.markets)
        if not g["teams"]:
            g["teams"] = [
                {"ticker": t, "code": t.rsplit("-", 1)[-1], "label": gm.markets[t].get("yes_sub_title"),
                 "bid_cents": gm.markets[t].get("bid_cents"), "ask_cents": gm.markets[t].get("ask_cents"),
                 "quote_source": "kalshi_public:/events"}
                for t in tickers
            ]
        for t in tickers:
            c = _contract(t)
            c.error = None
            if c.open_ts is None:
                c.open_ts = (gm.markets.get(t) or {}).get("open_ts")
                if c.open_ts is None:
                    c.error = "OPEN_TIME_UNAVAILABLE"
            contracts.append(c)

    refresh_contracts(contracts, rule, now, deadline, io)
    for f in clocks:
        f.result()
    if evidence is not None:
        evidence.result()
    for gm, g in tracked:
        for t in g["teams"]:
            c = _contract(t["ticker"])
            c.result = evaluate_contract(c, rule, list(gm.clock), gm.start_ts, now)
    return {
        "games": games,
        "games_source": source,
        "errors": errors,
        "now": now,
        "refresh_ms": int((time.monotonic() - started) * 1000),
    }


# --------------------------------------------------------------------------------------------- evidence

def _evidence() -> None:
    try:
        from roller.choosin_texas.first78.api import handle_first78

        body = handle_first78("67")
    except Exception as exc:  # noqa: BLE001
        body = {"status": "ERROR", "message": f"{type(exc).__name__}: {exc}"[:200]}
    _EVIDENCE.update({"at": time.monotonic(), "body": body})


def _cell(part: dict[str, Any] | None) -> dict[str, Any] | None:
    if not part:
        return None
    trade = part.get("trade") or {}
    terminal = part.get("terminal") or {}
    return {
        "n": part.get("n"),
        "trade_key": trade.get("key"),
        "S_display": trade.get("S_display"),
        "S_pct_display": trade.get("S_pct_display"),
        "ev_per_trade_display": trade.get("ev_per_trade_display"),
        "terminal_win_display": terminal.get("p_display"),
        "terminal_win_pct_display": terminal.get("p_pct_display"),
    }


def evidence_view() -> dict[str, Any]:
    body = _EVIDENCE.get("body")
    base = {
        "route": "/choosin-texas/first78?variant=67",
        "labels": ["HISTORICAL", "CANDLE_PATH_NOT_FILL", "FEE_APPLICABILITY_UNVERIFIED"],
        "note": "S = share of entries with no later minute close at or below 67. EV per trade as the desk publishes "
        "it. Historical 2025-26 book, not this game.",
    }
    if not isinstance(body, dict):
        return {**base, "status": "NOT_LOADED"}
    if body.get("status") != "OBSERVED":
        return {**base, "status": body.get("status"), "message": body.get("message")}
    desk = body.get("desk") or {}
    parts = {p.get("partition_id"): p for p in desk.get("partitions") or []}
    return {
        **base,
        "status": "OBSERVED",
        "population_id": body.get("population_id"),
        "run_id": body.get("run_id"),
        "cache_key": body.get("cache_key"),
        "official_stop_cents": body.get("official_stop_cents"),
        "nba_q2": _cell(parts.get("Q2")),
        "nba_q3": _cell(parts.get("Q3")),
        "all_slices": _cell(desk.get("universe")),
        "disclaimers": list(desk.get("disclaimers") or []),
    }


# -------------------------------------------------------------------------------------------- response

QUEUE_ORDER = (
    "TRIGGER_MET_NOW",
    "ARMED_IN_SLICE",
    "ENTERED_HOLDING",
    "ARMED_WAITING_FOR_SLICE",
    "STOPPED",
    "EVALUATING",
    "CLOCK_UNAVAILABLE_AT_SIGNAL",
    "NOT_SELECTED_LATER_CONTRACT",
    "GAME_ALREADY_SELECTED",
    "NO_QUALITY_CLOSE_YET",
    "CONSUMED_OUTSIDE_SLICE",
    "SLICE_PASSED",
    "EXCLUDED_UNPROVEN_FIRST",
    "EXCLUDED_CHRONOLOGY_UNRESOLVED",
)


def _clock_view(game: _Game, now: int) -> dict[str, Any]:
    latest = game.clock[-1] if game.clock else None
    fresh = latest is not None and now - latest.received_at <= CLOCK_MAX_AGE_S
    slice_now = classify(latest) if fresh and latest else "UNAVAILABLE:NO_RECENT_OBSERVATION"
    return {
        "source": "kalshi_public:live_data/basketball_game",
        "milestone_id": game.milestone_id,
        "scheduled_start": _iso(game.start_ts),
        "status": None if latest is None else latest.status,
        "period": None if latest is None else latest.period,
        "period_remaining": None if latest is None else latest.period_remaining,
        "away_points": None if latest is None else latest.away_points,
        "home_points": None if latest is None else latest.home_points,
        "slice_now": slice_now,
        "observed_at": None if latest is None else _iso(latest.received_at),
        "source_updated_at": None if latest is None else _iso(latest.source_updated_at),
        "observations_in_memory": len(game.clock),
        "error": game.clock_error,
    }


def _queue_status(view: dict[str, Any], selected: str | None, slice_now: str, rule: Rule) -> str:
    state = view.get("rule_state")
    if not view["history"]["complete"]:
        return "EVALUATING"
    if state == "ENTRY_SIGNAL":
        if selected != view["ticker"]:
            return "NOT_SELECTED_LATER_CONTRACT"
        if view["stop"]["hit"]:
            return "STOPPED"
        if view["signal"]["ts"] >= (view.get("latest_bar_ts") or 0) and view["signal"]["age_s"] <= 120:
            return "TRIGGER_MET_NOW"
        return "ENTERED_HOLDING"
    if state == "CROSSED_OUTSIDE_SLICE":
        return "CONSUMED_OUTSIDE_SLICE"
    if state == "CROSSED_CLOCK_UNAVAILABLE":
        return "CLOCK_UNAVAILABLE_AT_SIGNAL"
    if state == "UNPROVEN_FIRST":
        return "EXCLUDED_UNPROVEN_FIRST"
    if state == "CHRONOLOGY_UNRESOLVED":
        return "EXCLUDED_CHRONOLOGY_UNRESOLVED"
    if slice_now in ("Q4", "OVERTIME", "FINAL"):
        return "SLICE_PASSED"
    if state == "ARMED_BELOW_TRIGGER":
        if selected is not None:
            return "GAME_ALREADY_SELECTED"
        return "ARMED_IN_SLICE" if slice_now in rule.slices else "ARMED_WAITING_FOR_SLICE"
    return "NO_QUALITY_CLOSE_YET"


def _build(day: Date, rule: Rule, summary: dict[str, Any], snap: dict[str, Any], finished: bool) -> dict[str, Any]:
    now = int(snap.get("now") or _NOW())
    inside = rule.window_start <= day.isoformat() <= rule.window_end
    labels = list(LABELS) + ([] if inside else ["OUTSIDE_REGISTERED_SEASON_WINDOW"])
    evidence = evidence_view()
    games_out: list[dict[str, Any]] = []
    queue: list[dict[str, Any]] = []
    for g in snap.get("games") or []:
        gm = _game(g["event"])
        clock = _clock_view(gm, now)
        views = []
        for t in g["teams"]:
            c = _contract(t["ticker"])
            view = dict(c.result) if c.result else {
                "ticker": t["ticker"], "rule_state": "EVALUATING", "signal": None, "stop": None, "distance": None,
                "last_close": None, "latest_bar_ts": None,
                "history": {"complete": False, "error": c.error},
            }
            view["team"] = {"code": t.get("code"), "label": t.get("label")}
            bid, ask = t.get("bid_cents"), t.get("ask_cents")
            view["live_quote"] = {
                "bid_cents": bid,
                "ask_cents": ask,
                "source": t.get("quote_source"),
                "bid_at_or_above_trigger": None if bid is None else bid >= rule.entry_cents,
                "note": "Observed live quote. Context only: the trigger is a settled minute close.",
            }
            views.append(view)
        entries = [v for v in views if v.get("rule_state") == "ENTRY_SIGNAL"]
        selected = min(entries, key=lambda v: (v["signal"]["ts"], v["ticker"]))["ticker"] if entries else None
        for v in views:
            v["selected"] = None if v.get("rule_state") != "ENTRY_SIGNAL" else v["ticker"] == selected
            v["queue_status"] = _queue_status(v, selected, clock["slice_now"], rule)
            v["trigger_met_now"] = v["queue_status"] == "TRIGGER_MET_NOW"
            v["armed_in_slice_now"] = v["queue_status"] == "ARMED_IN_SLICE"
            sig = v.get("signal") or {}
            v["evidence_slice"] = (
                sig.get("slice") if sig.get("slice") in rule.slices
                else clock["slice_now"] if clock["slice_now"] in rule.slices else None
            )
            queue.append({
                "event": g["event"],
                "game": f"{g.get('away') or '?'}@{g.get('home') or '?'}",
                "ticker": v["ticker"],
                "team": v["team"]["code"],
                "queue_status": v["queue_status"],
                "rule_state": v.get("rule_state"),
                "slice_now": clock["slice_now"],
                "period": clock["period"],
                "period_remaining": clock["period_remaining"],
                "last_close_cents": (v.get("last_close") or {}).get("bid_cents"),
                "cents_to_trigger": (v.get("distance") or {}).get("cents_to_trigger"),
                "live_bid_cents": v["live_quote"]["bid_cents"],
                "live_ask_cents": v["live_quote"]["ask_cents"],
                "signal_at": sig.get("at"),
                "signal_slice": sig.get("slice"),
                "stop_hit": (v.get("stop") or {}).get("hit"),
                "evidence_slice": v["evidence_slice"],
            })
        games_out.append({
            "event": g["event"],
            "title": g.get("title"),
            "away": g.get("away"),
            "home": g.get("home"),
            "tip": None if g.get("tip_ms") is None else _iso(int(g["tip_ms"]) / 1000),
            "desk_phase": g.get("desk_phase"),
            "desk_score": g.get("desk_score"),
            "clock": clock,
            "selection": {
                "rule": rule.selection,
                "selected_contract": selected,
                "state": "ENTRY_SELECTED" if selected else "NO_ENTRY_YET",
            },
            "contracts": views,
        })
    rank = {s: i for i, s in enumerate(QUEUE_ORDER)}
    queue.sort(key=lambda q: (rank.get(q["queue_status"], len(rank)), q["cents_to_trigger"] if q["cents_to_trigger"] is not None else 999, q["ticker"]))
    counts: dict[str, int] = {}
    for q in queue:
        counts[q["queue_status"]] = counts.get(q["queue_status"], 0) + 1
    if snap.get("games") is None:
        status = "SOURCE_UNAVAILABLE" if finished else "WARMING_UP"
    elif not games_out:
        status = "NO_GAMES"
    elif finished and all(q["queue_status"] != "EVALUATING" for q in queue) and not snap.get("errors"):
        status = "OK"
    else:
        status = "PARTIAL"
    return {
        "schema_version": SCHEMA_VERSION,
        "route": ROUTE,
        "status": status,
        "date": day.isoformat(),
        "date_zone": "America/Los_Angeles",
        "evaluated_at": _iso(now),
        "live_execution": False,
        "submits": False,
        "writes": False,
        "labels": labels,
        "strategy": summary,
        "rule": {
            "strategy_id": rule.strategy_id,
            "display_name": rule.display_name,
            "artifact": rule.artifact,
            "artifact_sha256": rule.sha256,
            "entry_trigger_cents": rule.entry_cents,
            "stop_trigger_cents": rule.stop_cents,
            "slices": list(rule.slices),
            "selection": rule.selection,
            "text": rule.text,
            "code": "ROLLER/roller/choosin_texas/first78/eligibility.py (find_entry, stop_after)",
            "validation": rule.validation,
        },
        "season_window": {
            "start": rule.window_start,
            "end": rule.window_end,
            "zone": rule.window_zone,
            "inside": inside,
        },
        "sources": {
            "games": snap.get("games_source"),
            "candles": "kalshi_public: candlesticks period_interval=1 (hourly bounds period_interval=60)",
            "clock": "kalshi_public: live_data/basketball_game (NBA-001's clock)",
            "evidence": "/choosin-texas/first78?variant=67 (in process)",
        },
        "source_errors": snap.get("errors") or [],
        "refresh": {
            "finished": finished,
            "refresh_ms": snap.get("refresh_ms"),
            "kalshi_requests_total": _COUNTS["kalshi_requests"],
        },
        "summary": {"games": len(games_out), "contracts": len(queue), "by_queue_status": counts},
        "queue": queue,
        "games": games_out,
        "evidence": evidence,
        "differences_from_research_definition": [dict(d) for d in DIFFERENCES],
    }


# ---------------------------------------------------------------------------------------------- entry

def parse_day(value: str | None) -> Date:
    if value in (None, ""):
        return datetime.fromtimestamp(_NOW(), LOCAL_ZONE).date()
    try:
        return Date.fromisoformat(str(value))
    except ValueError as exc:
        raise LiveEvaluationError("BAD_DATE", "date must be YYYY-MM-DD") from exc


def evaluate(date: str | None = None, budget_s: float = BUDGET_S) -> dict[str, Any]:
    """Evaluate one game date. Answers within ``budget_s``; an unfinished refresh keeps running in the
    background and the next call reads its result."""
    day = parse_day(date)
    rule, summary = load_rule()
    key = day.isoformat()
    cached = _RESPONSES.get(key)
    if cached and time.monotonic() - cached[0] < RESPONSE_TTL_S:
        return cached[1]
    with _STATE_LOCK:
        running = _RUNNING.get(key)
        if running is None or running.done():
            running = _pool("runner", 1).submit(_refresh, day, rule)
            _RUNNING[key] = running
    try:
        snap = running.result(timeout=budget_s)
        finished = True
    except FutureTimeout:
        games, source = _last_games.get(key, (None, None))
        snap = {"games": games, "games_source": source, "errors": [], "now": int(_NOW())}
        finished = False
    body = _build(day, rule, summary, snap, finished)
    if finished and body["status"] in ("OK", "NO_GAMES"):
        _RESPONSES[key] = (time.monotonic(), body)
    return body


_last_games: dict[str, tuple[list[dict[str, Any]], str]] = {}


def handle_live_evaluation(date: str | None = None) -> dict[str, Any]:
    from roller.momento.api import MomentoApiError

    try:
        return evaluate(date)
    except LiveEvaluationError as exc:
        raise MomentoApiError(exc.code, exc.message, status_code=exc.status_code) from exc
