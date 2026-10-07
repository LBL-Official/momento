"""Periodic jobs: end-to-end on synthetic tapes, idempotency, failure isolation, lock, alerts."""

from __future__ import annotations

import fcntl
import json
from pathlib import Path

import pytest
from archive_testkit import make_cfg, ns
from test_compact_streams import EV, GAME as BASE_GAME, TK_A, TK_B, make_rest_tape

from momento_archive import alerts as AL
from momento_archive import compact as C
from momento_archive import jobs as J
from momento_archive import manifest as M
from momento_archive.registry import RegistryStore

NOW = ns(2026, 10, 7, 12, 0) / 1e9          # long after the game window


def game(**kw) -> dict:
    g = {"game_key": EV, "sport": "NBA", "season": "2026-27", "kalshi_event": EV, "kalshi_series": "KXNBAGAME",
         "tickers": [TK_A, TK_B], "state": "scheduled", "exchange_index": 3,
         "away_code": "NOP", "home_code": "OKC", "espn_game_id": None,
         "scheduled_start_utc": "2026-10-07T00:00:00Z", "subscribe_from_utc": "2026-10-06T22:30:00Z",
         "subscribe_until_utc": "2026-10-07T08:00:00Z", "mapping_authority": "NONE", "mapping_confidence": "UNMAPPED"}
    g.update(kw)
    return g


def setup(tmp_path, *, rest=True, games=None):
    cfg = make_cfg(tmp_path)
    store = RegistryStore(tmp_path)
    store.write_day("2026-10-06", games or [game()])
    if rest:
        make_rest_tape(tmp_path)
    return cfg


def run(cfg, **kw):
    return J.run_jobs(cfg, now=NOW, do_backfill=False, history=False, replay_check=False, **kw)


def test_end_to_end_manifest_index_health_and_alerts(tmp_path):
    cfg = setup(tmp_path)
    out = run(cfg)
    assert out["status"] == "OK" and len(out["games"]) == 1
    r = out["games"][0]
    assert r["steps"]["compact_rest"] == "WRITTEN" and r["steps"]["manifest"] == "WRITTEN"
    man = M.read_manifest(tmp_path, dict(BASE_GAME))
    assert man["trade_count"] == 3 and man["settlement_present"] is True       # t1, t2, t3; both markets finalized
    assert man["classification"] in ("PARTIAL", "HISTORICAL_UNAVAILABLE")
    idx = (tmp_path / "index" / "season_index.csv").read_text().splitlines()
    assert idx[0].startswith("schedule_date,sport") and EV in idx[1]
    hb = json.loads((tmp_path / "health" / "jobs.json").read_text())
    assert hb["last_ok"] and hb["games_processed"] == 1 and hb["pid"]
    assert out["index"]["games"] == 1
    # ESPN is unmapped for this game: reported, not fatal
    assert any(a["kind"] == "ESPN_UNMAPPED" for a in AL.AlertStore(tmp_path).active())


def test_second_run_is_a_no_op_with_identical_files(tmp_path):
    cfg = setup(tmp_path)
    run(cfg)
    gdir = C.game_dir(tmp_path, BASE_GAME)
    before = {p.relative_to(tmp_path).as_posix(): (p.stat().st_mtime_ns, p.stat().st_size)
              for p in gdir.rglob("*") if p.is_file() and p.name not in (".compact.lock", ".espn.lock")}
    out = run(cfg)
    assert out["games"][0]["steps"]["manifest"] == "UNCHANGED"
    after = {p.relative_to(tmp_path).as_posix(): (p.stat().st_mtime_ns, p.stat().st_size)
             for p in gdir.rglob("*") if p.is_file() and p.name not in (".compact.lock", ".espn.lock")}
    assert before == after                                                     # nothing rewritten
    # forcing recomputes but yields the same content
    man1 = M.read_manifest(tmp_path, BASE_GAME)
    run(cfg, force=True)
    man2 = M.read_manifest(tmp_path, BASE_GAME)
    for k in ("trade_count", "classification", "settlement_present", "archive_checksum", "replay_hash"):
        assert man1[k] == man2[k]


def test_live_games_are_not_processed(tmp_path):
    cfg = setup(tmp_path, games=[game(scheduled_start_utc="2026-10-07T11:00:00Z")])    # tips 1 h before NOW
    out = run(cfg)
    assert out["games"] == []


