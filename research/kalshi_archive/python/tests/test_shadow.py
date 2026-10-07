"""Shadow first-touch detector (momento_archive/shadow.py): definitions, latch, gating, lanes, certainty.

Also hosts the synthetic-scenario helpers shared with ``test_virtual_maker.py`` and ``test_shadow_fees.py``
(``Sc``, ``st``, ``states_between``, ``GAME``): scenarios are written second by second on a synthetic tape and
replayed with the canonical replay, so every expected value below is derived by hand from the frames.
"""

from __future__ import annotations

import json

import pytest

from momento_archive import compact as C
from momento_archive import parquet_io as P
from momento_archive import replay as R
from momento_archive import shadow as S
from momento_archive import shadow_tables as ST
from momento_archive import tables as TB
from momento_archive.espn import StateRow
from test_replay import A, B, INC1, WALL0, Tape, delta, snap, trade

NS = 1_000_000_000


def at(sec: float) -> int:
    return WALL0 + int(round(sec * NS))


GAME = {"game_key": "KXNBAGAME-26OCT06MIATOR", "sport": "NBA", "schedule_date": "2026-10-06", "tickers": [A, B],
        "kalshi_event": "KXNBAGAME-26OCT06MIATOR", "scheduled_start_utc": C.utc_iso_ns(at(5)),
        "espn_game_id": "401800000"}
NCAAB = {**GAME, "sport": "NCAAB", "game_key": "KXNCAAMBGAME-26OCT06AAABBB", "kalshi_event": "KXNCAAMBGAME-26OCT06AAABBB"}

_NAMES = {"pre": "STATUS_SCHEDULED", "in": "STATUS_IN_PROGRESS", "post": "STATUS_FINAL"}


def st(sec: float, state: str = "in", period: int | None = 2, clock: float | None = 600.0, name: str | None = None,
       completed: bool | None = None, home: int = 50, away: int = 48) -> StateRow:
    return StateRow(espn_game_id="401800000", status_state=state, status_name=name or _NAMES[state],
                    completed=(state == "post") if completed is None else completed, period=period, clock_s=clock,
                    home_score=home, away_score=away, recv_wall_ns=at(sec))


def states_between(t0: float, t1: float, step: float = 5.0, **kw) -> list[StateRow]:
    out, t = [], t0
    while t <= t1 + 1e-9:
        out.append(st(t, **kw))
        t += step
    return out


class Sc:
    """Second-by-second synthetic tape of one game (tickers A and B). Seq numbers are tracked per
    (connection, sid); ``sec`` is seconds after ``WALL0`` and must not go backwards."""

    def __init__(self, sid: int = 1):
        self.t = Tape(step=1_000_000)
        self.sid, self.conn, self.seq = sid, 1, {}
        self.has_trade = False

    def _dt(self, sec: float) -> int:
        dt = at(sec) - self.t.wall
        assert dt >= 0, f"time goes backwards at {sec}"
        return dt

    def _next(self, sid: int) -> int:
        k = (self.conn, sid)
        self.seq[k] = self.seq.get(k, 0) + 1
        return self.seq[k]

    def snapshot(self, ticker, yes, no, sec, sid=None):
        sid = sid or self.sid
        self.t.ws(snap(sid, self._next(sid), ticker, yes=yes, no=no), dt=self._dt(sec), conn=self.conn)

    def delta(self, ticker, side, price, qty, sec, sid=None):
        sid = sid or self.sid
        self.t.ws(delta(sid, self._next(sid), ticker, side, price, qty), dt=self._dt(sec), conn=self.conn)

    def trade(self, ticker, yes_cents, count, taker, sec, tid=None, **kw):
        """A WS trade frame on its own sid (never sequenced). ``count`` may be fractional ("1.50")."""
        self.has_trade = True
        msg = {"trade_id": tid or f"t{self.t.wall}", "yes_price_dollars": f"{yes_cents / 100:.4f}",
               "no_price_dollars": f"{(100 - yes_cents) / 100:.4f}", "count_fp": f"{count:.2f}"}
        if taker is not None:
            msg["taker_side"] = taker
        msg.update(kw)
        self.t.ws(trade(9, ticker, **msg), dt=self._dt(sec), conn=self.conn)

    def raw_trade(self, ticker, sec, **msg):
        self.t.ws(trade(9, ticker, **msg), dt=self._dt(sec), conn=self.conn)

    def lifecycle(self, ticker, event_type, result, sec):
        self.t.ws({"type": "market_lifecycle_v2", "sid": 4, "msg": {
            "market_ticker": ticker, "event_type": event_type, "result": result}}, dt=self._dt(sec), conn=self.conn)

    def disconnect(self, sec):
        self.t.ctl("disconnect", dt=self._dt(sec), conn=self.conn)

    def reconnect(self, sec, sid=7):
        self.conn += 1
        self.sid = sid
        self.t.ctl("connect", dt=self._dt(sec), conn=self.conn)

    def quality(self, ev, sec, **fields):
        self.t.wall += self._dt(sec)
        self.t.mono += 0
        return self.t.quality(ev, **fields)

    def tables(self) -> dict:
        return R.replay(self.t.items, [A, B]).tables


def prelude(sc: Sc, t0: float = 0.0) -> None:
    """A: bid 75 (5.00) / ask 82 (best NO bid 0.18, 9.00). B: bid 17 (5.00) / ask 25 (NO 0.75, 5.00)."""
    sc.snapshot(A, [("0.7500", "5.00")], [("0.1800", "9.00")], t0)
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], t0 + 0.001)


def touch_rows(t, **kw) -> list[dict]:
    rows = t.to_pylist() if hasattr(t, "to_pylist") else t
    return [r for r in rows if all(r[k] == v for k, v in kw.items())]


