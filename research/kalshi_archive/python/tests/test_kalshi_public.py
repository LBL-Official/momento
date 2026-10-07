"""Unsigned Kalshi public client: rate limit, retry/backoff, headers, paging, live/historical split."""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

import pytest
from archive_testkit import UA, Clock, espn_tape, load, make_cfg, read_http, resp

from momento_archive import tape as T
from momento_archive.http_common import HttpFetcher, TokenBucket
from momento_archive.kalshi_public import KalshiHttpError, KalshiPublic, cutoff_unix, series_of


class Net:
    """Scripted transport: a list of responses/exceptions per call, or a callable router."""

    def __init__(self, router):
        self.router, self.calls = router, []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, dict(headers), timeout))
        r = self.router(url, len(self.calls)) if callable(self.router) else self.router[min(len(self.calls), len(self.router)) - 1]
        if isinstance(r, Exception):
            raise r
        return r


def client(net, clock=None, **cfgkw):
    clock = clock or Clock()
    return KalshiPublic(make_cfg("/nonexistent-not-used", **cfgkw), transport=net, sleep=clock.sleep, mono=clock.mono), clock


# ------------------------------------------------------------------ rate limit / retry


def test_token_bucket_spaces_requests_at_the_configured_rate():
    clk = Clock()
    b = TokenBucket(2.0, burst=1.0, clock=clk.mono, sleep=clk.sleep)
    t0 = clk.mono()
    for _ in range(7):
        b.acquire()
    assert clk.mono() - t0 == pytest.approx(3.0, abs=1e-6)         # 6 waits of 0.5 s after the burst token


def test_bucket_refills_during_idle_time_and_caps_at_burst():
    clk = Clock()
    b = TokenBucket(2.0, burst=3.0, clock=clk.mono, sleep=clk.sleep)
    for _ in range(3):
        assert b.acquire() == 0.0
    clk.advance(100)
    assert [b.acquire() for _ in range(3)] == [0.0, 0.0, 0.0] and b.acquire() > 0


def test_client_default_rate_is_two_per_second():
    from momento_archive.config import ArchiveConfig
    assert ArchiveConfig().kalshi_rest_rps == 2.0
    net = Net([resp({"events": [], "cursor": ""})])
    k, clk = client(net, kalshi_rest_rps=ArchiveConfig().kalshi_rest_rps)
    t0 = clk.mono()
    for _ in range(11):
        k.events("KXNBAGAME", status="open")
    assert clk.mono() - t0 == pytest.approx(5.0, abs=1e-6)         # 10 gaps x 0.5 s: never above 2 req/s
    with pytest.raises(ValueError):
        make_cfg("/x", kalshi_rest_rps=20.0).validate()            # the shared account limit is respected


def test_retries_503_with_exponential_backoff_then_succeeds():
    net = Net([resp({}, 503), resp({}, 503), resp({"ok": 1})])
    k, clk = client(net, kalshi_rest_rps=5.0)
    t0 = clk.mono()
    assert k.get_json("/series/KXNBAGAME") == {"ok": 1}
    assert len(net.calls) == 3
    assert clk.mono() - t0 >= 1.0 + 2.0 - 0.01                     # backoff 1 s then 2 s


def test_429_honours_retry_after_and_counts_throttling():
    net = Net([resp({}, 429, {"Retry-After": "7"}), resp({"ok": True})])
    k, clk = client(net)
    t0 = clk.mono()
    assert k.get_json("/exchange/status") == {"ok": True}
    assert clk.mono() - t0 >= 7.0
    assert k.fetcher.counters["throttled_429"] == 1 and k.fetcher.counters["retries"] == 1


def test_gives_up_after_max_attempts_and_raises_a_typed_error():
    net = Net([resp({}, 500)])
    k, _ = client(net, http_max_attempts=3)
    with pytest.raises(KalshiHttpError) as ei:
        k.get_json("/markets/X")
    assert ei.value.status == 500 and len(net.calls) == 3


def test_non_retryable_4xx_is_not_retried():
    net = Net([resp({"error": "nope"}, 404)])
    k, _ = client(net)
    with pytest.raises(KalshiHttpError) as ei:
        k.market("KXNBAGAME-NOPE")
    assert ei.value.status == 404 and len(net.calls) == 1


def test_transport_exceptions_are_retried_and_reported_not_leaked():
    net = Net([TimeoutError("read timed out"), ConnectionResetError("reset"), resp({"ok": 1})])
    k, _ = client(net)
    assert k.get_json("/series/KXNBAGAME") == {"ok": 1}
    net2 = Net([TimeoutError("read timed out")])
    k2, _ = client(net2, http_max_attempts=2)
    res = k2.request("/series/KXNBAGAME")
    assert (res.status, res.ok, res.attempts) == (0, False, 2) and "TimeoutError" in res.error