def test_one_failing_game_does_not_stop_the_others(tmp_path, monkeypatch):
    other = game(game_key="KXNBAGAME-26OCT06AAABBB", kalshi_event="KXNBAGAME-26OCT06AAABBB",
                 tickers=["KXNBAGAME-26OCT06AAABBB-AAA", "KXNBAGAME-26OCT06AAABBB-BBB"])
    cfg = setup(tmp_path, games=[game(), other])
    real = M.build_manifest

    def boom(root, g, **kw):
        if g["game_key"] == other["game_key"]:
            raise RuntimeError("disk exploded")
        return real(root, g, **kw)

    monkeypatch.setattr(J.M, "build_manifest", boom)
    out = run(cfg)
    by = {r["game_key"]: r for r in out["games"]}
    assert by[EV]["steps"]["manifest"] == "WRITTEN"
    assert by[other["game_key"]]["steps"]["manifest"] == "FAILED" and by[other["game_key"]]["errors"]
    assert out["status"] == "OK"
    assert any(a["kind"] == "COMPACTION_FAILED" for a in AL.AlertStore(tmp_path).active())


def test_concurrent_run_is_refused_with_busy(tmp_path):
    cfg = setup(tmp_path)
    (tmp_path / "health").mkdir(exist_ok=True)
    fh = open(tmp_path / "health" / "jobs.lock", "ab")
    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        assert run(cfg)["status"] == "BUSY"
    finally:
        fh.close()
    assert run(cfg)["status"] == "OK"


def test_disk_halt_skips_only_optional_derived_work(tmp_path, monkeypatch):
    cfg = setup(tmp_path)
    low = J.ST.DiskStatus(5 * J.ST.GB, 500 * J.ST.GB, "CRITICAL", True)
    monkeypatch.setattr(J.ST, "disk_status", lambda *a, **k: low)
    out = run(cfg)
    r = out["games"][0]
    assert r["steps"]["compact_rest"] == "WRITTEN" and r["steps"]["manifest"] == "WRITTEN"   # raw work still done
    assert r["steps"]["derive"] == "HALTED_DISK"
    kinds = {a["kind"] for a in AL.AlertStore(tmp_path).active()}
    assert "DISK_CRITICAL" in kinds


def test_pending_backfill_selects_only_finished_unfetched_games(tmp_path):
    cfg = setup(tmp_path, rest=False, games=[
        game(), game(game_key="KXNBAGAME-26OCT07NEWGAM", scheduled_start_utc="2026-10-07T11:00:00Z",
                     tickers=["KXNBAGAME-26OCT07NEWGAM-AAA", "KXNBAGAME-26OCT07NEWGAM-BBB"],
                     kalshi_event="KXNBAGAME-26OCT07NEWGAM")])
    todo = J.pending_backfill(cfg, NOW)
    assert [g["game_key"] for g in todo] == [EV]
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "backfill_state.json").write_text(json.dumps({EV: {"done": 1.0}}))
    assert J.pending_backfill(cfg, NOW) == []


def test_unrelated_new_tape_segments_do_not_rewrite_a_finished_game(tmp_path):
    """Regression: the live REST/ESPN streams are shared by all games, so a new segment from another
    game must not change this finished game's inputs (this rewrote every game on real data)."""
    from momento_archive import tape as T
    from test_compact_streams import http, orderbook
    from archive_testkit import Clock
    cfg = setup(tmp_path)
    run(cfg)
    gdir = C.game_dir(tmp_path, BASE_GAME)

    def snapshot():
        return {p.relative_to(tmp_path).as_posix(): (p.stat().st_mtime_ns, p.stat().st_size)
                for p in gdir.rglob("*") if p.is_file() and p.name not in (".compact.lock", ".espn.lock")}
    before = snapshot()
    clock = Clock(ns(2026, 10, 7, 9, 0))                      # later, about a different game
    w = T.TapeWriter(tmp_path, T.STREAM_REST, clock=clock, block_interval_s=0.0)
    http(w, clock, "/markets/KXNBAGAME-26OCT07ZZZYYY-ZZZ/orderbook?depth=0", orderbook([["0.5000", "1.00"]], []))
    w.close()
    w2 = T.TapeWriter(tmp_path, T.STREAM_ESPN, clock=clock, block_interval_s=0.0)
    w2.append(T.KIND_HTTP_RESP, T.http_resp_payload({"source": "espn", "url": "https://x/scoreboard?dates=20261007",
                                                     "status": 200, "resp_recv_wall_ns": clock()[0]}, b"{}"))
    w2.close()
    out = run(cfg)
    assert out["games"][0]["steps"]["manifest"] == "UNCHANGED"
    assert snapshot() == before


