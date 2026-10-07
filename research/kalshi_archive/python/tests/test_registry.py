"""Registry writer/reader: atomic write, generation rules, mappings.jsonl, merge rules, tolerance."""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timezone

import pytest

from momento_archive import registry as R
from momento_archive.registry import GameUpdate, RegistryStore, desired_tickers, merge_game


def game(key="KXNBAGAME-26OCT06MIATOR", **kw) -> dict:
    g = {"game_key": key, "sport": "NBA", "season": "2026-27", "season_phase": "PRESEASON",
         "kalshi_event": key, "kalshi_series": "KXNBAGAME", "tickers": [f"{key}-MIA", f"{key}-TOR"],
         "exchange_index": 3, "away_code": "MIA", "home_code": "TOR", "espn_game_id": None, "espn_status": None,
         "scheduled_start_utc": "2026-10-06T23:00:00Z", "subscribe_from_utc": "2026-10-06T21:30:00Z",
         "subscribe_until_utc": "2026-10-07T07:00:00Z", "state": "scheduled", "mapping_authority": "NONE",
         "mapping_confidence": "UNMAPPED", "p5_vs_p5": None}
    g.update(kw)
    return g


def mapped(**kw) -> dict:
    base = dict(espn_game_id="401800000", espn_status="STATUS_SCHEDULED",
                mapping_authority="ESPN_SCOREBOARD_EXACT_TEAM_ID_DATE", mapping_confidence="EXACT")
    base.update(kw)
    return game(**base)


def dt(h, mi=0, d=6):
    return datetime(2026, 10, d, h, mi, tzinfo=timezone.utc)


# ------------------------------------------------------------------ writing


def test_atomic_write_matches_the_contract_and_leaves_no_temp_files(tmp_path):
    st = RegistryStore(tmp_path, clock=lambda: 1_790_000_000.0)
    w = st.write_day(date(2026, 10, 6), [game()])
    assert w.changed and w.generation == 1
    path = tmp_path / "registry" / "games" / "2026-10-06.json"
    body = json.loads(path.read_text())
    assert body["registry_version"] == 1 and body["generation"] == 1 and body["schedule_date"] == "2026-10-06"
    assert body["generated_at"].endswith("Z")
    assert list(body["games"][0]) == list(R.GAME_FIELDS)               # contract field order
    assert body["games"][0]["tickers"] == ["KXNBAGAME-26OCT06MIATOR-MIA", "KXNBAGAME-26OCT06MIATOR-TOR"]
    assert [p.name for p in path.parent.iterdir()] == ["2026-10-06.json"]


def test_generation_bumps_only_on_content_change_and_noop_does_not_touch_the_file(tmp_path):
    st = RegistryStore(tmp_path, clock=lambda: 1_790_000_000.0)
    d = date(2026, 10, 6)
    assert st.write_day(d, [game()]).generation == 1
    path = st.day_path(d)
    before = (path.stat().st_mtime_ns, path.stat().st_ino, path.read_bytes())
    again = st.write_day(d, [game()], now=1_800_000_000.0)             # same games, different clock
    assert (again.changed, again.generation) == (False, 1)
    assert (path.stat().st_mtime_ns, path.stat().st_ino, path.read_bytes()) == before
    assert st.write_day(d, [game(state="live")]).generation == 2
    assert st.write_day(d, [game(state="live"), game("KXNBAGAME-26OCT06BKNCHA")]).generation == 3
    assert json.loads(path.read_text())["generation"] == 3
    # order of the input list is irrelevant
    assert not st.write_day(d, [game("KXNBAGAME-26OCT06BKNCHA"), game(state="live")]).changed
    assert not RegistryStore(tmp_path).write_day(date(2026, 10, 9), []).changed   # empty new day writes nothing
    assert not (tmp_path / "registry" / "games" / "2026-10-09.json").exists()


