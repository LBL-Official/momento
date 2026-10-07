"""Derived candles, venue comparison and as-of lookup."""

from __future__ import annotations

from pathlib import Path

import pyarrow as pa
import pytest

from momento_archive import compact as C
from momento_archive import derive as D
from momento_archive import parquet_io as P
from momento_archive import replay as R
from momento_archive import tables as TB
from test_compact import GAME, build_game
from test_replay import A, B, WALL0, Tape, delta, snap, trade

S = 1_000_000_000
assert WALL0 % (60 * S) == 0          # minute aligned, so minute m starts at WALL0 + 60*m seconds
END0 = WALL0 // S                     # epoch seconds of minute 0 start


def at(t: Tape, sec: int):
    """Position the tape clock at WALL0 + sec seconds (the next record is stamped exactly there)."""
    t.wall = WALL0 + sec * S - 1
    t.mono = t.wall - WALL0 + 1
    t.step = 1


def scenario():
    t = Tape()
    at(t, 10)
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[("0.4000", "10.00")]))          # m0: 5000/6000
    at(t, 30)
    t.ws(delta(1, 2, A, "yes", "0.5100", "1.00"))                                     # m0: bid 5100
    at(t, 50)
    t.ws(trade(5, A, trade_id="a", yes_price=55, no_price=45, count=2, taker_side="yes"))
    at(t, 130)
    t.ws(delta(1, 3, A, "no", "0.4200", "1.00"))                                      # m2: ask 5800
    at(t, 150)
    t.ws(delta(1, 5, A, "yes", "0.5200", "1.00"))                                     # m2: seq 4 missing -> GAP
    at(t, 170)
    t.ws(snap(1, 6, A, yes=[("0.4900", "5.00")], no=[("0.4500", "5.00")]))            # m2: resync 4900/5500
    at(t, 250)
    t.ws(trade(5, A, trade_id="b", yes_price=53, no_price=47, count=1, taker_side="no"))   # m4: trade only
    return t


def candle_rows(res):
    c = D.candles_1m(res.tables["topbook"], res.tables["trades"])
    cols = ("period_end_ts", "yes_bid_open_e4", "yes_bid_high_e4", "yes_bid_low_e4", "yes_bid_close_e4",
            "yes_ask_open_e4", "yes_ask_high_e4", "yes_ask_low_e4", "yes_ask_close_e4", "price_open_e4",
            "price_high_e4", "price_low_e4", "price_close_e4", "volume_h", "n_trades", "n_events",
            "n_untrusted_events")
    return [tuple(r[k] for k in cols) for r in c.to_pylist()], c


def test_hand_verified_one_minute_candles_with_carry_in_carry_forward_and_fault():
    res = R.replay(scenario().items, [A])
    rows, c = candle_rows(res)
    e = lambda m: END0 + 60 * (m + 1)  # noqa: E731  (period_end_ts of minute m)
    assert rows == [
        # end_ts,  bid o h l c,          ask o h l c,          px o h l c,          vol n_tr n_ev n_unt
        (e(0), 5000, 5100, 5000, 5100, 6000, 6000, 6000, 6000, 5500, 5500, 5500, 5500, 200, 1, 2, 0),
        (e(1), 5100, 5100, 5100, 5100, 6000, 6000, 6000, 6000, None, None, None, None, 0, 0, 0, 0),    # carried
        (e(2), 5100, 5100, 4900, 4900, 6000, 6000, 5500, 5500, None, None, None, None, 0, 0, 3, 1),
        (e(3), 4900, 4900, 4900, 4900, 5500, 5500, 5500, 5500, None, None, None, None, 0, 0, 0, 0),    # carried
        (e(4), 4900, 4900, 4900, 4900, 5500, 5500, 5500, 5500, 5300, 5300, 5300, 5300, 100, 1, 0, 0),
    ]
    assert c.schema.equals(TB.schema_of("candles_1m"), check_metadata=False)
    assert set(c.column("ticker").to_pylist()) == {A}


def test_no_carry_forward_after_a_fault_until_a_new_trusted_state():
    t = Tape()
    at(t, 10)
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[("0.4000", "10.00")]))          # m0 trusted
    at(t, 70)
    t.ws(delta(1, 3, A, "yes", "0.5100", "1.00"))                                     # m1: GAP -> UNCERTAIN, rejected
    at(t, 400)
    t.ws(trade(5, A, trade_id="x", yes_price=50, no_price=50, count=3, taker_side="yes"))     # m6: only a trade
    res = R.replay(t.items, [A])
    rows, _ = candle_rows(res)
    e = lambda m: END0 + 60 * (m + 1)  # noqa: E731
    assert [r[0] for r in rows] == [e(0), e(1), e(6)]            # m2..m5: unknown book, no events -> no candle
    assert rows[1][1:9] == (5000, 5000, 5000, 5000, 6000, 6000, 6000, 6000)  # carry-in, then the fault row
    assert rows[1][-2:] == (1, 1)                                # n_events 1, n_untrusted 1
    assert rows[2] == (e(6), None, None, None, None, None, None, None, None, 5000, 5000, 5000, 5000, 300, 1, 0, 0)


