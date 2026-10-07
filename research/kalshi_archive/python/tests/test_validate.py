"""Per-game validation: each check passes on a clean archive and fails on the matching defect."""

from __future__ import annotations

import hashlib
import json

import pyarrow as pa
import pyarrow.compute as pc
import pytest

from momento_archive import compact as C
from momento_archive import derive as D
from momento_archive import parquet_io as P
from momento_archive import tables as TB
from momento_archive import tape as T
from momento_archive import validate as V
from test_compact import GAME, OTHER_A, Feeder, build_game
from test_replay import A, B, INC2, WALL0, FakeClock, Tape, delta, snap, tape_writer

IDS = ["V01_COMPACTION_PRESENT", "V02_TAPE_CHAIN_VERIFIED", "V03_REC_IDX_CONTIGUOUS",
       "V04_SOURCE_SEGMENTS_IMMUTABLE", "V05_COMPACTION_CURRENT", "V06_PARQUET_CONTENT_STABLE",
       "V07_FILE_CHECKSUMS_MATCH", "V08_SNAPSHOTS_LEGAL_BOOK", "V09_NO_CROSSED_BOOK",
       "V10_TABLES_REPLAY_CONSISTENT", "V11_REPLAY_DETERMINISTIC", "V12_SEQUENCE_ANOMALIES_EXPLAINED",
       "V13_TIMESTAMPS_VALID", "V14_MAPPING_VALID", "V15_SIDES_IDENTIFIED", "V16_MARKETS_HAVE_BOOK",
       "V17_SETTLEMENT_PRESENT", "V18_DERIVED_CANDLES_RECONCILE"]


def status(rep, cid):
    return rep.get(cid).status


def retable(root, game, name, table):
    """Replace one compacted table AND keep _compact.json self-consistent, so only the check that
    looks at the content (not the file hashes) can notice the tampering."""
    cj = C.read_compact_json(root, game)
    kd = C.kalshi_dir(root, game)
    info = P.write_parquet(kd / f"{name}.parquet", table, name)
    info["file"] = f"{name}.parquet"
    cj["tables"][name] = info
    cj["table_hashes"][name] = info["content_hash"]
    h = hashlib.sha256(cj["algo_version"].encode("ascii"))
    for n in ("topbook", "book_generations", "quality_events"):
        h.update(bytes.fromhex(cj["table_hashes"][n]))
    cj["replay_hash"] = h.hexdigest()
    P.atomic_write_json(kd / "_compact.json", cj)


def clean(tmp_path, **kw):
    build_game(tmp_path, **kw)
    r = C.compact_game(tmp_path, GAME)
    assert r.ok, r.errors
    return r


# ------------------------------------------------------------------ clean archive


def test_clean_archive_passes_every_check_with_stable_ids(tmp_path):
    clean(tmp_path)
    rep = V.validate_game(tmp_path, GAME)
    assert [c.id for c in rep.checks] == IDS
    assert rep.passed and rep.integrity_passed, [(c.id, c.detail, c.items) for c in rep.failed()]
    got = {c.id: c.status for c in rep.checks}
    assert {k: v for k, v in got.items() if v != "PASS"} == {"V18_DERIVED_CANDLES_RECONCILE": "NA"}
    assert rep.warnings == []
    j = rep.to_json()
    assert j["passed"] is True and j["failed_checks"] == [] and len(j["checks"]) == 18
    assert json.loads(json.dumps(j)) == j                                    # JSON-serializable
    assert all(set(c) == {"id", "title", "severity", "status", "count", "detail", "items"} for c in j["checks"])
    path = V.write_report(tmp_path, GAME, rep)
    assert json.loads(path.read_text())["game_key"] == GAME["game_key"]
    deep = V.validate_game(tmp_path, GAME, deep=True)
    assert deep.passed and "2 fresh replay" in deep.get("V11_REPLAY_DETERMINISTIC").detail
    assert status(V.validate_game(tmp_path, GAME, replay=False), "V11_REPLAY_DETERMINISTIC") == "NA"