def test_unreadable_files_are_tolerated_by_the_reader_and_moved_aside_by_the_writer(tmp_path):
    st = RegistryStore(tmp_path)
    p = st.day_path("2026-10-06")
    p.parent.mkdir(parents=True)
    p.write_text("{not json")
    assert st.read_day("2026-10-06") is None and str(p) in st.unreadable
    p.write_text(json.dumps({"games": "nope"}))
    assert st.read_day("2026-10-06") is None
    assert desired_tickers(tmp_path, dt(22)) == []                         # never raises
    w = st.write_day("2026-10-06", [game()])
    assert w.changed and w.generation == 1                                 # fresh file, corrupt one kept
    assert (p.parent / "2026-10-06.json.corrupt-1").exists()
    assert st.read_day("2026-10-06").games[0]["game_key"] == "KXNBAGAME-26OCT06MIATOR"
    assert str(p) not in st.unreadable


def test_reader_skips_garbage_game_rows_but_keeps_valid_ones(tmp_path):
    st = RegistryStore(tmp_path)
    p = st.day_path("2026-10-06")
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"generation": 4, "schedule_date": "2026-10-06", "games": [game(), "x", {"no": "key"}]}))
    day = st.read_day("2026-10-06")
    assert day.generation == 4 and [g["game_key"] for g in day.games] == ["KXNBAGAME-26OCT06MIATOR"]


# ------------------------------------------------------------------ merge rules


def test_merge_exact_beats_unmapped_but_not_the_reverse():
    unm, exact = game(), mapped()
    m, info = merge_game(unm, exact)
    assert (m["espn_game_id"], m["mapping_confidence"], info.kind) == ("401800000", "EXACT", "UPGRADE")
    m, info = merge_game(exact, game())                                    # a failed pass cannot erase a mapping
    assert (m["espn_game_id"], m["mapping_confidence"], info.kind) == ("401800000", "EXACT", "KEPT_PRIOR")
    m, info = merge_game(exact, game(mapping_confidence="AMBIGUOUS", mapping_authority="X"))
    assert m["mapping_confidence"] == "EXACT" and info.kind == "KEPT_PRIOR"
    m, info = merge_game(game(mapping_confidence="AMBIGUOUS"), mapped())
    assert info.kind == "UPGRADE"


def test_merge_conflicting_id_needs_a_strictly_better_rank():
    prior = mapped(mapping_confidence="ALIAS", mapping_authority="A")
    other_same = mapped(espn_game_id="999", mapping_confidence="ALIAS", mapping_authority="A")
    m, info = merge_game(prior, other_same)
    assert (m["espn_game_id"], info.kind) == ("401800000", "CONFLICT_KEPT_PRIOR")
    m, info = merge_game(prior, mapped(espn_game_id="999", mapping_confidence="NAME_CROSSWALK"))
    assert (m["espn_game_id"], info.kind) == ("401800000", "CONFLICT_KEPT_PRIOR")
    m, info = merge_game(prior, mapped(espn_game_id="999"))                # EXACT > ALIAS: replaced, flagged
    assert (m["espn_game_id"], info.kind) == ("999", "CHANGED_ID")


def test_merge_same_game_updates_state_and_never_weakens_confidence():
    prior = mapped()
    m, info = merge_game(prior, mapped(state="live", espn_status="STATUS_IN_PROGRESS",
                                       mapping_confidence="ALIAS", mapping_authority="ALT"))
    assert (m["state"], m["espn_status"], m["mapping_confidence"], m["mapping_authority"]) == (
        "live", "STATUS_IN_PROGRESS", "EXACT", "ESPN_SCOREBOARD_EXACT_TEAM_ID_DATE")
    assert info.state_changed and info.kind == "UPDATED"
    assert merge_game(prior, mapped())[1].kind == "UNCHANGED"