def test_candle_trade_options_and_empty_sides():
    t = Tape()
    at(t, 5)
    t.ws(snap(1, 1, A, yes=[], no=[("0.4000", "1.00")]))                              # no bid, ask 6000
    at(t, 20)
    t.ws(trade(5, A, trade_id="1", yes_price=60, no_price=40, count=1, ts_ms=(WALL0 // 10**6) + 65_000))   # exchange time: m1
    res = R.replay(t.items, [A])
    wall_rows, _ = candle_rows(res)
    assert [(r[0] - END0, r[1], r[5], r[13]) for r in wall_rows] == [(60, None, 6000, 100)]
    src = D.candles_1m(res.tables["topbook"], res.tables["trades"], trade_time="src").to_pylist()
    assert [(r["period_end_ts"] - END0, r["volume_h"], r["yes_ask_close_e4"]) for r in src] == [(60, 0, 6000), (120, 100, 6000)]
    assert D.candles_1m(res.tables["topbook"], res.tables["trades"], trade_sources=("rest",)).num_rows == 1
    with pytest.raises(ValueError):
        D.candles_1m(res.tables["topbook"], res.tables["trades"], trade_time="x")


def test_candles_are_deterministic_and_content_hash_stable():
    res = R.replay(scenario().items, [A])
    a = D.candles_1m(res.tables["topbook"], res.tables["trades"])
    b = D.candles_1m(res.tables["topbook"], res.tables["trades"])
    assert P.content_hash(a) == P.content_hash(b)


# ------------------------------------------------------------------ comparison with venue candles


def venue_table(rows):
    """rows of dicts keyed by warehouse column names; missing keys are null."""
    names = ["ticker", "end_period_ts"] + [v for _, v in D.CANDLE_FIELDS]
    return pa.table({n: pa.array([r.get(n) for r in rows],
                                 type=pa.string() if n == "ticker" else pa.int64()) for n in names})


def test_candle_compare_reports_every_discrepancy_and_never_forces_equality():
    res = R.replay(scenario().items, [A])
    arch = D.candles_1m(res.tables["topbook"], res.tables["trades"])
    e = lambda m: END0 + 60 * (m + 1)  # noqa: E731
    base = {"ticker": A}
    venue = venue_table([
        # m0: identical to the archive except yes_bid_close (5000 vs 5100) -> DIFF delta +100
        {**base, "end_period_ts": e(0), "yes_bid_open_e4": 5000, "yes_bid_high_e4": 5100, "yes_bid_low_e4": 5000,
         "yes_bid_close_e4": 5000, "yes_ask_open_e4": 6000, "yes_ask_high_e4": 6000, "yes_ask_low_e4": 6000,
         "yes_ask_close_e4": 6000, "price_open_e4": 5500, "price_high_e4": 5500, "price_low_e4": 5500,
         "price_close_e4": 5500, "volume_hundredths": 200},
        # m1: archive carried the book; venue says no trades (NULL) - equal; bid reported as 0 = empty side
        {**base, "end_period_ts": e(1), "yes_bid_open_e4": 0, "yes_bid_high_e4": 0, "yes_bid_low_e4": 0,
         "yes_bid_close_e4": 0, "yes_ask_open_e4": 6000, "yes_ask_high_e4": 6000, "yes_ask_low_e4": 6000,
         "yes_ask_close_e4": 6000, "volume_hundredths": 0},
        # m2: venue has a trade the archive does not (VENUE_ONLY price fields) and a different ask low
        {**base, "end_period_ts": e(2), "yes_bid_open_e4": 5100, "yes_bid_high_e4": 5100, "yes_bid_low_e4": 4900,
         "yes_bid_close_e4": 4900, "yes_ask_open_e4": 6000, "yes_ask_high_e4": 6000, "yes_ask_low_e4": 5400,
         "yes_ask_close_e4": 5500, "price_open_e4": 5200, "volume_hundredths": 0},
        # m3: missing in the venue -> ARCHIVE_ONLY_MINUTE (and m4 as well)
        # a venue minute before the archive span (ignored) and one inside the span the archive lacks
        {**base, "end_period_ts": END0 - 600, "yes_ask_open_e4": 7000},
        {**base, "end_period_ts": e(9) , "yes_ask_open_e4": 7000},
    ])
    diff, s = D.candle_compare(arch, venue)
    rows = [(r["period_end_ts"] - END0, r["field"], r["kind"], r["archive_value"], r["venue_value"], r["delta"])
            for r in diff.to_pylist()]
    assert rows == [
        (60, "yes_bid_close_e4", "DIFF", 5100, 5000, 100),
        (120, "yes_bid_close_e4", "ARCHIVE_ONLY", 5100, None, None),     # venue 0 = empty side -> NULL
        (120, "yes_bid_high_e4", "ARCHIVE_ONLY", 5100, None, None),
        (120, "yes_bid_low_e4", "ARCHIVE_ONLY", 5100, None, None),
        (120, "yes_bid_open_e4", "ARCHIVE_ONLY", 5100, None, None),
        (180, "price_open_e4", "VENUE_ONLY", None, 5200, None),
        (180, "yes_ask_low_e4", "DIFF", 5500, 5400, 100),
        (240, "*", "ARCHIVE_ONLY_MINUTE", None, None, None),
        (300, "*", "ARCHIVE_ONLY_MINUTE", None, None, None),
    ]
    assert s["matched_minutes"] == 3 and s["archive_minutes"] == 5 and s["venue_minutes"] == 5
    assert s["archive_only_minutes"] == 2
    assert s["venue_only_minutes"] == 0 and s["venue_minutes_outside_span"] == 2   # both lie outside [m0, m4]
    assert s["venue_zero_bid_normalized"] == 4 and s["field_discrepancies"] == 7
    assert s["identical"] is False
    assert s["per_field"]["yes_bid_close_e4"] == {
        "compared": 3, "match": 1, "diff": 1, "archive_only": 1, "venue_only": 0, "max_abs_delta": 100,
        "sum_abs_delta": 100, "mean_abs_delta": 100.0}
    assert s["per_field"]["yes_ask_low_e4"]["diff"] == 1 and s["per_field"]["price_open_e4"]["venue_only"] == 1
    assert s["minutes_with_diff_in_untrusted_minutes"] == 1            # m2 holds the fault
    # without the empty-side convention the zeros are ordinary (different) values
    diff0, s0 = D.candle_compare(arch, venue, venue_zero_bid_is_empty=False)
    zeros = [r for r in diff0.to_pylist() if r["period_end_ts"] - END0 == 120]
    assert [(r["kind"], r["delta"]) for r in zeros] == [("DIFF", 5100)] * 4 and s0["venue_zero_bid_normalized"] == 0
    # venue minutes outside the archive span become findings when the restriction is off
    _, s1 = D.candle_compare(arch, venue, restrict_to_archive_span=False)
    assert s1["venue_only_minutes"] == 2 and s1["venue_minutes_outside_span"] == 0


def test_candle_compare_identical_inputs_and_inside_span_venue_minutes():
    res = R.replay(scenario().items, [A])
    arch = D.candles_1m(res.tables["topbook"], res.tables["trades"])
    venue = D.candles_1m(res.tables["topbook"], res.tables["trades"])
    venue = pa.table({"ticker": venue.column("ticker"), "end_period_ts": venue.column("period_end_ts"),
                      **{v: venue.column(a).cast(pa.int64()) for a, v in D.CANDLE_FIELDS}})
    diff, s = D.candle_compare(arch, venue)
    assert diff.num_rows == 0 and s["identical"] is True and s["field_discrepancies"] == 0
    # a venue minute inside the archive span that the archive lacks is reported
    extra = pa.concat_tables([venue, venue_table([{"ticker": A, "end_period_ts": END0 + 60 * 3 + 30}])])
    diff2, s2 = D.candle_compare(arch, extra)
    assert s2["venue_only_minutes"] == 1 and diff2.to_pylist()[0]["kind"] == "VENUE_ONLY_MINUTE"
    with pytest.raises(ValueError):
        D.candle_compare(arch, pa.table({"ticker": ["x"], "end_period_ts": [1], "yes_bid_open_e4": pa.array([1.5])}))


REAL_VENUE = Path("/Users/user/Desktop/Momento/Backtesting Suite/Data/NBA/2026-2027/warehouse/normalized/nba/candles_1m")


@pytest.mark.skipif(not REAL_VENUE.exists(), reason="repo warehouse not present")
def test_real_warehouse_schema_is_readable_read_only():
    files = sorted(REAL_VENUE.glob("**/*.parquet"))
    tk = files[0].stem
    v = D.read_venue_candles(REAL_VENUE, [tk])
    assert v.num_rows > 0 and "end_period_ts" in v.column_names
    arch = TB.empty_table("candles_1m")
    diff, s = D.candle_compare(arch, v)
    assert s["archive_minutes"] == 0 and s["venue_minutes"] == v.num_rows       # nothing to compare to, no crash


# ------------------------------------------------------------------ as-of


def test_topbook_asof_never_interpolates_and_reports_age():
    res = R.replay(scenario().items, [A])
    tb = res.tables["topbook"]
    assert D.topbook_asof(tb, A, WALL0 + 5 * S) == (None, None)                    # before the first row
    row, age = D.topbook_asof(tb, A, WALL0 + 10 * S)
    assert (row["best_bid_e4"], row["best_ask_e4"], age) == (5000, 6000, 0)
    row, age = D.topbook_asof(tb, A, WALL0 + 29 * S)
    assert (row["best_bid_e4"], age) == (5000, 19 * S)                              # still the snapshot state
    row, age = D.topbook_asof(tb, A, WALL0 + 30 * S)
    assert (row["best_bid_e4"], age) == (5100, 0)
    row, age = D.topbook_asof(tb, A, WALL0 + 155 * S)                               # after the gap, before the resync
    assert row["trust"] == "UNCERTAIN" and (row["best_bid_e4"], row["best_ask_e4"]) == (5100, 5800)
    assert age == 5 * S
    row, _ = D.topbook_asof(tb, A, WALL0 + 10_000 * S)
    assert row["trust"] == "TRUSTED" and row["best_bid_e4"] == 4900
    assert D.topbook_asof(tb, B, WALL0 + 100 * S) == (None, None)
    idx = D.TopBookIndex(tb)
    assert idx.asof(A, WALL0 + 30 * S)[0]["best_bid_e4"] == 5100


def test_topbook_asof_uses_receive_order_when_the_wall_clock_steps_backwards():
    t = Tape()
    at(t, 100)
    t.ws(snap(1, 1, A, yes=[("0.5000", "1.00")], no=[]))
    at(t, 200)
    t.ws(delta(1, 2, A, "yes", "0.5100", "1.00"))
    at(t, 150)                                       # wall steps back 50 s
    t.ws(delta(1, 3, A, "yes", "0.5200", "1.00"))
    res = R.replay(t.items, [A])
    tb = res.tables["topbook"]
    # receive order wins: the 200 s row precedes the stepped-back 150 s row, so at 160 s only the first row is known
    assert D.topbook_asof(tb, A, WALL0 + 160 * S)[0]["best_bid_e4"] == 5000
    row, age = D.topbook_asof(tb, A, WALL0 + 200 * S)
    assert row["best_bid_e4"] == 5200 and age == 50 * S      # age is measured from the row's own wall time


# ------------------------------------------------------------------ per-game derivation


def test_derive_game_writes_idempotent_outputs(tmp_path):
    build_game(tmp_path)
    C.compact_game(tmp_path, GAME)
    info = D.derive_game(tmp_path, GAME)
    dd = D.derived_dir(tmp_path, GAME)
    assert (dd / "candles_1m.parquet").exists() and (dd / "_derive.json").exists()
    cj = C.read_compact_json(tmp_path, GAME)
    assert info["replay_hash"] == cj["replay_hash"] and info["derive_version"] == D.DERIVE_VERSION
    v = P.verify_parquet(dd / "candles_1m.parquet", "candles_1m", expected_content_hash=info["files"]["candles_1m"]["content_hash"])
    assert v.ok
    first = (dd / "candles_1m.parquet").read_bytes()
    info2 = D.derive_game(tmp_path, GAME)
    assert (dd / "candles_1m.parquet").read_bytes() == first
    assert info2["files"]["candles_1m"]["content_hash"] == info["files"]["candles_1m"]["content_hash"]
    # with a venue table the diff and summary are written
    arch = P.read_parquet(dd / "candles_1m.parquet")
    venue = pa.table({"ticker": arch.column("ticker"), "end_period_ts": arch.column("period_end_ts"),
                      **{v_: arch.column(a).cast(pa.int64()) for a, v_ in D.CANDLE_FIELDS}})
    info3 = D.derive_game(tmp_path, GAME, venue_candles=venue)
    assert info3["candle_compare"]["identical"] is True and (dd / "candle_compare.json").exists()
    assert not (dd / "candle_diff.parquet").exists()
    assert D.read_derive_json(tmp_path, GAME)["derive_version"] == D.DERIVE_VERSION
    with pytest.raises(FileNotFoundError):
        D.derive_game(tmp_path, {**GAME, "game_key": "KXNBAGAME-26OCT06NOPE"})
