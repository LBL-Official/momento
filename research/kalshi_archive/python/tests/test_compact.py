"""Per-game compaction: segment selection, idempotency, determinism, restarts, torn/corrupt tapes."""

from __future__ import annotations

import fcntl
import json
import random
import shutil
from pathlib import Path

import pytest

from momento_archive import compact as C
from momento_archive import parquet_io as P
from momento_archive import tables as TB
from momento_archive import tape as T
from test_replay import (  # noqa: F401  (shared tape helpers)
    A, B, INC1, INC2, WALL0, FakeClock, delta, snap, tape_writer, trade,
)

OTHER_A = "KXNBAGAME-26OCT06XXXYYY-XXX"
OTHER_B = "KXNBAGAME-26OCT06XXXYYY-YYY"
GAME = {"game_key": "KXNBAGAME-26OCT06MIATOR", "sport": "NBA", "schedule_date": "2026-10-06",
        "tickers": [A, B], "kalshi_event": "KXNBAGAME-26OCT06MIATOR", "season": "2026-27",
        "scheduled_start_utc": "2026-10-06T23:00:00Z", "away_code": "MIA", "home_code": "TOR",
        "espn_game_id": "401800000"}
OTHER_GAME = {**GAME, "game_key": "KXNBAGAME-26OCT06XXXYYY", "tickers": [OTHER_A, OTHER_B]}


class Feeder:
    """Writes frames on one sid to a TapeWriter, tracking seq and an independent expected book model."""

    def __init__(self, w, sid=1):
        self.w, self.sid, self.seq = w, sid, 0
        self.book: dict[str, dict] = {}

    def _put(self, frame):
        self.w.append(T.KIND_WS_FRAME, json.dumps(frame).encode())

    def snapshot(self, ticker, yes, no):
        self.seq += 1
        self._put(snap(self.sid, self.seq, ticker, yes=yes, no=no))
        self.book[ticker] = {"yes": {int(round(float(p) * 10000)): int(round(float(q) * 100)) for p, q in yes},
                             "no": {int(round(float(p) * 10000)): int(round(float(q) * 100)) for p, q in no}}

    def delta(self, ticker, side, price, qty):
        self.seq += 1
        self._put(delta(self.sid, self.seq, ticker, side, price, qty))
        p, q = int(round(float(price) * 10000)), int(round(float(qty) * 100))
        d = self.book[ticker][side]
        d[p] = d.get(p, 0) + q
        assert d[p] >= 0
        if d[p] == 0:
            del d[p]

    def skip_seq(self, n=1):
        self.seq += n

    def top(self, ticker):
        b = self.book[ticker]
        bb = max(b["yes"]) if b["yes"] else None
        na = max(b["no"]) if b["no"] else None
        return (bb, b["yes"][bb] if bb else None, 10000 - na if na else None, b["no"][na] if na else None)


