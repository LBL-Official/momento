"""Targeted fixtures where history cannot establish an invariant (spec §8). Synthetic play-by-play in the store's row format, run through checkpoints.snapshot."""
from __future__ import annotations

import pytest

from ncaab_machine import checkpoints as CP
from lcommon.state import POS_UNKNOWN
from .common import PB, synth_game

H, A = "H", "A"


def half1(b: PB, end=True, clock_end=0.0):
    b.add("Jumpball", 1, 1200, text="Start game")
    b.add("Jumpball", 1, 1199, team=H, athlete="h1", text="Jump Ball won by H")
    b.add("JumpShot", 1, 1150, team=H, athlete="h1", text="makes", scoring=True, pts=2)
    b.add("JumpShot", 1, 1100, team=A, athlete="a1", text="makes", scoring=True, pts=3)
    b.add("PersonalFoul", 1, 900, team=H, athlete="h2", text="Foul on h2.")
    if end:
        b.add("End Period", 1, clock_end, text="End of 1st half")


def snap(b, ck, basis="event_time"):
    return CP.snapshot(synth_game(b.rows), b.rows, ck, basis)


def test_same_clock_ordering_convention():
    """FT, foul, rebound, substitution at the SAME clock as the media timeout: listed-before included, listed-after excluded."""
    b = PB()
    half1(b)
    b.add("Substitution", 2, 1200, team=H, athlete="h3", text="h3 subbing in for H")
    b.add("JumpShot", 2, 700, team=A, athlete="a1", text="misses")
    b.add("Defensive Rebound", 2, 698, team=H, athlete="h1", text="reb")
    b.add("PersonalFoul", 2, 600, team=A, athlete="a2", text="Foul on a2.")                    # before, same clock
    b.add("MadeFreeThrow", 2, 600, team=H, athlete="h1", text="makes free throw 1 of 2", scoring=True, pts=1)   # before
    b.add("OfficialTVTimeOut", 2, 600, text="Official TV Timeout")
    b.add("MadeFreeThrow", 2, 600, team=H, athlete="h1", text="makes free throw 2 of 2", scoring=True, pts=1)   # after: must be excluded
    b.add("PersonalFoul", 2, 600, team=A, athlete="a3", text="Foul on a3.")                    # after
    b.add("Substitution", 2, 600, team=H, athlete="h4", text="h4 subbing in for H")            # after
    b.add("Offensive Rebound", 2, 600, team=A, athlete="a1", text="reb")                       # after
    s = snap(b, "media_2h")
    d = s["decision"]
    assert s["status"] == "ok" and d["same_clock_before_included"] == 2 and d["same_clock_after_excluded"] == 4
    assert (s["score"]["home"], s["score"]["away"]) == (3, 3)        # 2 + 1 FT; the second FT is after the trigger
    assert s["state"]["player_fouls"] == {"h2": 1, "a2": 1}           # a3's foul listed after the trigger is not in
    assert s["state"]["event_seq"] == next(r["seq"] for r in b.rows if r["type_text"] == "OfficialTVTimeOut")
    assert "h4" not in s["state"]["on_court"].get(H, ())             # documented consequence: lineup is as of the trigger's list position


def test_duplicate_rows_dropped_and_counted():
    b = PB()
    half1(b)
    dup = dict(b.rows[2])
    b.rows.insert(3, dup)                                            # same play_id, same seq
    P, dd = CP.dedup_order(b.rows)
    assert dd["duplicates_dropped"] == 1 and len(P) == len(b.rows) - 1
    assert snap(b, "halftime")["score"] == {"home": 2, "away": 3}      # not double counted
    # a duplicate with a NEW seq and the same play_id is also dropped (the second revision never replaces the first)
    b2 = PB()
    half1(b2)
    r = dict(b2.rows[2]); r["seq"] = 99
    P2, dd2 = CP.dedup_order(b2.rows + [r])
    assert dd2["duplicates_dropped"] == 1


def test_out_of_order_rows_use_seq_not_arrival():
    b = PB()
    half1(b)
    rows = list(reversed(b.rows))
    assert CP.snapshot(synth_game(rows), rows, "halftime")["sha256"] == snap(b, "halftime")["sha256"]


