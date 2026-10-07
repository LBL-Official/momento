"""Agent loop, config loading and process-level shutdown, all offline (fake transports / refused localhost)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from archive_testkit import FIX, load, make_cfg, resp

from momento_archive import health
from momento_archive import tape as T
from momento_archive.agent import Agent, discover_once, run_agent
from momento_archive.config import ArchiveConfig, load_config
from momento_archive.registry import RegistryStore

EXAMPLE = Path(__file__).resolve().parents[2] / "config" / "archive.toml.example"
T0 = 1_791_328_200.0            # 2026-10-06T23:10:00Z, inside tonight's live windows
PY = Path(__file__).resolve().parents[1]


def fake_world(url, headers, timeout):
    """Serves the saved fixtures by URL: ESPN scoreboards/summary and Kalshi events."""
    p = urlparse(url)
    q = parse_qs(p.query)
    if "espn.com" in p.netloc:
        if p.path.endswith("/summary"):
            return resp(load("espn_nba_summary_401898716.json"))
        if "mens-college" in p.path:
            return resp({"events": []})
        d = q["dates"][0]
        name = {"20261006": "espn_nba_scoreboard_20261006.json", "20261005": "espn_nba_scoreboard_20261005.json"}.get(d)
        return resp(load(name) if name else {"events": []})
    if p.path.endswith("/events"):
        if q.get("series_ticker") != ["KXNBAGAME"]:
            return resp({"events": [], "cursor": ""})
        status = q["status"][0]
        name = {"open": "kalshi_events_nba_open.json", "settled": "kalshi_events_nba_settled.json"}.get(status)
        return resp({**load(name), "cursor": ""} if name else {"events": [], "cursor": ""})
    return resp({"error": "unexpected"}, 404)


def agent_cfg(tmp_path, **kw):
    base = dict(discovery_interval_s=0.3, heartbeat_s=0.05, espn_live_scoreboard_s=0.05, espn_pregame_scoreboard_s=0.2,
                espn_idle_scoreboard_s=0.2, espn_summary_plays_s=0.05, jobs_interval_s=3600.0, http_backoff_base_s=0.01,
                http_backoff_cap_s=0.02, kalshi_rest_rps=5.0, espn_max_rps=1000.0)
    base.update(kw)
    return make_cfg(tmp_path, **base)


def wait_for(cond, timeout=15.0, step=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = cond()
        if v:
            return v
        time.sleep(step)
    raise AssertionError("condition not met in time")


def clock_from(t0):
    m0 = time.monotonic()
    return lambda: t0 + (time.monotonic() - m0)


def read_hb(root):
    try:
        return json.loads((Path(root) / "health" / "agent.json").read_text())
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ the loop


def test_agent_discovers_captures_heartbeats_and_stops_cleanly(tmp_path):
    cfg = agent_cfg(tmp_path)
    stop = threading.Event()
    out: list[Agent] = []
    rc: list[int] = []
    clock = clock_from(T0)
    th = threading.Thread(target=lambda: rc.append(run_agent(cfg, stop, agent_out=out, transport=fake_world, clock=clock)))
    th.start()
    try:
        hb = wait_for(lambda: (h := read_hb(tmp_path)) and h["discovery"]["last_ok"] and h["espn"].get("mode") == "LIVE"
                      and h["espn"]["counters"].get("scoreboard_ok", 0) >= 5 and h)
        # heartbeat format shared with health.py: epoch-second numbers and a pid
        assert hb["pid"] == os.getpid() and isinstance(hb["now"], float) and isinstance(hb["started_at"], float)
        assert T0 <= hb["started_at"] <= hb["now"] < T0 + 60
        assert hb["discovery"]["summary"]["registered"] == 11 and hb["games_registered"] == 11
        assert hb["unmapped"] == ["KXNBAGAME-26OCT07MILOKC", "KXNBAGAME-26OCT07MININD"] or sorted(hb["unmapped"]) == [
            "KXNBAGAME-26OCT07MILOKC", "KXNBAGAME-26OCT07MININD"]
        assert hb["disk_free_bytes"] and hb["disk_level"] in ("OK", "WARN", "CRITICAL")
        assert hb["espn"]["mode"] == "LIVE" and set(hb["threads"]) == {"discovery", "espn", "heartbeat", "jobs", "rest"}
        assert hb["http"]["kalshi"]["requests"] >= 3 and hb["http"]["espn"]["requests"] >= 3
        status = health.collect_status(tmp_path, now=clock())
        assert status["AGENT_RUNNING"] is True
        # the registry the collector reads was written
        wait_for(lambda: RegistryStore(tmp_path).read_day("2026-10-06"))
        day = RegistryStore(tmp_path).read_day("2026-10-06")
        assert len(day.games) == 4 and all(g["espn_game_id"] for g in day.games)
    finally:
        stop.set()
        th.join(30)
    assert rc == [0] and not th.is_alive()
    final = read_hb(tmp_path)
    assert final["stopping"] is True
    espn_dir = tmp_path / "tape" / "espn"
    assert list(espn_dir.glob("*/*.mkt.open")) == [] and list(espn_dir.glob("*/*.mkt"))      # sealed, nothing left open
    reports = T.verify_stream(espn_dir)
    assert reports and all(r.ok and r.sealed for r in reports), [r.errors for r in reports]
    from momento_archive.espn_capture import state_rows_from_tape
    reb = state_rows_from_tape(tmp_path)
    assert reb.n_ok > 3 and any(s.espn_game_id == "401901820" for s in reb.states)
    assert reb.n_full_summaries == 0                                                          # scheduled in the fixture: no summaries yet


def test_agent_survives_a_total_network_outage(tmp_path):
    cfg = agent_cfg(tmp_path, http_max_attempts=2)
    calls = []

    def dead(url, headers, timeout):
        calls.append(url)
        raise ConnectionError("network is unreachable")

    stop = threading.Event()
    out: list[Agent] = []
    th = threading.Thread(target=lambda: run_agent(cfg, stop, agent_out=out, transport=dead, clock=clock_from(T0)))
    th.start()
    try:
        hb = wait_for(lambda: (h := read_hb(tmp_path)) and h["discovery"]["failures"] >= 2 and h["espn"]["counters"]["scoreboard_err"] >= 2 and h)
        assert hb["discovery"]["last_ok"] is None and hb["discovery"]["last_error"]
        assert hb["espn"]["counters"]["loop_exceptions"] == 0 and hb["espn"]["consecutive_errors"] >= 2
        assert {t.name for t in out[0].threads if t.is_alive()} >= {"discovery", "espn", "heartbeat"}   # nothing died
        assert health.collect_status(tmp_path, now=hb["now"])["AGENT_RUNNING"] is True
    finally:
        stop.set()
        th.join(30)
    assert not th.is_alive()
    metas = []
    for p in T.list_segments(tmp_path / "tape" / "espn"):
        for r in T.read_segment(p).records:
            if r.kind == T.KIND_HTTP_RESP:
                metas.append(T.parse_http_resp(r.payload)[0])
    assert metas and all(m["status"] == 0 and "ConnectionError" in m["error"] for m in metas)   # outage is on the tape
    assert all(r.ok for r in T.verify_stream(tmp_path / "tape" / "espn"))


def test_a_second_agent_on_the_same_root_refuses_to_start(tmp_path):
    a = Agent(agent_cfg(tmp_path), transport=fake_world, clock=clock_from(T0))
    a.build()
    try:
        b = Agent(agent_cfg(tmp_path), transport=fake_world, clock=clock_from(T0), tape_lock_retries=1, tape_lock_wait_s=0.0)
        with pytest.raises(T.TapeError):
            b.build()
    finally:
        a.shutdown()


def test_jobs_are_spawned_niced_never_overlapping_and_skipped_when_the_module_is_missing(tmp_path, monkeypatch):
    import importlib.util
    a = Agent(agent_cfg(tmp_path), transport=fake_world, clock=clock_from(T0),
              jobs_cmd=[sys.executable, "-c", "import time; time.sleep(1.0)"])
    a.build()
    try:
        assert a.jobs["enabled"] is True
        assert a.spawn_jobs() is True and a.jobs["spawns"] == 1
        assert a.spawn_jobs() is False and a.jobs["spawns"] == 1                           # previous run still going
        wait_for(lambda: a._jobs_proc.poll() is not None, timeout=10)
        assert a.spawn_jobs() is True and a.jobs["spawns"] == 2 and a.jobs["last_rc"] == 0
        a._jobs_proc.wait(10)
        assert (tmp_path / "logs" / "jobs.log").exists()
    finally:
        a.shutdown()
    cmd = Agent(agent_cfg(tmp_path / "x"), clock=clock_from(T0)).jobs_command()
    assert cmd[-3:-1] == ["--root", str(tmp_path / "x")] or "--root" in cmd
    assert "momento_archive.jobs" in cmd and (cmd[0] == "/usr/bin/nice" or cmd[0] == sys.executable)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a, **k: None)
    b = Agent(agent_cfg(tmp_path / "y"), transport=fake_world, clock=clock_from(T0))
    b.build()
    try:
        assert b.jobs["enabled"] is False
        b._jobs_loop()                                                                      # returns immediately, no spawn
        assert b.jobs["spawns"] == 0
    finally:
        b.shutdown()


# ------------------------------------------------------------------ process level


def test_sigterm_flushes_and_seals_the_tape_and_exits_zero(tmp_path):
    """Real process, real signal, no external network: both base URLs point at a closed local port."""
    root = tmp_path / "root"
    cfg = tmp_path / "archive.toml"
    cfg.write_text("\n".join([
        "[espn]", 'espn_base_url = "http://127.0.0.1:9/apis/site/v2/sports"', "espn_idle_scoreboard_s = 0.2",
        "espn_live_scoreboard_s = 0.2", "espn_max_rps = 1000",
        "[kalshi]", 'kalshi_base_url = "http://127.0.0.1:9/trade-api/v2"', "http_max_attempts = 1", "kalshi_rest_rps = 5",
        "[discovery]", "discovery_interval_s = 1",
        "[agent]", "heartbeat_s = 0.2", "jobs_interval_s = 3600"]))
    env = dict(os.environ, PYTHONPATH=str(PY), PYTHONUNBUFFERED="1")
    env.pop("MOMENTO_ARCHIVE_ROOT", None)
    proc = subprocess.Popen([sys.executable, "-m", "momento_archive.agent", "--root", str(root), "--config", str(cfg)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        hb = wait_for(lambda: (h := read_hb(root)) and h["espn"].get("counters", {}).get("scoreboard_err", 0) >= 1 and h, timeout=40)
        assert hb["pid"] == proc.pid and hb["discovery"]["runs"] >= 1
        proc.send_signal(signal.SIGTERM)
        rc = proc.wait(40)
    finally:
        if proc.poll() is None:
            proc.kill()
    out = proc.stdout.read()
    assert rc == 0, out[-2000:]
    espn_dir = root / "tape" / "espn"
    assert list(espn_dir.glob("*/*.mkt.open")) == []
    reports = T.verify_stream(espn_dir)
    assert reports and all(r.ok and r.sealed for r in reports)
    assert read_hb(root)["stopping"] is True
    assert "shutting down" in out


def test_module_help_runs():
    p = subprocess.run([sys.executable, "-m", "momento_archive.agent", "--help"], cwd=PY, capture_output=True, text=True,
                       env=dict(os.environ, PYTHONPATH=str(PY)), timeout=60)
    assert p.returncode == 0 and "--root" in p.stdout and "--config" in p.stdout


# ------------------------------------------------------------------ config


def test_example_toml_loads_and_matches_the_defaults():
    c = load_config(EXAMPLE, root="/tmp/archive-test")
    d = ArchiveConfig()
    assert c.unknown_keys == () and c.sports == ("NBA", "NCAAB") and c.ncaab_scope == "all"
    for k in ("season", "pregame_minutes", "subscribe_until_after_start_hours", "discovery_interval_s", "discovery_days_back",
              "discovery_days_ahead", "kalshi_rest_rps", "espn_live_scoreboard_s", "espn_pregame_scoreboard_s",
              "espn_idle_scoreboard_s", "espn_summary_plays_s", "espn_raw_summary_snapshot_s", "warn_free_gb",
              "critical_free_gb", "halt_optional_free_gb", "user_agent", "jobs_interval_s"):
        assert getattr(c, k) == getattr(d, k), k
    assert (d.pregame_minutes, d.subscribe_until_after_start_hours, d.discovery_interval_s) == (90, 8.0, 600.0)
    assert (d.discovery_days_back, d.discovery_days_ahead, d.kalshi_rest_rps) == (1, 2, 2.0)
    assert (d.espn_live_scoreboard_s, d.espn_pregame_scoreboard_s, d.espn_idle_scoreboard_s) == (5.0, 60.0, 600.0)
    assert (d.espn_summary_plays_s, d.espn_raw_summary_snapshot_s) == (30.0, 300.0)
    assert (d.warn_free_gb, d.critical_free_gb, d.halt_optional_free_gb) == (40.0, 15.0, 25.0)
    assert d.user_agent == "MomentoArchive/0.1 (research data retention)" and d.season == "2026-27"
    assert c.phase_calendar["NBA"]["preseason_end"] == "2026-10-19"
    assert c.registry_dir == Path("/tmp/archive-test/registry/games")


def test_root_precedence_env_and_cli_and_toml(tmp_path, monkeypatch):
    toml = tmp_path / "a.toml"
    toml.write_text('[archive]\narchive_root = "/from/toml"\nsports = ["nba"]\nncaab_scope = "p5_only"\n')
    assert load_config(toml, env={}).archive_root == Path("/from/toml")
    assert load_config(toml, env={"MOMENTO_ARCHIVE_ROOT": "/from/env"}).archive_root == Path("/from/env")
    assert load_config(toml, root="/from/cli", env={"MOMENTO_ARCHIVE_ROOT": "/from/env"}).archive_root == Path("/from/cli")
    c = load_config(toml, env={})
    assert c.sports == ("NBA",) and c.ncaab_scope == "p5_only"
    assert load_config(None, env={}).archive_root == Path("~/MomentoArchive/2026-27").expanduser()
    assert load_config(None, env={"MOMENTO_ARCHIVE_CONFIG": str(toml)}).ncaab_scope == "p5_only"
    assert load_config(None, env={"MOMENTO_ARCHIVE_CONFIG": str(tmp_path / "missing.toml")}).ncaab_scope == "all"
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "missing.toml", env={})


def test_config_validation_and_unknown_keys(tmp_path):
    toml = tmp_path / "b.toml"
    toml.write_text('[archive]\nfuture_key = 1\n[espn]\nespn_live_scoreboard_s = "2.5"\n[disk]\nwarn_free_gb = 50\n')
    c = load_config(toml, root=tmp_path, env={})
    assert c.unknown_keys == ("future_key",) and c.espn_live_scoreboard_s == 2.5 and c.warn_free_gb == 50.0
    for bad in ('ncaab_scope = "some"', 'sports = ["MLB"]', 'kalshi_rest_rps = 50', 'user_agent = "Mozilla/5.0 Chrome/128"',
                'discovery_days_back = -1'):
        toml.write_text(f"[archive]\n{bad}\n")
        with pytest.raises(ValueError):
            load_config(toml, root=tmp_path, env={})
    assert isinstance(ArchiveConfig().to_dict()["archive_root"], str)


def test_discover_once_writes_the_registry_without_capture_or_tape(tmp_path):
    from datetime import datetime, timezone
    s = discover_once(agent_cfg(tmp_path), transport=fake_world, now=datetime(2026, 10, 6, 20, 0, tzinfo=timezone.utc))
    assert s["ok"] and s["registered"] == 11 and s["mapped"] == {"EXACT": 9, "UNMAPPED": 2}
    assert RegistryStore(tmp_path).list_days() == ["2026-10-05", "2026-10-06", "2026-10-07"]
    assert not (tmp_path / "tape").exists()


def test_requests_transport_sends_only_the_honest_headers_to_a_local_server():
    """The real default transport (requests) against a loopback server: no external traffic."""
    import gzip
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from momento_archive.espn import EspnClient

    seen = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, dict(self.headers)))
            body = gzip.compress(json.dumps({"events": []}).encode())
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        cfg = make_cfg("/nonexistent", espn_base_url=f"http://127.0.0.1:{srv.server_port}/apis/site/v2/sports")
        res = EspnClient(cfg).scoreboard("NBA", "2026-10-06", dedupe=False)
    finally:
        srv.shutdown()
    assert res.ok and res.json() == {"events": []}
    path, headers = seen[0]
    assert path == "/apis/site/v2/sports/basketball/nba/scoreboard?dates=20261006"
    h = {k.lower(): v for k, v in headers.items()}
    assert h["user-agent"] == "MomentoArchive/0.1 (research data retention)" and h["accept"] == "application/json"
    banned = {"sec-ch-ua", "sec-ch-ua-mobile", "sec-ch-ua-platform", "sec-fetch-site", "sec-fetch-mode", "sec-fetch-dest",
              "origin", "referer", "cookie", "authorization", "upgrade-insecure-requests"}
    assert not banned & set(h), banned & set(h)
    assert set(h) <= {"host", "user-agent", "accept", "accept-encoding", "connection"}
