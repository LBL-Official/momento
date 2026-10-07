"""Compaction of the REST-only tape streams (``rest`` agent capture, ``backfill`` one-off fetches)."""

from __future__ import annotations

import json

import pytest
from archive_testkit import Clock, ns

from momento_archive import compact as C
from momento_archive import parquet_io as P
from momento_archive import tape as T

EV = "KXNBAGAME-26OCT06NOPOKC"
TK_A, TK_B = f"{EV}-NOP", f"{EV}-OKC"
OTHER = "KXNBAGAME-26OCT06ZZZYYY-ZZZ"
GAME = {"game_key": EV, "sport": "NBA", "schedule_date": "2026-10-06", "tickers": [TK_A, TK_B],
        "kalshi_event": EV, "scheduled_start_utc": "2026-10-07T00:00:00Z"}
T0 = ns(2026, 10, 7, 1, 0)


def http(w, clock, path, body: dict, *, status=200, source="kalshi_rest"):
    clock.advance(1.0)
    wall, mono = clock()
    meta = {"source": source, "method": "GET", "url": f"https://external-api.kalshi.com/trade-api/v2{path}",
            "status": status, "date_header": "", "req_start_wall_ns": wall - 40_000_000,
            "req_start_mono_ns": mono - 40_000_000, "resp_recv_wall_ns": wall, "resp_recv_mono_ns": mono,
            "attempt": 1, "error": None}
    w.append(T.KIND_HTTP_RESP, T.http_resp_payload(meta, json.dumps(body).encode()), conn_gen=0)


def orderbook(yes, no):
    return {"orderbook_fp": {"yes_dollars": yes, "no_dollars": no}}


def market(ticker, status="active", result=""):
    return {"market": {"ticker": ticker, "status": status, "result": result}}


def trades(ticker, items):
    return {"trades": [{"trade_id": tid, "ticker": ticker, "yes_price_dollars": px, "count_fp": "2.00",
                        "taker_side": "no", "created_time": "2026-10-07T01:02:03Z"} for tid, px in items],
            "cursor": ""}


def make_rest_tape(root, stream=T.STREAM_REST):
    clock = Clock(T0)
    w = T.TapeWriter(root, stream, clock=clock, block_interval_s=0.0, incarnation_id=b"\x07" * 16,
                     boot_id=bytes(16))
    http(w, clock, f"/markets/{TK_A}/orderbook?depth=0", orderbook([["0.5000", "10.00"]], [["0.4800", "5.00"]]))
    http(w, clock, f"/markets/{TK_B}/orderbook?depth=0", orderbook([["0.4800", "5.00"]], [["0.5000", "10.00"]]))
    http(w, clock, f"/markets/{OTHER}/orderbook?depth=0", orderbook([["0.1000", "1.00"]], []))   # other game
    http(w, clock, f"/markets/{TK_A}", market(TK_A))
    http(w, clock, f"/markets/trades?ticker={TK_A}&limit=1000", trades(TK_A, [("t1", "0.5000"), ("t2", "0.5100")]))
    http(w, clock, f"/markets/trades?ticker={TK_A}&limit=1000", trades(TK_A, [("t2", "0.5100"), ("t3", "0.5200")]))
    http(w, clock, f"/markets/{TK_A}", market(TK_A, "finalized", "yes"))
    http(w, clock, f"/markets/{TK_B}", market(TK_B, "finalized", "no"))
    w.close()
    return clock


def test_rest_stream_compacts_into_its_own_directory(tmp_path):
    make_rest_tape(tmp_path)
    res = C.compact_game(tmp_path, GAME, stream="rest")
    assert res.status == "WRITTEN"
    d = tmp_path / "games" / "NBA" / "2026-10-06" / EV / "rest"
    assert (d / "_compact.json").exists()
    tabs = C.load_game_tables(tmp_path, GAME, stream="rest")
    rb = tabs["rest_books"].to_pylist()
    assert {r["ticker"] for r in rb} == {TK_A, TK_B}                  # the other game's book is not included
    a = [r for r in rb if r["ticker"] == TK_A][0]
    assert (a["best_bid_e4"], a["bid_qty_h"], a["best_ask_e4"], a["ask_qty_h"]) == (5000, 1000, 10000 - 4800, 500)
    assert a["matches_replay"] is None                                # no WS generation to compare with
    tr = tabs["trades"].to_pylist()
    assert sorted(r["trade_id"] for r in tr) == ["t1", "t2", "t3"]    # t2 deduplicated across responses
    assert all(r["source"] == "rest" for r in tr)
    st = tabs["status"].to_pylist()
    assert {(r["ticker"], r["status"], r["result"]) for r in st} >= {(TK_A, "finalized", "yes"),
                                                                    (TK_B, "finalized", "no")}


