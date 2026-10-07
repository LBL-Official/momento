"""ESPN capture: cadence selection, tape contents, dedupe, snapshots, error handling, rebuild from tape."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone

import pytest
from archive_testkit import Clock, espn_tape, load, make_cfg, ns, raw, read_http, resp

from momento_archive import tape as T
from momento_archive.espn import StateRow, normalize_scoreboard
from momento_archive.espn_capture import (DONE, IDLE, LIVE, PREGAME, EspnCapture, as_of, cadence_s, game_phase,
                                          select_cadence, state_rows_from_tape)
from momento_archive.espn import EspnClient

GID = "401901820"                                    # BKN at CHA, 2026-10-06 23:00Z
SUMMARY = load("espn_nba_summary_401898716.json")


def game(**kw) -> dict:
    g = {"game_key": "KXNBAGAME-26OCT06BKNCHA", "sport": "NBA", "espn_game_id": GID, "state": "scheduled",
         "scheduled_start_utc": "2026-10-06T23:00:00Z", "subscribe_from_utc": "2026-10-06T21:30:00Z",
         "subscribe_until_utc": "2026-10-07T07:00:00Z"}
    g.update(kw)
    return g


def utc(h, mi=0, d=6):
    return datetime(2026, 10, d, h, mi, tzinfo=timezone.utc)


# ------------------------------------------------------------------ pure cadence logic


def test_game_phase_windows():
    cfg = make_cfg("/x")
    g = game()
    assert game_phase(g, utc(20), cfg) == IDLE
    assert game_phase(g, utc(21, 30), cfg) == PREGAME
    assert game_phase(g, utc(22, 44), cfg) == PREGAME
    assert game_phase(g, utc(22, 45), cfg) == LIVE                         # start - 15 min
    assert game_phase(g, utc(3, 0, d=7), cfg) == LIVE                      # start + 4 h
    assert game_phase(g, utc(3, 1, d=7), cfg) == IDLE
    assert game_phase(game(state="final"), utc(23, 30), cfg) == DONE
    assert game_phase(game(state="cancelled"), utc(23, 30), cfg) == DONE
    assert game_phase(game(state="postponed"), utc(23, 30), cfg) == IDLE
    assert game_phase(game(scheduled_start_utc=None), utc(23, 30), cfg) == IDLE
    live_row = normalize_scoreboard(load("espn_nba_scoreboard_live_synth_q2.json"), sport="NBA")[0]
    assert game_phase(g, utc(9, 0, d=7), cfg, live_row) == LIVE            # ESPN in-progress wins over the clock
    final_row = normalize_scoreboard(load("espn_nba_scoreboard_final_synth.json"), sport="NBA")[0]
    assert game_phase(g, utc(23, 30), cfg, final_row) == DONE


def test_select_cadence_per_sport_and_date():
    cfg = make_cfg("/x")
    nba_live = ("2026-10-06", game())
    ncaab_live = ("2026-10-06", game(sport="NCAAB", espn_game_id="9", game_key="K2"))
    nba_tomorrow = ("2026-10-07", game(game_key="K3", espn_game_id="3", scheduled_start_utc="2026-10-07T23:00:00Z",
                                       subscribe_from_utc="2026-10-07T21:30:00Z"))
    done = ("2026-10-05", game(game_key="K4", state="final"))
    t = select_cadence([nba_live, ncaab_live, nba_tomorrow, done], utc(23, 10), cfg)
    assert t[("NBA", "2026-10-06")] == (LIVE, 5.0)
    assert t[("NCAAB", "2026-10-06")] == (LIVE, 15.0)                       # the 2.6 MB all-D1 scoreboard polls slower
    assert t[("NBA", "2026-10-07")] == (IDLE, 600.0)
    assert ("NBA", "2026-10-05") not in t                                  # only finished games: not polled
    t = select_cadence([nba_live], utc(22, 0), cfg)
    assert t[("NBA", "2026-10-06")] == (PREGAME, 60.0) and t[("NCAAB", "2026-10-06")] == (IDLE, 600.0)
    t = select_cadence([], utc(12, 0), cfg)                                # nothing registered: today at the idle cadence
    assert t == {("NBA", "2026-10-06"): (IDLE, 600.0), ("NCAAB", "2026-10-06"): (IDLE, 600.0)}
    assert cadence_s(LIVE, "NBA", cfg.__class__(espn_live_scoreboard_s=7.0)) == 7.0


# ------------------------------------------------------------------ rig


class Rig:
    def __init__(self, tmp_path, games=None, start=ns(2026, 10, 6, 23, 10), **cfgkw):
        self.tmp = tmp_path
        self.clk = Clock(start)
        self.cfg = make_cfg(tmp_path, sports=("NBA",), **cfgkw)
        self.tape = espn_tape(tmp_path, self.clk)
        self.board = raw("espn_nba_scoreboard_live_synth_q2.json")
        self.summary = json.dumps(SUMMARY).encode()
        self.fail: dict | None = None           # {'mode': 'status'|'raise', 'status': 500, 'scope': 'scoreboard'|'summary'|None}
        self.calls: list[str] = []
        self.games = [("2026-10-06", game())] if games is None else games
        self.client = EspnClient(self.cfg, transport=self.transport, tape=self.tape, sleep=self.clk.sleep,
                                 mono=self.clk.mono)
        self.cap = EspnCapture(self.cfg, self.client, lambda: self.games, tape=self.tape,
                               clock=lambda: self.clk.seconds)
        self.cap.registry_refresh_s = 0.0

    def transport(self, url, headers, timeout):
        self.calls.append(url)
        kind = "summary" if "/summary" in url else "scoreboard"
        f = self.fail
        if f and f.get("scope") in (None, kind):
            if f["mode"] == "raise":
                raise ConnectionError("network is down")
            return resp({"error": "x"}, f.get("status", 500))
        return resp(self.summary if kind == "summary" else self.board)

    def run(self, seconds: int, step_s: float = 1.0):
        for _ in range(int(seconds / step_s)):
            self.cap.step()
            self.clk.advance(step_s)

    def n(self, kind: str) -> int:
        return sum(1 for u in self.calls if kind in u)

    def tape_http(self):
        self.tape.flush()
        return read_http(self.tmp / "tape" / "espn")


# ------------------------------------------------------------------ cadence in action


def test_live_window_polls_scoreboard_every_5s_and_summary_every_30s(tmp_path):
    r = Rig(tmp_path)
    r.run(60)
    assert r.n("/scoreboard?dates=20261006") == 12                          # t = 0, 5, ... 55
    assert r.n("/summary?event=401901820") == 2                             # t = 0, 30
    assert r.cap.mode == LIVE and r.cap.live_games == [GID]
    assert r.cap.health()["last_ok"]["scoreboard_live"] is not None


def test_pregame_polls_every_60s_and_idle_every_600s(tmp_path):
    r = Rig(tmp_path, start=ns(2026, 10, 6, 22, 0))
    r.board = raw("espn_nba_scoreboard_20261006.json")                              # pre-tip: STATUS_SCHEDULED
    r.run(180)
    assert r.n("dates=20261006") == 3 and r.n("/summary") == 0 and r.cap.mode == PREGAME
    r2 = Rig(tmp_path / "idle", start=ns(2026, 10, 6, 15, 0))
    r2.board = raw("espn_nba_scoreboard_20261006.json")
    r2.run(1300, step_s=10)
    assert r2.n("dates=20261006") == 3 and r2.cap.mode == IDLE              # t = 0, 600, 1200


def test_ncaab_live_scoreboard_uses_the_slower_cadence(tmp_path):
    g = ("2026-10-06", game(sport="NCAAB", game_key="C1", espn_game_id="555"))
    r = Rig(tmp_path, games=[g])
    r.cfg = make_cfg(tmp_path, sports=("NCAAB",))
    r.cap.cfg = r.cfg
    r.client.config = r.cfg
    r.run(60)
    assert r.n("mens-college-basketball/scoreboard") == 4                   # t = 0, 15, 30, 45


# ------------------------------------------------------------------ tape contents


def test_identical_scoreboard_bodies_are_recorded_deduped_and_state_rows_keep_every_poll_time(tmp_path):
    r = Rig(tmp_path)
    r.run(30)
    recs = [(m, b) for m, b, _ in r.tape_http() if "/scoreboard" in m["url"]]
    assert len(recs) == 6
    assert recs[0][0].get("deduped_sha256") is None and recs[0][1] == r.board       # first body stored in full
    assert all(m.get("deduped_sha256") and b == b"" and m["deduped_len"] == len(r.board) for m, b in recs[1:])
    rows = r.cap.store.states(GID)
    assert len(rows) == 6 and len({x.recv_wall_ns for x in rows}) == 6              # one row per poll, none lost
    assert [x.recv_wall_ns - rows[0].recv_wall_ns for x in rows] == [i * 5_000_000_000 for i in range(6)]
    r.board = raw("espn_nba_scoreboard_live_synth_q3.json")                        # a changed body is stored in full again
    r.run(10)
    again = [(m, b) for m, b, _ in r.tape_http() if "/scoreboard" in m["url"]][6]
    assert again[0].get("deduped_sha256") is None and again[1] == r.board


def test_raw_bodies_land_on_the_tape_with_request_and_response_timestamps_and_the_tape_verifies(tmp_path):
    r = Rig(tmp_path)
    r.run(12)
    r.tape.close()
    recs = read_http(tmp_path / "tape" / "espn")
    assert recs
    for meta, body, rec in recs:
        for k in ("source", "method", "url", "status", "date_header", "req_start_wall_ns", "req_start_mono_ns",
                  "resp_recv_wall_ns", "resp_recv_mono_ns", "attempt", "error"):
            assert k in meta, k
        assert meta["source"] == "espn" and meta["method"] == "GET" and meta["status"] == 200 and meta["error"] is None
        assert meta["resp_recv_wall_ns"] >= meta["req_start_wall_ns"]
        assert rec.wall_ns == meta["resp_recv_wall_ns"] and rec.mono_ns == meta["resp_recv_mono_ns"]
        assert meta["url"].startswith("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/")
    assert all(rep.ok for rep in T.verify_stream(tmp_path / "tape" / "espn"))


def test_summary_bodies_are_full_snapshots_or_plays_deltas_with_the_documented_reasons(tmp_path):
    r = Rig(tmp_path)
    r.run(330)                                                                      # FIRST ... INTERVAL (300 s)
    r.board = raw("espn_nba_scoreboard_live_synth_q3.json")                         # period 2 -> 3
    r.run(60)
    recs = [(m, b) for m, b, _ in r.tape_http() if "/summary" in m["url"]]
    kinds = [(m["body_kind"], m.get("snapshot_reason")) for m, _ in recs]
    full = [k for k in kinds if k[0] == "FULL"]
    assert [k[1] for k in full] == ["FIRST", "INTERVAL", "PERIOD_CHANGE"]
    assert kinds[0] == ("FULL", "FIRST")
    # between snapshots the 30 s polls are deltas: nothing new => empty plays, labelled and traceable to the source body
    deltas = [(m, json.loads(b)) for m, b in recs if m["body_kind"] == "PLAYS_DELTA"]
    assert len(deltas) >= 8 and all(d["_body_kind"] == "PLAYS_DELTA" and d["plays"] == [] for _, d in deltas)
    assert all(len(m["source_sha256"]) == 64 and m["source_len"] == len(r.summary) for m, _ in deltas)
    first_full = recs[0][1]
    assert first_full == r.summary                                                  # FULL is the verbatim response


def test_new_plays_appear_in_the_delta_and_in_the_rebuilt_plays_table(tmp_path):
    r = Rig(tmp_path)
    r.run(35)
    extra = copy.deepcopy(SUMMARY["plays"][-1])
    extra["id"], extra["sequenceNumber"], extra["text"] = "NEWPLAY1", "791", "synthetic new play"
    r.summary = json.dumps({**SUMMARY, "plays": SUMMARY["plays"] + [extra]}).encode()
    r.run(30)
    r.tape.close()
    deltas = [json.loads(b) for m, b, _ in read_http(tmp_path / "tape" / "espn") if m.get("body_kind") == "PLAYS_DELTA"]
    assert [p["id"] for d in deltas for p in d["plays"]] == ["NEWPLAY1"]            # exactly once, never repeated
    reb = state_rows_from_tape(tmp_path)
    ids = [p.play_id for p in reb.plays]
    assert len(ids) == 37 and len(set(ids)) == 37 and ids[-1] == "NEWPLAY1"
    assert [p.play_id for p in r.cap.store.plays(GID)] == ids


def test_final_triggers_a_full_summary_and_one_resnapshot_then_polling_stops(tmp_path):
    r = Rig(tmp_path)
    r.run(100)
    r.board = raw("espn_nba_scoreboard_final_synth.json")
    r.run(900)
    recs = [(m, b) for m, b, _ in r.tape_http() if "/summary" in m["url"]]
    reasons = [m["snapshot_reason"] for m, _ in recs if m["body_kind"] == "FULL"]
    assert reasons == ["FIRST", "FINAL", "FINAL_RESNAPSHOT"]
    n_before = r.n("/summary")
    r.run(300)
    assert r.n("/summary") == n_before                                              # finished games are not polled
    assert r.cap.mode in (IDLE, DONE)


def test_old_finished_games_are_not_summarised_after_a_restart(tmp_path):
    g = game(scheduled_start_utc="2026-10-05T23:00:00Z", subscribe_from_utc="2026-10-05T21:30:00Z")
    r = Rig(tmp_path, games=[("2026-10-06", g)], start=ns(2026, 10, 6, 23, 10))
    r.board = raw("espn_nba_scoreboard_final_synth.json")
    r.run(30)
    assert r.n("/summary") == 0


# ------------------------------------------------------------------ errors never escape


def test_network_errors_are_recorded_counted_and_never_raised(tmp_path):
    r = Rig(tmp_path)
    r.fail = {"mode": "raise"}
    r.run(40)                                                                        # a 40 s outage
    c = r.cap.health()["counters"]
    assert c["loop_exceptions"] == 0 and c["scoreboard_err"] >= 2 and c["scoreboard_ok"] == 0
    assert r.cap.consecutive_errors >= 2 and "HTTP 0" in r.cap.last_error and "ConnectionError" in r.cap.last_error
    r.fail = {"mode": "status", "status": 503}
    r.run(40)
    r.fail = None
    r.run(600)                                                                       # recovers on its own, with backoff
    assert r.cap.consecutive_errors == 0 and r.cap.counters["scoreboard_ok"] > 0
    assert r.cap.store.latest(GID) is not None
    http = r.tape_http()
    bad = [m for m, b, _ in http if m["status"] != 200]
    assert any(m["status"] == 0 and "ConnectionError" in m["error"] for m in bad)
    assert any(m["status"] == 503 for m in bad)
    assert all(b == b"" for m, b, _ in http if m["status"] == 0)                     # transport error: empty body, error text in meta
    # failed polls back off instead of hammering: far fewer requests than one per second
    assert r.n("scoreboard") < 400


def test_summary_failures_are_recorded_as_error_records(tmp_path):
    r = Rig(tmp_path)
    r.run(5)
    r.fail = {"mode": "status", "status": 500, "scope": "summary"}
    r.run(70)
    http = [(m, b) for m, b, _ in r.tape_http() if "/summary" in m["url"]]
    errs = [m for m, _ in http if m["status"] == 500]
    assert errs and all(m["body_kind"] == "ERROR" for m in errs)
    assert r.cap.counters["summary_err"] == len(errs) and r.cap.counters["loop_exceptions"] == 0


def test_registry_loader_failure_and_disk_critical_do_not_stop_capture(tmp_path):
    r = Rig(tmp_path)
    r.cap.registry = lambda: (_ for _ in ()).throw(RuntimeError("registry boom"))
    r.cap._reg_cache = []
    r.run(10)
    assert r.cap.counters["loop_exceptions"] == 0 and "registry" in r.cap.last_error
    r2 = Rig(tmp_path / "d")
    r2.cap.disk_ok = lambda: False
    r2.run(40)
    assert r2.n("/summary") == 0 and r2.cap.counters["summary_skipped_disk"] > 0 and r2.n("/scoreboard?dates=20261006") > 0


def test_step_swallows_an_unexpected_bug(tmp_path):
    r = Rig(tmp_path)
    r.cap._poll_scoreboard = lambda *a, **k: (_ for _ in ()).throw(ValueError("bug"))
    out = r.cap.step()
    assert r.cap.counters["loop_exceptions"] == 1 and out["mode"] and "bug" in r.cap.last_error


# ------------------------------------------------------------------ rebuild from the tape


def _key(rows):
    return [(x.espn_game_id, x.rec_idx, x.recv_wall_ns, x.recv_mono_ns, x.state_key(), x.home_code, x.away_code, x.source)
            for x in rows]


def test_state_rows_are_regenerable_from_the_tape_and_identical_to_the_live_rows(tmp_path):
    r = Rig(tmp_path)
    r.run(100)
    r.board = raw("espn_nba_scoreboard_live_synth_q3.json")
    r.run(100)
    live_states = [x for gid in sorted(r.cap.store.game_ids()) for x in r.cap.store.states(gid)]
    live_plays = r.cap.store.plays(GID)
    r.tape.close()
    reb = state_rows_from_tape(tmp_path)
    assert reb.n_deduped > 30 and reb.n_full_summaries >= 2 and reb.n_delta_summaries > 3 and not reb.issues and reb.n_errors == 0
    assert sorted(_key(reb.states)) == sorted(_key(live_states))
    assert [(p.play_id, p.rec_idx, p.recv_wall_ns) for p in reb.plays] == [(p.play_id, p.rec_idx, p.recv_wall_ns) for p in live_plays]
    # deterministic: the same tape gives the same rows every time, from any accepted `paths` form
    again = state_rows_from_tape(T.list_segments(tmp_path / "tape" / "espn"))
    assert _key(again.states) == _key(reb.states) and again.plays == reb.plays
    assert _key(state_rows_from_tape(tmp_path / "tape" / "espn").states) == _key(reb.states)
    # deduped polls still carry their own receive time and rec_idx
    g = reb.states_for(GID)
    assert len({x.rec_idx for x in g}) == len(g) and [x.recv_wall_ns for x in g] == sorted(x.recv_wall_ns for x in g)
    assert {x.period for x in g} == {2, 3}


def test_rebuild_reports_a_missing_dedupe_base_and_skips_errors(tmp_path):
    clk = Clock()
    tape = espn_tape(tmp_path, clk)
    from momento_archive.http_common import HttpFetcher
    f = HttpFetcher(source="espn", transport=lambda u, h, t: resp(raw("espn_nba_scoreboard_20261006.json")), tape=tape,
                    sleep=clk.sleep, mono=clk.mono)
    url = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=20261006"
    f.get(url, dedupe=True)
    f.get(url, dedupe=True)
    tape.flush()
    # simulate a lost base: a tape that starts with the deduped record
    tape.close()
    segs = T.list_segments(tmp_path / "tape" / "espn")
    reb = state_rows_from_tape(segs)
    assert len(reb.states) == 8 and not reb.issues
    recs = [(T.parse_http_resp(x.payload)) for s in segs for x in T.read_segment(s).records if x.kind == T.KIND_HTTP_RESP]
    from momento_archive.espn_capture import TapeDecoder
    dec = TapeDecoder()
    out = dec.feed(recs[1][0], recs[1][1], 1, 1, 1)                                  # deduped record without its base
    assert out.issue == "DEDUPE_BASE_MISSING" and out.states == []


# ------------------------------------------------------------------ as_of


def test_as_of_returns_the_last_row_at_or_before_with_its_age_and_never_interpolates(tmp_path):
    r = Rig(tmp_path)
    r.run(30)
    rows = r.cap.store.states(GID)
    t0 = rows[0].recv_wall_ns
    assert r.cap.as_of(GID, t0 - 1) == (None, None)
    row, age = r.cap.as_of(GID, t0)
    assert row is rows[0] and age == 0
    row, age = r.cap.as_of(GID, t0 + 7_300_000_000)                                  # between the 5 s and 10 s polls
    assert row is rows[1] and age == 2_300_000_000 and row.clock_s == 342.0
    row, age = r.cap.as_of(GID, rows[-1].recv_wall_ns + 3_600_000_000_000)           # an hour later: stale, still the last row
    assert row is rows[-1] and age == 3_600_000_000_000
    assert r.cap.as_of("nope", t0) == (None, None)
    assert as_of(rows, t0 + 5_000_000_000)[0] is rows[1]                              # module-level form for tape-rebuilt rows
    assert as_of([], 5) == (None, None)
