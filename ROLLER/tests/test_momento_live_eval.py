"""Live evaluation of FIRST78_67 on one day's NBA games. A fake desk + Kalshi; no network."""

from __future__ import annotations

import builtins
import hashlib
import pathlib
import random
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from roller.choosin_texas.first78.eligibility import find_entry, stop_after  # noqa: E402
from roller.momento import live_eval as le  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
ARTIFACT = REPO / "research/season_strategy/2026_27/FIRST78_67_OFFICIAL_V1.json"
START = 1_792_522_800  # 2026-10-20T19:00:00Z, an hour boundary
DAY = "2026-10-20"
EVENT = "KXNBAGAME-26OCT20AAABBB"
A, B = f"{EVENT}-AAA", f"{EVENT}-BBB"

FAKE_EVIDENCE = {
    "status": "OBSERVED",
    "population_id": "DERIVED_FOUR_FIRST78",
    "run_id": "fake",
    "official_stop_cents": 67,
    "desk": {
        "partitions": [
            {"partition_id": "Q2", "n": 294, "trade": {"key": "78/67", "S_display": "131/294"}, "terminal": {"p_display": "252/294"}},
            {"partition_id": "Q3", "n": 275, "trade": {"key": "78/67", "S_display": "133/275"}, "terminal": {"p_display": "223/275"}},
        ],
        "universe": {"n": 854, "trade": {"key": "78/67", "S_display": "397/854"}},
    },
}


def _d(cents):
    return None if cents is None else f"{cents / 100:.4f}"


