import json, pytest
from lcommon.chain import Chain, record_game
import l3, l8
from helpers import *


def plays_with_two_timeouts(resume_gap_s=100):
    P = []
    P.append(play("JumpShot", 2, 1150, H, "h1", 2, 0, scoring=True, value=2, wall=1000 * NS))
    P.append(play("OfficialTVTimeOut", 2, 960, None, None, 2, 0, wall=1100 * NS))
    P.append(play("JumpShot", 2, 950, A, "a1", 2, 3, scoring=True, value=3, wall=(1100 + resume_gap_s) * NS))
    P.append(play("OfficialTVTimeOut", 2, 720, None, None, 2, 3, wall=1500 * NS))
    P.append(play("JumpShot", 2, 710, H, "h2", 4, 3, scoring=True, value=2, wall=1700 * NS))
    return P


def run(tmp_path, **kw):
    ch = Chain(tmp_path / "chain.jsonl")
    rows = record_game(ch, plays_with_two_timeouts(**kw.pop("g", {})), "g1", H, A, contract(), **kw)
    return ch, rows


def test_rows_chain_verify_and_label(tmp_path):
    ch, rows = run(tmp_path)
    assert [r["body"]["first_2h_media_timeout"] for r in rows] == [True, False]
    assert all(r["body"]["status"] == "SERVED" and r["body"]["pit_basis"] == "reconstructed" and r["body"]["published"] for r in rows)
    assert ch.verify()["ok"] and Chain(tmp_path / "chain.jsonl").verify()["ok"]
    b = rows[0]["body"]
    assert b["first_receipt_ns"] == 1100 * NS + 60 * NS and b["deadline_ns"] == min(b["first_receipt_ns"] + 90 * NS, b["play_resume_receipt_ns"])


def test_tamper_and_duplicate_detected(tmp_path):
    ch, rows = run(tmp_path)
    with pytest.raises(ValueError):
        ch.append(rows[0]["key"], {})
    lines = (tmp_path / "chain.jsonl").read_text().splitlines()
    d = json.loads(lines[0]); d["body"]["score"] = [99, 0]
    (tmp_path / "chain.jsonl").write_text("\n".join([json.dumps(d)] + lines[1:]) + "\n")
    assert Chain(tmp_path / "chain.jsonl").verify() == {"ok": False, "first_bad_seq": 0, "n": 2}


def test_rerun_is_insert_only(tmp_path):
    P = plays_with_two_timeouts()
    ch = Chain(tmp_path / "chain.jsonl")
    record_game(ch, P, "g1", H, A, contract())
    again = record_game(ch, P, "g1", H, A, contract())
    assert again == [] and len(ch.rows) == 2


def test_late_compute_and_play_resumed_are_missed_rows(tmp_path):
    ch, rows = run(tmp_path, runtime_fn=lambda s: 200.0)               # slow host: ready 200 s after receipt
    assert all(r["body"]["status"] == "MISSED_OPPORTUNITY" and not r["body"]["published"] for r in rows)
    assert rows[0]["body"]["forecasts"]["L3"]["p_home"] is not None          # computed for audit, not published
    assert {r["body"]["miss_reason"] for r in rows} <= {"LATE_COMPUTE", "PLAY_RESUMED"}
    ch2, rows2 = run(tmp_path / "b", runtime_fn=lambda s: 50.0, g={"resume_gap_s": 20})    # play resumes 20 s after the trigger: a 50 s forecast is too late
    assert rows2[0]["body"]["miss_reason"] == "PLAY_RESUMED"


def test_chain_replay_summary_and_rerun_appends_nothing(tmp_path):
    """The replay-script path on one scripted game, run twice: second pass appends nothing; summary reports reconstructed receipts."""
    from lcommon.chain_replay import summarize
    P = plays_with_two_timeouts()
    ch = Chain(tmp_path / "chain.jsonl")
    for _ in range(2):
        record_game(ch, P, "g1", H, A, contract(), methods=("L3", "L8"))
    ch = Chain(tmp_path / "chain.jsonl")
    s = summarize(ch)
    assert s["rows"] == 2 and s["games_with_first_2h_row"] == 1 and s["pit_basis"] == {"reconstructed": 2} and s["verify"]["ok"]
    assert len((tmp_path / "chain.jsonl").read_text().splitlines()) == 2