def test_order_violations_counted_not_resorted():
    b = PB()
    b.add("Jumpball", 1, 1200)
    b.add("JumpShot", 1, 1100, team=H, athlete="h1", scoring=True, pts=2)
    b.add("Substitution", 1, 1100, team=H, athlete="h2", text="h2 subbing in for H", home_score=0, away_score=0)   # score falls: stale row
    b.add("JumpShot", 1, 1200, team=A, athlete="a1", scoring=True, pts=2)                                       # clock rises
    P, dd = CP.dedup_order(b.rows)
    assert dd["score_order_violations"] >= 1 and dd["clock_order_violations"] == 1
    assert [p["seq"] for p in P] == [0, 1, 2, 3]


def test_stale_score_row_must_not_lower_checkpoint_score():
    """ESPN rows (substitutions, timeouts) sometimes carry the score from BEFORE the previous basket. Real examples: 401929001, 401919827, 401922030, 401919020.
    The checkpoint score must be the highest score listed up to the trigger. KNOWN FAILURE."""
    b = PB()
    half1(b)
    b.add("JumpShot", 2, 800, team=H, athlete="h1", scoring=True, pts=2)             # 4-3
    b.add("OfficialTVTimeOut", 2, 800, text="Official TV Timeout", home_score=2, away_score=3)   # stale: pre-basket score
    s = snap(b, "media_2h")
    assert (s["score"]["home"], s["score"]["away"]) == (4, 3)


def test_no_media_timeout_is_unavailable_with_inferred_candidate():
    b = PB()
    half1(b)
    b.add("RegularTimeOut", 2, 900, team=H, text="Team timeout")
    b.add("JumpShot", 2, 800, team=H, athlete="h1", scoring=True, pts=2)
    s = snap(b, "media_2h")
    assert s["status"] == "unavailable" and s["state"] is None
    assert s["inferred_candidate"]["kind"] == "inferred" and s["inferred_candidate"]["seq"] == b.rows[6]["seq"]
    assert snap(b, "halftime")["status"] == "ok"


def test_period1_media_timeout_is_not_the_second_half_one():
    b = PB()
    b.add("Jumpball", 1, 1200)
    b.add("OfficialTVTimeOut", 1, 935, text="Official TV Timeout")
    b.add("End Period", 1, 0.0)
    b.add("JumpShot", 2, 1100, team=H, athlete="h1", scoring=True, pts=2)
    assert snap(b, "media_2h")["status"] == "unavailable"


def test_overtime_timeout_is_never_the_media_checkpoint():
    b = PB()
    half1(b)
    b.add("End Period", 2, 0.0, text="End of 2nd half")
    b.add("OfficialTVTimeOut", 3, 120, text="Official TV Timeout")             # an OT timeout
    assert snap(b, "media_2h")["status"] == "unavailable"


def test_halftime_missing_or_implausible_is_unavailable_not_imputed():
    b = PB()
    half1(b, end=False)
    b.add("JumpShot", 2, 1100, team=H, athlete="h1", scoring=True, pts=2)
    s = snap(b, "halftime")
    assert s["status"] == "unavailable" and s["state"] is None and s["events_included"] == 0
    b2 = PB()
    half1(b2, end=True, clock_end=300.0)                                       # End Period with 5:00 left: implausible
    s2 = snap(b2, "halftime")
    assert s2["status"] == "unavailable"


def test_halftime_ignores_period1_plays_listed_after_end_period():
    """Late-listed period-1 plays (after End Period) are excluded by list order. Documented behaviour; asserts the score is that of the listed prefix."""
    b = PB()
    half1(b)
    b.add("JumpShot", 1, 5, team=H, athlete="h1", scoring=True, pts=2)         # period 1, listed after End Period
    s = snap(b, "halftime")
    assert (s["score"]["home"], s["score"]["away"]) == (2, 3)


def test_pregame_has_no_events_and_records_input_timestamps():
    b = PB()
    half1(b)
    g = synth_game(b.rows)
    s = CP.snapshot(g, b.rows, "pregame", inputs_ts={"availability_known_through_ns": 1})
    assert s["events_included"] == 0 and s["state"] is None
    assert s["decision"]["inputs_ts"] == {"availability_known_through_ns": 1}
    import datetime as dt
    assert s["decision"]["cutoff"] == (g["tip"] - dt.timedelta(hours=12)).isoformat()
    assert CP.snapshot(g, [], "pregame")["sha256"] == CP.snapshot(g, b.rows, "pregame")["sha256"]     # plays cannot influence pregame


