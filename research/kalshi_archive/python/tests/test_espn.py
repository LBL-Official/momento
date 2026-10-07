"""ESPN normalizers (real saved fixtures) and the honest client."""

from __future__ import annotations

import json

import pytest
from archive_testkit import UA, Clock, espn_tape, load, make_cfg, raw, read_http, resp

from momento_archive import tape as T
from momento_archive.espn import (EspnClient, normalize_plays, normalize_scoreboard, normalize_summary_state,
                                  parse_clock, registry_state, trim_summary_for_delta)


# ------------------------------------------------------------------ clock / status parsing


@pytest.mark.parametrize("raw_clock,want", [("12:00", 720.0), ("5:42", 342.0), ("0:09", 9.0), ("8.8", 8.8), ("0.0", 0.0),
                                            ("19:47", 1187.0), ("0:00", 0.0), ("1:05.5", 65.5), ("", None),
                                            (None, None), ("End of 1st", None), ("--", None), (342, 342.0)])
def test_parse_clock(raw_clock, want):
    assert parse_clock(raw_clock) == want


def test_clock_s_is_seconds_remaining_and_null_before_tip():
    live = normalize_scoreboard(load("espn_nba_scoreboard_live_synth_q2.json"), sport="NBA")[0]
    assert (live.period, live.clock_display, live.clock_s) == (2, "5:42", 342.0)
    assert (live.status_name, live.status_state, live.registry_state) == ("STATUS_IN_PROGRESS", "in", "live")
    assert (live.home_score, live.away_score) == (58, 55)
    pre = normalize_scoreboard(load("espn_nba_scoreboard_20261006.json"), sport="NBA")[0]
    assert (pre.period, pre.clock_s, pre.registry_state) == (0, None, "scheduled")      # 0.0 before tip is not a clock
    fin = normalize_scoreboard(load("espn_nba_scoreboard_final_synth.json"), sport="NBA")[0]
    assert (fin.registry_state, fin.completed, fin.clock_s, fin.period) == ("final", True, 0.0, 4)
    q3 = normalize_scoreboard(load("espn_nba_scoreboard_live_synth_q3.json"), sport="NBA")[0]
    assert (q3.period, q3.clock_s) == (3, 720.0)


def test_status_precedence_postponed_cancel_final():
    assert registry_state("STATUS_POSTPONED", "post", False) == "postponed"
    assert registry_state("STATUS_CANCELED", "post", False) == "cancelled"
    assert registry_state("STATUS_FINAL", "post", True) == "final"
    assert registry_state(None, None, False) == "scheduled"


# ------------------------------------------------------------------ scoreboard (real NBA)


def test_nba_scoreboard_normalisation_from_the_real_fixture():
    rows = normalize_scoreboard(load("espn_nba_scoreboard_20261006.json"), sport="NBA")
    assert [r.espn_game_id for r in rows] == ["401901820", "401898389", "401914128", "401898390"]
    r = {x.espn_game_id: x for x in rows}
    bkn = r["401901820"]
    assert (bkn.home_abbr, bkn.home_code, bkn.home_team_id) == ("CHA", "CHA", "30")
    assert (bkn.away_abbr, bkn.away_code, bkn.away_team_id) == ("BKN", "BKN", "17")
    assert bkn.start_time_utc == "2026-10-06T23:00:00Z"            # ESPN sends 2026-10-06T23:00Z
    assert bkn.status_detail and bkn.completed is False and bkn.season_type == 1
    assert bkn.neutral_site is False and r["401898389"].neutral_site is True
    assert r["401898389"].venue_name == "BOK Center"
    # ESPN alias abbreviations keep the raw value and expose the canonical Kalshi code
    gs = r["401898390"]
    assert (gs.home_abbr, gs.home_code) == ("GS", "GSW")
    ut = r["401914128"]
    assert (ut.home_abbr, ut.home_code) == ("UTAH", "UTA")
    no = r["401898389"]
    assert (no.away_abbr, no.away_code) == ("NO", "NOP")
    assert all(x.sport == "NBA" and x.source == "scoreboard" and x.home_score == 0 for x in rows)


def test_nba_final_scoreboard_with_late_game_and_ny_alias():
    rows = {r.espn_game_id: r for r in normalize_scoreboard(load("espn_nba_scoreboard_20261005.json"), sport="NBA")}
    assert len(rows) == 5 and all(r.registry_state == "final" for r in rows.values())
    assert rows["401914101"].away_abbr == "NY" and rows["401914101"].away_code == "NYK"
    assert (rows["401898716"].home_score, rows["401898716"].away_score) == (103, 127)
    assert rows["401898716"].start_time_utc == "2026-10-06T02:00:00Z"


