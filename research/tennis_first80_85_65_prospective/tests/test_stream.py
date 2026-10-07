"""Tape-level tests: canonical replay conformance, duplicate / missing-sequence / reconnect handling, and the full
raw-tape -> ledger roundtrip (required tests 18-20 and 30)."""
from __future__ import annotations

import json
import random

import pytest

import tfx  # noqa: F401
from tapekit import NS, TapeKit
from tfx import config as C
from tfx import runner
from tfx.book import Book
from tfx.events import DeltaEv, FaultEv, SnapshotEv
from tfx.spec import MatchSpec
from tfx.stream import Dispatcher, merged_records, run_stream
import momento_archive.tape as T
from momento_archive.replay import replay

EV = "KXATPMATCH-26OCT06AAABBB"
TA, TB = EV + "-AAA", EV + "-BBB"
MS_ID = "ms-aaabbb"


def spec(**kw):
    d = dict(event_ticker=EV, series="KXATPMATCH", tickers=[TA, TB], players={TA: "A", TB: "B"}, tour="ATP",
             tournament_name="ATP Shanghai", round="Round Of 128", best_of=3, milestone_id=MS_ID,
             fee_type="quadratic_with_maker_fees", fee_multiplier_milli=1000)
    d.update(kw)
    return MatchSpec(**d)


def base_tape(k: TapeKit):
    """connect, PRE poll, snapshots 76/78 and 22/24, a minute of quiet pre-match, then LIVE."""
    k.connect()
    k.poll(MS_ID, "not_started")
    k.adv(0.01)
    k.snapshot(TA, {76: 1000}, {78: 1000})
    k.adv(0.001)
    k.snapshot(TB, {22: 1000}, {24: 1000})
    k.adv(5)
    k.poll(MS_ID, "not_started")                                       # the feed keeps confirming PRE after the first book
    k.adv(115)
    k.poll(MS_ID, "live", "live")
    k.adv(1)


# ------------------------------------------------------------------------------------------------ conformance


def collect_book_states(root):
    """Replay through StreamReplayer into plain Books; return {(rec_idx, ticker): (bb, bq, ba, aq, trusted)}."""
    books = {}
    out = {}

    def on_event(ev):
        k = type(ev)
        if k in (SnapshotEv, DeltaEv, FaultEv):
            b = books.setdefault(ev.ticker, Book())
            if k is SnapshotEv:
                b.load(ev.yes.items(), ev.no.items(), ev.gen)
            elif k is DeltaEv:
                assert b.apply(ev.side, ev.price, ev.delta_h)
            else:
                b.fault()
            bb, ba = b.best_bid(), b.best_ask()
            out[(ev.rec, ev.ticker)] = (bb[0] if bb else None, bb[1] if bb else None, ba[0] if ba else None,
                                        ba[1] if ba else None, b.trusted)

    run_stream(merged_records(root), on_event)
    return out


def test_streaming_books_equal_canonical_replay_topbook_on_random_tapes():
    rnd = random.Random(7)
    for trial in range(4):
        k = TapeKit()
        k.connect()
        books = {TA: ({70: 500, 72: 800}, {75: 500, 77: 900}), TB: ({23: 500}, {26: 700})}
        for tk, (b, a) in books.items():
            k.adv(0.01)
            k.snapshot(tk, b, a)
        live = {tk: [dict(b), dict(a)] for tk, (b, a) in books.items()}
        for i in range(300):
            k.adv(0.05)
            tk = rnd.choice([TA, TB])
            side = rnd.choice(["bid", "ask"])
            lv = live[tk][0 if side == "bid" else 1]
            if lv and rnd.random() < 0.45:
                p = rnd.choice(list(lv))
                d = -min(lv[p], rnd.randint(1, 500))
            else:
                p = rnd.randint(60, 76) if (tk == TA and side == "bid") else rnd.randint(78, 90) if tk == TA else \
                    rnd.randint(15, 23) if side == "bid" else rnd.randint(25, 35)
                d = rnd.randint(1, 600)
            lv[p] = lv.get(p, 0) + d
            if lv[p] <= 0:
                del lv[p]
            (k.bid if side == "bid" else k.ask)(tk, p, d)
            if rnd.random() < 0.2:
                k.trade(tk, p, 5, rnd.choice(["yes", "no"]))
        root = k.close()
        mine = collect_book_states(root)
        recs = [r for _h, r in T.iter_records(T.list_segments(root / "tape" / "kalshi"))]
        # canonical replay for the SAME records
        segs = T.list_segments(root / "tape" / "kalshi")
        res = replay(T.iter_records(segs))
        top = res.tables["topbook"].to_pylist()
        assert top, "replay produced no topbook rows"
        for row in top:
            key = (row["rec_idx"], row["ticker"])
            assert key in mine, key
            exp = (row["best_bid_e4"], row["bid_qty_h"], row["best_ask_e4"], row["ask_qty_h"], row["trust"] == "TRUSTED")
            assert mine[key] == exp, (trial, key, mine[key], exp)


