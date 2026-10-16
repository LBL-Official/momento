"""Historical ingestion defects found on the 2026-10-16 backfill: mirror status words, never-played ids, 0-based
series ids and a typed-store batch failure that must not kill the job."""
from __future__ import annotations

import datetime as dt

from stryke.ingest import historical
from stryke.sources import livedata


def test_game_status_accepts_mirror_status_words():
    assert livedata.game_status({"gameStatus": 3}) == 3
    assert livedata.game_status({"gameStatus": "3"}) == 3
    assert livedata.game_status({"gameStatus": "finalbox"}) == 3          # 0021900973, last game before the 2020 suspension
    assert livedata.game_status({"gameStatus": "pregame"}) == 1           # 0021900974.. never played
    assert livedata.game_status({"gameStatus": "something-else"}) is None
    assert livedata.game_status({}) is None and livedata.game_status(None) is None
    assert livedata.is_final({"gameStatus": "finalbox"}) and not livedata.is_final({"gameStatus": "pregame"})


def test_candidates_cover_series_zero_and_bubble_ids():
    c = set(historical.livedata_candidates("2020-21"))
    assert "0042000101" in c and "0042000401" in c and "0042000407" in c      # round 1 series 0, Finals
    assert "0042000177" in c                                                 # round 1 series 7 game 7
    assert "0052000101" in c and "0052000111" in c and "0052000201" in c    # play-in
    assert "0021901318" in set(historical.livedata_candidates("2019-20"))    # 2020 bubble seeding games
    assert "0062300001" in set(historical.livedata_candidates("2023-24"))    # NBA Cup final, competition `cup`


def test_flush_falls_back_per_game_and_records_the_bad_one(monkeypatch):
    from stryke.store import db
    job = historical.HistoricalJob(["2019-20"])
    calls = []

    def fake_upsert(results, c=None):
        calls.append([r["game"]["gid"] for r in results])
        if any(r["game"].get("bad") for r in results):
            raise ValueError("invalid literal for int() with base 10: 'finalbox'")

    monkeypatch.setattr(db, "upsert_results", fake_upsert)
    buf = [{"game": {"gid": "A"}}, {"game": {"gid": "B", "bad": True}}, {"game": {"gid": "C"}}]
    sp = {"failed": {}}
    done = {"A", "B", "C"}
    assert job._flush(buf, sp, done) == 2
    assert calls[0] == ["A", "B", "C"] and calls[1:] == [["A"], ["B"], ["C"]]
    assert "B" in sp["failed"] and "finalbox" in sp["failed"]["B"]
    assert done == {"A", "C"}
    assert job.state["failed"] == 1 and any(e["gid"] == "B" for e in job.state["errors"])


def test_schedule_holes_are_absent_ids_before_the_last_stored_one():
    sp = {"done": ["0021900001", "0021900667", "0021901318", "0041900101"], "absent": ["0021900194", "0021900668", "0021900974", "0021901230", "0021901319", "0021901399", "0041900181"]}
    assert historical.schedule_holes(sp) == ["0021900194", "0021900668"]          # 974..1230 were cancelled, not holes
    assert historical.schedule_holes({"done": ["0022000001", "0022001080"], "absent": ["0022000974", "0022001081"]}) == ["0022000974"]
    assert historical.schedule_holes({"done": [], "absent": ["0021900001"]}) == []
    assert historical.season_dates("2019-20")[1] >= dt.date(2020, 10, 11)   # bubble Finals
    assert historical.season_dates("2021-22")[1] == dt.date(2022, 6, 30)


def test_feed_variant_detects_the_legacy_2020_play_by_play():
    assert livedata.feed_variant([{"actionType": "2pt", "shotResult": "Made", "isFieldGoal": 1}]) == "current"
    assert livedata.feed_variant([{"actionType": "2pt", "shotResult": ": Made"}]) == "legacy_2020"
    assert livedata.feed_variant([{"actionType": "substitution", "subType": "out", "subsInPersonId": 201949}, {"actionType": "2pt", "shotResult": "Made"}]) == "current"   # one-action subs are supported
    assert livedata.feed_variant([]) == "current" and livedata.feed_variant(None) == "current"


def test_unsupported_feed_ids_count_as_schedule_holes_and_fill_dedupes_within_a_day():
    sp = {"done": ["0021900001", "0021901318"], "absent": [], "unsupported_feed": {"0021900844": "legacy_2020"}, "not_final": {"0021900500": "pregame", "0041900116": "pregame"}}
    assert historical.schedule_holes(sp) == ["0021900500", "0021900844"]       # playoff game 6 never played: not a hole
    have = {("POR", "DET"): {"2020-02-23"}}
    assert historical._near(have, "2020-02-24", "POR", "DET")
    assert historical._near(have, "2020-02-23", "POR", "DET")
    assert not historical._near(have, "2020-02-26", "POR", "DET")
    assert not historical._near(have, "2020-02-23", "DET", "POR")