def one(t, **kw) -> dict:
    rows = touch_rows(t, **kw)
    assert len(rows) == 1, (kw, len(rows))
    return rows[0]


def detect(sc: Sc, states, game=GAME, thresholds=S.THRESHOLDS):
    return S.detect_first_touches(sc.tables(), game, states, thresholds)


# ------------------------------------------------------------------ lanes


@pytest.mark.parametrize("sport,period,clock,lane", [
    # NBA Q2: period 2 with 0 < clock <= 720
    ("NBA", 2, 720.0, S.LANE_NBA_Q2), ("NBA", 2, 720.001, S.LANE_OUTSIDE), ("NBA", 2, 0.001, S.LANE_NBA_Q2),
    ("NBA", 2, 0.0, S.LANE_OUTSIDE), ("NBA", 2, 360.0, S.LANE_NBA_Q2),
    # NBA Q3: period 3 with clock <= 720 (0 included)
    ("NBA", 3, 720.0, S.LANE_NBA_Q3), ("NBA", 3, 0.0, S.LANE_NBA_Q3), ("NBA", 3, 720.5, S.LANE_OUTSIDE),
    ("NBA", 1, 300.0, S.LANE_OUTSIDE), ("NBA", 4, 300.0, S.LANE_OUTSIDE), ("NBA", 5, 100.0, S.LANE_OUTSIDE),
    # NCAAB H1 second ten: period 1 with 0 < clock <= 600; H2 first ten: period 2 with 600 <= clock <= 1200
    ("NCAAB", 1, 600.0, S.LANE_NCAAB_H1), ("NCAAB", 1, 600.001, S.LANE_OUTSIDE), ("NCAAB", 1, 0.0, S.LANE_OUTSIDE),
    ("NCAAB", 1, 0.001, S.LANE_NCAAB_H1), ("NCAAB", 2, 1200.0, S.LANE_NCAAB_H2),
    ("NCAAB", 2, 1200.001, S.LANE_OUTSIDE), ("NCAAB", 2, 600.0, S.LANE_NCAAB_H2),
    ("NCAAB", 2, 599.999, S.LANE_OUTSIDE), ("NCAAB", 3, 300.0, S.LANE_OUTSIDE),
])
def test_lane_table_including_boundaries(sport, period, clock, lane):
    assert S.lane_for(sport, period, round(clock * 1000)) == lane


def test_unknown_clock_or_sport_is_labelled_not_forced_into_a_lane():
    assert S.lane_for("NBA", None, 1000) == S.LANE_UNKNOWN_CLOCK
    assert S.lane_for("NBA", 2, None) == S.LANE_UNKNOWN_CLOCK
    assert S.lane_for("WNBA", 2, 1000) == S.LANE_UNKNOWN_SPORT


# ------------------------------------------------------------------ definitions


def _in_game_states(t0=10, t1=200, **kw):
    return [st(2, "pre", 0, None)] + states_between(t0, t1, **kw)


def test_bid_and_mid_definitions_differ_and_units_are_pinned():
    sc = Sc()
    sc.snapshot(A, [("0.7900", "4.00")], [("0.1900", "6.00")], 0.0)          # bid 79 / ask 81: mid2 = 16000 (mid 80)
    sc.snapshot(B, [("0.1800", "5.00")], [("0.7900", "5.00")], 0.001)
    ft = detect(sc, _in_game_states(), thresholds=(79, 80, 81))
    rows = {(r["threshold"], r["definition"]): r for r in ft.to_pylist()}
    assert sorted(rows) == [(79, "BID_GE_T"), (79, "MID_GE_T"), (80, "MID_GE_T")]
    # bid 79 never reaches 80, but mid2 = 16000 >= 2 * 80 * 100; mid 80 does not reach 81 (16000 < 16200)
    r = rows[(80, "MID_GE_T")]
    assert (r["best_bid_e4"], r["best_ask_e4"], r["mid2_e4"], r["spread_e4"]) == (7900, 8100, 16000, 200)
    assert rows[(79, "BID_GE_T")]["best_bid_e4"] == 7900


def test_either_contract_can_trigger_and_the_row_names_it():
    sc = Sc()
    prelude(sc)
    sc.delta(B, "yes", "0.8000", "2.00", 40)                                  # B (the other contract) bids 80
    ft = detect(sc, _in_game_states(), thresholds=(80,))
    r = one(ft, definition="BID_GE_T")
    assert r["ticker"] == B and r["best_bid_e4"] == 8000 and r["bid_qty_h"] == 200 and r["wall_ns"] == at(40)
    assert touch_rows(ft, ticker=A) == []


def test_first_touch_latch_is_per_threshold_and_second_crossing_is_ignored():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 30)         # bid 80: BID 77..80 latch here
    sc.delta(A, "yes", "0.8000", "-2.00", 40)        # back to 75
    sc.delta(A, "yes", "0.8000", "2.00", 50)         # second crossing of 80: ignored
    sc.delta(A, "yes", "0.8200", "1.00", 60)         # bid 82: BID 81 and 82 (82 is not tracked) -> 81 latches
    ft = detect(sc, _in_game_states(), thresholds=(79, 80, 81, 83))
    bids = {r["threshold"]: r["wall_ns"] for r in touch_rows(ft, definition="BID_GE_T", consumed_latch=True)}
    assert bids == {79: at(30), 80: at(30), 81: at(60)}                       # 83 never reached; 80 stays at t=30
    assert len(touch_rows(ft, definition="BID_GE_T")) == 3


