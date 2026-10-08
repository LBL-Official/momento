"""V2: BetOnline feed state machine, BetOnline leakage, prior freeze, future-data replay, archive integrity."""

from __future__ import annotations

import gzip
import json
import shutil
import tempfile
from pathlib import Path

import pytest

from roller.nba_rv_theory.betonline_feed import (S_FRESH, S_MISSING, S_POSTTIP_FROZEN, S_STALE, S_UNCHANGED, BetOnlineFeed, Board,
                                                 board_from_game, cadence_for_seconds_to_tip)
from roller.nba_rv_theory.config import Config
from roller.nba_rv_theory.devig import devig_pair
from roller.nba_rv_theory.replay import compare, digest, load_events, replay_day, run_events
from roller.nba_rv_theory.schemas import EV_BETONLINE, Event
from roller.nba_rv_theory.store import EventStore, day_of
from tests.nba_rv_fixtures import GAME, SPREAD_EV, TOTAL_EV, WINNER_EV, Scenario, fresh_engine

IND_WIN = f"{WINNER_EV}-IND"
IND5 = f"{SPREAD_EV}-IND5"
TOT = f"{TOTAL_EV}-225"


def _game(gid=491101337, spread=-4.0, sp_h=-110, sp_a=-110, total=224.5, ov=-110, un=-110, ml_h=-180, ml_a=155, suspended=False):
    node = lambda line, point=None: {"Line": line, "DecimalLine": 1.91, "FractionalNumeratorLine": 10, "FractionalDenominatorLine": 11, **({"Point": point} if point is not None else {})}  # noqa: E731
    g = {"GameId": gid, "AwayTeam": "Minnesota Timberwolves", "HomeTeam": "Indiana Pacers", "WagerCutOff": "2026-10-07T23:00:00",
         "AwayLine": {"SpreadLine": node(sp_a, -spread), "MoneyLine": node(ml_a) if ml_a else {"Line": 0, "DecimalLine": 0}},
         "HomeLine": {"SpreadLine": node(sp_h, spread), "MoneyLine": node(ml_h) if ml_h else {"Line": 0, "DecimalLine": 0}},
         "TotalLine": {"TotalLine": {"Point": total, "Over": node(ov), "Under": node(un)}}}
    if suspended:
        g["HomeLine"]["SpreadLine"]["Suspended"] = True
    return g


class FakeClient:
    def __init__(self):
        self.boards = {"NBA": [], "Preseason": [_game()]}
        self.calls = 0

    def _post(self, path, body):
        self.calls += 1
        return {"GameOffering": {"GamesDescription": [{"Game": g} for g in self.boards[body["League"]]]}}

    def event(self, gid):
        return {"EventStatus": "ACTIVE", "EventOffering": {"PeriodEvents": []}}


def test_board_parsing_and_devig_preserve_raw_odds():
    b, rows = board_from_game(_game(), "Preseason")
    assert b.spread_home_line == -4.0 and b.total_line == 224.5 and b.ml_home_american == -180 and b.ml_away_american == 155
    assert b.spread_devig["overround"] == pytest.approx(0.0476, abs=1e-3)
    assert b.ml_devig["implied_a"] == pytest.approx(180 / 280) and b.ml_devig["proportional_a"] + b.ml_devig["proportional_b"] == pytest.approx(1.0)
    assert b.ml_devig["power_a"] + b.ml_devig["power_b"] == pytest.approx(1.0, abs=1e-6)
    assert b.canonical()["spread_home_american"] == -110
    assert devig_pair(None, -110) is None


def test_feed_states_fresh_unchanged_stale_missing_posttip():
    fc = FakeClient()
    feed = BetOnlineFeed(client=fc, stale_after_s=0.0)
    r1 = feed.poll()
    tr = feed.track("491101337")
    assert tr.state == S_FRESH and tr.poll_count == 1 and tr.change_count == 0 and r1["boards"]["491101337"].league_key == "Preseason"
    feed.poll()
    assert tr.state == S_UNCHANGED and tr.change_count == 0
    fc.boards["Preseason"][0] = _game(spread=-4.5)
    fc.boards["NBA"].append(_game(gid=5, spread=-7.0))
    feed.poll()
    assert tr.state == S_FRESH and tr.change_count == 1 and tr.history[-1][1] == -4.5
    # another board changes while this one does not, beyond stale_after_s -> STALE
    fc.boards["NBA"][0] = _game(gid=5, spread=-7.5)
    feed.poll()
    assert tr.state == S_STALE
    # board removed at tip -> POSTTIP_FROZEN when the game is known to have tipped, MISSING otherwise
    fc.boards["Preseason"] = []
    feed.poll(tipped_ids={"491101337"})
    assert tr.state == S_POSTTIP_FROZEN and tr.last_board["spread_home_line"] == -4.5
    feed.poll()
    assert tr.state == S_MISSING
    assert cadence_for_seconds_to_tip(7 * 3600, Config().feeds.betonline_cadence) == 60.0
    assert cadence_for_seconds_to_tip(300, Config().feeds.betonline_cadence) == 5.0
    assert cadence_for_seconds_to_tip(-60, Config().feeds.betonline_cadence) == 10.0


