"""Checkpoints (spec §2): halftime / first observed 2H media timeout identification, same-clock convention, unavailable cases, dedup,
exclusion of later events, basis labelling, hash reproducibility, immutable prediction store."""
import datetime as dt

import pytest

from ncaab_machine import checkpoints as CP
from ncaab_machine.prediction_store import PredictionStore

T0 = 1_795_000_000 * 10**9
GAME = {"gid": "g1", "home": "H", "away": "A", "tip": dt.datetime(2026, 12, 1, 20, 0, tzinfo=dt.timezone.utc), "date_et": "2026-12-01", "neutral": False, "game_class": "D1_VS_D1"}


def mk(seq, period, clock, typ, hs=0, as_=0, team=None, scoring=False, sv=0, pid=None):
    return {"seq": seq, "play_id": pid or f"p{seq}", "period": period, "clock_seconds": clock, "type_text": typ, "text": typ, "team_id": team, "athlete_id_1": None,
            "scoring": scoring, "score_value": sv, "home_score": hs, "away_score": as_, "wallclock_ns": T0 + seq * 10**9}


def game_plays(media=True, same_clock=True, extra_dup=False, ot=False):
    p = [mk(1, 1, 1200.0, "Jumpball"), mk(2, 1, 1100.0, "JumpShot", 2, 0, "H", True, 2), mk(3, 1, 500.0, "JumpShot", 2, 3, "A", True, 3),
         mk(4, 1, 0.0, "End Period", 2, 3)]
    p += [mk(5, 2, 1200.0, "Jumpball", 2, 3), mk(6, 2, 1000.0, "JumpShot", 4, 3, "H", True, 2)]
    if media:
        p += [mk(7, 2, 915.0, "PersonalFoul", 4, 3, "A"), mk(8, 2, 914.0, "OfficialTVTimeOut", 4, 3)]
        if same_clock:
            p += [mk(9, 2, 914.0, "Substitution", 4, 3), mk(10, 2, 914.0, "Substitution", 4, 3)]
    else:
        p += [mk(7, 2, 900.0, "RegularTimeOut", 4, 3)]
    p += [mk(11, 2, 600.0, "JumpShot", 4, 6, "A", True, 3), mk(12, 2, 0.0, "End Game", 4, 6)]
    if extra_dup:
        p.append(dict(p[1]))
    return p


def test_halftime_and_media_checkpoints_and_exclusion():
    pl = game_plays()
    h = CP.snapshot(GAME, pl, "halftime")
    assert h["status"] == "ok" and h["score"] == {"home": 2, "away": 3} and h["events_included"] == 4 and h["decision"]["events_excluded_after"] == len(pl) - 4
    m = CP.snapshot(GAME, pl, "media_2h")
    assert m["status"] == "ok" and m["decision"]["media_kind"] == "observed" and m["decision"]["trigger_type"] == "OfficialTVTimeOut"
    assert m["score"] == {"home": 4, "away": 3}                                   # nothing after the timeout (the 600 s shot) is included
    d = m["decision"]
    assert d["same_clock_before_included"] == 0 and d["same_clock_after_excluded"] == 2     # the two same-clock substitutions listed AFTER are excluded
    assert d["events_included"] == 8 and d["nearest_scheduled_mark_min"] == 15


def test_unavailable_when_media_timeout_not_observed_inferred_reported_separately():
    m = CP.snapshot(GAME, game_plays(media=False), "media_2h")
    assert m["status"] == "unavailable" and m["state"] is None and "no observed" in m["reason"]
    assert m["inferred_candidate"]["kind"] == "inferred" and m["inferred_candidate"]["seq"] == 7


def test_halftime_unreliable_or_missing():
    pl = [p for p in game_plays() if p["type_text"] != "End Period"]
    assert CP.snapshot(GAME, pl, "halftime")["status"] == "unavailable"
    bad = game_plays()
    bad[3]["home_score"] = 1                                                    # score falls at the period end: implausible
    assert CP.snapshot(GAME, bad, "halftime")["status"] == "unavailable"


def test_dedup_order_and_violation_counts_and_reproducible_hash():
    pl = game_plays(extra_dup=True)
    s1, s2 = CP.snapshot(GAME, pl, "halftime"), CP.snapshot(GAME, list(reversed(pl)), "halftime")
    assert s1["event_quality"]["duplicates_dropped"] == 1 and s1["sha256"] == s2["sha256"]      # input order does not matter, ESPN seq does
    bad = game_plays()
    bad[2]["clock_seconds"] = 1150.0                                            # clock rises after 1100 -> violation counted, not re-sorted
    assert CP.snapshot(GAME, bad, "halftime")["event_quality"]["clock_order_violations"] == 1


def test_basis_is_labelled_and_changes_the_hash():
    pl = game_plays()
    a, b = CP.snapshot(GAME, pl, "halftime", "event_time"), CP.snapshot(GAME, pl, "halftime", "receipt_time_reconstructed")
    assert a["basis"] == "event_time" and b["basis"] == "receipt_time_reconstructed" and a["sha256"] != b["sha256"]
    assert "corrected archive" in a["decision_note"] and "reconstructed" in b["decision_note"] and b["pit_basis"] == "reconstructed"


def test_pregame_records_cutoff_and_input_timestamps():
    s = CP.snapshot(GAME, [], "pregame", cutoff_h=12, inputs_ts={"availability_known_through_ns": 5})
    assert s["decision"]["cutoff"] == "2026-12-01T08:00:00+00:00" and s["decision"]["inputs_ts"]["availability_known_through_ns"] == 5 and s["events_included"] == 0


def test_game_class_non_di():
    assert CP.game_class("c1", "c2") == "D1_VS_D1" and CP.game_class("c1", None) == "D1_VS_NONDI" and CP.game_class(None, None) == "NONDI_VS_NONDI"


def test_prediction_store_original_is_immutable_and_chain_verifies(tmp_path):
    ps = PredictionStore(tmp_path)
    kw = dict(gid="g1", checkpoint="halftime", kind="live", model="M1", live="L2", basis="event_time", snapshot_sha256="abc", model_version="v1", cutoff="c")
    r1 = ps.save(payload={"p_home": 0.4}, **kw)
    r2 = ps.save(payload={"p_home": 0.9}, **kw)                                  # a later "correction" is a new version, never an overwrite
    assert r1["original"] and r1["version"] == 1 and not r2["original"] and r2["version"] == 2 and r2["supersedes"] == r1["id"]
    assert ps.get("g1", "halftime", "live", "M1", "L2")["payload"]["p_home"] == 0.4
    assert ps.get("g1", "halftime", "live", "M1", "L2", latest=True)["payload"]["p_home"] == 0.9
    assert ps.verify() == {"ok": True, "n": 2, "bad_lines": []}
    lines = ps.path.read_text().splitlines()
    ps.path.write_text(lines[0].replace("0.4", "0.5") + "\n" + lines[1] + "\n")   # tamper with the original
    assert ps.verify()["ok"] is False