def test_not_compacted_game_fails_coverage_only(tmp_path):
    rep = V.validate_game(tmp_path, GAME)
    assert status(rep, "V01_COMPACTION_PRESENT") == "FAIL" and rep.get("V01_COMPACTION_PRESENT").severity == "coverage"
    assert rep.integrity_passed and not rep.passed
    assert status(rep, "V14_MAPPING_VALID") == "PASS" and status(rep, "V10_TABLES_REPLAY_CONSISTENT") == "NA"


# ------------------------------------------------------------------ integrity failures


def test_tampered_parquet_fails_content_and_checksum_checks(tmp_path):
    r = clean(tmp_path)
    p = r.kalshi_dir / "deltas.parquet"
    p.write_bytes(p.read_bytes()[:-20] + b"x" * 20)
    rep = V.validate_game(tmp_path, GAME)
    assert status(rep, "V06_PARQUET_CONTENT_STABLE") == "FAIL" and status(rep, "V07_FILE_CHECKSUMS_MATCH") == "FAIL"
    assert not rep.integrity_passed and not rep.passed


def test_rewritten_table_with_a_consistent_json_still_fails_replay_determinism_and_consistency(tmp_path):
    clean(tmp_path)
    tb = C.load_game_tables(tmp_path, GAME)["topbook"]
    rows = tb.to_pylist()
    rows[5]["best_bid_e4"] = (rows[5]["best_bid_e4"] or 0) + 100
    retable(tmp_path, GAME, "topbook", pa.Table.from_pylist(rows, schema=TB.schema_of("topbook")))
    rep = V.validate_game(tmp_path, GAME)
    assert status(rep, "V06_PARQUET_CONTENT_STABLE") == "PASS" and status(rep, "V07_FILE_CHECKSUMS_MATCH") == "PASS"
    assert status(rep, "V10_TABLES_REPLAY_CONSISTENT") == "FAIL"             # independent re-application disagrees
    assert status(rep, "V11_REPLAY_DETERMINISTIC") == "FAIL"                 # a fresh replay does not reproduce it
    assert "topbook" in " ".join(rep.get("V11_REPLAY_DETERMINISTIC").items)


def test_missing_topbook_row_and_wrong_generation_counts_are_detected(tmp_path):
    clean(tmp_path)
    tabs = C.load_game_tables(tmp_path, GAME)
    tb = tabs["topbook"].to_pylist()
    del tb[10]
    retable(tmp_path, GAME, "topbook", pa.Table.from_pylist(tb, schema=TB.schema_of("topbook")))
    assert status(V.validate_game(tmp_path, GAME, replay=False), "V10_TABLES_REPLAY_CONSISTENT") == "FAIL"
    clean_gens = tabs["book_generations"].to_pylist()
    clean_gens[0]["n_deltas_applied"] += 1
    retable(tmp_path, GAME, "topbook", tabs["topbook"])
    retable(tmp_path, GAME, "book_generations", pa.Table.from_pylist(clean_gens, schema=TB.schema_of("book_generations")))
    rep = V.validate_game(tmp_path, GAME, replay=False)
    assert status(rep, "V10_TABLES_REPLAY_CONSISTENT") == "FAIL"
    assert any("n_deltas_applied" in str(i) for i in rep.get("V10_TABLES_REPLAY_CONSISTENT").items)


def test_illegal_snapshot_levels_fail(tmp_path):
    clean(tmp_path)
    sn = C.load_game_tables(tmp_path, GAME)["snapshots"].to_pylist()
    sn[0]["price_e4"] = 10000
    sn[1]["qty_h"] = 0
    retable(tmp_path, GAME, "snapshots", pa.Table.from_pylist(sn, schema=TB.schema_of("snapshots")))
    c = V.validate_game(tmp_path, GAME, replay=False).get("V08_SNAPSHOTS_LEGAL_BOOK")
    assert c.status == "FAIL" and c.count == 2