def test_touch_outside_every_lane_consumes_the_latch():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 30)         # touch while ESPN says period 1 (NBA Q1: no lane)
    sc.delta(A, "yes", "0.8000", "-2.00", 40)
    sc.delta(A, "yes", "0.8000", "2.00", 80)         # crosses again in Q2 (a lane): the latch is gone
    states = [st(2, "pre", 0, None)] + states_between(10, 60, period=1, clock=300.0) + states_between(65, 120, period=2, clock=600.0)
    ft = detect(sc, states, thresholds=(80,))
    r = one(ft, definition="BID_GE_T")
    assert r["wall_ns"] == at(30) and r["lane"] == S.LANE_OUTSIDE and r["in_lane"] is False
    assert r["period"] == 1 and r["clock_ms"] == 300_000 and r["consumed_latch"] is True


def test_lane_fields_scores_state_age_and_clock_at_touch():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 32.5)
    states = [st(2, "pre", 0, None), st(10, home=40, away=44, period=3, clock=720.0),
              st(30, home=51, away=47, period=3, clock=655.5)]
    ft = detect(sc, states, thresholds=(80,))
    r = one(ft, definition="BID_GE_T")
    assert (r["lane"], r["in_lane"], r["period"], r["clock_ms"]) == (S.LANE_NBA_Q3, True, 3, 655_500)
    assert (r["home_score"], r["away_score"]) == (51, 47)                       # the state in force, not a later one
    assert r["sports_state_age_ms"] == 2500 and r["sports_state_recv_wall_ns"] == at(30)
    assert (r["espn_status_state"], r["espn_status_name"]) == ("in", "STATUS_IN_PROGRESS")


def test_ncaab_game_uses_halves():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 30)
    ft = detect(sc, [st(2, "pre", 0, None)] + states_between(10, 60, period=2, clock=900.0), NCAAB, (80,))
    assert one(ft, definition="BID_GE_T")["lane"] == S.LANE_NCAAB_H2
    ft1 = detect(sc, [st(2, "pre", 0, None)] + states_between(10, 60, period=1, clock=300.0), NCAAB, (80,))
    assert one(ft1, definition="BID_GE_T")["lane"] == S.LANE_NCAAB_H1


# ------------------------------------------------------------------ gating


def test_pregame_touch_is_ignored_and_the_in_game_carry_in_latches_at_tip_off():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 30)         # bid 80 while ESPN still says pre
    sc.delta(A, "yes", "0.7900", "1.00", 52)         # unrelated book change after tip-off (bid stays 80)
    states = [st(2, "pre", 0, None)] + states_between(10, 45, 5, state="pre", period=0, clock=None) + \
        states_between(50, 120, 5, period=2, clock=700.0)
    ft = detect(sc, states, thresholds=(80,))
    r = one(ft, definition="BID_GE_T")
    # the pre-game observation at t=30 is not reported, the book state in force at tip-off (t=50) is the touch
    assert r["obs_kind"] == S.OBS_STATE and r["wall_ns"] == at(50) and r["touch_rec_idx"] == 2
    assert r["book_wall_ns"] == at(30) and r["lane"] == S.LANE_NBA_Q2
    assert r["ingame_start_wall_ns"] == at(50)
    assert touch_rows(ft, row_kind=S.ROW_UNVERIFIED) == []


def test_halftime_and_post_game_observations_never_count():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 130)        # bid 80 during halftime (status 'in' but not play)
    sc.delta(A, "yes", "0.8000", "-2.00", 200)       # drops back after the game ended; nothing counts
    sc.delta(A, "yes", "0.8300", "2.00", 210)        # bid 83 after the final
    states = (states_between(10, 120, 5, period=2, clock=300.0)
              + states_between(125, 150, 5, period=2, clock=0.0, name="STATUS_HALFTIME")
              + states_between(155, 190, 5, period=3, clock=720.0)
              + states_between(195, 260, 5, state="post", period=4, clock=0.0))
    ft = detect(sc, [st(2, "pre", 0, None)] + states, thresholds=(80, 83))
    r = one(ft, definition="BID_GE_T", threshold=80)
    # the halftime touch at 130 is ignored; the first counting observation is the third-quarter start at t=155
    assert r["wall_ns"] == at(155) and r["obs_kind"] == S.OBS_STATE and r["lane"] == S.LANE_NBA_Q3
    assert touch_rows(ft, threshold=83) == []                                    # t=210 is after the final


def test_stale_state_is_recorded_unverified_and_does_not_latch():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 100)        # ESPN last spoke at t=20: 80 s old > 60 s
    states = [st(2, "pre", 0, None)] + states_between(10, 20, 5) + states_between(130, 160, 5, clock=500.0)
    ft = detect(sc, states, thresholds=(80,))
    cand = one(ft, definition="BID_GE_T", row_kind=S.ROW_UNVERIFIED)
    assert cand["state_verified"] is False and cand["consumed_latch"] is False and cand["lane"] is None
    assert cand["wall_ns"] == at(100) and cand["sports_state_age_ms"] == 80_000
    assert cand["first_touch_certainty"] == S.UNC_STATE
    # ESPN returns at t=130: the state in force then (age 0) verifies the book state: that is the latch
    touch = one(ft, definition="BID_GE_T", row_kind=S.ROW_FIRST_TOUCH)
    assert touch["wall_ns"] == at(130) and touch["obs_kind"] == S.OBS_STATE and touch["state_verified"] is True
    assert touch["first_touch_certainty"] == S.UNC_STATE and touch["cert_earlier_unverified"] is True


def test_no_espn_state_at_all_is_unverified_unless_before_the_scheduled_start():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 3)          # before the scheduled start (t=5): provably pre-game
    sc.delta(A, "yes", "0.8100", "1.00", 30)         # after it, with no ESPN state ever received
    ft = detect(sc, [], thresholds=(80, 81))
    assert [(r["threshold"], r["wall_ns"], r["row_kind"]) for r in ft.to_pylist()
            if r["definition"] == "BID_GE_T"] == [(80, at(30), S.ROW_UNVERIFIED), (81, at(30), S.ROW_UNVERIFIED)]
    assert all(r["consumed_latch"] is False for r in ft.to_pylist())


