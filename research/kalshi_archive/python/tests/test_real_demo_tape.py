"""A real tape from the Kalshi demo exchange (schemas/fixtures/demo_real): venue behaviour pinned as a regression."""

from __future__ import annotations

from pathlib import Path

from momento_archive import replay as R
from momento_archive import tape as T

TAPE = Path(__file__).resolve().parents[2] / "schemas" / "fixtures" / "demo_real" / "tape" / "kalshi"


def records():
    return list(T.iter_records(T.list_segments(TAPE)))


def test_real_tape_verifies_and_contains_the_venue_behaviours_we_rely_on():
    assert all(r.ok for r in T.verify_stream(TAPE))
    frames = [__import__("json").loads(r.payload) for _, r in records() if r.kind == T.KIND_WS_FRAME]
    oks = [f for f in frames if f.get("type") == "ok"]
    assert [f["seq"] for f in oks if f["sid"] == 1] == [3, 8]                    # ok replies consume orderbook-sid seqs
    snaps = [f for f in frames if f.get("type") == "orderbook_snapshot"]
    assert [f["seq"] for f in snaps if f.get("id") == 8] == [6, 7]               # get_snapshot reply: snapshots, with id
    assert not any(f.get("type") == "ok" and f.get("id") == 8 for f in frames)   # ... and no ok for it


def test_replay_of_real_venue_traffic_has_no_phantom_sequence_gaps():
    res = R.replay(records())
    assert res.counters.get("seq_gap", 0) == 0 and res.counters.get("seq_reorder", 0) == 0
    assert res.counters["ws_ok"] == 6 and res.counters["snapshots"] == 8
    q = [(r["ev"], r["source"]) for r in res.tables["quality_events"].to_pylist()]
    assert not any(ev == "SEQ_GAP" for ev, _ in q)


def test_replay_of_real_venue_traffic_generations_and_determinism():
    res = R.replay(records())
    gens = [(r["ticker"][-14:], r["gen"], r["start_reason"], r["end_reason"], r["completeness"])
            for r in res.tables["book_generations"].to_pylist()]
    assert ("75-3BC195A1345", 1, "SUBSCRIBE", "NEW_SNAPSHOT", "EXACT_COMPLETE") in gens
    assert ("75-3BC195A1345", 2, "RESYNC", "DISCONNECT", "REPAIRED_RESYNC") in gens   # get_snapshot resync, then reconnect
    assert ("75-3BC195A1345", 3, "RESYNC", "END_OF_DATA", "REPAIRED_RESYNC") in gens
    assert R.replay(records()).replay_hash == res.replay_hash