def test_mutated_sealed_tape_segment_fails_chain_and_immutability(tmp_path):
    clean(tmp_path)
    seg = T.list_segments(tmp_path / "tape" / "kalshi")[1]
    raw = bytearray(seg.read_bytes())
    raw[T.HEADER_LEN + 14] ^= 0x01
    seg.write_bytes(bytes(raw))
    rep = V.validate_game(tmp_path, GAME)
    assert status(rep, "V02_TAPE_CHAIN_VERIFIED") == "FAIL" and status(rep, "V04_SOURCE_SEGMENTS_IMMUTABLE") == "FAIL"
    assert status(rep, "V05_COMPACTION_CURRENT") == "FAIL"
    assert status(rep, "V11_REPLAY_DETERMINISTIC") == "NA"                  # recorded inputs no longer present
    assert not rep.integrity_passed


def test_deleted_middle_segment_is_a_rec_idx_hole_and_a_broken_chain(tmp_path):
    build_game(tmp_path, rotate_every=80)
    segs = T.list_segments(tmp_path / "tape" / "kalshi")
    segs[len(segs) // 2].unlink()
    r = C.compact_game(tmp_path, GAME)
    rep = V.validate_game(tmp_path, GAME)
    assert status(rep, "V03_REC_IDX_CONTIGUOUS") == "FAIL" and status(rep, "V02_TAPE_CHAIN_VERIFIED") == "FAIL"
    assert any("REC_IDX_HOLE" in str(i) for i in rep.get("V03_REC_IDX_CONTIGUOUS").items)
    assert rep.get("V12_SEQUENCE_ANOMALIES_EXPLAINED").status == "PASS"      # the hole ended generations, with rows


def test_hole_followed_by_a_collector_explanation_is_explained(tmp_path):
    clock = FakeClock()
    w = tape_writer(tmp_path, clock, rotate_s=1e9)
    w.new_connection()
    f = Feeder(w)
    for tk in (A, B):
        f.snapshot(tk, [("0.5000", "10.00")], [("0.4000", "10.00")])
    w.rotate()
    f.delta(A, "yes", "0.5000", "1.00")
    w.rotate()                                                  # this middle segment will be lost
    w.append(T.KIND_QUALITY, json.dumps({"ev": "DROPPED_BACKPRESSURE", "n": 7}).encode())
    f.delta(A, "yes", "0.5000", "1.00")
    w.close()
    T.list_segments(tmp_path / "tape" / "kalshi")[1].unlink()
    C.compact_game(tmp_path, GAME)
    rep = V.validate_game(tmp_path, GAME)
    c3 = rep.get("V03_REC_IDX_CONTIGUOUS")
    assert c3.status == "PASS" and "1 explained hole" in c3.detail
    assert status(rep, "V02_TAPE_CHAIN_VERIFIED") == "FAIL"                  # a lost segment always breaks the hash chain


def test_unexplained_sequence_anomalies_fail(tmp_path):
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[]))
    t.ws(delta(1, 2, A, "yes", "0.5000", "1.00"))
    t.ws(delta(1, 2, A, "yes", "0.5000", "1.00"))            # duplicate
    t.ws(delta(1, 5, A, "yes", "0.5000", "1.00"))            # gap
    w = tape_writer(tmp_path, FakeClock(), rotate_s=1e9)
    w.new_connection()
    for _, rec in t.items:
        w.append(rec.kind, rec.payload)
    w.close()
    C.compact_game(tmp_path, {**GAME, "tickers": [A, B]})
    base = V.validate_game(tmp_path, GAME, replay=False)
    assert status(base, "V12_SEQUENCE_ANOMALIES_EXPLAINED") == "PASS"
    q = C.load_game_tables(tmp_path, GAME)["quality_events"]
    assert {r["ev"] for r in q.to_pylist()} == {"DUPLICATE_FRAME", "SEQ_GAP"}
    kept = pc.filter(q, pc.invert(pc.is_in(q.column("ev"), value_set=pa.array(["DUPLICATE_FRAME"]))))
    retable(tmp_path, GAME, "quality_events", kept)
    c = V.validate_game(tmp_path, GAME, replay=False).get("V12_SEQUENCE_ANOMALIES_EXPLAINED")
    assert c.status == "FAIL" and "DUPLICATE" in c.items[0]["why"]
    retable(tmp_path, GAME, "quality_events", pa.Table.from_pylist([], schema=TB.schema_of("quality_events")))
    c = V.validate_game(tmp_path, GAME, replay=False).get("V12_SEQUENCE_ANOMALIES_EXPLAINED")
    assert c.status == "FAIL" and c.count >= 2