def test_uncertain_book_states_are_not_observations():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 30)                         # bid 80 while pre-game: not counted
    sc.disconnect(40)                                                # UNCERTAIN row carries bid 80 (last known)
    states = [st(2, "pre", 0, None)] + states_between(10, 45, 5, state="pre", period=0, clock=None) + \
        states_between(50, 120, 5, period=2, clock=700.0)
    sc.reconnect(55)
    sc.snapshot(A, [("0.8000", "2.00")], [("0.1800", "9.00")], 60)  # a TRUSTED bid-80 state again at t=60
    ft = detect(sc, states, thresholds=(80,))
    r = one(ft, definition="BID_GE_T")
    # at tip-off (t=50) the state in force is UNCERTAIN: no observation; the resnapshot at t=60 is the touch
    assert r["wall_ns"] == at(60) and r["obs_kind"] == S.OBS_BOOK and r["trust"] == "TRUSTED"


def test_touch_at_tip_off_when_the_market_already_trades_above_t():
    sc = Sc()
    sc.snapshot(A, [("0.8400", "3.00")], [("0.1400", "9.00")], 0.0)  # heavy favourite: bid 84 / ask 86 pre-game
    sc.snapshot(B, [("0.1300", "5.00")], [("0.8400", "5.00")], 0.001)
    sc.delta(B, "yes", "0.1200", "1.00", 70)                          # some later activity
    states = [st(2, "pre", 0, None)] + states_between(10, 40, 5, state="pre", period=0, clock=None) + \
        states_between(45, 100, 5, period=1, clock=700.0)
    ft = detect(sc, states, thresholds=(77, 83))
    for T_ in (77, 83):
        r = one(ft, definition="BID_GE_T", threshold=T_)
        assert r["wall_ns"] == at(45) and r["obs_kind"] == S.OBS_STATE and r["lane"] == S.LANE_OUTSIDE   # period 1
    assert one(ft, definition="MID_GE_T", threshold=83)["mid2_e4"] == 17000


# ------------------------------------------------------------------ first_touch_certainty


def _cert(ft, T_=80, d="BID_GE_T"):
    return one(ft, threshold=T_, definition=d, row_kind=S.ROW_FIRST_TOUCH)["first_touch_certainty"]


def test_certainty_certain_with_clean_continuous_coverage_and_through_a_matching_resnapshot():
    sc = Sc()
    prelude(sc)
    sc.snapshot(A, [("0.7500", "5.00")], [("0.1800", "9.00")], 26)      # same book again: a clean RESYNC, no gap
    sc.delta(A, "yes", "0.8000", "2.00", 30)
    ft = detect(sc, _in_game_states(), thresholds=(80,))
    r = one(ft, definition="BID_GE_T")
    assert r["first_touch_certainty"] == S.CERTAIN
    assert (r["cert_no_pregame_book"], r["cert_gap_before_touch"], r["cert_earlier_unverified"]) == (False, False, False)
    # generations: SUBSCRIBE then RESYNC (a clean NEW_SNAPSHOT end); the proven chain still joins
    g = [(x["gen"], x["start_reason"], x["end_reason"]) for x in sc.tables()["book_generations"].to_pylist()
         if x["ticker"] == A]
    assert g == [(1, "SUBSCRIBE", "NEW_SNAPSHOT"), (2, "RESYNC", "END_OF_DATA")]


def test_certainty_gap_before_touch():
    sc = Sc()
    prelude(sc)
    sc.disconnect(25)                                  # connection lost after tip-off ...
    sc.reconnect(27)
    sc.snapshot(A, [("0.8000", "2.00")], [("0.1800", "9.00")], 28)      # ... and the first look afterwards shows 80
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 28.001)
    ft = detect(sc, _in_game_states(), thresholds=(80,))
    r = one(ft, definition="BID_GE_T")
    assert r["wall_ns"] == at(28) and r["first_touch_certainty"] == S.UNC_GAP and r["cert_gap_before_touch"] is True
    assert r["cert_no_pregame_book"] is False


def test_certainty_no_pregame_book():
    sc = Sc()
    sc.snapshot(A, [("0.8000", "2.00")], [("0.1800", "9.00")], 30)      # the book is first seen mid-game
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 30.001)
    ft = detect(sc, _in_game_states(), thresholds=(80,))
    r = one(ft, definition="BID_GE_T")
    assert r["first_touch_certainty"] == S.UNC_NO_PREGAME and r["cert_no_pregame_book"] is True


def test_certainty_needs_both_contracts_a_gap_in_the_other_market_counts():
    sc = Sc()
    prelude(sc)
    sc.quality("MARKET_QUARANTINE", 25, ticker=B)                        # only B's book is quarantined ...
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 27)        # ... and resnapshotted: B could have touched meanwhile
    sc.delta(A, "yes", "0.8000", "2.00", 30)                             # A (clean throughout) touches 80
    ft = detect(sc, _in_game_states(), thresholds=(80,))
    r = one(ft, definition="BID_GE_T")
    assert r["ticker"] == A and r["first_touch_certainty"] == S.UNC_GAP and r["cert_gap_before_touch"] is True
    gens = [(g["ticker"], g["gen"], g["end_reason"]) for g in sc.tables()["book_generations"].to_pylist()]
    assert (B, 1, "CORRUPTION") in gens and (A, 1, "END_OF_DATA") in gens