def test_receipt_basis_drops_plays_received_after_trigger_and_labels_it():
    """Receipt basis must be internally consistent: a play excluded as not-yet-received must not leak through the cumulative score columns of a later row.
    KNOWN FAILURE: Builder takes the score from the trigger row itself, so the excluded basket's points stay in the checkpoint score."""
    b = PB()
    half1(b)
    b.add("JumpShot", 2, 800, team=H, athlete="h1", scoring=True, pts=2, wall_s=1000)     # listed before the timeout, wall clock far later
    b.add("OfficialTVTimeOut", 2, 790, text="Official TV Timeout", wall_s=700)
    e, r = snap(b, "media_2h", "event_time"), snap(b, "media_2h", "receipt_time_reconstructed")
    assert e["score"]["home"] == 4 and r["score"]["home"] == 2
    assert r["decision"]["excluded_by_receipt_rule"] == 1 and r["pit_basis"] == "reconstructed"
    assert e["sha256"] != r["sha256"]


def test_recorded_receipt_column_is_labelled_recorded():
    b = PB()
    half1(b)
    for r in b.rows:
        r["receipt_ns"] = r["wallclock_ns"] + 1
    assert snap(b, "halftime", "event_time")["pit_basis"] == "recorded"
    assert snap(b, "halftime", "receipt_time_reconstructed")["pit_basis"] == "reconstructed"   # reconstructed basis stays labelled reconstructed


def test_unknown_possession_and_arrow_not_defaulted():
    """No jump ball row -> possession and arrow stay unknown, never defaulted to home."""
    b = PB()
    b.add("Jumpball", 1, 1200, text="Start game")
    b.add("PersonalFoul", 1, 1000, team=H, athlete="h2", text="Foul on h2.")
    b.add("End Period", 1, 0.0)
    s = snap(b, "halftime")
    assert s["state"]["possession"] == POS_UNKNOWN and s["state"]["arrow"] == 0


def test_foul_with_unmapped_team_is_not_silently_zero():
    """A personal foul whose team id is missing / not one of the two teams must not vanish from the team-foul state (unknown preserved).
    KNOWN FAILURE: the Builder ignores the row for team fouls and reports (0, 0) as if known. Real data: 13 PersonalFoul rows with a team id that is neither
    team of the game; 35 with no athlete."""
    b = PB()
    b.add("Jumpball", 1, 1200)
    b.add("PersonalFoul", 1, 1000, team="OTHER", athlete="x1", text="Foul on x1.")
    b.add("End Period", 1, 0.0)
    s = snap(b, "halftime")
    tf = s["state"]["team_fouls"]
    assert tf is None or sum(tf) == 1 or s["state"].get("team_fouls_unknown")


def test_foul_out_five_fouls_disqualify():
    b = PB()
    b.add("Jumpball", 1, 1200)
    for i in range(5):
        b.add("PersonalFoul", 1, 1000 - i * 50, team=H, athlete="h9", text="Foul on h9.")
    b.add("End Period", 1, 0.0)
    s = snap(b, "halftime")
    assert s["state"]["player_fouls"]["h9"] == 5 and "h9" in s["state"]["dq"]
    assert s["state"]["team_fouls"][0] == 5


def test_team_fouls_reset_at_second_half():
    b = PB()
    half1(b)
    b.add("PersonalFoul", 2, 1100, team=H, athlete="h2", text="Foul on h2.")
    b.add("OfficialTVTimeOut", 2, 1000, text="Official TV Timeout")
    s = snap(b, "media_2h")
    assert s["state"]["team_fouls"] == [1, 0] or tuple(s["state"]["team_fouls"]) == (1, 0)
    assert tuple(snap(b, "halftime")["state"]["team_fouls"]) == (1, 0)


def test_low_scoring_half_fixture_totals():
    b = PB()
    half1(b)
    s = snap(b, "halftime")
    assert s["score"]["home"] + s["score"]["away"] == 5