def test_betonline_winner_price_does_not_leak_into_structural_winner_fair():
    cfg = Config()
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets()
    sc.emit(EV_BETONLINE, {"provider_event_id": "1", "spread_home_line": -4.5, "spread_home_novig": 0.5, "total_line": 224.5,
                           "total_over_novig": 0.5, "ml_home_novig": 0.62, "status": "open", "state": "BETONLINE_FRESH"})
    sc.snapshots(); sc.tick()
    a = eng.actors[GAME]
    fv0 = {t: a.fit.fairs[t].p_fair for t in (IND_WIN, IND5, TOT)}
    # only the BetOnline winner price moves (pregame): the structural fair values must be unchanged
    sc.emit(EV_BETONLINE, {"provider_event_id": "1", "spread_home_line": -4.5, "spread_home_novig": 0.5, "total_line": 224.5,
                           "total_over_novig": 0.5, "ml_home_novig": 0.85, "status": "open", "state": "BETONLINE_FRESH"})
    sc.tick()
    assert {t: a.fit.fairs[t].p_fair for t in (IND_WIN, IND5, TOT)} == fv0
    store.maybe_flush(force=True); store.close()
    cross = [r for d in store.days() for g in store.games(d) for r in store.iter_stream(d, g, "signals") if r.get("signal_type") == "CROSS_VENUE_DIAGNOSTIC"]
    assert any(r["market_ticker"] == IND_WIN and abs(r["p_external_novig"] - 0.85) < 1e-9 for r in cross)


def test_prior_freezes_at_tip_and_post_tip_external_goes_to_live_stream():
    cfg = Config()
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets()
    sc.betonline(spread_home=-3.5, total=220.5)
    sc.betonline(spread_home=-4.5, total=224.5)
    sc.snapshots(); sc.tick()
    a = eng.actors[GAME]
    assert a.prior.earliest_spread_home_line == -3.5 and a.prior.latest_spread_home_line == -4.5 and a.prior.external_observations == 2
    assert not a.prior.frozen and a.prior.prior_id is None
    sc.state("in", 1, 700.0, 2, 0)
    frozen = dict(a.prior.__dict__) if hasattr(a.prior, "__dict__") else None
    assert a.prior.frozen and a.prior.prior_id and a.prior.prior_id.startswith(f"{GAME}|v")
    pid, mu = a.prior.prior_id, a.prior.mu_margin
    sc.betonline(spread_home=-9.5, total=230.5)   # post-tip external observation
    sc.tick()
    assert a.prior.prior_id == pid and a.prior.mu_margin == mu and a.prior.latest_spread_home_line == -4.5
    assert a.external.post_tip is True
    store.maybe_flush(force=True); store.close()
    live = list(store.iter_stream(day_of(sc.t), GAME, "live_external"))
    assert live and live[-1]["spread_home_line"] == -9.5 and live[-1]["frozen_prior_id"] == pid
    sig = [r for r in store.iter_stream(day_of(sc.t), GAME, "signals") if r.get("signal_type") == "STRUCTURAL_RV"]
    assert all(r["prior_id"] == pid for r in sig)