def test_garbage_and_partial_scoreboards_never_raise():
    assert normalize_scoreboard(None) == [] and normalize_scoreboard({}) == [] and normalize_scoreboard([]) == []
    assert normalize_scoreboard({"events": [{"id": "1"}, {"competitions": []}, {"id": "2", "competitions": [{}]}]}) == []
    odd = {"events": [{"id": "9", "date": "2026-10-06T23:00Z", "competitions": [{"competitors": [
        {"homeAway": "home", "team": {"id": "1"}, "score": "x"}, {"homeAway": "away", "team": {}}]}]}]}
    r = normalize_scoreboard(odd, sport="NBA")[0]
    assert r.home_score is None and r.away_code is None and r.status_name is None and r.clock_s is None


def test_ncaab_scoreboard_normalisation_from_the_real_fixture():
    rows = normalize_scoreboard(load("espn_ncaab_scoreboard_20260110.json"), sport="NCAAB")
    assert len(rows) == 6
    r = {x.espn_game_id: x for x in rows}
    tcu = r["401827612"]
    assert (tcu.home_abbr, tcu.home_code, tcu.away_code, tcu.home_score, tcu.away_score) == ("TCU", "TCU", "ARIZ", 73, 86)
    assert tcu.home_location == "TCU" and tcu.away_location == "Arizona" and tcu.away_name == "Arizona Wildcats"
    assert tcu.period == 2 and tcu.registry_state == "final" and tcu.season_type == 2
    assert r["401822893"].home_code == "CONN"
    assert normalize_scoreboard(load("espn_ncaab_scoreboard_20261006_empty.json"), sport="NCAAB") == []


# ------------------------------------------------------------------ plays / summary


def test_nba_plays_from_the_real_summary_fixture():
    s = load("espn_nba_summary_401898716.json")
    plays = normalize_plays(s)
    assert len(plays) == 36                                         # 30 first + 6 last of 522 in the original
    p0 = plays[0]
    assert (p0.espn_game_id, p0.play_id, p0.sequence_number, p0.period, p0.clock_display, p0.clock_s) == (
        "401898716", "4018987164", 4, 1, "12:00", 720.0)
    assert (p0.type_text, p0.type_id, p0.home_score, p0.away_score, p0.team_id) == ("Jumpball", "615", 0, 0, "23")
    assert p0.wallclock_utc == "2026-10-06T01:52:43Z" and p0.wallclock_ns == 1_791_251_563_000_000_000
    assert p0.scoring_play is False and p0.period_display == "1st Quarter"
    last = plays[-1]
    # real ESPN quirk worth keeping visible: the End Game play carries home 100 while the final score is 103
    assert (last.type_text, last.clock_s, last.home_score, last.away_score) == ("End Game", 0.0, 100, 127)
    ids = [p.play_id for p in plays]
    assert len(set(ids)) == len(ids)
    assert [p.sequence_number for p in plays] == sorted(p.sequence_number for p in plays)


def test_ncaab_plays_use_long_sequence_numbers_and_halves():
    plays = normalize_plays(load("espn_ncaab_summary_401820657.json"))
    p = next(x for x in plays if x.scoring_play)
    assert p.sequence_number is not None and p.sequence_raw == str(p.sequence_number)
    assert p.period in (1, 2) and p.period_display in ("1st Half", "2nd Half") and p.score_value in (1, 2, 3)
    assert p.wallclock_utc and p.clock_s is not None and p.home_score is not None


def test_summary_state_from_header_and_delta_trim_roundtrip():
    s = load("espn_nba_summary_401898716.json")
    st = normalize_summary_state(s, sport="NBA")
    assert (st.espn_game_id, st.registry_state, st.home_score, st.away_score, st.source) == ("401898716", "final", 103, 127, "summary")
    assert (st.home_code, st.away_code, st.start_time_utc) == ("SAC", "LAL", "2026-10-06T02:00:00Z")
    seen = {p.play_id for p in normalize_plays(s)[:30]}
    delta = trim_summary_for_delta(s, seen)
    assert delta["_body_kind"] == "PLAYS_DELTA" and len(delta["plays"]) == 6 and "boxscore" not in delta
    again = normalize_plays(json.loads(json.dumps(delta)))                  # a delta decodes like a summary
    assert [p.play_id for p in again] == [p.play_id for p in normalize_plays(s)[30:]]
    assert normalize_summary_state(json.loads(json.dumps(delta)), sport="NBA").away_score == 127