# ------------------------------------------------------------------------------------------------ 18-20


def run_engine(root, sp=None, study_start_ns=1):
    results, stats = runner.process_root(root, [sp or spec()], study_start_ns)
    return results[0], stats


def drive_to_trigger(k: TapeKit):
    base_base = k.t
    k.adv(0)
    k.bid(TA, 78, 1000)
    k.bid(TA, 76, -1000)
    k.ask(TA, 80, 1000)
    k.ask(TA, 78, -1000)                                              # 78/80: mid 79 -> trigger
    k.bid(TB, 20, 1000)
    k.ask(TB, 22, 1000)


def test_18_duplicated_websocket_event_is_not_applied_twice_and_is_flagged():
    k = TapeKit()
    base_tape(k)
    drive_to_trigger(k)
    k.adv(0.3)
    seq = k.seq
    k.bid(TA, 79, 400)
    k.delta(TA, "yes", 79, 400, seq_override=k.seq)                   # the SAME seq again: a duplicate frame
    k.adv(2)
    root = k.close()
    r, _ = run_engine(root)
    row = r.signal_row
    assert row is not None
    flags = json.loads(row["data_quality_flags"])
    assert "DUPLICATE_EVENT" in flags
    # the duplicate was NOT applied: the bid level at 79 is 400, not 800
    assert row["eligibility"] == "ELIGIBLE"
    states = collect_book_states(root)
    a_states = [v for (rec, tk), v in sorted(states.items()) if tk == TA]
    # the bid at 79 was added ONCE (400); had the duplicate been applied the best bid quantity would be 800
    assert max(v[1] for v in a_states if v[0] == 7900) == 40000


def test_19_missing_sequence_number_makes_the_book_untrusted_until_resnapshot():
    k = TapeKit()
    base_tape(k)
    drive_to_trigger(k)
    k.adv(0.3)
    k.bid(TA, 79, 400)
    k.seq += 1                                                         # frame lost: the next seq jumps
    k.bid(TA, 79, 100)
    k.adv(1)
    k.snapshot(TA, {78: 1000}, {80: 1000})                             # resync
    k.snapshot(TB, {20: 1000}, {22: 1000})
    k.adv(1)
    k.poll(MS_ID, "closed", "finished")
    r, stats = run_engine(k.close())
    row = r.signal_row
    flags = json.loads(row["data_quality_flags"])
    assert "BAD_SEQUENCE_NUMBER" in flags and "ORDERBOOK_GAP" in flags
    assert stats.get("seq_gap", 0) >= 1
    assert row["in_signal_primary"] is True                            # still a signal; execution-realistic excludes it later


def test_20_reconnect_and_resnapshot_replaces_the_book_without_ghost_levels():
    k = TapeKit()
    base_tape(k)
    drive_to_trigger(k)
    k.adv(0.5)
    k.disconnect()
    k.adv(2)
    k.connect()                                                        # new connection generation
    k.snapshot(TA, {64: 1000}, {66: 1000})                             # book is somewhere else entirely now
    k.snapshot(TB, {34: 1000}, {36: 1000})
    root = k.close()
    states = collect_book_states(root)
    last_a = [v for (rec, tk), v in sorted(states.items()) if tk == TA][-1]
    assert last_a == (6400, 100000, 6600, 100000, True)               # exactly the new snapshot, nothing left over
    r, _ = run_engine(root)
    assert "ORDERBOOK_GAP" in json.loads(r.signal_row["data_quality_flags"])


def test_collector_start_with_market_already_above_80_is_no_signal_at_tape_level():
    k = TapeKit()
    k.connect()
    k.poll(MS_ID, "not_started")
    k.adv(0.01)
    k.snapshot(TA, {84: 1000}, {86: 1000})
    k.snapshot(TB, {14: 1000}, {16: 1000})
    k.adv(60)
    k.poll(MS_ID, "live", "live")
    k.adv(30)
    k.poll(MS_ID, "closed", "finished")
    r, _ = run_engine(k.close())
    assert r.signal_row is None and r.match_row["disposition"] == "STARTED_IN_REGION"


# ------------------------------------------------------------------------------------------------ 30


