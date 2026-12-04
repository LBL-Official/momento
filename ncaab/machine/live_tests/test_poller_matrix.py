import json, pathlib
from live_poller import poller as PL
from lcommon import matrix as MX


def doc(plays):
    return {"plays": plays, "header": {"competitions": [{"status": {"type": {"completed": False}}}]}}


def P(i, typ, per, clk, team, ath, h, a, scoring=False, val=0, text=""):
    return {"id": f"p{i}", "sequenceNumber": i, "type": {"id": "1", "text": typ}, "text": text, "period": {"number": per}, "clock": {"displayValue": clk},
            "team": {"id": team}, "participants": [{"athlete": {"id": ath}}], "scoringPlay": scoring, "scoreValue": val, "homeScore": h, "awayScore": a, "wallclock": "2026-12-01T20:00:00Z"}


def test_first_seen_receipt_and_prev_poll(tmp_path):
    log = PL.GameLog(tmp_path / "g1.jsonl")
    d1 = doc([P(0, "Jumpball", 1, "20:00", "10", "h1", 0, 0), P(1, "JumpShot", 1, "19:40", "10", "h1", 2, 0, True, 2)])
    assert log.ingest(PL.parse_plays(d1), 100, 110) == 2
    d2 = doc(d1["plays"] + [P(2, "PersonalFoul", 1, "19:00", "20", "a1", 2, 0)])
    assert log.ingest(PL.parse_plays(d2), 200, 210) == 1
    rows = [json.loads(x) for x in (tmp_path / "g1.jsonl").read_text().splitlines()]
    assert [r["receipt_ns"] for r in rows] == [110, 110, 210]
    assert rows[2]["prev_poll_ns"] == 110 and rows[2]["athlete_id_1"] == "a1"       # it appeared inside (110, 210]
    assert log.ingest(PL.parse_plays(d2), 300, 310) == 0                             # nothing new, nothing rewritten
    assert len((tmp_path / "g1.jsonl").read_text().splitlines()) == 3


def test_revision_and_removal_are_appended_not_overwritten(tmp_path):
    log = PL.GameLog(tmp_path / "g.jsonl")
    d = doc([P(0, "JumpShot", 1, "19:40", "10", "h1", 2, 0, True, 2), P(1, "JumpShot", 1, "19:20", "20", "a1", 2, 3, True, 3)])
    log.ingest(PL.parse_plays(d), 1, 2)
    d["plays"][1]["awayScore"] = 2
    d["plays"][1]["scoreValue"] = 2
    log.ingest(PL.parse_plays(d), 3, 4)
    log.ingest(PL.parse_plays(doc(d["plays"][:1])), 5, 6)
    kinds = [json.loads(x)["row"] for x in (tmp_path / "g.jsonl").read_text().splitlines()]
    assert kinds == ["play", "play", "revision", "removed"]
    assert PL.GameLog(tmp_path / "g.jsonl").seen["p0"]["receipt_ns"] == 2              # reloadable


def test_observations_feed_a_live_adapter_with_athlete_level_state(tmp_path):
    import datetime as dt
    from lcommon.adapter import WrappedAdapter
    from ncaab_machine.registry import Forecast, GameInputs
    import l3
    log = PL.GameLog(tmp_path / "g7.jsonl")
    pl = [P(0, "Jumpball", 1, "20:00", "10", "h1", 0, 0, text="Jump Ball won by Home")]
    for k in range(5):
        pl.append(P(1 + k, "PersonalFoul", 1, f"{18 - k}:00", "10", "h3", 0, 0))
    pl.append(P(9, "OfficialTVTimeOut", 1, "12:00", None, None, 0, 0, text="Official TV Timeout"))
    log.ingest(PL.parse_plays(doc(pl)), 10 ** 18, 10 ** 18 + 5)
    obs = PL.observations(tmp_path / "g7.jsonl")
    now = dt.datetime.fromtimestamp(10 ** 9, dt.timezone.utc)
    inp = GameInputs("g7", "10", "20", now, "2026-12-01", False, now, now, 1)
    ad = WrappedAdapter("L3", ("M3",), l3.L3Method)
    st = ad.start(inp, Forecast("M3", "t", 0.6, margin={"mean": 3.0, "sd": 11.0}, total={"mean": 146.0, "sd": 17.0}))
    got = []
    for o in obs:
        st, lf = ad.update(st, o)
        got.append(lf)
    assert "h3" in st.builder.snapshot().dq and st.builder.snapshot().player_fouls["h3"] == 5
    trig = [lf.provenance["trigger"] for lf in got if lf]
    assert trig == ["TIP", "MEDIA_TIMEOUT"] and all(lf.received_ns == 10 ** 18 + 5 for lf in got if lf)


def test_default_pairing_table_declares_all_64():
    t = MX.default_pairing_table()
    assert len(t["active"]) == 64 and not t["not_active"]