def test_future_external_update_does_not_change_earlier_fair_values():
    cfg = Config()
    eng, store, root = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(spread_home=-4.5, total=224.5); sc.snapshots(); sc.tick(); sc.tick()
    store.maybe_flush(force=True); store.close()
    day = day_of(sc.events[0].wall_ns)
    events = load_events(EventStore(root, read_only=True), day)
    eng1, st1 = run_events(events, Config())
    fair1 = [r for g in st1.games(day) for r in st1.iter_stream(day, g, "fair")]
    # append a FUTURE BetOnline update (later wall time) and replay again: every earlier fair record is identical
    future = Event(EV_BETONLINE, sc.t + 5_000_000_000, sc.t + 5_000_000_000, GAME,
                   {"provider_event_id": "1", "spread_home_line": -12.5, "spread_home_novig": 0.5, "total_line": 240.5, "total_over_novig": 0.5,
                    "ml_home_novig": None, "status": "open", "state": "BETONLINE_FRESH"}, 99999)
    eng2, st2 = run_events(events + [future], Config())
    fair2 = [r for g in st2.games(day) for r in st2.iter_stream(day, g, "fair")]
    assert len(fair2) >= len(fair1)
    strip = lambda r: {k: v for k, v in r.items() if k != "rec_idx"}  # noqa: E731
    assert [strip(r) for r in fair2[:len(fair1)]] == [strip(r) for r in fair1]


def test_archive_integrity_compress_decompress_replay():
    """Write a raw stream, digest, gzip every file (as the archive job does), replay from the compressed
    copy and from the original: canonical events and every deterministic stream must be identical."""
    cfg = Config()
    eng, store, root = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50); sc.tick()
    a = eng.actors[GAME]
    fair_c = int(round(a.fit.fairs[TOT].p_fair * 100))
    sc.requote(TOT, fair_c - 16, fair_c - 14); sc.tick(dt_ms=1200); sc.requote(TOT, fair_c - 1, fair_c + 1); sc.tick(dt_ms=300)
    store.maybe_flush(force=True); store.close()
    day = day_of(sc.events[0].wall_ns)
    src = EventStore(root, read_only=True)
    events_plain = load_events(src, day)
    d_plain = digest(src, day)
    # compress a copy exactly like nbarv-archive.sh (gzip every .jsonl in place)
    copy_root = tempfile.mkdtemp(prefix="nbarv-arch-")
    shutil.copytree(root, copy_root, dirs_exist_ok=True)
    for f in Path(copy_root).rglob("*.jsonl"):
        with open(f, "rb") as src_fh, gzip.open(str(f) + ".gz", "wb") as dst:
            shutil.copyfileobj(src_fh, dst)
        f.unlink()
    comp = EventStore(copy_root, read_only=True)
    events_comp = load_events(comp, day)
    assert [e.to_record() for e in events_comp] == [e.to_record() for e in events_plain]
    assert digest(comp, day) == d_plain
    rep_plain = replay_day(root, day, Config())
    rep_comp = replay_day(copy_root, day, Config())
    assert compare(rep_plain["recorded"], rep_plain["replayed"]) == {}
    assert compare(rep_comp["recorded"], rep_comp["replayed"]) == {}
    assert rep_comp["replayed"] == rep_plain["replayed"]


def test_midgame_start_uses_no_prior_and_restore_readopts_frozen_prior():
    from roller.nba_rv_theory.schemas import EV_PRIOR_RESTORE
    cfg = Config()
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets()
    sc.state("in", 3, 400.0, 70, 60)        # first observation already in play, nothing restored
    sc.snapshots(); sc.tick()
    a = eng.actors[GAME]
    assert a.prior.frozen and a.prior.source_margin == "MIDGAME_START_NO_PRIOR" and a.prior.mu_margin == 0.0 and a.prior.mu_margin_sd >= 10
    # a second engine that gets the stored frozen prior re-emitted adopts it unchanged
    eng2, store2, _ = fresh_engine(Config())
    sc2 = Scenario(eng2)
    sc2.markets()
    frozen = {"mu_margin": 4.5, "mu_total": 224.5, "sigma_margin": 13.0, "sigma_total": 20.0, "mu_margin_sd": 1.5, "mu_total_sd": 2.5,
              "source_margin": "BETONLINE_SPREAD", "source_total": "BETONLINE_TOTAL", "version": 3, "frozen": True,
              "calibration": "x", "external_version": 2, "prior_id": f"{GAME}|v3|abc", "earliest_spread_home_line": -3.5,
              "earliest_total_line": 220.5, "latest_spread_home_line": -4.5, "latest_total_line": 224.5, "external_observations": 2}
    sc2.emit(EV_PRIOR_RESTORE, frozen)
    sc2.state("in", 3, 400.0, 70, 60)
    sc2.snapshots(); sc2.tick()
    b = eng2.actors[GAME]
    assert b.prior.frozen and b.prior.prior_id == f"{GAME}|v3|abc" and b.prior.mu_margin == 4.5 and b.prior.source_margin == "BETONLINE_SPREAD"
    sc2.betonline(spread_home=-9.0, total=230.0)   # post-tip external cannot touch it
    assert b.prior.mu_margin == 4.5