def test_merge_kalshi_final_overrides_a_kept_prior_state_but_postponed_keeps_the_window():
    prior = mapped(state="live")
    m, _ = merge_game(prior, game(state="final"))
    assert m["state"] == "final" and m["espn_game_id"] == "401800000"
    prior = mapped(state="scheduled")
    postponed = mapped(state="postponed", espn_status="STATUS_POSTPONED", scheduled_start_utc="2026-10-08T23:00:00Z",
                       subscribe_from_utc="2026-10-08T21:30:00Z", subscribe_until_utc="2026-10-09T07:00:00Z")
    m, info = merge_game(prior, postponed)
    assert m["state"] == "postponed"
    assert (m["scheduled_start_utc"], m["subscribe_from_utc"], m["subscribe_until_utc"]) == (
        prior["scheduled_start_utc"], prior["subscribe_from_utc"], prior["subscribe_until_utc"])
    assert not info.window_moved
    # once ESPN gives the new time (scheduled again) the window moves
    moved, info = merge_game(m, mapped(state="scheduled", scheduled_start_utc="2026-10-08T23:00:00Z",
                                       subscribe_from_utc="2026-10-08T21:30:00Z",
                                       subscribe_until_utc="2026-10-09T07:00:00Z"))
    assert moved["scheduled_start_utc"] == "2026-10-08T23:00:00Z" and info.window_moved


# ------------------------------------------------------------------ reconcile + mappings.jsonl


def upd(g, d=date(2026, 10, 6), **ev) -> GameUpdate:
    return GameUpdate(d, g, ev)


def test_reconcile_writes_files_appends_mappings_and_is_idempotent(tmp_path):
    st = RegistryStore(tmp_path, clock=lambda: 1_790_000_000.0)
    r1 = st.reconcile([upd(game(), reason="NO_ESPN_CANDIDATE")])
    assert r1.new_games == ["KXNBAGAME-26OCT06MIATOR"] and r1.changed_days == ["2026-10-06"]
    maps = st.read_mappings()
    assert [m["event"] for m in maps] == ["MAPPING_NEW"] and maps[0]["mapping_confidence"] == "UNMAPPED"
    r2 = st.reconcile([upd(game())])
    assert r2.changed_days == [] and r2.unchanged == 1 and len(st.read_mappings()) == 1
    assert st.read_day("2026-10-06").generation == 1
    r3 = st.reconcile([upd(mapped(), candidate_espn_game_id="401800000")])           # late mapping
    assert r3.upgraded == ["KXNBAGAME-26OCT06MIATOR"] and r3.changed_days == ["2026-10-06"]
    assert st.read_day("2026-10-06").generation == 2
    maps = st.read_mappings()
    assert [m["event"] for m in maps] == ["MAPPING_NEW", "MAPPING_UPGRADE"]
    assert maps[1]["prev_confidence"] == "UNMAPPED" and maps[1]["espn_game_id"] == "401800000"
    lines = (tmp_path / "registry" / "mappings.jsonl").read_text().splitlines()
    assert all(json.loads(x) for x in lines) and len(lines) == 2            # append-only, one JSON object per line
    # a later failed pass keeps the mapping, no new generation, nothing appended
    r4 = st.reconcile([upd(game())])
    assert r4.kept_prior and r4.changed_days == [] and len(st.read_mappings()) == 2
    assert st.read_day("2026-10-06").games[0]["espn_game_id"] == "401800000"


def test_conflict_is_logged_once_per_distinct_candidate(tmp_path):
    st = RegistryStore(tmp_path)
    st.reconcile([upd(mapped(mapping_confidence="ALIAS"))])
    other = mapped(espn_game_id="999", mapping_confidence="ALIAS")
    for _ in range(3):
        st.reconcile([upd(other, candidate_espn_game_id="999", candidate_confidence="ALIAS")])
    assert [m["event"] for m in st.read_mappings()].count("MAPPING_CONFLICT_KEPT_PRIOR") == 1
    st2 = RegistryStore(tmp_path)                                            # survives a restart
    st2.reconcile([upd(other, candidate_espn_game_id="999", candidate_confidence="ALIAS")])
    assert [m["event"] for m in st2.read_mappings()].count("MAPPING_CONFLICT_KEPT_PRIOR") == 1