def scenario_tape(k: TapeKit):
    """Full winner: trigger at 78/80, climb to 79/81, fill at 80, target fill at 85, settle YES."""
    base_tape(k)
    k.bid(TA, 78, 1000)
    k.bid(TA, 76, -1000)
    k.ask(TA, 80, 1000)
    k.ask(TA, 78, -1000)                                               # mid 79 trigger
    k.bid(TB, 20, 1000)
    k.ask(TB, 22, 1000)
    k.adv(0.1)
    k.bid(TA, 79, 600)
    k.bid(TA, 78, -1000)
    k.ask(TA, 81, 1000)
    k.ask(TA, 80, -1000)                                               # mid 80: climb
    k.adv(0.6)
    k.trade(TA, 80, 3000, "no")                                        # fills the amended 80 bid
    k.adv(0.3)
    k.bid(TA, 84, 1000)
    k.bid(TA, 79, -600)
    k.ask(TA, 86, 1000)
    k.ask(TA, 81, -1000)                                               # mid 85
    k.adv(0.01)
    k.trade(TA, 85, 4000, "yes")                                       # our resting 85 sell fills
    k.adv(5)
    k.lifecycle(TA, "settled", "yes")
    k.lifecycle(TB, "settled", "no")
    k.adv(1)
    k.poll(MS_ID, "closed", "finished")


def test_30_raw_event_replay_reproduces_the_ledger_outcome_deterministically():
    k = TapeKit()
    scenario_tape(k)
    root = k.close()
    r1, _ = run_engine(root)
    r2, _ = run_engine(root)
    row = r1.signal_row
    assert row["barrier_outcome"] == "TARGET_ALL"
    assert row["execution_outcome"] == "FULL_FILL"
    assert row["entry_vwap_c"] == pytest.approx(80.0)
    assert row["target_vwap_c"] == pytest.approx(85.0)
    assert row["gross_pnl_usd"] == pytest.approx(62.5)
    assert row["eligibility"] == "ELIGIBLE" and row["in_signal_primary"] is True
    assert row["struct_label_trigger"] == "85_BEFORE_65"
    # byte-identical on a second replay of the same raw bytes
    assert json.dumps(r1.signal_row, sort_keys=True, default=str) == json.dumps(r2.signal_row, sort_keys=True, default=str)
    assert r1.match_row["disposition"] == "SIGNAL_ELIGIBLE"
    assert r1.match_row["result_a"] == "yes" and r1.match_row["result_b"] == "no"
    assert r1.match_row["coverage_a"] == pytest.approx(1.0)


def test_tape_verification_passes_on_the_synthetic_tapes():
    k = TapeKit()
    scenario_tape(k)
    root = k.close()
    reps = T.verify_stream(root / "tape" / "kalshi")
    assert reps and all(getattr(r, "ok", True) for r in reps)


def test_match_still_in_progress_is_incomplete_pending_and_never_in_the_primary_sample():
    k = TapeKit()
    base_tape(k)
    drive_to_trigger(k)
    k.adv(0.3)
    k.adv(5)
    k.poll(MS_ID, "live", "live")                                      # no FINISHED poll, no result: the match is not over
    r, _ = run_engine(k.close())
    assert r.match_row["disposition"] == "INCOMPLETE_PENDING" and r.match_row["complete"] is False
    assert r.match_row["provisional_disposition"].startswith("SIGNAL")
    assert r.signal_row["in_signal_primary"] is False and r.signal_row["complete"] is False


def test_match_with_no_events_for_24h_is_abandoned_not_pending():
    k = TapeKit()
    base_tape(k)
    drive_to_trigger(k)
    k.adv(5)
    k.poll(MS_ID, "live", "live")
    k.adv(25 * 3600)
    k.quiet(1)                                                         # unrelated market keeps the tape (and the horizon) moving
    r, _ = run_engine(k.close())
    assert r.match_row["complete"] is True and r.match_row["complete_reason"] == "ABANDONED_NO_EVENTS_24H"


def test_determined_lifecycle_event_without_status_ends_the_market():
    k = TapeKit()
    scenario_tape(k)                                                   # settles via status+result
    k2 = TapeKit()
    base_tape(k2)
    k2.bid(TA, 78, 1000); k2.bid(TA, 76, -1000); k2.ask(TA, 80, 1000); k2.ask(TA, 78, -1000)
    k2.adv(0.1)
    k2.bid(TA, 79, 600); k2.bid(TA, 78, -1000); k2.ask(TA, 81, 1000); k2.ask(TA, 80, -1000)
    k2.adv(0.6)
    k2.trade(TA, 80, 3000, "no")
    k2.adv(3)
    k2._frame({"type": "market_lifecycle_v2", "sid": 3, "msg": {"market_ticker": TA, "event_type": "determined", "result": "yes"}},
              sequenced=False)
    k2.adv(2)
    k2.poll(MS_ID, "closed", "finished")
    r, _ = run_engine(k2.close())
    assert r.signal_row["barrier_outcome"] == "SETTLED_WIN" and r.match_row["result_a"] == "yes"