def test_timestamp_checks(tmp_path):
    # wall clock steps back (recorded) -> PASS; same table with the CLOCK_STEP row removed -> FAIL
    clock = FakeClock()
    w = tape_writer(tmp_path, clock, rotate_s=1e9)
    w.new_connection()
    f = Feeder(w)
    for tk in (A, B):
        f.snapshot(tk, [("0.5000", "10.00")], [("0.4000", "10.00")])
    f.delta(A, "yes", "0.5000", "1.00")
    clock.wall -= 30 * 10**9
    f.delta(A, "yes", "0.5000", "1.00")
    f.delta(A, "yes", "0.5000", "1.00")
    w.close()
    C.compact_game(tmp_path, GAME)
    assert status(V.validate_game(tmp_path, GAME, replay=False), "V13_TIMESTAMPS_VALID") == "PASS"
    q = C.load_game_tables(tmp_path, GAME)["quality_events"]
    assert [r["ev"] for r in q.to_pylist()] == ["CLOCK_STEP"]
    retable(tmp_path, GAME, "quality_events", pa.Table.from_pylist([], schema=TB.schema_of("quality_events")))
    c = V.validate_game(tmp_path, GAME, replay=False).get("V13_TIMESTAMPS_VALID")
    assert c.status == "FAIL" and "CLOCK_STEP" in c.items[0]["why"]
    # a collector-written CLOCK_STEP (its own field names) does not replace the replay's finding
    only_collector = [{**q.to_pylist()[0], "source": "collector", "detail_json": '{"kind":"wall_backward"}'}]
    retable(tmp_path, GAME, "quality_events", pa.Table.from_pylist(only_collector, schema=TB.schema_of("quality_events")))
    assert status(V.validate_game(tmp_path, GAME, replay=False), "V13_TIMESTAMPS_VALID") == "FAIL"
    # monotonic clock going backwards inside an incarnation is always a failure
    d = tmp_path / "m"
    clock2 = FakeClock()
    w2 = tape_writer(d, clock2, rotate_s=1e9)
    w2.new_connection()
    f2 = Feeder(w2)
    for tk in (A, B):
        f2.snapshot(tk, [("0.5000", "10.00")], [("0.4000", "10.00")])
    f2.delta(A, "yes", "0.5000", "1.00")
    clock2.mono += 5 * 10**9
    f2.delta(A, "yes", "0.5000", "1.00")
    clock2.mono -= 4 * 10**9                                       # monotonic clock goes backwards
    f2.delta(A, "yes", "0.5000", "1.00")
    w2.close()
    C.compact_game(d, GAME)
    c = V.validate_game(d, GAME, replay=False).get("V13_TIMESTAMPS_VALID")
    assert c.status == "FAIL" and "mono_ns" in c.items[0]["why"]


# ------------------------------------------------------------------ warnings and coverage