def test_certainty_gap_that_spans_tip_off_is_a_gap_not_a_missing_book():
    sc = Sc()
    prelude(sc)
    sc.disconnect(15)                                  # connection lost before tip-off (t=20) ...
    sc.reconnect(40)
    sc.snapshot(A, [("0.8000", "2.00")], [("0.1800", "9.00")], 41)
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 41.001)
    ft = detect(sc, [st(2, "pre", 0, None)] + states_between(20, 100, 5), thresholds=(80,))
    r = one(ft, definition="BID_GE_T")
    assert r["first_touch_certainty"] == S.UNC_GAP and r["cert_no_pregame_book"] is False


def test_certainty_state_unverified_beats_nothing_but_loses_to_book_problems():
    sc = Sc()
    sc.snapshot(A, [("0.8000", "2.00")], [("0.1800", "9.00")], 100)     # no pregame book AND a stale-state spell
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 100.001)
    states = [st(2, "pre", 0, None)] + states_between(10, 20, 5) + states_between(130, 160, 5)
    ft = detect(sc, states, thresholds=(80,))
    assert _cert(ft) == S.UNC_NO_PREGAME                                         # the book problem is reported first
    assert one(ft, row_kind=S.ROW_FIRST_TOUCH, definition="BID_GE_T")["cert_earlier_unverified"] is True


# ------------------------------------------------------------------ content, determinism, schema


def test_row_fields_depth_spread_and_context_are_the_replayed_values():
    sc = Sc()
    sc.snapshot(A, [("0.7900", "1.00"), ("0.7800", "2.00"), ("0.7700", "3.00"), ("0.7600", "4.00"),
                    ("0.7500", "5.00")], [("0.1900", "1.50"), ("0.1800", "2.50")], 0.0)
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 0.001)
    sc.trade(A, 78, 1.25, "no", 25, tid="last")
    sc.delta(A, "yes", "0.8000", "2.00", 30)
    ft = detect(sc, _in_game_states(), thresholds=(80,))
    r = one(ft, definition="BID_GE_T")
    assert r["ticker"] == A and r["game_key"] == GAME["game_key"]
    assert (r["best_bid_e4"], r["bid_qty_h"], r["best_ask_e4"], r["ask_qty_h"], r["spread_e4"]) == (8000, 200, 8100, 150, 100)
    assert (r["depth_bid_3_qty_h"], r["depth_bid_5_qty_h"]) == (200 + 100 + 200, 200 + 100 + 200 + 300 + 400)
    assert (r["depth_ask_3_qty_h"], r["depth_ask_5_qty_h"]) == (400, 400)
    assert (r["last_trade_price_e4"], r["last_trade_age_ms"]) == (7800, 5000)
    assert r["touch_on_ask_side"] is False and r["gen"] == 1 and r["conn_gen"] == 1 and r["trust"] == "TRUSTED"
    assert r["incarnation"] == INC1.hex() and r["touch_rec_idx"] == 3


def test_touch_on_ask_side_flags_a_mid_touch_caused_by_the_ask():
    sc = Sc()
    sc.snapshot(A, [("0.7900", "4.00")], [("0.2000", "9.00"), ("0.1900", "2.00")], 0.0)     # bid 79 / ask 80
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 0.001)
    sc.delta(A, "no", "0.2000", "-9.00", 30)                             # best NO bid 0.19: ask 81, mid2 16000
    ft = detect(sc, _in_game_states(), thresholds=(80,))
    r = one(ft, definition="MID_GE_T")
    assert r["touch_on_ask_side"] is True and r["best_ask_e4"] == 8100 and r["best_bid_e4"] == 7900


def test_detection_is_deterministic_and_matches_the_declared_schema():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 30)
    states = _in_game_states()
    a = S.detect_first_touches(sc.tables(), GAME, states)
    b = S.detect_first_touches(sc.tables(), GAME, states)
    assert a.equals(b) and P.content_hash(a) == P.content_hash(b)
    assert a.schema.equals(TB.schema_of("first_touch_events"), check_metadata=False)
    keys = [tuple(r[k] for k in TB.TABLES["first_touch_events"].sort_key) for r in a.to_pylist()]
    assert keys == sorted(keys) and len(set(keys)) == len(keys)


def test_empty_inputs_give_an_empty_typed_table():
    ft = S.detect_first_touches({}, GAME, [])
    assert ft.num_rows == 0 and ft.schema.equals(TB.schema_of("first_touch_events"), check_metadata=False)
    sc = Sc()
    prelude(sc)
    ft = S.detect_first_touches(sc.tables(), GAME, _in_game_states())
    # bid 75 / ask 82 never reaches a 77 bid; its mid (78.5) does reach the 77 and 78 mid definitions
    assert [(r["threshold"], r["definition"]) for r in ft.to_pylist()] == [(77, "MID_GE_T"), (78, "MID_GE_T")]


def test_shadow_tables_are_registered_and_write_through_parquet_io(tmp_path):
    for name in ST.SHADOW_TABLE_NAMES:
        assert name in TB.TABLES and TB.TABLES[name] is not None
        p = tmp_path / f"{name}.parquet"
        info = P.write_parquet(p, TB.empty_table(name), name)
        assert info["rows"] == 0 and P.verify_parquet(p, name).ok
    assert "first_touch_events" not in TB.REPLAY_TABLE_NAMES
    assert ST.SHADOW_ALGO_VERSION.startswith("shadow-v")


def test_sports_state_age_stays_integer_and_clock_ms_is_rounded_not_floored():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 30)
    ft = detect(sc, [st(2, "pre", 0, None), st(20, period=2, clock=12.3456)], thresholds=(80,))
    assert one(ft, definition="BID_GE_T")["clock_ms"] == 12346
    assert json.dumps(ft.to_pylist()[0], default=str)                 # no floats leak into the rows
    assert all(not isinstance(v, float) for v in ft.to_pylist()[0].values())