# ------------------------------------------------------------------ client


class Net:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, dict(headers)))
        r = self.responses[min(len(self.calls), len(self.responses)) - 1]
        if isinstance(r, Exception):
            raise r
        return r


def make_client(net, clk, tmp_path=None, tape=None, **kw):
    return EspnClient(make_cfg(tmp_path or "/nonexistent", **kw), transport=net, tape=tape, sleep=clk.sleep, mono=clk.mono)


def test_urls_and_honest_headers():
    clk = Clock()
    net = Net(resp({"events": []}))
    c = make_client(net, clk)
    c.scoreboard("NBA", "2026-10-06", dedupe=False)
    c.scoreboard("NCAAB", __import__("datetime").date(2026, 1, 10), dedupe=False)
    c.summary("NBA", "401898716")
    c.summary("NCAAB", "401820657")
    urls = [u for u, _ in net.calls]
    assert urls[0] == "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=20261006"
    assert urls[1] == ("https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/"
                       "scoreboard?dates=20260110&groups=50&limit=300")
    assert urls[2].endswith("/basketball/nba/summary?event=401898716")
    assert urls[3].endswith("/basketball/mens-college-basketball/summary?event=401820657")
    for _, h in net.calls:
        assert h == {"User-Agent": UA, "Accept": "application/json"}


def test_retry_backoff_on_5xx_and_errors_are_returned_not_raised():
    clk = Clock()
    net = Net(resp({}, 503), TimeoutError("timed out"), resp(load("espn_nba_scoreboard_20261006.json")))
    c = make_client(net, clk)
    t0 = clk.mono()
    res = c.scoreboard("NBA", "2026-10-06", dedupe=False)
    assert res.ok and res.attempts == 3 and len(normalize_scoreboard(res.json(), sport="NBA")) == 4
    assert clk.mono() - t0 >= 3.0                                      # 1 s + 2 s backoff
    c2 = make_client(Net(TimeoutError("boom")), clk)
    res = c2.scoreboard("NBA", "2026-10-06", max_attempts=1, dedupe=False)
    assert (res.status, res.ok) == (0, False) and "TimeoutError" in res.error and res.json() is None
    with pytest.raises(Exception):
        res.raise_for_status()


def test_scoreboard_polls_are_recorded_and_identical_bodies_are_deduped(tmp_path):
    clk = Clock()
    tape = espn_tape(tmp_path, clk)
    body = raw("espn_nba_scoreboard_20261006.json")
    other = raw("espn_nba_scoreboard_live_synth_q2.json")
    net = Net(resp(body), resp(body), resp(other), resp(other), resp(body))
    c = make_client(net, clk, tmp_path, tape)
    results = []
    for _ in range(5):
        clk.advance(5)
        results.append(c.scoreboard("NBA", "2026-10-06"))
    tape.close()
    recs = read_http(tmp_path / "tape" / "espn")
    assert [m.get("deduped_sha256") is not None for m, _, _ in recs] == [False, True, False, True, False]
    full = [b for _, b, _ in recs]
    assert full[0] == body and full[1] == b"" and full[2] == other and full[3] == b"" and full[4] == body
    assert recs[1][0]["deduped_len"] == len(body) and len(recs[1][0]["deduped_sha256"]) == 64
    assert results[1].deduped and results[1].body == body                      # callers still see the bytes
    ts = [m["resp_recv_wall_ns"] for m, _, _ in recs]
    assert ts == sorted(ts) and all(m["resp_recv_wall_ns"] >= m["req_start_wall_ns"] for m, _, _ in recs)
    assert all(r.ok for r in T.verify_stream(tmp_path / "tape" / "espn"))


def test_dedupe_base_is_only_a_body_that_reached_the_tape(tmp_path):
    clk = Clock()
    tape = espn_tape(tmp_path, clk)
    body = raw("espn_nba_scoreboard_20261006.json")
    c = make_client(Net(resp(body), resp(body)), clk, tmp_path, tape)
    c.scoreboard("NBA", "2026-10-06", record=False)                    # discovery-style fetch: not on the tape
    r = c.scoreboard("NBA", "2026-10-06")                              # first recorded poll must carry the full body
    assert not r.deduped
    tape.close()
    assert read_http(tmp_path / "tape" / "espn")[0][1] == body