def build_game(root, *, deltas=300, rotate_every=120, seed=2, settle=True, close=True, clock=None,
               inc=INC1, w=None, feeder=None, first=True):
    """Standard clean two-market game (plus a second game on the same sid). Returns (w, feeder)."""
    rng = random.Random(seed)
    clock = clock or FakeClock()
    if w is None:
        w = tape_writer(root, clock, rotate_s=1e9, inc=inc)
        w.new_connection()
    f = feeder or Feeder(w)
    if first:
        for tk in (OTHER_A, A, B, OTHER_B):
            f.snapshot(tk, [("0.5000", "100.00")], [("0.4000", "100.00")])
    for i in range(deltas):
        tk = rng.choice([OTHER_A, A, B, OTHER_B])
        side = rng.choice(["yes", "no"])
        price = rng.choice(["0.4000", "0.4500", "0.5000"] if side == "yes" else ["0.3500", "0.4000", "0.4500"])   # never crossed
        cur = f.book[tk][side].get(int(round(float(price) * 10000)), 0)
        qty = -rng.randrange(1, cur // 100 + 1) if cur and rng.random() < 0.4 else rng.randrange(1, 4)
        f.delta(tk, side, price, f"{qty}.00")
        if tk in (A, B) and rng.random() < 0.3:
            w.append(T.KIND_WS_FRAME, json.dumps(trade(2, tk, trade_id=f"t{i}", yes_price=50, no_price=50,
                                                         count=1, taker_side="yes")).encode())
        if rotate_every and (i + 1) % rotate_every == 0:
            w.rotate()
    if settle:
        w.append(T.KIND_WS_FRAME, json.dumps({"type": "market_lifecycle_v2", "sid": 4, "msg": {
            "market_ticker": A, "event_type": "determined", "result": "yes"}}).encode())
        w.append(T.KIND_WS_FRAME, json.dumps({"type": "market_lifecycle_v2", "sid": 4, "msg": {
            "market_ticker": B, "event_type": "determined", "result": "no"}}).encode())
    if close:
        w.close()
    return w, f


def tables_of(res):
    return {n: i["content_hash"] for n, i in res.tables.items()}


# ------------------------------------------------------------------ the happy path


def test_compaction_writes_verified_tables_and_manifest_json(tmp_path):
    _, f = build_game(tmp_path)
    r = C.compact_game(tmp_path, GAME)
    assert r.status == "WRITTEN" and r.ok, r.errors
    kdir = tmp_path / "games" / "NBA" / "2026-10-06" / "KXNBAGAME-26OCT06MIATOR" / "kalshi"
    assert r.kalshi_dir == kdir
    # a clean game has no quality rows, REST books or ticker updates: those tables are not written
    assert {p.name for p in kdir.glob("*.parquet")} == {
        "snapshots.parquet", "deltas.parquet", "trades.parquet", "status.parquet", "book_generations.parquet",
        "topbook.parquet"}
    cj = json.loads((kdir / "_compact.json").read_text())
    assert cj["replay_hash"] == r.replay_hash and cj["algo_version"] == "replay-v1.2.0"
    assert cj["tickers"] == sorted([A, B]) and cj["no_data"] is False
    for name, info in cj["tables"].items():
        v = P.verify_parquet(kdir / info["file"], name, expected_content_hash=info["content_hash"],
                             expected_sha256=info["sha256"])
        assert v.ok, (name, v.errors)
        assert v.rows == info["rows"]
    # only this game's tickers are materialized, and the model book agrees with the final topbook row
    tabs = C.load_game_tables(tmp_path, GAME)
    assert set(tabs["deltas"].column("ticker").to_pylist()) == {A, B}
    last = {}
    for row in tabs["topbook"].to_pylist():
        last[row["ticker"]] = row
    for tk in (A, B):
        assert (last[tk]["best_bid_e4"], last[tk]["bid_qty_h"], last[tk]["best_ask_e4"], last[tk]["ask_qty_h"]) == f.top(tk)
        assert last[tk]["trust"] == "TRUSTED"
    assert tabs["book_generations"].num_rows == 2
    assert {r["completeness"] for r in tabs["book_generations"].to_pylist()} == {"EXACT_COMPLETE"}
    assert {r["result"] for r in tabs["status"].to_pylist()} == {"yes", "no"}
    # every source segment is listed with its file sha256 and a contiguous rec_idx chain
    segs = cj["source_segments"]
    assert len(segs) >= 3
    for a, b in zip(segs, segs[1:]):
        assert b["first_rec_idx"] == a["last_rec_idx"] + 1
    for s in segs:
        assert s["sha256"] == P.sha256_file(tmp_path / s["path"]) and s["status"] == "OK"
    assert cj["pyarrow_version"] and cj["generated_at"].endswith("Z")


def test_second_run_is_unchanged_and_touches_nothing(tmp_path):
    build_game(tmp_path)
    r1 = C.compact_game(tmp_path, GAME)
    kdir = r1.kalshi_dir
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in kdir.iterdir() if p.is_file()}
    r2 = C.compact_game(tmp_path, GAME)
    assert r2.status == "UNCHANGED"
    assert r2.replay_hash == r1.replay_hash and tables_of(r2) == tables_of(r1)
    after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in kdir.iterdir() if p.is_file()}
    assert before == after
    r3 = C.compact_game(tmp_path, GAME, force=True)
    assert r3.status == "REWRITTEN" and r3.replay_hash == r1.replay_hash and tables_of(r3) == tables_of(r1)
    # a tampered output is detected and repaired
    p = kdir / "topbook.parquet"
    p.write_bytes(p.read_bytes()[:-9] + b"corrupted")
    r4 = C.compact_game(tmp_path, GAME)
    assert r4.status == "REWRITTEN" and tables_of(r4) == tables_of(r1)
    assert P.verify_parquet(p, "topbook", expected_content_hash=tables_of(r1)["topbook"]).ok