# ------------------------------------------------------------------ latency counterfactuals


def _lat_scenario() -> Sc:
    sc = Sc()
    sc.snapshot(A, [("0.7500", "5.00")], [("0.1800", "9.00"), ("0.1700", "5.00")], 0.0)     # bid 75 / ask 82
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 0.001)
    sc.delta(A, "yes", "0.8000", "2.00", 30)                       # the BID 80 touch: bid 80 / ask 82
    sc.delta(A, "no", "0.1800", "-9.00", 30.02)                    # ask moves to 83 20 ms later
    sc.delta(A, "yes", "0.8100", "1.00", 30.3)                     # bid 81 / ask 83 at 300 ms
    sc.disconnect(30.8)                                            # the book becomes UNCERTAIN at 800 ms
    sc.reconnect(35)
    return sc


def test_latency_counterfactuals_use_the_last_known_state_without_interpolation():
    sc = _lat_scenario()
    tabs = sc.tables()
    ft = S.detect_first_touches(tabs, GAME, _in_game_states(), (80,))
    lat = S.latency_counterfactuals(tabs, ft)
    rows = [r for r in lat.to_pylist() if r["definition"] == "BID_GE_T"]
    assert [r["latency_ms"] for r in rows] == [0, 10, 25, 50, 100, 250, 500, 1000]
    assert all(r["state_label"] == "LAST_KNOWN_STATE" and r["ticker"] == A and r["threshold"] == 80 for r in rows)
    cols = ("latency_ms", "state_age_ms", "best_bid_e4", "best_ask_e4", "entry_ask_e4", "maker_price_e4", "ask_delta_e4",
            "bid_delta_e4", "state_trust", "ask_le_threshold")
    got = [tuple(r[c] for c in cols) for r in rows]
    T_, U_ = "TRUSTED", "UNCERTAIN"
    assert got == [
        (0, 0, 8000, 8200, 8200, 8100, 0, 0, T_, False),             # the touch itself: bid 80 / ask 82; maker = bid + 1c
        (10, 10, 8000, 8200, 8200, 8100, 0, 0, T_, False),           # the ask has not moved yet (it moves at +20 ms)
        (25, 5, 8000, 8300, 8300, 8100, 100, 0, T_, False),          # the 30.02 state, 5 ms old: ask 83
        (50, 30, 8000, 8300, 8300, 8100, 100, 0, T_, False),         # still the same state: never interpolated
        (100, 80, 8000, 8300, 8300, 8100, 100, 0, T_, False),
        (250, 230, 8000, 8300, 8300, 8100, 100, 0, T_, False),
        (500, 200, 8100, 8300, 8300, 8200, 100, 100, T_, False),     # the 30.3 state: bid 81, maker price 82
        (1000, 200, 8100, 8300, None, None, 100, 100, U_, None),     # the 30.8 fault: last known values, not trusted
    ]
    assert rows[0]["tick_e4"] == 100 and rows[-1]["state_gen"] == 1 and rows[0]["state_rec_idx"] == 2
    assert rows[0]["query_wall_ns"] == at(30) and rows[-1]["query_wall_ns"] == at(31)
    assert rows[1]["touch_wall_ns"] == at(30) and rows[1]["touch_rec_idx"] == 2
    assert rows[0]["spread_e4"] == 200 and rows[0]["bid_qty_h"] == 200 and rows[0]["ask_qty_h"] == 900


def test_latency_counterfactual_flags_a_crossing_entry_and_withholds_an_unsafe_tick():
    sc = Sc()
    sc.snapshot(A, [("0.7500", "5.00")], [("0.1800", "9.00")], 0.0)
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 0.001)
    sc.delta(A, "yes", "0.8000", "2.00", 30)
    sc.delta(A, "no", "0.2000", "1.00", 30.1)                       # ask 80: at the threshold price
    tabs = sc.tables()
    ft = S.detect_first_touches(tabs, GAME, _in_game_states(), (80,))
    rows = [r for r in S.latency_counterfactuals(tabs, ft, (0, 250)).to_pylist() if r["definition"] == "BID_GE_T"]
    assert [(r["entry_ask_e4"], r["ask_le_threshold"], r["maker_price_e4"]) for r in rows] == [
        (8200, False, 8100), (8000, True, None)]                    # bid 80 / ask 80: bid + 1 tick would cross: null
    # a sub-cent level in the mid range: the tick cannot be stated safely
    sc = Sc()
    sc.snapshot(A, [("0.7500", "5.00"), ("0.7450", "1.00")], [("0.1800", "9.00")], 0.0)
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 0.001)
    sc.delta(A, "yes", "0.8000", "2.00", 30)
    tabs = sc.tables()
    ft = S.detect_first_touches(tabs, GAME, _in_game_states(), (80,))
    r = [x for x in S.latency_counterfactuals(tabs, ft, (0,)).to_pylist() if x["definition"] == "BID_GE_T"][0]
    assert r["tick_e4"] is None and r["maker_price_e4"] is None and r["entry_ask_e4"] == 8200


