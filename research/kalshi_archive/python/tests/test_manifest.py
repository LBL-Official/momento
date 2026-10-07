"""Manifest: every field, checksums, and each classification / book class with its rules."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pyarrow as pa
import pytest

from momento_archive import compact as C
from momento_archive import derive as D
from momento_archive import manifest as M
from momento_archive import parquet_io as P
from momento_archive import tables as TB
from momento_archive import tape as T
from momento_archive import validate as V
from test_compact import GAME, OTHER_A, Feeder, build_game
from test_replay import A, B, INC2, WALL0, FakeClock, tape_writer, trade

S = 10**9
NOW = WALL0 + 10**15            # a time long after everything in these tests

REQUIRED = ["season", "sport", "game_id", "espn_game_id", "kalshi_event_id", "market_tickers", "scheduled_tip",
            "actual_start", "capture_start", "capture_end", "markets_expected", "markets_found", "snapshot_count",
            "delta_count", "trade_count", "status_count", "first_book_ts", "last_book_ts", "sequence_gap_count",
            "resync_count", "corruption_count", "espn_play_count", "espn_state_coverage", "settlement_present",
            "raw_checksum", "archive_checksum", "replay_status", "derived_status", "archive_bytes",
            "classification", "classification_reasons", "book_class"]


def lifecycle(w, result_a="yes", result_b="no", sids=4):
    for tk, res in ((A, result_a), (B, result_b)):
        if res:
            w.append(T.KIND_WS_FRAME, json.dumps({"type": "market_lifecycle_v2", "sid": sids, "msg": {
                "market_ticker": tk, "event_type": "determined", "result": res}}).encode())


def snaps(f, qty="10.00"):
    for tk in (A, B):
        f.snapshot(tk, [("0.5000", qty)], [("0.4000", qty)])


def build(root, *, game=GAME, now=NOW, **kw):
    C.compact_game(root, game)
    return M.build_manifest(root, game, now_ns=now, **kw)


def repaired_game(root, *, drop=False):
    """Gap mid-game on the shared sid, then resync snapshots for both markets, then settlement.
    ``drop=True``: the collector recorded a DROPPED_BACKPRESSURE just before the gap shows up."""
    clock = FakeClock()
    w = tape_writer(root, clock, rotate_s=1e9)
    w.new_connection()
    f = Feeder(w)
    snaps(f)
    f.delta(A, "yes", "0.5000", "1.00")
    f.delta(B, "no", "0.4000", "1.00")
    f.skip_seq(1)                                            # a frame was lost
    if drop:
        w.append(T.KIND_QUALITY, json.dumps({"ev": "DROPPED_BACKPRESSURE", "dropped": 1}).encode())
    f.delta(A, "yes", "0.5000", "1.00")                      # reveals the gap: both generations end GAP
    snaps(f, "20.00")                                        # RESYNC generations
    f.delta(A, "yes", "0.5000", "1.00")
    w.append(T.KIND_WS_FRAME, json.dumps(trade(2, A, trade_id="t1", yes_price=50, no_price=50, count=1)).encode())
    lifecycle(w)
    w.close()
    return w


# ------------------------------------------------------------------ COMPLETE


def test_complete_game_has_every_field_and_exact_checksums(tmp_path):
    f = build_game(tmp_path)[1]
    m = build(tmp_path)
    assert m["classification"] == "COMPLETE", m["classification_reasons"]
    assert m["classification_reasons"][:3] == ["VALIDATION_PASSED", "EXACT_COMPLETE_GENERATION_BOTH_MARKETS", "SETTLEMENT_PRESENT"]
    assert m["book_class"] == "LIVE_FULL_BOOK"
    missing = [k for k in REQUIRED if k not in m]
    assert not missing, missing
    # identity and schedule
    assert (m["season"], m["sport"], m["game_id"], m["kalshi_event_id"], m["espn_game_id"]) == (
        "2026-27", "NBA", GAME["game_key"], GAME["kalshi_event"], "401800000")
    assert m["market_tickers"] == sorted([A, B]) and m["markets_expected"] == 2 and m["markets_found"] == 2
    assert m["scheduled_tip"] == "2026-10-06T23:00:00Z" and m["actual_start"] is None
    assert m["espn_play_count"] is None and m["espn_state_coverage"] is None
    # counts equal the tables
    tabs = C.load_game_tables(tmp_path, GAME)
    assert m["snapshot_count"] == 2 and m["snapshot_level_rows"] == tabs["snapshots"].num_rows
    assert m["delta_count"] == tabs["deltas"].num_rows == m["delta_applied_count"] and m["delta_rejected_count"] == 0
    assert m["trade_count"] == tabs["trades"].num_rows == m["trade_count_ws"] and m["trade_count_rest"] == 0
    assert m["status_count"] == 2 and m["settlement_present"] is True and m["settlement_by_market"] == {A: True, B: True}
    assert (m["sequence_gap_count"], m["resync_count"], m["corruption_count"], m["rec_idx_hole_count"]) == (0, 0, 0, 0)
    assert m["capture_start"] <= m["first_book_ts"] <= m["last_book_ts"] <= m["capture_end"]
    assert m["capture_start"].endswith("Z") and len(m["capture_start"]) == 27
    # checksums are recomputable from first principles
    cj = C.read_compact_json(tmp_path, GAME)
    segs = cj["source_segments"]
    rows = [[s["sha256"], s["first_rec_idx"], s["last_rec_idx"]] for s in segs]
    assert [[s["sha256"], s["first_rec_idx"], s["last_rec_idx"]] for s in m["raw_checksum"]["segments"]] == rows
    assert m["raw_checksum"]["sha256"] == hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    kd = C.kalshi_dir(tmp_path, GAME)
    shas = sorted(P.sha256_file(p) for p in kd.glob("*.parquet"))
    assert m["archive_checksum"] == hashlib.sha256("\n".join(shas).encode()).hexdigest()
    gdir = C.game_dir(tmp_path, GAME)
    assert m["archive_bytes"] == sum(p.stat().st_size for p in gdir.rglob("*") if p.is_file() and p.name not in (
        "manifest.json", "validation.json", ".compact.lock"))
    assert m["replay_hash"] == cj["replay_hash"] and m["replay_status"] == "OK" and m["derived_status"] == "NOT_DERIVED"
    assert m["validation"]["passed"] is True and m["validation"]["failed_checks"] == []
    # written atomically next to the tables, and read back identically
    assert (gdir / "manifest.json").exists() and M.read_manifest(tmp_path, GAME) == m
    assert (gdir / "validation.json").exists()


def test_manifest_is_idempotent_and_write_false_writes_nothing(tmp_path):
    build_game(tmp_path)
    C.compact_game(tmp_path, GAME)
    m1 = M.build_manifest(tmp_path, GAME, now_ns=NOW, write=False)
    assert not (C.game_dir(tmp_path, GAME) / "manifest.json").exists()
    m2 = M.build_manifest(tmp_path, GAME, now_ns=NOW)
    m3 = M.build_manifest(tmp_path, GAME, now_ns=NOW)
    for k in m1:
        assert m1[k] == m2[k] == m3[k], k
    D.derive_game(tmp_path, GAME)
    m4 = M.build_manifest(tmp_path, GAME, now_ns=NOW)
    assert m4["derived_status"] == "CURRENT" and m4["classification"] == "COMPLETE"
    assert m4["archive_checksum"] == m3["archive_checksum"]                      # derived files are not Tier-1 tables


# ------------------------------------------------------------------ COMPLETE_WITH_REPAIRED_GAPS


def test_gap_repaired_by_resync_generations(tmp_path):
    repaired_game(tmp_path)
    m = build(tmp_path)
    assert m["classification"] == "COMPLETE_WITH_REPAIRED_GAPS", m["classification_reasons"]
    assert m["classification_reasons"][:2] == ["VALIDATION_PASSED", "FAULTS_REPAIRED_BY_RESYNC_GENERATIONS"]
    assert m["book_class"] == "LIVE_FULL_BOOK"
    assert (m["sequence_gap_count"], m["resync_count"], m["snapshot_count"]) == (1, 2, 4)
    assert m["delta_rejected_count"] == 1
    assert m["coverage"]["per_market"][A] == {"generations": 2, "single": False, "chain": True, "reasons": []}
    assert m["validation"]["passed"] is True


def test_gap_explained_by_a_backpressure_drop_is_counted_but_is_still_a_gap(tmp_path):
    repaired_game(tmp_path, drop=True)
    m = build(tmp_path)
    assert m["classification"] == "COMPLETE_WITH_REPAIRED_GAPS", m["classification_reasons"]
    assert m["sequence_gap_count"] == 1 and m["sequence_gap_explained_by_drop_count"] == 1
    gens = C.load_game_tables(tmp_path, GAME)["book_generations"].to_pylist()
    first = [g for g in gens if g["gen"] == 1]
    assert {g["completeness"] for g in first} == {"GAP_CONTAINING"}
    assert {g["end_explained_by"] for g in first} == {"DROPPED_BACKPRESSURE"}
    assert m["coverage"]["per_market"][A]["single"] is False                  # explained, not undone
    undropped = tmp_path / "plain"
    repaired_game(undropped)
    assert build(undropped)["sequence_gap_explained_by_drop_count"] == 0


def test_restart_with_resync_is_also_a_repaired_gap(tmp_path):
    clock = FakeClock()
    w = tape_writer(tmp_path, clock, rotate_s=1e9)
    w.new_connection()
    f = Feeder(w)
    snaps(f)
    f.delta(A, "yes", "0.5000", "1.00")
    w.close()
    w2 = tape_writer(tmp_path, clock, inc=INC2, rotate_s=1e9)             # restart
    w2.new_connection()
    f2 = Feeder(w2)
    snaps(f2, "30.00")
    clock.wall += 5 * S                                      # the game goes on for a while after the restart
    clock.mono += 5 * S
    f2.delta(B, "no", "0.4000", "1.00")
    w2.append(T.KIND_WS_FRAME, json.dumps(trade(2, A, trade_id="end", yes_price=50, no_price=50, count=1)).encode())
    lifecycle(w2)
    w2.close()
    m = build(tmp_path)
    assert m["classification"] == "COMPLETE_WITH_REPAIRED_GAPS", m["classification_reasons"]
    assert m["resync_count"] == 2 and m["disconnect_count"] == 2


# ------------------------------------------------------------------ PARTIAL


def test_partial_when_settlement_is_missing(tmp_path):
    build_game(tmp_path, settle=False)
    m = build(tmp_path)
    assert m["classification"] == "PARTIAL" and "SETTLEMENT_MISSING" in m["classification_reasons"]
    assert "VALIDATION_FAILED:V17_SETTLEMENT_PRESENT" in m["classification_reasons"]
    assert m["settlement_present"] is False and m["validation"]["integrity_passed"] is True


def test_partial_when_a_market_has_no_book(tmp_path):
    w = tape_writer(tmp_path, FakeClock(), rotate_s=1e9)
    w.new_connection()
    f = Feeder(w)
    f.snapshot(A, [("0.5000", "10.00")], [("0.4000", "10.00")])
    f.delta(A, "yes", "0.5000", "1.00")
    lifecycle(w)
    w.close()
    m = build(tmp_path)
    assert m["classification"] == "PARTIAL" and "MARKET_NO_BOOK" in m["classification_reasons"]
    assert f"MARKET_NO_BOOK:{B}" in m["classification_reasons"]
    assert m["markets_found"] == 1 and m["book_class"] == "LIVE_PARTIAL_BOOK"


def test_partial_when_coverage_ends_before_the_last_in_game_trade(tmp_path):
    clock = FakeClock()
    w = tape_writer(tmp_path, clock, rotate_s=1e9)
    w.new_connection()
    f = Feeder(w)
    snaps(f)
    f.delta(A, "yes", "0.5000", "1.00")
    w.new_connection()                                       # the socket dies; nobody resubscribes
    clock.wall += 10 * S
    clock.mono += 10 * S
    w.append(T.KIND_WS_FRAME, json.dumps(trade(2, A, trade_id="late", yes_price=50, no_price=50, count=1)).encode())
    lifecycle(w)
    w.close()
    m = build(tmp_path)
    assert m["classification"] == "PARTIAL"
    assert f"COVERAGE_ENDS_BEFORE_LAST_TRADE_OR_CLOSE:{A}" in m["classification_reasons"]
    assert m["book_class"] == "LIVE_PARTIAL_BOOK"
    assert m["disconnect_count"] == 2 and m["resync_count"] == 0


def test_partial_when_capture_started_after_the_scheduled_tip_or_tip_unknown(tmp_path):
    build_game(tmp_path)
    late = {**GAME, "scheduled_start_utc": "2026-10-03T03:00:00Z"}            # tip is before the first snapshot
    m = build(tmp_path, game=late)
    assert m["classification"] == "PARTIAL" and f"PREGAME_COVERAGE_MISSING:{A}" in m["classification_reasons"]
    unknown = {k: v for k, v in GAME.items() if k != "scheduled_start_utc"}
    unknown["schedule_date"] = "2026-10-06"
    m = build(tmp_path, game=unknown)
    assert m["classification"] == "PARTIAL" and f"PREGAME_COVERAGE_UNVERIFIABLE:{A}" in m["classification_reasons"]


def test_partial_while_capture_is_still_running(tmp_path):
    w, f = build_game(tmp_path, deltas=80, close=False, rotate_every=0)
    w.flush()
    m = build(tmp_path)
    assert m["classification"] == "PARTIAL"
    assert any(r.startswith("UNSEALED_INPUT:") for r in m["classification_reasons"])
    assert m["replay_status"] == "OK_WITH_WARNINGS"
    w.close()
    m = build(tmp_path)                                  # sealed now; compaction ran again, settlement was written
    assert m["classification"] == "COMPLETE"
    assert m["raw_checksum"]["segments"][0]["sealed"] is True


def test_coverage_only_validation_failures_never_reach_complete(tmp_path):
    build_game(tmp_path)
    C.compact_game(tmp_path, GAME)
    D.derive_game(tmp_path, GAME)
    info = json.loads((D.derived_dir(tmp_path, GAME) / "_derive.json").read_text())
    info["replay_hash"] = "f" * 64
    P.atomic_write_json(D.derived_dir(tmp_path, GAME) / "_derive.json", info)
    m = M.build_manifest(tmp_path, GAME, now_ns=NOW)
    assert m["classification"] == "PARTIAL" and "VALIDATION_FAILED:V18_DERIVED_CANDLES_RECONCILE" in m["classification_reasons"]
    assert m["derived_status"] == "STALE"


def test_coverage_analysis_flags_an_unexplained_gap_between_generations():
    U = 10 * S          # time unit: 10 s, so the 2 s coverage slack is small against every fixture below

    def gen(t, g, start_rec, start_wall, ver_rec, ver_wall, s_reason, e_reason, comp):
        return {"ticker": t, "gen": g, "start_rec_idx": start_rec, "end_rec_idx": ver_rec + 1,
                "start_reason": s_reason, "end_reason": e_reason, "completeness": comp, "n_deltas_applied": 0,
                "n_deltas_rejected": 0, "start_wall_ns": start_wall * U, "end_wall_ns": ver_wall * U, "conn_gen": 1,
                "sid": 1, "verified_rec_idx": ver_rec, "verified_wall_ns": ver_wall * U}
    gens = [gen(A, 1, 0, 10, 10, 20, "SUBSCRIBE", "GAP", "GAP_CONTAINING"),          # A: gap after rec 10
            gen(A, 2, 20, 30, 30, 90, "RESYNC", "END_OF_DATA", "REPAIRED_RESYNC"),   # resync at rec 20
            gen(B, 1, 1, 10, 30, 90, "SUBSCRIBE", "END_OF_DATA", "EXACT_COMPLETE")]  # B: untouched
    def tabs(quality):
        t = {n: TB.empty_table(n) for n in TB.REPLAY_TABLE_NAMES}
        t["book_generations"] = pa.Table.from_pylist(gens, schema=TB.schema_of("book_generations"))
        t["quality_events"] = pa.Table.from_pylist(quality, schema=TB.schema_of("quality_events"))
        tr = [{"rec_idx": 40, "item_idx": 0, "source": "ws", "ticker": tk, "conn_gen": 1, "sid": 2, "seq": None,
               "wall_ns": 90 * U, "mono_ns": 1, "incarnation": "", "seg_seq": 1, "src_ts_ms": None, "trade_id": "x",
               "yes_price_e4": 5000, "no_price_e4": 5000, "count_h": 100, "taker_side": "yes", "side_raw": None,
               "is_block_trade": None, "raw_msg_json": "{}"} for tk in (A, B)]
        t["trades"] = pa.Table.from_pylist(tr, schema=TB.schema_of("trades"))
        return t
    q = {"rec_idx": 11, "item_idx": 0, "wall_ns": 21 * U, "mono_ns": 1, "conn_gen": 1, "incarnation": "", "seg_seq": 1,
         "ticker": A, "source": "replay", "ev": "SEQ_GAP", "detail_json": "{}"}
    cov = M.coverage_analysis(tabs([q]), [A, B], tip_ns=15 * U)                     # tip after both first snapshots
    assert cov["t_end_ns"] == 90 * U and cov["reasons"] == []
    assert cov["complete"] is False and cov["repaired"] is True
    assert cov["per_ticker"][B]["single"] is True and cov["per_ticker"][A]["single"] is False
    cov = M.coverage_analysis(tabs([]), [A, B], tip_ns=15 * U)                      # same, minus the explaining row
    assert cov["repaired"] is False and cov["reasons"] == [f"UNEXPLAINED_GAP:{A}@rec10-20"]
    cov = M.coverage_analysis(tabs([q]), [A, B], tip_ns=5 * U)                      # tip before the first snapshot: capture started late
    assert [r.split(":")[0] for r in cov["reasons"]] == ["PREGAME_COVERAGE_MISSING"] * 2
    assert not cov["complete"] and not cov["repaired"]
    cov = M.coverage_analysis(tabs([q]), [A, B], tip_ns=None)
    assert [r.split(":")[0] for r in cov["reasons"]] == ["PREGAME_COVERAGE_UNVERIFIABLE"] * 2
    # a trade later than any generation's verified frontier: the capture does not reach the end of the game
    late = tabs([q])
    late["trades"] = pa.Table.from_pylist(
        [{**r, "wall_ns": 200 * U} for r in late["trades"].to_pylist()], schema=TB.schema_of("trades"))
    cov = M.coverage_analysis(late, [A, B], tip_ns=15 * U)
    assert [r.split(":")[0] for r in cov["reasons"]] == ["COVERAGE_ENDS_BEFORE_LAST_TRADE_OR_CLOSE"] * 2


# ------------------------------------------------------------------ FAILED


def test_failed_when_integrity_validation_fails_even_if_everything_else_looks_complete(tmp_path):
    build_game(tmp_path)
    C.compact_game(tmp_path, GAME)
    p = C.kalshi_dir(tmp_path, GAME) / "deltas.parquet"
    p.write_bytes(p.read_bytes()[:-12] + b"x" * 12)
    m = M.build_manifest(tmp_path, GAME, now_ns=NOW)
    assert m["classification"] == "FAILED" and m["replay_status"] == "FAILED"
    assert "VALIDATION_FAILED:V06_PARQUET_CONTENT_STABLE" in m["classification_reasons"]
    assert any(r.startswith("TAPE_OR_TABLE_DEFECT:deltas") for r in m["classification_reasons"])
    assert m["validation"]["integrity_passed"] is False


def test_failed_when_a_tape_segment_is_corrupt(tmp_path):
    build_game(tmp_path, rotate_every=100)
    segs = T.list_segments(tmp_path / "tape" / "kalshi")
    victim = segs[len(segs) // 2]
    raw = bytearray(victim.read_bytes())
    raw[T.HEADER_LEN + 12] ^= 0xFF
    victim.write_bytes(bytes(raw))
    m = build(tmp_path)
    assert m["classification"] == "FAILED"
    assert any(r.startswith("TAPE_OR_TABLE_DEFECT:") and victim.name in r for r in m["classification_reasons"])
    assert m["rec_idx_hole_count"] == 1 and m["replay_status"] == "FAILED"


def test_failed_when_a_sealed_source_segment_was_modified_after_compaction(tmp_path):
    build_game(tmp_path)
    C.compact_game(tmp_path, GAME)
    seg = T.list_segments(tmp_path / "tape" / "kalshi")[0]
    raw = bytearray(seg.read_bytes())
    raw[T.HEADER_LEN + 14] ^= 0x01
    seg.write_bytes(bytes(raw))
    m = M.build_manifest(tmp_path, GAME, now_ns=NOW)
    assert m["classification"] == "FAILED"
    assert "VALIDATION_FAILED:V04_SOURCE_SEGMENTS_IMMUTABLE" in m["classification_reasons"]


# ------------------------------------------------------------------ HISTORICAL_UNAVAILABLE and book classes


def test_game_that_predates_capture_is_historical_unavailable(tmp_path):
    build_game(tmp_path)                                         # tape starts 2026-10-03T04:00Z
    old = {**GAME, "game_key": "KXNBAGAME-26OCT01AAABBB", "kalshi_event": "KXNBAGAME-26OCT01AAABBB",
           "tickers": ["KXNBAGAME-26OCT01AAABBB-AAA", "KXNBAGAME-26OCT01AAABBB-BBB"], "away_code": "AAA",
           "home_code": "BBB", "scheduled_start_utc": "2026-10-01T23:00:00Z", "schedule_date": "2026-10-01"}
    C.compact_game(tmp_path, old)
    m = M.build_manifest(tmp_path, old, now_ns=NOW)
    assert m["classification"] == "HISTORICAL_UNAVAILABLE"
    assert m["classification_reasons"] == ["GAME_PREDATES_CAPTURE", "NO_KALSHI_DATA"]
    assert m["book_class"] == "UNAVAILABLE" and m["replay_status"] == "NO_DATA"
    assert M.build_manifest(tmp_path, old, now_ns=NOW, backfill={"candles": True, "trades": True},
                            write=False)["book_class"] == "CANDLES_AND_TRADES_ONLY"
    assert M.build_manifest(tmp_path, old, now_ns=NOW, backfill={"orderbook": "FULL"}, write=False)["book_class"] == "FULL_BOOK_BACKFILL"
    assert M.build_manifest(tmp_path, old, now_ns=NOW, backfill={"orderbook": "PARTIAL"}, write=False)["book_class"] == "PARTIAL_BOOK_BACKFILL"


def test_uncompacted_game_without_any_tape(tmp_path):
    past = M.build_manifest(tmp_path, GAME, now_ns=NOW)
    assert past["classification"] == "HISTORICAL_UNAVAILABLE" and past["replay_status"] == "NOT_COMPACTED"
    future = M.build_manifest(tmp_path, GAME, now_ns=WALL0, write=False)               # tip is in the future
    assert future["classification"] == "PARTIAL" and future["classification_reasons"] == ["NOT_COMPACTED"]
    assert [k for k in REQUIRED if k not in future] == []
    assert future["markets_found"] == 0 and future["settlement_present"] is False


def test_tape_running_but_no_data_for_the_game_is_partial_not_historical(tmp_path):
    build_game(tmp_path)
    g = {**GAME, "game_key": "KXNBAGAME-26OCT03AAABBB", "kalshi_event": "KXNBAGAME-26OCT03AAABBB",
         "tickers": ["KXNBAGAME-26OCT03AAABBB-AAA", "KXNBAGAME-26OCT03AAABBB-BBB"], "away_code": "AAA",
         "home_code": "BBB", "scheduled_start_utc": "2026-10-03T02:00:00Z", "schedule_date": "2026-10-02"}
    C.compact_game(tmp_path, g)
    m = M.build_manifest(tmp_path, g, now_ns=NOW)
    assert m["classification"] == "PARTIAL" and m["classification_reasons"] == ["NO_MARKET_DATA_CAPTURED"]


def test_rest_books_without_any_usable_ws_book_are_a_partial_backfill_class(tmp_path):
    clock = FakeClock()
    w = tape_writer(tmp_path, clock, rotate_s=1e9)
    w.new_connection()
    for i, tk in enumerate((A, B)):          # WS snapshots exist but are unusable (5-decimal price): no generation
        w.append(T.KIND_WS_FRAME, json.dumps({"type": "orderbook_snapshot", "sid": 1, "seq": i + 1, "msg": {
            "market_ticker": tk, "yes_dollars_fp": [["0.50005", "1.00"]]}}).encode())
    for tk in (A, B):
        meta = {"source": "kalshi_rest", "method": "GET", "status": 200, "req_start_wall_ns": clock.wall,
                "resp_recv_wall_ns": clock.wall + 1,
                "url": f"https://api.elections.kalshi.com/trade-api/v2/markets/{tk}/orderbook"}
        body = {"orderbook_fp": {"yes_dollars": [["0.5000", "1.00"]], "no_dollars": [["0.4000", "1.00"]]}}
        w.append(T.KIND_HTTP_RESP, T.http_resp_payload(meta, json.dumps(body).encode()))
    w.close()
    m = build(tmp_path)
    assert m["classification"] == "PARTIAL" and "MARKET_NO_BOOK" in m["classification_reasons"]
    assert m["markets_found"] == 0 and m["snapshot_count"] == 0 and m["corruption_count"] == 2
    assert m["book_class"] == "PARTIAL_BOOK_BACKFILL" and "REST order book samples" in m["book_class_reason"]
    assert m["tables"]["rest_books"]["rows"] == 2


def test_rest_only_mentions_do_not_create_a_compaction(tmp_path):
    """A ticker mentioned only in REST responses (no WS frame) is NO_DATA: the tape keeps them."""
    w = tape_writer(tmp_path, FakeClock(), rotate_s=1e9)
    w.new_connection()
    meta = {"source": "kalshi_rest", "method": "GET", "status": 200, "req_start_wall_ns": 1, "resp_recv_wall_ns": 2,
            "url": f"https://api.elections.kalshi.com/trade-api/v2/markets/{A}"}
    w.append(T.KIND_HTTP_RESP, T.http_resp_payload(meta, json.dumps({"market": {"ticker": A, "status": "active"}}).encode()))
    w.close()
    r = C.compact_game(tmp_path, GAME)
    assert r.status == "NO_DATA"
    assert M.build_manifest(tmp_path, GAME, now_ns=NOW, write=False)["classification"] == "PARTIAL"