# ------------------------------------------------------------------ honesty / safety


def test_requests_carry_only_the_honest_user_agent_and_plain_accept():
    net = Net([resp({"events": [], "cursor": ""})])
    k, _ = client(net)
    k.events("KXNBAGAME", status="open")
    _, headers, timeout = net.calls[0]
    assert headers == {"User-Agent": UA, "Accept": "application/json"}
    assert timeout == 20.0
    assert "mozilla" not in headers["User-Agent"].lower()


def test_browser_user_agents_are_rejected_by_config():
    with pytest.raises(ValueError):
        make_cfg("/x", user_agent="Mozilla/5.0 (Macintosh) Chrome/128").validate()


def test_non_public_paths_are_refused_before_any_request():
    net = Net([resp({})])
    k, _ = client(net)
    for bad in ("/portfolio/balance", "/trade-api/v2/portfolio/orders", "portfolio", "/login", "/markets/../portfolio/x"):
        with pytest.raises(ValueError):
            k.request(bad)
    assert net.calls == []


# ------------------------------------------------------------------ endpoints


def test_urls_match_the_rust_public_client_paths():
    net = Net(lambda url, n: resp({"events": [], "cursor": "", "trades": [], "candlesticks": []}))
    k, _ = client(net)
    k.events("KXNBAGAME", status="open")
    k.event("KXNBAGAME-26OCT06MIATOR")
    k.series("KXNBAGAME")
    k.market("KXNBAGAME-26OCT06MIATOR-MIA")
    k.orderbook("KXNBAGAME-26OCT06MIATOR-MIA", depth=3)
    k.trades("T", min_ts=1, max_ts=2)
    k.trades("T", min_ts=1, max_ts=2, historical=True)
    k.candlesticks("KXNBAGAME", "T", 10, 20, 1)
    k.candlesticks("KXNBAGAME", "T", 10, 20, 1, historical=True)
    urls = [c[0] for c in net.calls]
    base = "https://external-api.kalshi.com/trade-api/v2"
    assert urls[0] == f"{base}/events?series_ticker=KXNBAGAME&status=open&with_nested_markets=true&limit=200"
    assert urls[1] == f"{base}/events/KXNBAGAME-26OCT06MIATOR?with_nested_markets=true"
    assert urls[2] == f"{base}/series/KXNBAGAME"
    assert urls[3] == f"{base}/markets/KXNBAGAME-26OCT06MIATOR-MIA"
    assert urls[4] == f"{base}/markets/KXNBAGAME-26OCT06MIATOR-MIA/orderbook?depth=3"
    assert urls[5] == f"{base}/markets/trades?ticker=T&min_ts=1&max_ts=2&limit=1000"
    assert urls[6] == f"{base}/historical/trades?ticker=T&min_ts=1&max_ts=2&limit=1000"
    assert urls[7] == f"{base}/series/KXNBAGAME/markets/T/candlesticks?start_ts=10&end_ts=20&period_interval=1"
    assert urls[8] == f"{base}/historical/markets/T/candlesticks?start_ts=10&end_ts=20&period_interval=1"


def test_event_paging_follows_the_cursor_and_stops_at_max_pages():
    def router(url, n):
        q = parse_qs(urlparse(url).query)
        cur = q.get("cursor", [None])[0]
        if cur is None:
            return resp({"events": [{"event_ticker": "A"}], "cursor": "c1"})
        if cur == "c1":
            return resp({"events": [{"event_ticker": "B"}], "cursor": "c2"})
        return resp({"events": [{"event_ticker": "C"}], "cursor": ""})

    k, _ = client(Net(router))
    assert [e["event_ticker"] for e in k.open_events("KXNBAGAME")] == ["A", "B", "C"]
    k2, _ = client(Net(lambda u, n: resp({"events": [{"event_ticker": f"E{n}"}], "cursor": "more"})))
    assert len(k2.open_events("KXNBAGAME", max_pages=4)) == 4


def test_real_fixture_shapes_parse():
    net = Net(lambda url, n: resp(load("kalshi_events_nba_open.json")) if "/events" in url else resp(load("kalshi_series_KXNBAGAME.json")))
    k, _ = client(net)
    evs = k.open_events("KXNBAGAME")
    assert len(evs) == 7 and evs[0]["markets"][0]["exchange_index"] == 3
    assert k.series("KXNBAGAME")["series"]["ticker"] == "KXNBAGAME"
    assert series_of("KXNBAGAME-26OCT03MIATOR-MIA") == "KXNBAGAME"