def test_latency_counterfactuals_skip_unverified_rows_and_are_deterministic():
    sc = _lat_scenario()
    tabs = sc.tables()
    states = [st(2, "pre", 0, None)] + states_between(10, 20, 5)                # stale by the touch at t=30? 10 s: fresh
    ft = S.detect_first_touches(tabs, GAME, states, (80,))
    a = S.latency_counterfactuals(tabs, ft)
    assert a.equals(S.latency_counterfactuals(tabs, ft)) and P.content_hash(a) == P.content_hash(a)
    stale = S.detect_first_touches(tabs, GAME, [st(2, "pre", 0, None), st(10)], (80,))     # the touch (t=30) is 20 s old: fresh
    assert S.latency_counterfactuals(tabs, stale).num_rows == 8 * touch_count(stale)
    nostate = S.detect_first_touches(tabs, GAME, [st(2, "pre", 0, None)] + states_between(10, 12, 1) + [st(500)], (80,))
    # an UNVERIFIED_CANDIDATE row never drives a counterfactual or a virtual order
    assert S.latency_counterfactuals(tabs, nostate).num_rows == 8 * touch_count(nostate)
    assert a.schema.equals(TB.schema_of("latency_counterfactuals"), check_metadata=False)


def touch_count(ft) -> int:
    return len([r for r in ft.to_pylist() if r["consumed_latch"] and r["state_verified"]])


# ------------------------------------------------------------------ wick support


def _wick_scenario() -> Sc:
    sc = Sc()
    sc.snapshot(A, [("0.7500", "5.00"), ("0.7400", "3.00"), ("0.7300", "2.00")], [("0.1800", "9.00")], 0.0)
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 0.001)
    sc.delta(A, "yes", "0.7500", "-5.00", 10)           # minute 0: bid 74
    sc.delta(A, "yes", "0.7400", "-3.00", 15)           #           bid 73 (2.00): the low of minute 0
    sc.delta(A, "yes", "0.7500", "1.00", 40)            #           bid back to 75: recovery 25 s after the low
    sc.delta(A, "yes", "0.7500", "-1.00", 70)           # minute 1: opens at 75 (carry-in), low 73 at t=70
    sc.delta(A, "yes", "0.7500", "1.00", 90)            #           75 again after 20 s
    sc.disconnect(200)                                  # minute 3: the book becomes UNCERTAIN ...
    sc.reconnect(205)
    sc.snapshot(A, [("0.7200", "4.00")], [("0.1800", "9.00")], 210)   # ... and resyncs lower: bid 72, never recovers
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 210.001)
    sc.delta(B, "yes", "0.1000", "1.00", 300)
    return sc


def test_wick_support_hand_verified_rows():
    sc = _wick_scenario()
    tabs = sc.tables()
    w = S.wick_support(tabs, game=GAME)
    base_ts = WALL0 // NS
    rows = [r for r in w.to_pylist() if r["ticker"] == A]
    cols = ("period_end_ts", "open_bid_e4", "low_bid_e4", "low_wall_ns", "low_bid_qty_h", "depth_bid_3_qty_h",
            "depth_bid_5_qty_h", "dwell_ms", "dwell_end_reason", "wick_depth_e4", "recovery_ms", "recovered",
            "n_events", "n_untrusted_events")
    got = [tuple(r[c] for c in cols) for r in rows]
    assert got == [
        # minute 0: open 75 (first state, t=0); bid 74 at t=10, 73 at t=15 (low, 2.00 at the best bid, nothing deeper:
        # the 74 and 75 levels are gone); within 1c of 73 until the bid returns to 75 at t=40 -> dwell 25 s; recovery 25 s
        (base_ts + 60, 7500, 7300, at(15), 200, 200, 200, 25_000, "ABOVE_LOW_PLUS_1C", 200, 25_000, True, 4, 0),
        # minute 1: carry-in 75 (open); 75 -> level removed at t=70: bid 73; back to 75 at t=90
        (base_ts + 120, 7500, 7300, at(70), 200, 200, 200, 20_000, "ABOVE_LOW_PLUS_1C", 200, 20_000, True, 2, 0),
        # minute 3: carry-in 75; UNCERTAIN row at t=200, TRUSTED resnapshot with bid 72 at t=210 -> low 72; never
        # back at 75 and no later state: censored at the end of the data (t=300)
        (base_ts + 240, 7500, 7200, at(210), 400, 400, 400, 90_000, "DATA_END", 300, None, False, 2, 1),
    ]
    # minute 2 has no event: no row. The opposite market's last known best ask at the low
    r0 = rows[0]
    assert (r0["opp_ticker"], r0["opp_best_ask_e4"], r0["opp_ask_qty_h"], r0["opp_trust"]) == (B, 2500, 500, "TRUSTED")
    assert r0["opp_state_age_ms"] == 14_999 and r0["game_key"] == GAME["game_key"]   # B's only state: the t=0.001 snapshot
    assert {r["game_key"] for r in S.wick_support(tabs).to_pylist()} == {""}         # no game given: no key, still works
    assert r0["low_rec_idx"] == 3 and r0["candle_yes_bid_low_e4"] is None and r0["low_matches_candle"] is None
    # B (the other contract) has states in minutes 0, 3 (resnapshot; carry-in from minute 0) and 5; its bid is always 17 and
    # A's ask is 82 at each of those moments (t=0, t=180 carry-in start, t=300 after the resnapshot to bid 72 / ask 82)
    brows = [r for r in w.to_pylist() if r["ticker"] == B]
    assert [(r["period_end_ts"], r["low_bid_e4"], r["opp_ticker"], r["opp_best_ask_e4"]) for r in brows] == [
        (base_ts + 60, 1700, A, 8200), (base_ts + 240, 1700, A, 8200), (base_ts + 360, 1700, A, 8200)]


