"""Backfill: raw recording, idempotency, exact candle normalization, manifest classification."""

from __future__ import annotations

import json
from urllib.parse import urlparse

import pytest
from archive_testkit import Clock, load, make_cfg, ns, resp

from momento_archive import backfill as BF
from momento_archive import compact as C
from momento_archive import manifest as M
from momento_archive import parquet_io as P
from momento_archive import tape as T

EV = "KXNBAGAME-26OCT03MIATOR"
TK_A, TK_B = f"{EV}-MIA", f"{EV}-TOR"
GAME = {"game_key": EV, "sport": "NBA", "schedule_date": "2026-10-03", "kalshi_event": EV,
        "kalshi_series": "KXNBAGAME", "tickers": [TK_A, TK_B], "espn_game_id": "401898716",
        "scheduled_start_utc": "2026-10-03T23:00:00Z", "season": "2026-27"}
NOW = ns(2026, 10, 6, 20, 0) / 1e9


class World:
    def __init__(self, fail=()):
        self.calls, self.fail = [], fail
        self.candles = load("kalshi_candles_MIATOR_MIA.json")

    def kalshi(self, url, headers, timeout):
        self.calls.append(url)
        path = urlparse(url).path
        if any(f in path for f in self.fail):
            return resp({"error": "boom"}, status=500)
        if path.endswith("/historical/cutoff"):
            return resp({"market_settled_ts": "2026-08-07T00:00:00Z", "trades_created_ts": "2026-08-07T00:00:00Z"})
        if path.endswith("/orderbook"):
            return resp({"orderbook_fp": {"yes_dollars": [], "no_dollars": []}})
        if path.endswith("/candlesticks"):
            return resp(self.candles)
        if path.endswith("/markets/trades") or "/markets/trades" in path:
            return resp({"trades": [{"trade_id": "t1", "ticker": TK_A, "yes_price_dollars": "0.5000",
                                     "count_fp": "1.00", "taker_side": "no",
                                     "created_time": "2026-10-04T00:10:00Z"}], "cursor": ""})
        if "/events/" in path:
            return resp({"event": {"event_ticker": EV}, "markets": []})
        if "/series/" in path:
            return resp({"series": {"ticker": "KXNBAGAME"}})
        if "/markets/" in path:
            return resp({"market": {"ticker": path.rsplit("/", 1)[1], "status": "finalized", "result": "yes",
                                    "open_time": "2026-10-01T00:00:00Z",
                                    "settlement_ts": "2026-10-04T02:30:00Z"}})
        return resp({})

    def espn(self, url, headers, timeout):
        self.calls.append(url)
        return resp(load("espn_nba_summary_401898716.json"))


def run(tmp_path, world=None, **kw):
    world = world or World()
    cfg = make_cfg(tmp_path, kalshi_rest_rps=5.0, rest_capture_rps=3.0)
    clk = Clock(ns(2026, 10, 6, 20, 0))
    out = BF.backfill_games(cfg, [GAME], kalshi_transport=world.kalshi, espn_transport=world.espn,
                            clock=lambda: NOW, sleep=clk.sleep, mono=clk.mono, **kw)
    return out, world, cfg


def test_backfill_records_raw_responses_and_is_idempotent(tmp_path):
    out, world, cfg = run(tmp_path)
    assert out["fetched"] == [EV] and out["failed"] == {}
    urls = [u for u in world.calls]
    assert any("/orderbook" in u for u in urls)                         # the "no book history" evidence
    assert sum("/candlesticks" in u for u in urls) >= 2                  # both markets
    assert any("espn" in u for u in urls)
    # every response is on the backfill tape with timestamps
    recs = [T.parse_http_resp(r.payload) for _, r in T.iter_records(T.list_segments(tmp_path / "tape" / "backfill"))
            if r.kind == T.KIND_HTTP_RESP]
    assert recs and all(m["req_start_wall_ns"] <= m["resp_recv_wall_ns"] for m, _ in recs)
    n = len(world.calls)
    out2, world2, _ = run(tmp_path)
    assert out2["skipped"] == [EV] and world2.calls == []                # done: nothing refetched
    assert n > 0


def test_a_failing_market_leaves_the_game_retryable(tmp_path):
    out, world, cfg = run(tmp_path, World(fail=("/candlesticks",)))
    assert EV in out["failed"] and out["fetched"] == []
    state = json.loads((tmp_path / "cache" / BF.STATE_FILE).read_text())
    assert state[EV]["done"] is None and state[EV]["attempts"] == 1
    out2, _, _ = run(tmp_path)                                            # retried and now succeeds
    assert out2["fetched"] == [EV]


def test_candle_normalization_is_exact_and_idempotent(tmp_path):
    run(tmp_path)
    meta = BF.normalize_candles(tmp_path, GAME)
    assert meta["status"] == "WRITTEN" and meta["n_candles"] > 0
    tab = P.read_parquet(BF.venue_dir(tmp_path, GAME) / "venue_candles_1m.parquet")
    first = tab.to_pylist()[0]
    src = World().candles["candlesticks"][0]
    assert first["period_end_ts"] == src["end_period_ts"]
    assert first["yes_bid_close_e4"] == int(round(float(src["yes_bid"]["close_dollars"]) * 10000))
    assert first["volume_h"] == int(round(float(src["volume_fp"]) * 100))
    again = BF.normalize_candles(tmp_path, GAME)
    assert again["status"] == "UNCHANGED"


def test_e4_conversion_refuses_lost_precision_and_negatives():
    assert BF._e4("0.4700") == 4700 and BF._e4("1") == 10000 and BF._e4("0.5") == 5000
    assert BF._e4("0.47001") is None and BF._e4("-0.1") is None and BF._e4("x") is None and BF._e4(None) is None
    assert BF._h("12.34") == 1234 and BF._h("1.234") is None