# ------------------------------------------------------------------ live vs historical fetch


CUTOFF = load("kalshi_historical_cutoff.json")      # market_settled_ts / trades_created_ts = 2026-08-07T00:00:00Z
C = 1786060800


def test_cutoff_parsing():
    assert cutoff_unix(CUTOFF) == C == cutoff_unix(CUTOFF, "trades_created_ts")
    assert cutoff_unix({"market_settled_ts": 123}) == 123 and cutoff_unix({}) is None and cutoff_unix(None) is None


def _candle_router(log):
    def router(url, n):
        p = urlparse(url)
        if p.path.endswith("/historical/cutoff"):
            return resp(CUTOFF)
        q = parse_qs(p.query)
        log.append((p.path, int(q["start_ts"][0]), int(q["end_ts"][0])))
        a, b = int(q["start_ts"][0]), int(q["end_ts"][0])
        return resp({"ticker": "T", "candlesticks": [{"end_period_ts": t, "price": {}} for t in range(a, b + 1, 60)]})
    return router


def test_candles_choose_live_for_recent_and_historical_for_markets_settled_before_the_cutoff():
    log = []
    k, _ = client(Net(_candle_router(log)))
    live = k.fetch_candles_for_market("KXNBAGAME-26OCT03MIATOR-MIA", 1_791_068_400, 1_791_068_400 + 600,
                                      settled_ts=1_791_070_000)
    assert live.endpoint == "live" and live.complete and len(live.rows) == 11
    assert log[-1][0] == "/trade-api/v2/series/KXNBAGAME/markets/KXNBAGAME-26OCT03MIATOR-MIA/candlesticks"
    old = k.fetch_candles_for_market("KXNBAGAME-26JUN13NYKSAS-NYK", C - 7200, C - 3600, settled_ts=C - 3600)
    assert old.endpoint == "historical"
    assert log[-1][0] == "/trade-api/v2/historical/markets/KXNBAGAME-26JUN13NYKSAS-NYK/candlesticks"
    assert old.cutoff_ts == C
    # without settled_ts the window end decides, as in ingest.rs
    assert k.fetch_candles_for_market("KXNBAGAME-X-Y", C - 7200, C - 3600).endpoint == "historical"


