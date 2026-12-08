import json, gzip
from live_poller import poller as PL


def P(i, typ="JumpShot", per=1, clk="19:40", h=2, a=0, text="x"):
    return {"id": f"p{i}", "sequenceNumber": str(i), "type": {"id": "1", "text": typ}, "text": text, "period": {"number": per}, "clock": {"displayValue": clk},
            "team": {"id": "10"}, "participants": [{"athlete": {"id": "a"}}], "scoringPlay": True, "scoreValue": 2, "homeScore": h, "awayScore": a, "wallclock": "2026-12-01T20:00:00Z"}


def doc(plays, state="in", completed=False):
    return {"plays": plays, "header": {"competitions": [{"status": {"period": 1, "displayClock": "19:40", "type": {"state": state, "completed": completed, "name": "STATUS_IN_PROGRESS"}}}]}}


def F(d, sent, recv, status=200, headers=None):
    return PL.Fetched(status, headers or {}, json.dumps(d).encode(), sent, recv)


def test_poll_row_every_response_and_unchanged_hash_skips_parse(tmp_path):
    log = PL.GameLog(tmp_path / "g.jsonl")
    d = doc([P(0)])
    r1 = PL.poll_once("g", log, lambda u: F(d, 10, 20), root=tmp_path)
    r2 = PL.poll_once("g", log, lambda u: F(d, 30, 40), root=tmp_path)
    polls = [json.loads(x) for x in (tmp_path / "g.polls.jsonl").read_text().splitlines()]
    assert [p["changed"] for p in polls] == [True, False] and [p["new_plays"] for p in polls] == [1, 0]
    assert polls[1]["request_sent_ns"] == 30 and polls[1]["receipt_ns"] == 40 and r2["new"] == 0
    plays = [json.loads(x) for x in (tmp_path / "g.jsonl").read_text().splitlines()]
    assert plays[0]["first_receipt_ns"] == 20 and plays[0]["request_sent_ns"] == 10 and plays[0]["provider_event_ns"] == plays[0]["wallclock_ns"] and plays[0]["raw"]["id"] == "p0"
    assert (tmp_path / "g.first.json.gz").exists()
    # the next play's prev_poll_ns is the previous RESPONSE (unchanged polls included), not the previous change
    PL.poll_once("g", log, lambda u: F(doc([P(0), P(1)]), 50, 60), root=tmp_path)
    assert json.loads((tmp_path / "g.jsonl").read_text().splitlines()[-1])["prev_poll_ns"] == 40


def test_revision_carries_raw_and_prev_poll_removed_then_restored(tmp_path):
    log = PL.GameLog(tmp_path / "g.jsonl")
    PL.poll_once("g", log, lambda u: F(doc([P(0), P(1, a=3)]), 1, 2))
    PL.poll_once("g", log, lambda u: F(doc([P(0), P(1, a=2)]), 3, 4))              # score fix
    PL.poll_once("g", log, lambda u: F(doc([P(0)]), 5, 6))                          # deleted
    PL.poll_once("g", log, lambda u: F(doc([P(0), P(1, a=2)]), 7, 8))               # back
    rows = [json.loads(x) for x in (tmp_path / "g.jsonl").read_text().splitlines()]
    assert [r["row"] for r in rows] == ["play", "play", "revision", "removed", "restored"]
    assert rows[2]["rev"] == 1 and rows[2]["prev_poll_ns"] == 2 and "away_score" in rows[2]["changed"] and rows[2]["raw"]["awayScore"] == 2
    log2 = PL.GameLog(tmp_path / "g.jsonl")                                          # reload: state rebuilt, nothing re-emitted
    assert log2.prev_poll_ns == 8 and not log2.seen["p1"].get("removed")
    assert PL.poll_once("g", log2, lambda u: F(doc([P(0), P(1, a=2)]), 9, 10))["new"] == 0
    assert len((tmp_path / "g.jsonl").read_text().splitlines()) == 5


def test_304_is_a_poll_row_not_an_error(tmp_path):
    log = PL.GameLog(tmp_path / "g.jsonl")
    PL.poll_once("g", log, lambda u: F(doc([P(0)]), 1, 2, headers={"etag": '"abc"'}))
    assert log.validators == {"etag": '"abc"'}
    r = PL.poll_once("g", log, lambda u: PL.Fetched(304, {}, b"", 3, 4))
    assert r["new"] == 0 and json.loads((tmp_path / "g.polls.jsonl").read_text().splitlines()[-1])["http_status"] == 304


def test_live_provider_prefers_store_else_fallback(tmp_path):
    log = PL.GameLog(tmp_path / "g1.jsonl")
    PL.poll_once("g1", log, lambda u: F(doc([P(0), P(1, typ="OfficialTVTimeOut", clk="15:55", text="TO")]), 1, 2))
    class FB:
        def observations(self, gid, since_ns): return ["fallback"]
    prov = PL.LiveObsProvider(tmp_path, FB())
    obs = prov.observations("g1", 0)
    assert [o.kind for o in obs] == ["score_state", "timeout"] and all(o.received_ns == 2 for o in obs) and obs[0].gid == "g1"
    assert prov.observations("g1", 2) == [] and prov.observations("nope", 0) == ["fallback"]


def test_event_dates_cover_us_evening():
    import datetime as dt
    assert "20261203" in PL._event_dates(dt.datetime(2026, 12, 4, 3, 55, tzinfo=dt.timezone.utc))


def test_lineup_row_once_and_not_an_observation(tmp_path):
    d = doc([P(0)])
    d["boxscore"] = {"players": [{"team": {"id": "10"}, "statistics": [{"athletes": [
        {"starter": True, "athlete": {"id": "a1"}}, {"starter": False, "athlete": {"id": "a2"}}, {"starter": True, "athlete": {"id": "a3"}}]}]},
        {"team": {"id": "20"}, "statistics": [{"athletes": [{"starter": False, "athlete": {"id": "b1"}}]}]}]}
    log = PL.GameLog(tmp_path / "g.jsonl")
    PL.poll_once("g", log, lambda u: F(d, 1, 2))
    PL.poll_once("g", log, lambda u: F(d, 3, 4))
    lu = PL.lineups(tmp_path / "g.jsonl")
    assert lu == [{"row": "lineup", "team_id": "10", "starters": ["a1", "a3"], "request_sent_ns": 1, "receipt_ns": 2}]
    assert len(PL.observations(tmp_path / "g.jsonl")) == 1
    PL.poll_once("g", PL.GameLog(tmp_path / "g.jsonl"), lambda u: F(d, 5, 6))      # reload: still one row
    assert len(PL.lineups(tmp_path / "g.jsonl")) == 1


def test_live_provider_delegates_other_attributes_and_signature_changes(tmp_path):
    class FB:
        db = "the-db"
        def slate(self, now, h): return ["g"]
        def observations(self, gid, since_ns): return []
    prov = PL.LiveObsProvider(tmp_path, FB())
    assert prov.db == "the-db" and prov.slate(None, 1) == ["g"] and prov.signature("g1") is None
    log = PL.GameLog(tmp_path / "g1.jsonl")
    PL.poll_once("g1", log, lambda u: F(doc([P(0)]), 1, 2))
    s1 = prov.signature("g1")
    PL.poll_once("g1", log, lambda u: F(doc([P(0), P(1)]), 3, 4))
    assert s1 is not None and prov.signature("g1") != s1
    import pytest
    with pytest.raises(AttributeError):
        PL.LiveObsProvider(tmp_path).nothing