def test_verify_rechecks_stored_hashes_including_registered_table_types(tmp_path):
    """Regression: verify must be able to re-read venue/espn tables (their definitions register on import)."""
    import subprocess, sys
    from momento_archive import verify as VF
    cfg = setup(tmp_path)
    run(cfg)
    rep = VF.verify_archive(tmp_path)
    assert rep["n_games"] == 1 and rep["n_with_problems"] == 0, rep
    # corrupt one compacted table: verify must notice
    gdir = C.game_dir(tmp_path, BASE_GAME)
    victim = next((gdir / "rest").glob("trades.parquet"))
    data = bytearray(victim.read_bytes())
    data[len(data) // 2] ^= 0xFF
    victim.write_bytes(bytes(data))
    bad = VF.verify_archive(tmp_path)
    assert bad["n_with_problems"] == 1 and any("rest/trades.parquet" in p for p in bad["games"][0]["problems"])
    # a fresh interpreter that never imported backfill/espn_merge directly can still verify
    out = subprocess.run([sys.executable, "-c",
                          "import sys; sys.path.insert(0, '.'); from momento_archive import verify; print('ok')"],
                         capture_output=True, text=True, cwd=str(Path(__file__).resolve().parents[1]))
    assert out.stdout.strip() == "ok", out.stderr


def test_read_state_rows_returns_ordered_espn_state_dicts(tmp_path):
    from momento_archive import espn_merge as EM
    assert EM.read_state_rows(tmp_path, BASE_GAME) == []                   # no ESPN data: empty, not an error
    gdir = EM.espn_dir(tmp_path, BASE_GAME)
    gdir.mkdir(parents=True)
    rows = [{n: None for n in EM.ESPN_STATE.names} for _ in range(2)]
    for i, r in enumerate(reversed(rows)):
        r.update(espn_game_id="1", source="scoreboard", stream="espn", completed=False, recv_wall_ns=100 - i * 50,
                 recv_mono_ns=1, rec_idx=i, kalshi_event=EV, status_state="in")
    EM.write_parquet(gdir / "espn_state.parquet", EM._table(EM.ESPN_STATE, rows), EM.ESPN_STATE.name, already_sorted=True)
    got = EM.read_state_rows(tmp_path, BASE_GAME)
    assert [r["recv_wall_ns"] for r in got] == [50, 100] and got[0]["status_state"] == "in"


def test_ws_game_runs_through_compaction_validation_derive_and_shadow(tmp_path):
    """A game with a WebSocket book goes all the way: compact -> manifest -> derive -> shadow tables written."""
    from test_compact import GAME as WS_GAME, build_game
    from test_replay import FakeClock
    import test_compact as TC
    w, feeder = build_game(tmp_path, deltas=150, clock=FakeClock())
    w.close()
    store = RegistryStore(tmp_path)
    reg = dict(WS_GAME, state="scheduled", exchange_index=3, espn_game_id=None, kalshi_series="KXNBAGAME",
               subscribe_from_utc="2026-10-06T21:30:00Z", subscribe_until_utc="2026-10-07T07:00:00Z",
               mapping_authority="NONE", mapping_confidence="UNMAPPED")
    reg.pop("schedule_date", None)
    store.write_day("2026-10-06", [reg])
    cfg = make_cfg(tmp_path)
    out = J.run_jobs(cfg, now=ns(2026, 10, 7, 12, 0) / 1e9, do_backfill=False, history=False, replay_check=True)
    r = out["games"][0]
    assert r["steps"]["compact_kalshi"] in ("WRITTEN", "REWRITTEN") and r["steps"]["manifest"] == "WRITTEN", r
    assert r["steps"].get("derive") == "OK" and r["steps"].get("shadow") == "OK", r
    gdir = C.game_dir(tmp_path, WS_GAME)
    assert (gdir / "derived" / "v1" / "shadow" / "_shadow.json").exists()
    assert (gdir / "derived" / "v1" / "candles_1m.parquet").exists()
    man = M.read_manifest(tmp_path, WS_GAME)
    assert man["book_class"] in ("LIVE_FULL_BOOK", "LIVE_PARTIAL_BOOK") and man["snapshot_count"] >= 2
    again = J.run_jobs(cfg, now=ns(2026, 10, 7, 12, 5) / 1e9, do_backfill=False, history=False, replay_check=True)
    assert again["games"][0]["steps"]["manifest"] == "UNCHANGED"