def test_candle_windows_are_split_at_4900_bars_and_boundary_duplicates_are_dropped():
    log = []
    k, _ = client(Net(_candle_router(log)))
    start = 1_791_000_000
    end = start + 60 * 10_000                     # 10,001 inclusive one-minute bars
    out = k.fetch_candles_for_market("KXNBAGAME-26OCT03MIATOR-MIA", start, end, settled_ts=end)
    assert out.n_requests == 3 and out.complete
    assert all((b - a) // 60 <= 4900 for _, a, b in log)
    ts = [c["end_period_ts"] for c in out.rows]
    assert ts == sorted(set(ts)) and ts[0] == start and ts[-1] == end and len(ts) == 10_001


def test_a_failed_candle_window_marks_the_fetch_incomplete_without_raising():
    def router(url, n):
        if "historical/cutoff" in url:
            return resp(CUTOFF)
        return resp({}, 400)
    k, _ = client(Net(router))
    out = k.fetch_candles_for_market("KXNBAGAME-26OCT03MIATOR-MIA", 1_791_000_000, 1_791_003_600, settled_ts=1_791_003_600)
    assert not out.complete and out.rows == [] and "candles" in out.errors[0]


def test_trades_page_by_cursor_dedupe_and_sort_oldest_first():
    pages = {None: {"trades": [{"trade_id": "b", "created_time": "2026-10-04T00:00:02Z"},
                               {"trade_id": "a", "created_time": "2026-10-04T00:00:01Z"}], "cursor": "p2"},
             "p2": {"trades": [{"trade_id": "a", "created_time": "2026-10-04T00:00:01Z"},
                               {"trade_id": "c", "created_time": "2026-10-04T00:00:03Z"}], "cursor": ""}}

    def router(url, n):
        p = urlparse(url)
        if p.path.endswith("cutoff"):
            return resp(CUTOFF)
        return resp(pages[parse_qs(p.query).get("cursor", [None])[0]])

    k, _ = client(Net(router))
    out = k.fetch_trades_for_market("KXNBAGAME-26OCT03MIATOR-MIA", 1_791_000_000, 1_791_100_000)
    assert [t["trade_id"] for t in out.rows] == ["a", "b", "c"]
    assert out.endpoint == "live" and out.complete and out.n_requests == 2


def test_trades_straddling_the_cutoff_query_both_endpoints():
    seen = []

    def router(url, n):
        p = urlparse(url)
        if p.path.endswith("cutoff"):
            return resp(CUTOFF)
        q = parse_qs(p.query)
        seen.append((p.path.rsplit("/", 2)[-2:], int(q["min_ts"][0]), int(q["max_ts"][0])))
        return resp({"trades": [{"trade_id": p.path[-6:] + q["min_ts"][0], "created_time": "2026-08-07T00:00:00Z"}], "cursor": ""})

    k, _ = client(Net(router))
    out = k.fetch_trades_for_market("KXNBAGAME-26AUG06A-B", C - 3600, C + 3600)
    assert out.endpoint == "mixed" and len(out.rows) == 2
    assert seen == [(["historical", "trades"], C - 3600, C), (["markets", "trades"], C, C + 3600)]
    seen.clear()
    assert k.fetch_trades_for_market("T", C - 7200, C - 3600).endpoint == "historical"
    assert seen == [(["historical", "trades"], C - 7200, C - 3600)]


def test_cutoff_failure_falls_back_to_live_and_is_reported():
    def router(url, n):
        if "cutoff" in url:
            return resp({}, 500)
        return resp({"trades": [], "cursor": ""})
    k, _ = client(Net(router), http_max_attempts=1)
    out = k.fetch_trades_for_market("T", 1_791_000_000, 1_791_001_000)
    assert out.endpoint == "live" and out.errors and "cutoff" in out.errors[0]


# ------------------------------------------------------------------ tape recording


def test_responses_are_recorded_on_the_rest_tape_with_request_and_response_times(tmp_path):
    clk = Clock()
    w = T.TapeWriter(tmp_path, T.STREAM_REST, clock=clk, block_interval_s=0.0)
    from momento_archive.http_common import SharedTape
    tape = SharedTape(w)

    def transport(url, headers, timeout):
        clk.advance(0.25)                                   # the request takes 250 ms
        return resp(load("kalshi_orderbook_NOPOKC_NOP.json"))

    k = KalshiPublic(make_cfg(tmp_path), transport=transport, tape=tape, sleep=clk.sleep, mono=clk.mono)
    ob = k.orderbook("KXNBAGAME-26OCT06NOPOKC-NOP", depth=3)
    assert ob["orderbook_fp"]["yes_dollars"][-1] == ["0.4000", "9767.02"]
    tape.close()
    recs = read_http(tmp_path / "tape" / "rest")
    assert len(recs) == 1
    meta, body, rec = recs[0]
    assert meta["source"] == "kalshi_rest" and meta["method"] == "GET" and meta["status"] == 200
    assert meta["url"].endswith("/markets/KXNBAGAME-26OCT06NOPOKC-NOP/orderbook?depth=3") and meta["attempt"] == 1
    assert meta["resp_recv_wall_ns"] - meta["req_start_wall_ns"] == 250_000_000
    assert meta["resp_recv_mono_ns"] - meta["req_start_mono_ns"] == 250_000_000
    assert meta["date_header"] and meta["error"] is None
    assert rec.wall_ns == meta["resp_recv_wall_ns"]                  # record time == response receive time
    assert json.loads(body) == load("kalshi_orderbook_NOPOKC_NOP.json")
    assert all(r.ok for r in T.verify_stream(tmp_path / "tape" / "rest"))


def test_failed_attempts_are_recorded_with_status_zero_and_the_error_text(tmp_path):
    clk = Clock()
    from momento_archive.http_common import SharedTape
    tape = SharedTape(T.TapeWriter(tmp_path, T.STREAM_REST, clock=clk, block_interval_s=0.0))
    net = Net([TimeoutError("read timed out"), resp({}, 503), resp({"ok": 1})])
    k = KalshiPublic(make_cfg(tmp_path), transport=net, tape=tape, sleep=clk.sleep, mono=clk.mono)
    assert k.get_json("/series/KXNBAGAME") == {"ok": 1}
    tape.close()
    metas = [m for m, _, _ in read_http(tmp_path / "tape" / "rest")]
    assert [(m["attempt"], m["status"]) for m in metas] == [(1, 0), (2, 503), (3, 200)]
    assert "TimeoutError" in metas[0]["error"] and metas[2]["error"] is None


def test_recording_can_be_disabled_per_request(tmp_path):
    clk = Clock()
    from momento_archive.http_common import SharedTape
    tape = SharedTape(T.TapeWriter(tmp_path, T.STREAM_REST, clock=clk, block_interval_s=0.0))
    k = KalshiPublic(make_cfg(tmp_path), transport=Net([resp({"ok": 1})]), tape=tape, sleep=clk.sleep, mono=clk.mono)
    k.get_json("/series/KXNBAGAME", record=False)
    tape.close()
    assert read_http(tmp_path / "tape" / "rest") == []