def test_reschedule_moves_the_window_and_the_game_between_day_files(tmp_path):
    st = RegistryStore(tmp_path)
    st.reconcile([upd(mapped())])
    pm = mapped(state="postponed", espn_status="STATUS_POSTPONED")
    r = st.reconcile([upd(pm)])
    assert not r.moved and st.read_day("2026-10-06").games[0]["state"] == "postponed"
    new = mapped(scheduled_start_utc="2026-10-08T23:00:00Z", subscribe_from_utc="2026-10-08T21:30:00Z",
                 subscribe_until_utc="2026-10-09T07:00:00Z")
    r = st.reconcile([upd(new, d=date(2026, 10, 8))])
    assert r.moved == [{"game_key": "KXNBAGAME-26OCT06MIATOR", "from": "2026-10-06", "to": "2026-10-08"}]
    assert r.window_moved == ["KXNBAGAME-26OCT06MIATOR"]
    assert st.read_day("2026-10-06").games == []
    assert st.read_day("2026-10-08").games[0]["subscribe_from_utc"] == "2026-10-08T21:30:00Z"
    wm = [m for m in st.read_mappings() if m["event"] == "WINDOW_MOVED"]
    assert wm and wm[-1]["new"]["scheduled_start_utc"] == "2026-10-08T23:00:00Z"
    # the collector view follows the move
    assert desired_tickers(tmp_path, dt(22, d=6)) == []
    assert desired_tickers(tmp_path, dt(22, d=8)) == sorted(new["tickers"])


# ------------------------------------------------------------------ desired_tickers (collector mirror)


def test_desired_tickers_window_state_and_day_range(tmp_path):
    st = RegistryStore(tmp_path)
    live = game("KXNBAGAME-26OCT06BKNCHA")
    cancelled = game("KXNBAGAME-26OCT06NOPOKC", state="cancelled")
    later = game("KXNBAGAME-26OCT07DENUTA", scheduled_start_utc="2026-10-07T23:00:00Z",
                 subscribe_from_utc="2026-10-07T21:30:00Z", subscribe_until_utc="2026-10-08T07:00:00Z")
    far = game("KXNBAGAME-26OCT20BOSDET", scheduled_start_utc="2026-10-20T23:00:00Z",
               subscribe_from_utc="2026-10-20T21:30:00Z", subscribe_until_utc="2026-10-21T07:00:00Z")
    st.write_day("2026-10-06", [live, cancelled])
    st.write_day("2026-10-07", [later])
    st.write_day("2026-10-20", [far])
    both = sorted(live["tickers"])
    assert desired_tickers(tmp_path, dt(21, 29)) == []                                  # one minute before from
    assert desired_tickers(tmp_path, dt(21, 30)) == both                                # inclusive start
    assert desired_tickers(tmp_path, dt(22)) == both                                    # cancelled never subscribed
    assert desired_tickers(tmp_path, datetime(2026, 10, 7, 7, 0, tzinfo=timezone.utc)) == both    # inclusive end
    assert desired_tickers(tmp_path, datetime(2026, 10, 7, 7, 1, tzinfo=timezone.utc)) == []
    assert desired_tickers(tmp_path, datetime(2026, 10, 7, 22, tzinfo=timezone.utc)) == sorted(later["tickers"])
    assert desired_tickers(tmp_path, datetime(2026, 10, 20, 22, tzinfo=timezone.utc), days=2) == sorted(far["tickers"])
    assert desired_tickers(tmp_path, datetime(2026, 10, 14, 22, tzinfo=timezone.utc)) == []   # nothing within +/-2 days
    assert desired_tickers(tmp_path, 1_791_000_000.0) is not None                       # epoch seconds accepted


def test_read_mappings_ignores_a_torn_last_line(tmp_path):
    st = RegistryStore(tmp_path)
    st.append_mapping({"game_key": "A", "event": "MAPPING_NEW"})
    with open(st.mappings_path, "ab") as fh:
        fh.write(b'{"game_key": "B", "ev')
    assert [m["game_key"] for m in st.read_mappings()] == ["A"]