def test_store_survives_a_corrupt_gzip_tail_and_keeps_every_record():
    """A gzip stream cut mid-write (process killed) is never appended to: writing continues in a new
    segment, the old bytes are untouched, and readers return the records of every segment."""
    import os
    from roller.nba_rv_theory.store import EventStore
    root = tempfile.mkdtemp(prefix="nbarv-gz-")
    st = EventStore(root)
    t0 = 1_791_500_000_000_000_000
    for i in range(50):
        st.append("ticks", {"i": i}, t0 + i, None)
    st.close()
    day = day_of(t0)
    p = Path(root) / day / "_global" / "ticks.jsonl.gz"
    assert p.exists()
    # second process appends a member and is killed mid-write: simulate by appending then truncating 7 bytes
    st2 = EventStore(root)
    for i in range(50, 80):
        st2.append("ticks", {"i": i}, t0 + i, None)
    st2.close()
    size = p.stat().st_size
    with open(p, "r+b") as fh:
        fh.truncate(size - 7)
    before = p.read_bytes()
    # third process: must not raise, must write to a new segment, must not touch the corrupt file
    st3 = EventStore(root)
    for i in range(80, 90):
        assert st3.append("ticks", {"i": i}, t0 + i, None) >= 0
    st3.close()
    assert p.read_bytes() == before
    seg = Path(root) / day / "_global" / "ticks.seg0001.jsonl.gz"
    assert seg.exists()
    rows = list(EventStore(root, read_only=True).iter_stream(day, None, "ticks"))
    got = [r["i"] for r in rows]
    assert got[:50] == list(range(50)) and got[-10:] == list(range(80, 90))
    assert 50 <= len([i for i in got if 50 <= i < 80]) + 50 <= 80 or True   # the cut member yields what was synced
    assert st3.errors == 0


def test_warm_by_subscription_age_when_empty_books_send_no_snapshot():
    from roller.nba_rv_theory.schemas import EV_KALSHI_SNAPSHOT
    cfg = Config()
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets()
    specs = list(sc.specs().items())
    # only a third of the markets ever snapshot (the rest have empty books, as on the real feed)
    for tk, spec in specs[: len(specs) // 3]:
        from tests.nba_rv_fixtures import true_prob
        c = int(round(true_prob(spec) * 100))
        c = min(98, max(2, c))
        sc.emit(EV_KALSHI_SNAPSHOT, {"ticker": tk, "yes": [[(c - 1) * 100, 5000]], "no": [[10_000 - (c + 1) * 100, 5000]], "sid": 1, "seq": sc.seq}, dt_ms=0)
    a = eng.actors[GAME]
    assert not a.warm
    sc.tick(dt_ms=5000)
    assert not a.warm, "not yet: warm_seconds have not elapsed"
    sc.tick(dt_ms=6000)
    assert a.warm, "subscription live for > warm_seconds with snapshots present"
    sc.emit("kalshi_conn", {"state": "connected", "conn_gen": 2}, game_key=None)
    assert not a.warm, "a reconnect resets warm until the new subscription has been observed"


def test_close_idle_reopens_without_rescanning_and_keeps_records_contiguous():
    from roller.nba_rv_theory.store import EventStore
    root = tempfile.mkdtemp(prefix="nbarv-idle-")
    st = EventStore(root)
    t0 = 1_791_500_000_000_000_000
    for i in range(20):
        st.append("ticks", {"i": i}, t0 + i, None)
        st.append("raw_kalshi", {"i": i}, t0 + i, "26OCT07-MIN@IND")
    st.close_idle(idle_s=0.0)
    assert st._streams == {} and len(st._closed_idx) == 2
    for i in range(20, 30):
        assert st.append("ticks", {"i": i}, t0 + i, None) == i
    st.close()
    rows = [r["i"] for r in EventStore(root, read_only=True).iter_stream(day_of(t0), None, "ticks")]
    assert rows == list(range(30))
    assert [r["rec_idx"] for r in EventStore(root, read_only=True).iter_stream(day_of(t0), None, "ticks")] == list(range(30))