def test_backfilled_game_is_historical_unavailable_with_candles_and_trades_only(tmp_path):
    run(tmp_path)
    for stream in ("backfill",):
        C.compact_game(tmp_path, GAME, stream=stream)
    BF.normalize_candles(tmp_path, GAME)
    m = M.build_manifest(tmp_path, GAME, now_ns=ns(2026, 10, 6, 21, 0), replay_check=False)
    assert m["classification"] == "HISTORICAL_UNAVAILABLE"
    assert m["book_class"] == "CANDLES_AND_TRADES_ONLY"
    assert "GAME_PREDATES_CAPTURE" in m["classification_reasons"]
    assert "CANDLES_AVAILABLE" in m["classification_reasons"] and "TRADES_AVAILABLE" in m["classification_reasons"]
    assert m["venue_candle_count"] > 0 and m["trade_count"] == 1
    assert m["settlement_present"] is True                                # both markets finalized in the status rows
    assert m["rest_book_samples_in_game"] == 0                            # the probe books were empty


def test_in_game_rest_book_samples_make_a_live_partial_book(tmp_path):
    clock = Clock(ns(2026, 10, 4, 0, 30))                                # inside the game window
    w = T.TapeWriter(tmp_path, T.STREAM_REST, clock=clock, block_interval_s=0.0)
    for tk, yes, no in ((TK_A, [["0.5000", "10.00"]], [["0.4800", "5.00"]]),
                        (TK_B, [["0.4800", "5.00"]], [["0.5000", "10.00"]])):
        clock.advance(1)
        wall, mono = clock()
        meta = {"source": "kalshi_rest", "method": "GET", "status": 200,
                "url": f"https://x/trade-api/v2/markets/{tk}/orderbook?depth=0", "date_header": "",
                "req_start_wall_ns": wall - 1, "req_start_mono_ns": mono - 1, "resp_recv_wall_ns": wall,
                "resp_recv_mono_ns": mono, "attempt": 1, "error": None}
        w.append(T.KIND_HTTP_RESP, T.http_resp_payload(meta, json.dumps(
            {"orderbook_fp": {"yes_dollars": yes, "no_dollars": no}}).encode()))
    w.close()
    C.compact_game(tmp_path, GAME, stream="rest")
    m = M.build_manifest(tmp_path, GAME, now_ns=ns(2026, 10, 6, 21, 0), replay_check=False)
    assert m["book_class"] == "LIVE_PARTIAL_BOOK" and m["classification"] == "PARTIAL"
    assert "REST_SAMPLED_BOOK_ONLY" in m["classification_reasons"] and "NO_WS_BOOK" in m["classification_reasons"]
    assert m["rest_book_samples_in_game"] == 2


def test_markets_meta_keeps_one_row_per_distinct_state_with_exact_fields(tmp_path):
    from momento_archive import markets_meta as MMeta
    clock = Clock(ns(2026, 10, 4, 3, 0))
    w = T.TapeWriter(tmp_path, T.STREAM_REST, clock=clock, block_interval_s=0.0)

    def put(path, body):
        clock.advance(1)
        wall, mono = clock()
        meta = {"source": "kalshi_rest", "method": "GET", "status": 200, "url": f"https://x/trade-api/v2{path}",
                "date_header": "", "req_start_wall_ns": wall - 1, "req_start_mono_ns": mono - 1,
                "resp_recv_wall_ns": wall, "resp_recv_mono_ns": mono, "attempt": 1, "error": None}
        w.append(T.KIND_HTTP_RESP, T.http_resp_payload(meta, json.dumps(body).encode()))
    mk = lambda status, result: {"market": {"ticker": TK_A, "event_ticker": EV, "title": "MIA wins", "status": status,  # noqa: E731
                                            "result": result, "open_time": "2026-10-01T00:00:00Z",
                                            "price_level_structure": "linear_cent"}}
    put(f"/markets/{TK_A}", mk("active", ""))
    put(f"/markets/{TK_A}", mk("active", ""))                    # identical body: not a new row
    put(f"/markets/{TK_A}", mk("finalized", "yes"))              # a real change: new row
    put(f"/events/{EV}", {"event": {"event_ticker": EV, "title": "MIA vs TOR", "series_ticker": "KXNBAGAME"}, "markets": []})
    put("/series/KXNBAGAME", {"series": {"ticker": "KXNBAGAME", "fee_type": "quadratic", "fee_multiplier": 1}})
    put("/markets/KXNBAGAME-26OCT04OTHER-AAA", {"market": {"ticker": "KXNBAGAME-26OCT04OTHER-AAA", "status": "active"}})
    w.close()
    out = MMeta.normalize_meta(tmp_path, GAME)
    assert out["status"] == "WRITTEN" and out["kinds"] == {"market": 2, "event": 1, "series": 1}
    rows = P.read_parquet(venue_path(tmp_path) / "markets_meta.parquet").to_pylist()
    mrows = sorted((r for r in rows if r["kind"] == "market"), key=lambda r: r["recv_wall_ns"])
    assert [(r["status"], r["result"]) for r in mrows] == [("active", ""), ("finalized", "yes")]
    series = [r for r in rows if r["kind"] == "series"][0]
    assert series["fee_type"] == "quadratic" and series["fee_multiplier_milli"] == 1000
    assert all("OTHER" not in r["ticker"] for r in rows)         # another game's market is not included
    assert MMeta.normalize_meta(tmp_path, GAME)["status"] == "UNCHANGED"
    assert MMeta._milli(0.5) == 500 and MMeta._milli(1) == 1000 and MMeta._milli("x") is None and MMeta._milli(0.1234) is None


def venue_path(root):
    return BF.venue_dir(root, GAME)