def test_independent_runs_on_copies_of_the_tape_are_byte_identical(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    build_game(a)
    shutil.copytree(a / "tape", b / "tape")
    ra, rb = C.compact_game(a, GAME), C.compact_game(b, GAME)
    assert ra.replay_hash == rb.replay_hash and tables_of(ra) == tables_of(rb)
    for name, info in ra.tables.items():
        assert info["sha256"] == rb.tables[name]["sha256"], name
    assert ra.inputs_fingerprint == rb.inputs_fingerprint


def test_new_input_triggers_a_rewrite_and_unrelated_tables_keep_their_hashes(tmp_path):
    w, f = build_game(tmp_path, deltas=150, close=False, settle=False)
    w.close()
    r1 = C.compact_game(tmp_path, GAME)
    # capture continues in a *later* segment of the same process: more deltas, then settlement
    w2 = tape_writer(tmp_path, FakeClock(WALL0 + 10**12), inc=INC2)
    w2.new_connection()                       # a restart reconnects: new conn_gen
    f2 = Feeder(w2, sid=1)
    for tk in (A, B):
        f2.snapshot(tk, [("0.5000", "7.00")], [("0.4000", "7.00")])
    f2.delta(A, "yes", "0.5000", "1.00")
    w2.close()
    r2 = C.compact_game(tmp_path, GAME)
    assert r2.status == "REWRITTEN" and r2.inputs_fingerprint != r1.inputs_fingerprint
    assert r2.replay_hash != r1.replay_hash
    assert r2.tables["deltas"]["rows"] == r1.tables["deltas"]["rows"] + 1
    assert len(r2.source_segments) > len(r1.source_segments)
    gens = C.load_game_tables(tmp_path, GAME)["book_generations"].to_pylist()
    by = {(g["ticker"], g["gen"]): g for g in gens}
    assert by[(A, 1)]["end_reason"] == "DISCONNECT" and by[(A, 2)]["start_reason"] == "RESYNC"
    assert by[(A, 2)]["end_reason"] == "END_OF_DATA" and by[(A, 2)]["conn_gen"] > by[(A, 1)]["conn_gen"]
    incs = {s["incarnation"] for s in r2.source_segments}
    assert len(incs) == 2                     # restart = new incarnation id... (writer re-created)
    assert C.compact_game(tmp_path, GAME).status == "UNCHANGED"


# ------------------------------------------------------------------ segment selection


def test_segments_without_the_games_tickers_outside_the_window_are_not_read(tmp_path):
    clock = FakeClock()
    w = tape_writer(tmp_path, clock, rotate_s=1e9)
    w.new_connection()
    f = Feeder(w)
    f.snapshot(OTHER_A, [("0.5000", "10.00")], [])
    for _ in range(5):
        f.delta(OTHER_A, "yes", "0.5000", "1.00")
    w.rotate()                                                  # seg: only the other game
    f.snapshot(A, [("0.5000", "10.00")], [("0.4000", "10.00")])
    f.snapshot(B, [("0.4000", "10.00")], [("0.5000", "10.00")])
    w.rotate()                                                  # seg: the game
    for _ in range(5):
        f.delta(OTHER_A, "yes", "0.5000", "1.00")               # seg: other game only, INSIDE the window
    w.rotate()
    f.delta(A, "yes", "0.5000", "1.00")
    w.rotate()                                                  # seg: the game again (last candidate)
    for _ in range(5):
        f.delta(OTHER_A, "yes", "0.5000", "1.00")
    w.close()                                                   # seg: other game only, AFTER the window
    segs = T.list_segments(tmp_path / "tape" / "kalshi")
    assert len(segs) == 5
    r = C.compact_game(tmp_path, GAME, tail_s=0, head_s=0)
    got = [s["path"] for s in r.source_segments]
    assert got == [s.relative_to(tmp_path).as_posix() for s in segs[1:4]]
    assert r.compact["counters"].get("seq_gap", 0) == 0 and not r.errors     # inner segment replayed: no false gap
    # with a tail the trailing segment is replayed too (REST responses live there)
    r2 = C.compact_game(tmp_path, GAME, tail_s=3600, head_s=3600)
    assert len(r2.source_segments) == 5 and r2.status == "REWRITTEN"


def test_rest_only_segment_in_the_tail_is_included_but_far_tail_is_not(tmp_path):
    clock = FakeClock()
    w = tape_writer(tmp_path, clock, rotate_s=1e9)
    w.new_connection()
    f = Feeder(w)
    f.snapshot(A, [("0.5000", "10.00")], [("0.4000", "10.00")])
    f.snapshot(B, [("0.4000", "10.00")], [("0.5000", "10.00")])
    w.rotate()
    meta = {"source": "kalshi_rest", "method": "GET", "status": 200,
            "url": f"https://api.elections.kalshi.com/trade-api/v2/markets/{A}",
            "req_start_wall_ns": clock.wall, "resp_recv_wall_ns": clock.wall}
    w.append(T.KIND_HTTP_RESP, T.http_resp_payload(
        meta, json.dumps({"market": {"ticker": A, "status": "finalized", "result": "yes"}}).encode()))
    w.rotate()
    clock.wall += 10 * 3600 * 10**9                                          # ten hours later
    w.append(T.KIND_HTTP_RESP, T.http_resp_payload(
        {**meta, "url": meta["url"].replace(A, B)},
        json.dumps({"market": {"ticker": B, "status": "finalized", "result": "no"}}).encode()))
    w.close()
    r = C.compact_game(tmp_path, GAME, tail_s=3600)
    tabs = C.load_game_tables(tmp_path, GAME)
    assert [x["ticker"] for x in tabs["status"].to_pylist()] == [A]            # B's sweep is beyond the tail window
    assert len(r.source_segments) == 2


def test_no_data_games_are_recorded_and_idempotent(tmp_path):
    build_game(tmp_path)
    r = C.compact_game(tmp_path, {**OTHER_GAME, "tickers": ["KXNBAGAME-26OCT06NOPE-AAA", "KXNBAGAME-26OCT06NOPE-BBB"],
                                  "game_key": "KXNBAGAME-26OCT06NOPE"})
    assert r.status == "NO_DATA" and r.tables == {} and r.source_segments == []
    cj = json.loads((r.kalshi_dir / "_compact.json").read_text())
    assert cj["no_data"] is True and cj["tables"] == {}
    assert not list(r.kalshi_dir.glob("*.parquet"))
    r2 = C.compact_game(tmp_path, {**OTHER_GAME, "tickers": ["KXNBAGAME-26OCT06NOPE-AAA", "KXNBAGAME-26OCT06NOPE-BBB"],
                                   "game_key": "KXNBAGAME-26OCT06NOPE"})
    assert r2.status == "UNCHANGED"
    # no tape directory at all
    empty = tmp_path / "empty"
    r3 = C.compact_game(empty, GAME)
    assert r3.status == "NO_DATA"


# ------------------------------------------------------------------ restarts, midnight, open segments


def test_game_spanning_utc_midnight_multiple_day_directories(tmp_path):
    midnight = (WALL0 // (86400 * 10**9) + 1) * 86400 * 10**9
    clock = FakeClock(midnight - 20_000_000)                       # 20 ms before UTC midnight
    w = tape_writer(tmp_path, clock, rotate_s=1e9)                 # rotates on the day change by itself
    w.new_connection()
    f = Feeder(w)
    for tk in (A, B):
        f.snapshot(tk, [("0.5000", "50.00")], [("0.4000", "50.00")])
    for i in range(40):
        f.delta(A if i % 2 else B, "yes", "0.5000", "1.00")
    w.close()
    days = sorted(p.name for p in (tmp_path / "tape" / "kalshi").iterdir() if p.is_dir())
    assert len(days) == 2
    r = C.compact_game(tmp_path, GAME)
    assert r.ok and len(r.source_segments) >= 2
    assert {s["path"].split("/")[2] for s in r.source_segments} == set(days)
    gens = C.load_game_tables(tmp_path, GAME)["book_generations"].to_pylist()
    assert [(g["gen"], g["end_reason"]) for g in gens] == [(1, "END_OF_DATA"), (1, "END_OF_DATA")]
    assert r.compact["counters"].get("rec_idx_hole", 0) == 0


def test_unsealed_open_segment_is_read_from_a_consistent_copy(tmp_path):
    w, f = build_game(tmp_path, deltas=60, close=False, settle=False, rotate_every=0)
    w.flush()                                                      # durable, but still .mkt.open
    open_segs = list((tmp_path / "tape" / "kalshi").glob("*/*.mkt.open"))
    assert len(open_segs) == 1
    r = C.compact_game(tmp_path, GAME)
    assert r.status == "WRITTEN" and r.ok
    assert any("not sealed" in x for x in r.warnings)
    src = r.source_segments[0]
    assert src["sealed"] is False and src["path"].endswith(".mkt.open")
    assert C.compact_game(tmp_path, GAME).status == "UNCHANGED"
    w.append(T.KIND_WS_FRAME, json.dumps(delta(1, f.seq + 1, A, "yes", "0.5000", "1.00")).encode())
    w.flush()
    assert C.compact_game(tmp_path, GAME).status == "REWRITTEN"    # the open segment grew
    w.close()
    r3 = C.compact_game(tmp_path, GAME)
    assert r3.status == "REWRITTEN" and r3.source_segments[0]["sealed"] is True and not r3.warnings


def test_torn_tail_on_an_open_segment_is_replayable_with_a_quality_row(tmp_path):
    w, f = build_game(tmp_path, deltas=40, close=False, settle=False, rotate_every=0)
    w.flush()
    open_path = next((tmp_path / "tape" / "kalshi").glob("*/*.mkt.open"))
    with open(open_path, "ab") as fh:
        fh.write((999).to_bytes(4, "little") + (4000).to_bytes(4, "little") + b"partial")
    r = C.compact_game(tmp_path, GAME)
    assert r.status == "WRITTEN" and not r.errors
    assert r.source_segments[0]["status"] == "TORN_TAIL"
    tabs = C.load_game_tables(tmp_path, GAME)
    assert "TORN_TAIL_UNRECOVERED" in {q["ev"] for q in tabs["quality_events"].to_pylist()}
    assert tabs["deltas"].num_rows > 0 and tabs["book_generations"].num_rows == 2
    w._lock_fh.close()


def test_restart_recovery_records_collector_rows_and_new_generations(tmp_path):
    clock = FakeClock()
    w = tape_writer(tmp_path, clock, rotate_s=1e9)
    w.new_connection()
    f = Feeder(w)
    for tk in (A, B):
        f.snapshot(tk, [("0.5000", "10.00")], [("0.4000", "10.00")])
    f.delta(A, "yes", "0.5000", "1.00")
    w.flush()
    open_path = w._open_path
    with open(open_path, "ab") as fh:
        fh.write((999).to_bytes(4, "little") + (4000).to_bytes(4, "little") + b"partial")
    w._lock_fh.close()                                              # process dies
    w2 = tape_writer(tmp_path, clock, inc=INC2)                      # restart recovers + seals
    w2.new_connection()
    f2 = Feeder(w2)
    for tk in (A, B):
        f2.snapshot(tk, [("0.5000", "20.00")], [("0.4000", "20.00")])
    w2.close()
    r = C.compact_game(tmp_path, GAME)
    assert r.ok, r.errors
    tabs = C.load_game_tables(tmp_path, GAME)
    qs = [(q["source"], q["ev"]) for q in tabs["quality_events"].to_pylist()]
    assert ("collector", "TORN_TAIL_TRUNCATED") in qs and ("collector", "UNSEALED_RECOVERED") in qs
    assert ("collector", "PROCESS_RESTART") in qs
    gens = [(g["ticker"], g["gen"], g["start_reason"], g["end_reason"]) for g in tabs["book_generations"].to_pylist()]
    assert gens == [(A, 1, "SUBSCRIBE", "DISCONNECT"), (A, 2, "RESYNC", "END_OF_DATA"),
                    (B, 1, "SUBSCRIBE", "DISCONNECT"), (B, 2, "RESYNC", "END_OF_DATA")]
    assert r.compact["counters"].get("rec_idx_hole", 0) == 0


def test_corrupt_middle_segment_is_reported_recorded_and_never_hidden(tmp_path):
    build_game(tmp_path, deltas=300, rotate_every=100)
    segs = T.list_segments(tmp_path / "tape" / "kalshi")
    victim = segs[len(segs) // 2]
    raw = bytearray(victim.read_bytes())
    raw[T.HEADER_LEN + 12] ^= 0xFF                                    # corrupt the first block
    victim.write_bytes(bytes(raw))
    r = C.compact_game(tmp_path, GAME)
    assert r.status == "WRITTEN" and r.errors and victim.name in r.errors[0]
    bad = [s for s in r.source_segments if s["status"] == "CORRUPT"]
    assert [b["path"] for b in bad] == [victim.relative_to(tmp_path).as_posix()]
    tabs = C.load_game_tables(tmp_path, GAME)
    evs = [q["ev"] for q in tabs["quality_events"].to_pylist()]
    assert "SEGMENT_CORRUPT" in evs and "REC_IDX_HOLE" in evs
    ends = {g["end_reason"] for g in tabs["book_generations"].to_pylist()}
    assert "GAP" in ends                                              # data lost: the generation cannot be exact
    assert {g["completeness"] for g in tabs["book_generations"].to_pylist() if g["end_reason"] == "GAP"} == {"GAP_CONTAINING"}
    assert C.compact_game(tmp_path, GAME).status == "UNCHANGED"


# ------------------------------------------------------------------ misc


def test_quality_rows_are_restricted_to_the_games_window(tmp_path):
    clock = FakeClock()
    w = tape_writer(tmp_path, clock, rotate_s=1e9)
    w.new_connection()
    w.append(T.KIND_QUALITY, json.dumps({"ev": "STALE_FEED", "note": "before the game"}).encode())
    f = Feeder(w)
    for tk in (A, B):
        f.snapshot(tk, [("0.5000", "10.00")], [])
    w.append(T.KIND_QUALITY, json.dumps({"ev": "HOST_SLEEP_GAP", "note": "during"}).encode())
    f.delta(A, "yes", "0.5000", "1.00")
    w.append(T.KIND_QUALITY, json.dumps({"ev": "STALE_FEED", "note": "after the game"}).encode())
    f.snapshot(OTHER_A, [("0.5000", "10.00")], [])
    w.append(T.KIND_QUALITY, json.dumps({"ev": "STALE_FEED", "note": "much later"}).encode())
    w.close()
    r = C.compact_game(tmp_path, GAME)
    notes = [json.loads(q["detail_json"]).get("note") for q in C.load_game_tables(tmp_path, GAME)["quality_events"].to_pylist()
             if q["source"] == "collector"]
    assert notes == ["during"]


def test_stale_table_files_are_removed_and_lock_is_honoured(tmp_path):
    build_game(tmp_path)
    r = C.compact_game(tmp_path, GAME)
    stale = r.kalshi_dir / "rest_books.parquet"
    stale.write_bytes(b"not a table")
    assert C.compact_game(tmp_path, GAME).status == "REWRITTEN"        # unexpected file => outputs not intact
    assert not stale.exists()
    with open(r.kalshi_dir / ".compact.lock", "wb") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert C.compact_game(tmp_path, GAME).status == "BUSY"


def test_game_schedule_date_fallbacks():
    assert C.game_schedule_date({"schedule_date": "2026-10-06"}) == "2026-10-06"
    assert C.game_schedule_date({"scheduled_start_utc": "2026-10-07T01:30:00Z"}) == "2026-10-06"     # ET date
    assert C.game_schedule_date({"game_key": "KXNBAGAME-26OCT06MIATOR"}) == "2026-10-06"
    with pytest.raises(ValueError):
        C.game_schedule_date({"game_key": "weird"})
    assert C.utc_iso_ns(1_791_000_000_123_456_789) == "2026-10-03T04:00:00.123456Z"
    assert C.parse_iso_ns("2026-10-03T04:00:00.123456Z") == 1_791_000_000_123_456_000


def test_checkpoint_records_do_not_change_tables_and_the_last_chain_is_kept(tmp_path):
    def run(root, every):
        w = tape_writer(root, FakeClock(), rotate_s=1e9, checkpoint_every=every)
        w.new_connection()
        f = Feeder(w)
        for tk in (A, B):
            f.snapshot(tk, [("0.5000", "10.00")], [("0.4000", "10.00")])
        for i in range(60):
            f.delta(A if i % 2 else B, "yes", "0.4500", "1.00")
        w.close()
        return C.compact_game(root, GAME)
    plain = run(tmp_path / "plain", 10**9)
    with_cp = run(tmp_path / "cp", 7)
    assert plain.compact["last_checkpoint"] is None
    recs = [r for _, r in T.iter_records(T.list_segments(tmp_path / "cp" / "tape" / "kalshi")) if r.kind == T.KIND_CHECKPOINT]
    assert len(recs) >= 8
    last = with_cp.compact["last_checkpoint"]
    assert last["rec_idx"] == recs[-1].rec_idx and last["chain"] == recs[-1].json()["chain"]
    for name in ("snapshots", "deltas", "topbook", "book_generations"):
        assert with_cp.tables[name]["rows"] == plain.tables[name]["rows"], name
    assert "quality_events" not in with_cp.tables                    # checkpoints are not quality rows
    assert with_cp.compact["counters"]["kind_CHECKPOINT"] == len(recs)