def test_faults_after_the_match_is_over_do_not_count_as_gaps_of_that_match():
    k = TapeKit()
    scenario_tape(k)                                                   # complete winner ending with a FINISHED poll
    k.adv(30)
    k.quiet(5)
    k.seq += 1                                                         # a later sequence gap on the shared subscription
    k.bid(TB, 21, 5)
    k.adv(5)
    k.quiet(1)
    r, _ = run_engine(k.close())
    assert r.match_row["coverage_a"] == pytest.approx(1.0) and r.match_row["coverage_b"] == pytest.approx(1.0)
    flags = json.loads(r.signal_row["data_quality_flags"])
    assert "ORDERBOOK_GAP" not in flags and "STRUCT_PATH_GAP" not in flags
    assert r.signal_row["struct_label_trigger"] == "85_BEFORE_65"


def test_poller_running_long_before_the_collector_does_not_exclude_the_match():
    """The agent polled PRE for hours before the collector's first book snapshot: the match is still observed pre-match."""
    k = TapeKit()
    k.connect()
    for _ in range(5):
        k.poll(MS_ID, "not_started")
        k.adv(3600)                                                    # five hours of PRE polls with no book data at all
    k.poll(MS_ID, "not_started")
    k.adv(2)
    k.snapshot(TA, {76: 1000}, {78: 1000})
    k.snapshot(TB, {22: 1000}, {24: 1000})
    k.quiet(8)
    k.poll(MS_ID, "not_started")                                       # PRE confirmed again right after the first book
    k.quiet(60)
    k.poll(MS_ID, "started", "live")
    k.adv(1)
    k.bid(TA, 78, 1000); k.bid(TA, 76, -1000); k.ask(TA, 80, 1000); k.ask(TA, 78, -1000)   # in play: crosses 79
    k.adv(5)
    k.poll(MS_ID, "started", "live")
    k.adv(30)
    k.poll(MS_ID, "closed", "finished")
    r, _ = run_engine(k.close())
    assert r.match_row["observed_from_prematch"] is True
    assert r.signal_row["eligibility"] == "ELIGIBLE", r.signal_row["eligibility"]


def test_first_book_observation_with_a_stale_pre_poll_is_not_assumed_prematch():
    k = TapeKit()
    k.connect()
    k.poll(MS_ID, "not_started")
    k.adv(600)                                                         # the last PRE poll is 10 minutes older than the first book
    k.snapshot(TA, {76: 1000}, {78: 1000})
    k.snapshot(TB, {22: 1000}, {24: 1000})
    k.adv(5)
    k.poll(MS_ID, "closed", "finished")
    r, _ = run_engine(k.close())
    assert r.match_row["observed_from_prematch"] is False


def test_ok_reply_to_update_subscription_consumes_a_sequence_number_without_a_phantom_gap():
    """Collector >= the 2026-10-07 demo fix sequences `ok` replies (sid + seq). The replay must count them, or every add / delete /
    get_snapshot acknowledgement would look like a lost frame and blank every book on the shared subscription."""
    k = TapeKit()
    base_tape(k)
    drive_to_trigger(k)
    k._frame({"type": "ok", "msg": {"market_tickers": [TA]}})           # sequenced reply: consumes the next seq on the sid
    k.bid(TA, 79, 400)                                                  # the following delta carries seq + 1
    k.adv(1)
    k.poll(MS_ID, "closed", "finished")
    r, stats = run_engine(k.close())
    assert stats.get("seq_gap", 0) == 0 and stats.get("ws_ok", 0) == 1
    assert "BAD_SEQUENCE_NUMBER" not in json.loads(r.signal_row["data_quality_flags"])
    assert "ORDERBOOK_GAP" not in json.loads(r.signal_row["data_quality_flags"])


def test_a_match_with_no_book_data_yet_is_prospective_not_pre_study():
    k = TapeKit()
    k.connect()
    k.poll(MS_ID, "not_started")
    k.adv(5)
    k.poll(MS_ID, "not_started")
    k.quiet(5)
    r, _ = run_engine(k.close(), study_start_ns=1)
    assert r.match_row["disposition"] in ("INCOMPLETE_PENDING", "NO_BOOK_DATA") and r.match_row["sample"] == "PROSPECTIVE"
    r2, _ = run_engine(TapeKit_with_pre_study_book(), study_start_ns=10**19)
    assert r2.match_row["sample"] == "PRE_STUDY_EXPLORATORY"


def TapeKit_with_pre_study_book():
    k = TapeKit()
    base_tape(k)
    k.poll(MS_ID, "closed", "finished")
    return k.close()