def test_crossed_book_is_a_warning_not_a_failure(tmp_path):
    clock = FakeClock()
    w = tape_writer(tmp_path, clock, rotate_s=1e9)
    w.new_connection()
    f = Feeder(w)
    f.snapshot(A, [("0.6000", "10.00")], [("0.5000", "10.00")])        # bid 0.60 vs ask 1 - 0.50 = 0.50: crossed
    f.snapshot(B, [("0.4000", "10.00")], [("0.5000", "10.00")])
    for tk, res in ((A, "yes"), (B, "no")):
        w.append(T.KIND_WS_FRAME, json.dumps({"type": "market_lifecycle_v2", "sid": 4, "msg": {
            "market_ticker": tk, "event_type": "determined", "result": res}}).encode())
    w.close()
    C.compact_game(tmp_path, GAME)
    rep = V.validate_game(tmp_path, GAME)
    c = rep.get("V09_NO_CROSSED_BOOK")
    assert c.status == "FAIL" and c.severity == "warning" and c.count == 1
    assert rep.passed and [x.id for x in rep.warnings] == ["V09_NO_CROSSED_BOOK"]
    assert rep.to_json()["warning_checks"] == ["V09_NO_CROSSED_BOOK"] and rep.to_json()["failed_checks"] == []


def test_missing_settlement_and_missing_market_book_are_coverage_failures(tmp_path):
    clean(tmp_path, settle=False)
    rep = V.validate_game(tmp_path, GAME)
    c = rep.get("V17_SETTLEMENT_PRESENT")
    assert c.status == "FAIL" and sorted(c.items) == sorted([A, B]) and c.severity == "coverage"
    assert rep.integrity_passed and not rep.passed
    # one market never captured
    d = tmp_path / "one"
    w = tape_writer(d, FakeClock(), rotate_s=1e9)
    w.new_connection()
    Feeder(w).snapshot(A, [("0.5000", "10.00")], [])
    w.close()
    C.compact_game(d, GAME)
    rep = V.validate_game(d, GAME)
    assert rep.get("V16_MARKETS_HAVE_BOOK").items == [B] and rep.integrity_passed
    # one market settled (result), the other only by a determined event type without result: both count
    s = pa.Table.from_pylist([
        {"rec_idx": 1, "item_idx": 0, "ticker": A, "source": "rest_market", "conn_gen": 0, "wall_ns": 1, "mono_ns": 1,
         "incarnation": "", "seg_seq": 1, "event_type": "rest_poll", "status": "active", "result": ""},
        {"rec_idx": 2, "item_idx": 0, "ticker": B, "source": "ws_lifecycle", "conn_gen": 1, "wall_ns": 2, "mono_ns": 2,
         "incarnation": "", "seg_seq": 1, "event_type": "settled", "status": None, "result": None}],
        schema=TB.schema_of("status"))
    assert V.settlement_by_ticker(s, [A, B]) == {A: False, B: True}


def test_stale_compaction_is_a_coverage_failure_until_recompacted(tmp_path):
    w, f = build_game(tmp_path, close=False, settle=False)
    w.close()
    C.compact_game(tmp_path, GAME)
    assert status(V.validate_game(tmp_path, GAME), "V05_COMPACTION_CURRENT") == "PASS"
    w2 = tape_writer(tmp_path, FakeClock(WALL0 + 10**12), inc=INC2)
    w2.new_connection()
    f2 = Feeder(w2)
    for tk in (A, B):
        f2.snapshot(tk, [("0.5000", "1.00")], [])
    w2.close()
    rep = V.validate_game(tmp_path, GAME)
    assert status(rep, "V05_COMPACTION_CURRENT") == "FAIL" and rep.integrity_passed and not rep.passed
    C.compact_game(tmp_path, GAME)
    assert status(V.validate_game(tmp_path, GAME), "V05_COMPACTION_CURRENT") == "PASS"