def test_wick_support_candle_comparison_and_schema():
    sc = _wick_scenario()
    tabs = sc.tables()
    from momento_archive import derive as D
    candles = D.candles_1m(tabs["topbook"], tabs["trades"])
    w = S.wick_support(tabs, candles, game=GAME)
    a_rows = [r for r in w.to_pylist() if r["ticker"] == A]
    assert [r["low_matches_candle"] for r in a_rows] == [True, True, True]
    assert [r["candle_yes_bid_low_e4"] for r in a_rows] == [7300, 7300, 7200]
    # a venue-style table with a different low is reported, never forced
    import pyarrow as pa
    venue = pa.table({"ticker": [A], "end_period_ts": [WALL0 // NS + 60], "yes_bid_low_e4": [7400]})
    w2 = S.wick_support(tabs, venue, game=GAME)
    first = [r for r in w2.to_pylist() if r["ticker"] == A][0]
    assert first["candle_yes_bid_low_e4"] == 7400 and first["low_matches_candle"] is False
    assert w.schema.equals(TB.schema_of("wick_support"), check_metadata=False)
    assert P.content_hash(w) == P.content_hash(S.wick_support(tabs, candles, game=GAME))


def test_wick_support_bidless_and_untrusted_states_end_the_dwell():
    sc = Sc()
    sc.snapshot(A, [("0.7500", "5.00")], [("0.1800", "9.00")], 0.0)
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 0.001)
    sc.delta(A, "yes", "0.7000", "2.00", 10)              # bid 75 (0.70 deeper)
    sc.delta(A, "yes", "0.7500", "-5.00", 20)             # bid 70: the low
    sc.delta(A, "yes", "0.7000", "-2.00", 30)             # no bids at all: dwell ends with NO_BID
    w = S.wick_support(sc.tables(), game=GAME)
    r = [x for x in w.to_pylist() if x["ticker"] == A][0]
    assert (r["low_bid_e4"], r["dwell_ms"], r["dwell_end_reason"], r["recovered"]) == (7000, 10_000, "NO_BID", False)
    assert r["opp_best_ask_e4"] == 2500


# ------------------------------------------------------------------ inputs, parameters, odd states


def test_espn_state_table_rows_as_dicts_give_the_same_touches_as_state_rows():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 30)
    rows = [st(2, "pre", 0, None)] + states_between(10, 60, 5, period=3, clock=655.5)
    dicts = [{"recv_wall_ns": r.recv_wall_ns, "status_state": r.status_state, "status_name": r.status_name,
              "period": r.period, "clock_ms": None if r.clock_s is None else round(r.clock_s * 1000),
              "home_score": r.home_score, "away_score": r.away_score, "completed": r.completed} for r in rows]
    a = detect(sc, rows, thresholds=(80,))
    b = detect(sc, dicts, thresholds=(80,))
    assert a.equals(b) and one(a, definition="BID_GE_T")["lane"] == S.LANE_NBA_Q3
    assert S.espn_fingerprint(rows) == S.espn_fingerprint(dicts)
    assert S.espn_fingerprint(rows) != S.espn_fingerprint(rows[:-1])
    assert S.espn_fingerprint(iter(rows)) == S.espn_fingerprint(rows)                     # any iterable


def test_state_without_period_or_clock_is_a_verified_touch_with_an_unknown_lane():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 30)
    ft = detect(sc, [st(2, "pre", 0, None)] + states_between(10, 60, 5, period=None, clock=None), thresholds=(80,))
    r = one(ft, definition="BID_GE_T")
    assert r["state_verified"] is True and r["lane"] == S.LANE_UNKNOWN_CLOCK and r["in_lane"] is None
    assert r["period"] is None and r["clock_ms"] is None
    ft = detect(sc, [st(2, "pre", 0, None)] + states_between(10, 60, 5), {**GAME, "sport": "WNBA"}, (80,))
    assert one(ft, definition="BID_GE_T")["lane"] == S.LANE_UNKNOWN_SPORT


def test_fresh_state_with_an_unknown_status_cannot_verify():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 30)
    weird = [st(2, "pre", 0, None)] + [StateRow(espn_game_id="1", status_state=None, status_name="STATUS_DELAYED",
                                                period=2, clock_s=300.0, recv_wall_ns=at(t)) for t in range(10, 60, 5)]
    ft = detect(sc, weird, thresholds=(80,))
    assert [r["row_kind"] for r in ft.to_pylist() if r["definition"] == "BID_GE_T"] == [S.ROW_UNVERIFIED]


def test_threshold_argument_selects_sorts_and_deduplicates():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 30)
    ft = S.detect_first_touches(sc.tables(), GAME, _in_game_states(), (80, 79, 80, 79))
    assert [(r["threshold"], r["definition"]) for r in ft.to_pylist()] == [
        (79, "BID_GE_T"), (79, "MID_GE_T"), (80, "BID_GE_T"), (80, "MID_GE_T")]
    assert S.detect_first_touches(sc.tables(), GAME, _in_game_states(), ()).num_rows == 0


def test_fresh_ms_parameter_changes_the_stale_limit():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 30)
    states = [st(2, "pre", 0, None), st(10)]                       # 20 s old at the touch
    assert one(S.detect_first_touches(sc.tables(), GAME, states, (80,)), definition="BID_GE_T")["state_verified"] is True
    ft = S.detect_first_touches(sc.tables(), GAME, states, (80,), fresh_ms=15_000)
    assert one(ft, definition="BID_GE_T")["state_verified"] is False


def test_wall_clock_step_backwards_never_reorders_history():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "2.00", 30)
    sc.t.wall -= 5 * NS                                           # the host clock steps back 5 s after the touch
    sc.trade(A, 79, 1.0, "no", 26)                                # raw wall 26 s < touch 30 s, but received after it
    tabs = sc.tables()
    assert [r["ev"] for r in tabs["quality_events"].to_pylist()] == ["CLOCK_STEP"]
    gd = S._GameData(tabs, GAME)
    assert list(gd.g_eff) == sorted(gd.g_eff)                     # effective time is monotone
    assert gd.eff_at_rec(3) == at(30) and gd.rec_at_or_before(at(30)) == 3