class FakeSources:
    """Kalshi public REST + the desk slate, served from minute rows (bid, ask, low, high, vol) in cents."""

    def __init__(self) -> None:
        self.now = START
        self.markets: dict[str, dict[int, tuple]] = {}
        self.open: dict[str, int] = {}
        self.events: dict[str, list[str]] = {}
        self.live: dict[str, dict] = {}
        self.milestone_start: dict[str, int] = {}
        self.slate: dict | Exception | None = None
        self.delay = 0.0
        self.paths: list[str] = []

    def minute(self, ts, row):
        bid, ask, low, high, vol = row
        return {
            "end_period_ts": ts,
            "yes_bid": {"close_dollars": _d(bid), "low_dollars": _d(low), "high_dollars": _d(high)},
            "yes_ask": {"close_dollars": _d(ask)},
            "volume_fp": f"{vol / 100:.2f}",
        }

    def hour(self, end, rows):
        bids = [r for r in rows if r[0] is not None]
        return {
            "end_period_ts": end,
            "yes_bid": {
                "high_dollars": _d(max(r[3] for r in bids)) if bids else None,
                "low_dollars": _d(min(r[2] for r in bids)) if bids else None,
            },
            "volume_fp": f"{sum(r[4] for r in rows) / 100:.2f}",
        }

    def candles(self, ticker, start, end, interval):
        if (end - start) // (interval * 60) > le.MAX_PERIODS:
            raise RuntimeError("HTTP 400 max candlesticks")
        rows = {ts: r for ts, r in self.markets[ticker].items() if ts <= self.now}
        if interval == 1:
            return [self.minute(ts, r) for ts, r in sorted(rows.items()) if start <= ts <= end]
        hours: dict[int, list] = {}
        for ts, r in rows.items():
            hours.setdefault(le._hour_end(ts), []).append(r)
        return [self.hour(h, rs) for h, rs in sorted(hours.items()) if start <= h <= end and h <= self.now]

    def __call__(self, url, timeout):
        if self.delay:
            time.sleep(self.delay)
        u = urllib.parse.urlsplit(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        self.paths.append(u.path)
        if u.netloc == "desk.test":
            if isinstance(self.slate, Exception):
                raise self.slate
            return self.slate
        assert u.scheme == "https" and u.netloc == "external-api.kalshi.com"
        path = u.path.removeprefix("/trade-api/v2")
        parts = path.strip("/").split("/")
        if parts[0] == "series" and parts[-1] == "candlesticks":
            return {"candlesticks": self.candles(parts[3], int(q["start_ts"]), int(q["end_ts"]), int(q["period_interval"]))}
        if path == "/markets/candlesticks":
            tickers = q["market_tickers"].split(",")
            interval = int(q["period_interval"])
            if len(tickers) * ((int(q["end_ts"]) - int(q["start_ts"])) // (interval * 60)) > le.MAX_BATCH_PERIODS:
                raise RuntimeError("HTTP 400 max candlesticks across all markets")
            return {"markets": [{"market_ticker": t, "candlesticks": self.candles(t, int(q["start_ts"]), int(q["end_ts"]), interval)} for t in tickers]}
        if path == "/events":
            return {"events": [{"event_ticker": e} for e in self.events], "cursor": ""}
        if parts[0] == "events":
            event = parts[1]
            return {"event": {"event_ticker": event, "markets": [
                {"ticker": t, "open_time": le._iso(self.open[t]).replace("+00:00", "Z"), "yes_sub_title": t[-3:],
                 "yes_bid_dollars": _d(self._last(t)[0]), "yes_ask_dollars": _d(self._last(t)[1])}
                for t in self.events[event]]}}
        if path == "/milestones":
            event = q["related_event_ticker"]
            return {"milestones": [{"id": f"m-{event}", "type": "basketball_game",
                                    "start_date": le._iso(self.milestone_start.get(event, START)).replace("+00:00", "Z")}]}
        if parts[0] == "live_data":
            event = parts[-1].removeprefix("m-")
            return {"live_data": {"details": dict(self.live.get(event) or {"status": "scheduled", "period": 0}, last_updated_ts=self.now - 3)}}
        raise AssertionError(f"unexpected {url}")

    def _last(self, ticker):
        rows = [r for ts, r in sorted(self.markets[ticker].items()) if ts <= self.now]
        return rows[-1] if rows else (None, None)

    def add_game(self, event, tickers, *, date=DAY, desk=True):
        self.events[event] = tickers
        games = [] if not isinstance(self.slate, dict) else self.slate["games"]
        games.append({"event": event, "league": "NBA", "date": date, "away": event[-6:-3], "home": event[-3:], "tip": START * 1000,
                      "phase": "live", "teams": [{"ticker": t, "code": t[-3:], "label": t[-3:], "bid": self._last(t)[0], "ask": self._last(t)[1]} for t in tickers]})
        if desk:
            self.slate = {"games": games}


@pytest.fixture
def fake(monkeypatch):
    f = FakeSources()
    le.reset_state()
    monkeypatch.setattr(le, "_GET", f)
    monkeypatch.setattr(le, "_NOW", lambda: f.now)
    monkeypatch.setattr(le, "DESK_ORIGIN", "http://desk.test")
    monkeypatch.setattr(le._SPACING, "gap_s", 0.0)
    monkeypatch.setattr(le, "_evidence", lambda: le._EVIDENCE.update({"at": time.monotonic(), "body": FAKE_EVIDENCE}))
    yield f
    f.delay = 0.0
    for fut in list(le._RUNNING.values()):  # never let a background refresh outlive the fake transport
        fut.result(timeout=30)
    le.reset_state()


def _flat(f, ticker, frm, to, bid, ask=None, vol=100):
    rows = f.markets.setdefault(ticker, {})
    for ts in range(frm, to + 1, 60):
        rows[ts] = (bid, bid + 1 if ask is None else ask, bid, bid, vol)
    f.open.setdefault(ticker, frm - 60)


def _rule():
    return le.load_rule()[0]


# ------------------------------------------------------------------------------------- rule equivalence

def _random_rows(rng, open_ts, hours):
    rows = {}
    price = rng.randint(45, 92)
    dips = rng.random() < 0.5  # without intrabar dips the hourly low is the lowest close: the tightest bound
    for m in range(hours * 60):
        ts = open_ts + 60 * (m + 1)
        if rng.random() < 0.07:
            continue
        price = min(99, max(1, price + rng.choice((-3, -2, -1, 0, 0, 0, 1, 2, 3)) + (rng.choice((-14, 14)) if rng.random() < 0.01 else 0)))
        if rng.random() < 0.02:
            rows[ts] = (None, None, None, None, 0)
            continue
        ask = min(100, price + rng.choice((1, 1, 1, 2, 3, 6, 12)))
        if rng.random() < 0.01:
            ask = price - 1
        low = max(0, price - rng.choice((0, 0, 0, 1, 4, 13))) if dips else price
        high = min(99, price + rng.choice((0, 0, 1, 3))) if dips else price
        rows[ts] = (price, ask, low, high, rng.choice((0, 0, 100, 250, 1000)))
    return rows


def test_sparse_walk_matches_full_scan_on_random_paths(fake):
    rule = _rule()
    rng = random.Random(78_67)
    pool = ThreadPoolExecutor(max_workers=4)
    crossed = stopped = unproven = 0
    for i in range(120):
        ticker = f"KXNBAGAME-RAND{i:03d}-AAA"
        open_ts = START - 30 * 3600 - 17 * 60
        fake.markets[ticker] = _random_rows(rng, open_ts, 30)
        c = le._Contract(ticker)
        c.open_ts = open_ts
        for now in sorted(rng.sample(range(START - 26 * 3600, START), 3)) + [START + 3600]:
            fake.now = now
            le.refresh_contracts([c], rule, now, time.monotonic() + 60, pool)
            view = le.evaluate_contract(c, rule, [], None, now)
            full = [le.bar_from_candle(fake.minute(ts, r)) for ts, r in sorted(fake.markets[ticker].items()) if ts <= now - le.BAR_SETTLE_S]
            entry = find_entry(full, rule.entry_cents)
            assert view["history"]["complete"], (ticker, now, view["history"])
            if entry.get("cross_found"):
                stop = stop_after(entry, rule.stop_cents)
                assert view["signal"]["ts"] == entry["signal_ts"]
                assert view["signal"]["close_cents"] == entry["observed_close_cents"]
                assert view["signal"]["intrabar_ambiguity"] == stop["intrabar_ambiguity"]
                assert view["stop"]["ts"] == stop["stop_ts"]
            else:
                assert view["signal"] is None
                assert view["rule_state"] == {"NO_QUALITY_BARS": "NO_QUALITY_CLOSE_YET", "NO_CROSS": "ARMED_BELOW_TRIGGER"}.get(entry["reason"], entry["reason"])
        crossed += view["signal"] is not None
        stopped += bool(view["stop"] and view["stop"]["hit"])
        unproven += view["rule_state"] == "UNPROVEN_FIRST"
        assert view["history"]["minute_bars_read"] <= len(fake.markets[ticker])
    pool.shutdown()
    assert crossed > 20 and stopped > 5 and unproven > 5  # the sample exercises every branch


def test_single_minute_at_each_threshold_far_from_the_tail(fake):
    """One quality close exactly at the trigger, then one exactly at the stop, in hours the walk must read."""
    rule = _rule()
    open_ts = START - 40 * 3600
    rows = fake.markets.setdefault(A, {})
    for ts in range(open_ts + 60, START + 1, 60):
        hours_in = (ts - open_ts) // 3600
        rows[ts] = (None, None, None, None, 0) if hours_in < 5 else (70, 71, 70, 70, 0 if hours_in < 9 else 100)
    cross = open_ts + 15 * 3600 + 23 * 60
    rows[cross] = (78, 79, 78, 78, 100)
    for ts in range(cross + 60, START + 1, 60):
        rows[ts] = (75, 76, 75, 75, 100)
    stop = cross + 12 * 3600 + 7 * 60
    rows[stop] = (67, 68, 67, 67, 100)
    c = le._Contract(A)
    c.open_ts = open_ts
    fake.now = START
    with ThreadPoolExecutor(max_workers=2) as pool:
        le.refresh_contracts([c], rule, START, time.monotonic() + 60, pool)
    view = le.evaluate_contract(c, rule, [], None, START)
    assert view["history"]["complete"]
    assert view["signal"]["ts"] == cross and view["stop"]["ts"] == stop
    assert view["history"]["minute_bars_read"] < len(rows) // 2


def test_hour_bounds_skip_only_irrelevant_hours():
    rule = _rule()
    assert le.hour_needed(le.FRESH, (9000, 1000, 0), rule) is False
    assert le.hour_needed(le.FRESH, (None, None, None), rule) is True
    assert le.hour_needed(le.ARMED, (7799, 7000, 500), rule) is False
    assert le.hour_needed(le.ARMED, (7800, 7000, 500), rule) is True
    assert le.hour_needed(le.ENTERED, (9000, 6701, 500), rule) is False
    assert le.hour_needed(le.ENTERED, (9000, 6700, 500), rule) is True
    assert le.hour_needed(le.DONE, (None, None, None), rule) is False


def test_rule_parameters_come_from_the_registered_artifact():
    rule, summary = le.load_rule()
    assert rule.strategy_id == "FIRST78_67" and summary["official_strategy_id"] == "FIRST78_67"
    assert (rule.entry_cents, rule.stop_cents, rule.slices, rule.selection) == (78, 67, ("Q2", "Q3"), "CONTRACT_WISE_FIRST")
    assert rule.artifact == "research/season_strategy/2026_27/FIRST78_67_OFFICIAL_V1.json"
    assert rule.sha256 == hashlib.sha256(ARTIFACT.read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------------ clock

def _obs(status="inprogress", period=2, remaining="05:00", at=START, updated=None, kind="quarter"):
    return le.ClockObs(at, at if updated is None else updated, status, period, kind, remaining)


def test_classify_matches_nba001_slice_rules():
    assert le.classify(_obs(status="scheduled", period=0)) == "PREGAME"
    assert le.classify(_obs(period=2)) == "Q2"
    assert le.classify(_obs(period=3)) == "Q3"
    assert le.classify(_obs(period=5)) == "OVERTIME"
    assert le.classify(_obs(remaining="00:00")) == "PERIOD_BREAK"
    assert le.classify(_obs(status="halftime")) == "PERIOD_BREAK"
    assert le.classify(_obs(status="complete")) == "FINAL"
    assert le.classify(_obs(updated=START - 301)) == "UNAVAILABLE:SOURCE_STALE"
    assert le.classify(_obs(kind="half")) == "UNAVAILABLE:NOT_QUARTERS"
    assert le.classify(_obs(status="postponed")) == "UNAVAILABLE:STATUS_postponed"


def test_slice_at_signal_nearest_then_bounds():
    t = START + 1800
    assert le.slice_at([_obs(period=2, at=t + 80)], t, START) == ("Q2", "NEAREST_OBSERVATION_90S")
    assert le.slice_at([_obs(period=2, at=t + 200)], START - 60, START) == ("PREGAME", "BEFORE_SCHEDULED_START")
    assert le.slice_at([_obs(period=1, at=t + 600)], t, START)[0] == "PREGAME_OR_Q1"
    assert le.slice_at([_obs(period=4, at=t - 600)], t, START)[0] == "AFTER_Q3"
    assert le.slice_at([_obs(period=3, at=t - 600), _obs(period=3, at=t + 600)], t, START) == ("Q3", "BRACKETED_BY_OBSERVATIONS")
    assert le.slice_at([_obs(period=2, at=t - 600), _obs(period=3, at=t + 600)], t, START)[1] == "UNAVAILABLE"
    assert le.slice_at([], t, START)[0].startswith("UNAVAILABLE")


# ------------------------------------------------------------------------------------------------ route

def _q2_now(f):
    f.now = START + 3 * 3600 + 1234
    f.live[EVENT] = {"status": "inprogress", "period": 2, "period_type": "quarter", "period_remaining_time": "06:12",
                     "away_points": 50, "home_points": 61}
    return (f.now - le.BAR_SETTLE_S) // 60 * 60  # the newest settled minute


def test_route_reports_trigger_met_now_and_contract_wise_first(fake):
    from fastapi.testclient import TestClient
    import terminal_api

    last = _q2_now(fake)
    _flat(fake, A, START - 72 * 3600, last - 60, 70)
    fake.markets[A][last] = (78, 79, 77, 78, 300)
    _flat(fake, B, START - 72 * 3600, last, 22)
    fake.add_game(EVENT, [A, B])
    started = time.perf_counter()
    response = TestClient(terminal_api.app).get(f"/momento/live-evaluation?date={DAY}")
    assert time.perf_counter() - started < 2.0
    assert response.status_code == 200
    body = response.json()
    if not body["refresh"]["finished"]:  # a slow test host: the background refresh finishes the job
        le._RUNNING[DAY].result(timeout=10)
        le._RESPONSES.clear()
        body = le.evaluate(DAY)
    assert body["status"] == "OK"
    assert body["live_execution"] is False and body["submits"] is False and body["writes"] is False
    for label in ("RESEARCH_ONLY", "SHADOW", "CANDLE_PATH_NOT_FILL", "OUTSIDE_REGISTERED_SEASON_WINDOW"):
        assert label in body["labels"]
    assert body["season_window"]["inside"] is False
    game = body["games"][0]
    assert game["clock"]["slice_now"] == "Q2"
    assert game["selection"] == {"rule": "CONTRACT_WISE_FIRST", "selected_contract": A, "state": "ENTRY_SELECTED"}
    a, b = game["contracts"]
    assert a["queue_status"] == "TRIGGER_MET_NOW" and a["trigger_met_now"] is True
    assert a["signal"]["ts"] == last and a["signal"]["slice"] == "Q2" and a["signal"]["clock_basis"] == "NEAREST_OBSERVATION_90S"
    assert a["signal"]["in_slice"] is True and a["evidence_slice"] == "Q2"
    assert a["live_quote"]["source"] == "momento_desk:/api/slate"
    assert b["queue_status"] == "GAME_ALREADY_SELECTED"
    assert b["distance"]["cents_to_trigger"] == 56
    assert body["queue"][0]["ticker"] == A
    assert body["evidence"]["nba_q2"]["n"] == 294
    assert {d["topic"] for d in body["differences_from_research_definition"]} >= {"trigger", "clock", "history"}


def test_armed_in_slice_then_holding_and_stop(fake):
    last = _q2_now(fake)
    _flat(fake, A, START - 48 * 3600, last, 74)
    _flat(fake, B, START - 48 * 3600, last, 26)
    fake.add_game(EVENT, [A, B])
    body = le.evaluate(DAY, budget_s=10)
    a = body["games"][0]["contracts"][0]
    assert a["queue_status"] == "ARMED_IN_SLICE" and a["armed_in_slice_now"] is True
    assert a["distance"] == {"trigger_cents": 78, "last_close_cents": 74, "cents_to_trigger": 4, "basis": "LAST_QUALITY_MINUTE_YES_BID_CLOSE"}
    # the next close crosses (still Q2), two minutes later the contract trades at 66
    fake.markets[A][last + 60] = (79, 80, 79, 79, 100)
    fake.now += 60
    le._RESPONSES.clear()
    body = le.evaluate(DAY, budget_s=10)
    assert body["games"][0]["contracts"][0]["queue_status"] == "TRIGGER_MET_NOW"
    fake.markets[A][last + 120] = (75, 76, 75, 75, 100)
    fake.now += 60
    le._RESPONSES.clear()
    assert le.evaluate(DAY, budget_s=10)["games"][0]["contracts"][0]["queue_status"] == "ENTERED_HOLDING"
    fake.markets[A][last + 180] = (66, 67, 66, 66, 100)
    fake.now += 60
    le._RESPONSES.clear()
    a = le.evaluate(DAY, budget_s=10)["games"][0]["contracts"][0]
    assert a["queue_status"] == "STOPPED" and a["stop"] == {
        "trigger_cents": 67, "hit": True, "ts": last + 180, "at": le._iso(last + 180), "close_cents": 66}


def test_pregame_cross_consumes_the_contract(fake):
    last = _q2_now(fake)
    _flat(fake, A, START - 48 * 3600, START - 2 * 3600, 70)
    _flat(fake, A, START - 2 * 3600 + 60, START, 79)  # first up-cross before the scheduled start
    _flat(fake, A, START + 60, last - 600, 72)
    _flat(fake, A, last - 540, last, 80)  # crosses again in Q2: not a FIRST78 entry
    _flat(fake, B, START - 48 * 3600, last, 25)
    fake.add_game(EVENT, [A, B])
    a, b = le.evaluate(DAY, budget_s=10)["games"][0]["contracts"]
    assert a["rule_state"] == "CROSSED_OUTSIDE_SLICE" and a["queue_status"] == "CONSUMED_OUTSIDE_SLICE"
    assert a["signal"]["ts"] == START - 2 * 3600 + 60 and a["signal"]["clock_basis"] == "BEFORE_SCHEDULED_START"
    assert b["queue_status"] == "ARMED_IN_SLICE"


def test_unproven_first_and_slice_passed(fake):
    last = _q2_now(fake)
    fake.live[EVENT]["period"] = 4
    _flat(fake, A, START - 48 * 3600, last, 85)
    _flat(fake, B, START - 48 * 3600, last, 12)
    fake.add_game(EVENT, [A, B])
    a, b = le.evaluate(DAY, budget_s=10)["games"][0]["contracts"]
    assert a["queue_status"] == "EXCLUDED_UNPROVEN_FIRST"
    assert b["queue_status"] == "SLICE_PASSED"


def test_desk_down_falls_back_to_kalshi_events(fake):
    last = _q2_now(fake)
    _flat(fake, A, START - 24 * 3600, last, 60)
    _flat(fake, B, START - 24 * 3600, last, 40)
    fake.add_game(EVENT, [A, B], desk=False)
    fake.slate = ConnectionRefusedError("desk down")
    body = le.evaluate(DAY, budget_s=10)
    assert body["sources"]["games"] == "kalshi_public:/events"
    assert body["source_errors"][0]["source"] == "momento_desk:/api/slate"
    assert body["status"] == "PARTIAL"
    assert {c["live_quote"]["source"] for c in body["games"][0]["contracts"]} == {"kalshi_public:/events"}
    assert {c["queue_status"] for c in body["games"][0]["contracts"]} == {"ARMED_IN_SLICE"}


def test_no_games_and_no_sources(fake):
    fake.slate = {"games": []}
    assert le.evaluate(DAY, budget_s=10)["status"] == "NO_GAMES"
    le.reset_state()
    fake.slate = ConnectionRefusedError("desk down")
    fake.events = {}
    fake_events_down = fake.__call__

    def kalshi_down(url, timeout):
        if "external-api" in url:
            raise TimeoutError("kalshi down")
        return fake_events_down(url, timeout)

    le._GET = kalshi_down
    assert le.evaluate(DAY, budget_s=10)["status"] == "SOURCE_UNAVAILABLE"


def test_slow_sources_still_answer_inside_the_budget(fake):
    last = _q2_now(fake)
    _flat(fake, A, START - 24 * 3600, last, 70)
    _flat(fake, B, START - 24 * 3600, last, 30)
    fake.add_game(EVENT, [A, B])
    fake.delay = 0.4
    started = time.perf_counter()
    body = le.evaluate(DAY)
    assert time.perf_counter() - started < 2.0
    assert body["status"] in ("WARMING_UP", "PARTIAL") and body["refresh"]["finished"] is False
    fake.delay = 0.0
    le._RUNNING[DAY].result(timeout=30)
    body = le.evaluate(DAY)
    assert body["status"] == "OK"


def test_bad_date_is_a_400(fake):
    from fastapi.testclient import TestClient
    import terminal_api

    response = TestClient(terminal_api.app).get("/momento/live-evaluation?date=20-10-2026")
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "BAD_DATE"


def test_evaluation_writes_no_file(fake, monkeypatch):
    last = _q2_now(fake)
    _flat(fake, A, START - 24 * 3600, last, 70)
    _flat(fake, B, START - 24 * 3600, last, 30)
    fake.add_game(EVENT, [A, B])
    real_open = builtins.open

    def guarded_open(file, mode="r", *args, **kwargs):
        if any(ch in mode for ch in "wax+"):
            raise AssertionError(f"write attempted: {file}")
        return real_open(file, mode, *args, **kwargs)

    def refuse(*_args, **_kwargs):
        raise AssertionError("write attempted")

    with monkeypatch.context() as m:
        m.setattr(builtins, "open", guarded_open)
        for name in ("write_text", "write_bytes", "mkdir", "touch", "unlink", "rename", "replace"):
            m.setattr(pathlib.Path, name, refuse)
        body = le.evaluate(DAY, budget_s=10)
    assert body["status"] == "OK"


def test_module_has_no_order_or_signing_path():
    source = Path(le.__file__).read_text()
    for banned in ("/portfolio", "orders", "Authorization", "KALSHI-ACCESS", "method=", "POST", "private_key", "VITAL_AWS_CONTROL", "momento-live"):
        assert banned not in source, banned
    assert le.PUBLIC_ORIGIN == "https://external-api.kalshi.com"


def test_real_evidence_reads_the_first78_desk():
    le._evidence()
    view = le.evidence_view()
    assert view["route"] == "/choosin-texas/first78?variant=67"
    if view["status"] == "OBSERVED":
        assert view["population_id"] == "DERIVED_FOUR_FIRST78"
        assert view["nba_q2"]["trade_key"] == "78/67" and view["nba_q3"]["trade_key"] == "78/67"
    else:
        assert view["status"] in {"ARTIFACT_UNAVAILABLE", "ARTIFACT_STALE", "POPULATION_MISMATCH"}


def test_idle_contracts_leave_memory(fake):
    le._contract("KXNBAGAME-OLD-AAA").used -= le.IDLE_EVICT_S + 1
    le._game("KXNBAGAME-OLD").used -= le.IDLE_EVICT_S + 1
    kept = le._contract(A)
    le._evict_idle()
    assert "KXNBAGAME-OLD-AAA" not in le._CONTRACTS and "KXNBAGAME-OLD" not in le._GAMES
    assert le._CONTRACTS[A] is kept