@pytest.mark.parametrize("tickers,game_extra,ok14,ok15", [
    ([A, B], {}, True, True),
    ([A, A], {}, False, None),
    ([A, "KXNBAGAME-26OCT06XXXYYY-XXX"], {}, False, None),                       # two different events
    ([A, "KXNCAAMBGAME-26OCT06MIATOR-TOR"], {}, False, None),                    # series differs
    ([A, B], {"game_key": "KXNBAGAME-26OCT06OTHER"}, False, None),               # game_key != event
    ([A, B], {"away_code": "MIA", "home_code": "BOS"}, True, False),             # codes disagree with the schedule
    ([A, B], {"away_code": "TOR", "home_code": "MIA"}, True, True),              # order does not matter
    (["KXNBAGAME-26OCT06MIATOR-MIA", "KXNBAGAME-26OCT06MIATOR-MIA"], {}, False, None),
    (["KXNBAGAME-26OCT06MIATOR-MIA", "KXNBAGAME-26OCT06MIATOR-BOS"], {}, True, False),   # code not in the event token
    (["garbage", "KXNBAGAME-26OCT06MIATOR-TOR"], {}, False, None),
])
def test_mapping_and_side_identification(tmp_path, tickers, game_extra, ok14, ok15):
    g = {**GAME, "tickers": tickers, **game_extra}
    rep = V.validate_game(tmp_path, g)
    assert (status(rep, "V14_MAPPING_VALID") == "PASS") is ok14
    if ok15 is None:
        assert status(rep, "V15_SIDES_IDENTIFIED") == "NA"
    else:
        assert (status(rep, "V15_SIDES_IDENTIFIED") == "PASS") is ok15
    assert rep.get("V14_MAPPING_VALID").severity == "integrity"


# ------------------------------------------------------------------ derived candles


def test_derived_candles_reconcile_detect_tampering_and_staleness(tmp_path):
    clean(tmp_path)
    D.derive_game(tmp_path, GAME)
    assert status(V.validate_game(tmp_path, GAME), "V18_DERIVED_CANDLES_RECONCILE") == "PASS"
    dd = D.derived_dir(tmp_path, GAME)
    cs = P.read_parquet(dd / "candles_1m.parquet").to_pylist()
    cs[0]["volume_h"] += 100
    P.write_parquet(dd / "candles_1m.parquet", pa.Table.from_pylist(cs, schema=TB.schema_of("candles_1m")), "candles_1m")
    c = V.validate_game(tmp_path, GAME).get("V18_DERIVED_CANDLES_RECONCILE")
    assert c.status == "FAIL" and c.severity == "coverage"                    # regenerable Tier 2: never FAILED
    D.derive_game(tmp_path, GAME)
    assert status(V.validate_game(tmp_path, GAME), "V18_DERIVED_CANDLES_RECONCILE") == "PASS"
    # a different replay behind the derived data makes it stale
    C.compact_game(tmp_path, GAME, force=True)                                # same inputs: same hash, still current
    assert status(V.validate_game(tmp_path, GAME), "V18_DERIVED_CANDLES_RECONCILE") == "PASS"
    info = json.loads((dd / "_derive.json").read_text())
    info["replay_hash"] = "0" * 64
    P.atomic_write_json(dd / "_derive.json", info)
    c = V.validate_game(tmp_path, GAME).get("V18_DERIVED_CANDLES_RECONCILE")
    assert c.status == "FAIL" and "stale" in c.items[0]


def test_no_data_game(tmp_path):
    build_game(tmp_path)
    g = {**GAME, "game_key": "KXNBAGAME-26OCT06AAABBB", "tickers": ["KXNBAGAME-26OCT06AAABBB-AAA", "KXNBAGAME-26OCT06AAABBB-BBB"],
         "away_code": "AAA", "home_code": "BBB", "kalshi_event": "KXNBAGAME-26OCT06AAABBB"}
    C.compact_game(tmp_path, g)
    rep = V.validate_game(tmp_path, g)
    got = {c.id: c.status for c in rep.checks}
    assert got["V01_COMPACTION_PRESENT"] == "PASS" and got["V16_MARKETS_HAVE_BOOK"] == "FAIL"
    assert got["V17_SETTLEMENT_PRESENT"] == "FAIL" and got["V02_TAPE_CHAIN_VERIFIED"] == "NA"
    assert rep.integrity_passed and not rep.passed