def test_rest_compaction_is_idempotent_and_does_not_touch_the_ws_dir(tmp_path):
    make_rest_tape(tmp_path)
    first = C.compact_game(tmp_path, GAME, stream="rest")
    again = C.compact_game(tmp_path, GAME, stream="rest")
    assert again.status == "UNCHANGED" and again.replay_hash == first.replay_hash
    assert not (tmp_path / "games" / "NBA" / "2026-10-06" / EV / "kalshi").exists() or not list(
        (tmp_path / "games" / "NBA" / "2026-10-06" / EV / "kalshi").glob("*.parquet"))
    # tables verify against the recorded content hashes
    cj = C.read_compact_json(tmp_path, GAME, "rest")
    assert cj["stream"] == "rest"
    for name, info in cj["tables"].items():
        p = tmp_path / "games" / "NBA" / "2026-10-06" / EV / "rest" / info["file"]
        assert P.verify_parquet(p, name, expected_content_hash=info["content_hash"]).ok


def test_backfill_stream_is_independent_of_rest_stream(tmp_path):
    make_rest_tape(tmp_path, T.STREAM_BACKFILL)
    assert C.compact_game(tmp_path, GAME, stream="backfill").status == "WRITTEN"
    assert C.compact_game(tmp_path, GAME, stream="rest").status == "NO_DATA"


def test_game_with_no_rest_data_is_no_data_and_unknown_stream_is_rejected(tmp_path):
    assert C.compact_game(tmp_path, GAME, stream="rest").status == "NO_DATA"
    with pytest.raises(ValueError):
        C.compact_game(tmp_path, GAME, stream="espn")


def test_segment_ticker_index_is_cached_and_scopes_selection(tmp_path, monkeypatch):
    make_rest_tape(tmp_path)
    assert C.compact_game(tmp_path, GAME, stream="rest").status == "WRITTEN"
    cache = list((tmp_path / "cache" / "segment_tickers").glob("rest_*.json"))
    assert len(cache) == 1 and TK_A in json.loads(cache[0].read_text())["tickers"]
    calls = []
    real = T.read_segment
    monkeypatch.setattr(C.T, "read_segment", lambda p: (calls.append(p), real(p))[1])
    other = {**GAME, "game_key": "KXNBAGAME-26OCT06QQQRRR", "tickers": ["KXNBAGAME-26OCT06QQQRRR-QQQ",
                                                                         "KXNBAGAME-26OCT06QQQRRR-RRR"]}
    assert C.compact_game(tmp_path, other, stream="rest").status == "NO_DATA"
    assert calls == []                                    # answered from the cache, no segment re-read


def test_no_data_fingerprint_ignores_unrelated_new_segments(tmp_path):
    make_rest_tape(tmp_path)
    other = {**GAME, "game_key": "KXNBAGAME-26OCT06QQQRRR", "tickers": ["KXNBAGAME-26OCT06QQQRRR-QQQ",
                                                                         "KXNBAGAME-26OCT06QQQRRR-RRR"]}
    first = C.compact_game(tmp_path, other, stream="rest")
    clock = Clock(T0 + 10**12)
    w = T.TapeWriter(tmp_path, T.STREAM_REST, clock=clock, block_interval_s=0.0)
    http(w, clock, f"/markets/{TK_B}/orderbook?depth=0", orderbook([["0.4000", "1.00"]], []))
    w.close()
    second = C.compact_game(tmp_path, other, stream="rest")
    assert first.inputs_fingerprint == second.inputs_fingerprint and second.status == "UNCHANGED"
